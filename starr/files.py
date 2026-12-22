"""Download the files of a claim and turn every page into one image.

Links and files come from strangers, so nothing is trusted: not the address, the size, the type or the number of pages.
"""
import io
import ipaddress
import os
import re
import socket
import time
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import pymupdf
import urllib3
from PIL import Image, ImageOps

MAX_BYTES = 50_000_000     # one file
MAX_PAGES = 200            # one claim
MAX_PIXELS = 60_000_000    # one photo, checked before it is opened
LONGEST_SIDE = 3500        # of a page image
SECONDS = 120              # for one download
NAT64 = ipaddress.ip_network("64:ff9b::/96")


class FileProblem(Exception):
    """The file cannot be used. An officer must ask for it again."""


class TryAgain(Exception):
    pass


def local_files_allowed() -> bool:
    return os.environ.get("STARR_ALLOW_LOCAL_FILES") == "1"  # only for tests on our own computer


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.is_global and not ip.is_multicast and str(ip) != "168.63.129.16" and not (ip.version == 6 and ip in NAT64)


def safe_target(url: str) -> tuple[str, str, int, str, str]:
    """Return (scheme, host, port, path, IP address). We then connect to exactly this IP address,
    so the name cannot lead to a public address now and to a private one a moment later."""
    if len(url) > 4000 or re.search(r"[\\\x00-\x20\x7f]", url):
        raise FileProblem("the link is not a web address")
    try:
        parts = urllib3.util.parse_url(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        host = (parts.host or "").strip("[]")
        if parts.scheme not in ("http", "https") or not host or parts.auth or host != (urlsplit(url).hostname or "").strip("[]"):
            raise ValueError
        if port not in (80, 443) and not local_files_allowed():
            raise ValueError
        found = [a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    except OSError:
        raise FileProblem("the address of the link does not exist")
    except (ValueError, urllib3.exceptions.HTTPError):
        raise FileProblem("the link is not a web address")
    if not found or not (local_files_allowed() or all(is_public(a) for a in found)):
        raise FileProblem("the link points to a private network")
    return parts.scheme, host, port, parts.request_uri, found[0]


def fetch(url: str) -> bytes:
    end = time.monotonic() + SECONDS
    for _ in range(5):  # follow redirects, and check each one
        scheme, host, port, path, ip = safe_target(url)
        options = {"timeout": urllib3.Timeout(connect=10, read=30), "retries": False, "maxsize": 1}
        if scheme == "https":  # the certificate must belong to the name in the link
            pool = urllib3.HTTPSConnectionPool(ip, port, server_hostname=host, assert_hostname=host, **options)
        else:
            pool = urllib3.HTTPConnectionPool(ip, port, **options)
        name = f"[{host}]" if ":" in host else host
        with pool:
            r = pool.urlopen("GET", path, headers={"Host": name if port in (80, 443) else f"{name}:{port}", "Accept-Encoding": "identity", "User-Agent": "claims-reader"},
                             redirect=False, preload_content=False, decode_content=False, assert_same_host=False)
            try:
                if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    url = urljoin(url, r.headers["Location"])
                    continue
                if r.status >= 500 or r.status == 429:
                    raise TryAgain(f"the link gives error {r.status}")
                if r.status != 200:
                    raise FileProblem(f"the link gives error {r.status}")
                if r.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise FileProblem("the file is compressed in a way that we do not accept")
                data = bytearray()
                for part in r.stream(1 << 18, decode_content=False):
                    data += part
                    if len(data) > MAX_BYTES:
                        raise FileProblem("the file is larger than 50 MB")
                    if time.monotonic() > end:
                        raise FileProblem("the download was too slow")
                return bytes(data)
            finally:
                r.close()
    raise FileProblem("the link has too many redirects")


def download(url: str, tries=3) -> bytes:
    for left in reversed(range(tries)):
        try:
            return fetch(url)
        except TryAgain as error:
            problem = str(error)
        except (urllib3.exceptions.HTTPError, OSError) as error:
            problem = f"no connection ({type(error).__name__})"
        if not left:
            raise FileProblem(problem)


def file_name(url: str, number: int) -> str:
    name = re.sub(r"[^\w.\-]", "_", unquote(url.split("?")[0].split("#")[0].rsplit("/", 1)[-1]))[-80:].lstrip(".")
    return name or f"file_{number}"


def to_images(data: bytes, name: str, folder: Path, most=MAX_PAGES) -> list[Path]:
    """One PNG for each page. PDF pages use 200 dots per inch."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, images = Path(name).stem, []
    try:
        if b"%PDF" in data[:1024]:
            with pymupdf.open(stream=data, filetype="pdf") as document:
                if document.page_count > most:
                    raise FileProblem(f"the claim has more than {MAX_PAGES} pages")
                for n, page in enumerate(document, 1):
                    scale = min(200 / 72, LONGEST_SIDE / max(page.rect.width, page.rect.height, 1))
                    path = folder / f"{stem}_p{n}.png"
                    page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).save(path)
                    images.append(path)
        else:
            if most < 1:
                raise FileProblem(f"the claim has more than {MAX_PAGES} pages")
            with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as photo:
                if photo.width * photo.height > MAX_PIXELS:  # known from the first bytes, before the photo uses any memory
                    raise FileProblem("the photo is too large")
                photo = ImageOps.exif_transpose(photo).convert("RGB")  # a phone can store the photo sideways
                photo.thumbnail((LONGEST_SIDE, LONGEST_SIDE), Image.LANCZOS)
                path = folder / f"{stem}_p1.png"
                photo.save(path, compress_level=1)
                images.append(path)
    except FileProblem:
        raise
    except Exception as error:
        raise FileProblem(f"the file cannot be opened ({type(error).__name__})")
    if not images:
        raise FileProblem("the file has no pages")
    return images
