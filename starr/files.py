"""Download the files of a claim and turn every page into one image."""
import ipaddress
import os
import re
import socket
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import pymupdf
import requests

MAX_BYTES = 50_000_000
MAX_PAGES = 200


class FileProblem(Exception):
    """The file cannot be used. An officer must ask for it again."""


def check_address(url: str):
    """The server must not open addresses inside its own network for a stranger."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FileProblem("the link is not a web address")
    if os.environ.get("STARR_ALLOW_LOCAL_FILES") == "1":  # only for tests on our own computer
        return
    try:
        found = {a[4][0] for a in socket.getaddrinfo(parts.hostname, parts.port or 443)}
    except OSError:
        raise FileProblem("the address of the link does not exist")
    if not all(ipaddress.ip_address(a).is_global for a in found):
        raise FileProblem("the link points to a private network")


def fetch(url: str) -> bytes:
    for _ in range(5):  # follow redirects, and check each one
        check_address(url)
        with requests.get(url, timeout=(10, 60), stream=True, allow_redirects=False) as r:
            if r.is_redirect:
                url = urljoin(url, r.headers["Location"])
                continue
            if r.status_code >= 500 or r.status_code == 429:
                raise requests.HTTPError(f"the link gives error {r.status_code}")  # a new try can help
            if r.status_code != 200:
                raise FileProblem(f"the link gives error {r.status_code}")
            data = b""
            for part in r.iter_content(1 << 20):
                data += part
                if len(data) > MAX_BYTES:
                    raise FileProblem("the file is larger than 50 MB")
            return data
    raise FileProblem("the link has too many redirects")


def download(url: str, tries=3) -> bytes:
    for left in reversed(range(tries)):
        try:
            return fetch(url)
        except requests.RequestException as error:
            if not left:
                raise FileProblem(str(error) if isinstance(error, requests.HTTPError) else f"no connection ({type(error).__name__})")


def file_name(url: str, number: int) -> str:
    name = re.sub(r"[^\w.\-]", "_", unquote(urlsplit(url).path.rsplit("/", 1)[-1]))[-80:].lstrip(".")
    return name or f"file_{number}"


def to_images(data: bytes, name: str, folder: Path) -> list[Path]:
    """One PNG for each page. PDF pages use 200 dots per inch."""
    folder.mkdir(parents=True, exist_ok=True)
    is_pdf = b"%PDF" in data[:1024]
    images = []
    try:
        with pymupdf.open(stream=data, filetype="pdf" if is_pdf else None) as document:
            if document.page_count > MAX_PAGES:
                raise FileProblem(f"the file has more than {MAX_PAGES} pages")
            for n, page in enumerate(document, 1):
                if is_pdf:
                    scale = 200 / 72
                else:  # a photo: use its own pixels, but not more than 3500 on the long side
                    pixels = max(pymupdf.Pixmap(data).irect[2:])
                    scale = min(pixels, 3500) / max(page.rect.width, page.rect.height)
                path = folder / f"{Path(name).stem}_p{n}.png"
                page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).save(path)
                images.append(path)
    except FileProblem:
        raise
    except Exception as error:
        raise FileProblem(f"the file cannot be opened ({type(error).__name__})")
    if not images:
        raise FileProblem("the file has no pages")
    return images
