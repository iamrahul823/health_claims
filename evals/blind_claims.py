"""The answers of our blind claims, and what the program gave on its first try, before any repair.

    python evals/blind_claims.py                 scores the saved first try
    python evals/blind_claims.py --read          runs the program now on the saved text of all pages. Needs no model, no server and no claims pack
    python evals/blind_claims.py --data FOLDER   scores what a server gives now, from its STARR_DATA folder

blind_claims.json holds the answers. blind_pages.json.gz holds the text that the live server read on each page, with its place. First names and
policy numbers in it are changed. The pictures are on the live site under "Test claims".
--read ends with an error when one claim is not right, so GitHub runs it on every push."""
import argparse
import gzip
import json
import sqlite3
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent


def score(want: dict, got: dict) -> str:
    """A query costs an officer time, but nobody is paid or refused wrongly. 'wrong' is a decision that should have been another one."""
    flags = sorted(want["fraud_flags"]) == sorted(got["fraud_flags"])
    amount = abs((got["payable_amount"] or 0) - want["payable_amount"]) <= 2  # two rupees for rounding
    if flags and amount and want["decision"] == got["decision"]:
        return "right"
    if got["decision"] != "query" or not set(want["fraud_flags"]) <= set(got["fraud_flags"]):
        return "wrong"
    if set(got["fraud_flags"]) - set(want["fraud_flags"]):
        return "to an officer, with a false warning"
    return "to an officer, with another amount" if want["decision"] == "query" else "to an officer"


def read_again() -> dict:
    """Everything after the page reading runs as on the server: fields, bill lines, fraud checks and money rules."""
    sys.path.insert(0, str(HERE.parent))
    from PIL import Image
    from starr import pipeline
    from starr.store import Store
    claims = {c["claim_id"]: c for c in json.loads(gzip.decompress((HERE / "blind_pages.json.gz").read_bytes()))}
    members = {c["policy"]["number"]: c["policy"] for c in claims.values()}

    class Core:
        def policy(self, number):
            m = members[number]
            return m | {k: date.fromisoformat(m[k]) for k in ("date_of_birth", "policy_start")}

    class SavedText:
        pages = {}

        def read(self, image):
            return [{"text": w[0], "score": w[1], "box": w[2]} | ({"english": w[3]} if len(w) > 3 else {}) for w in self.pages[Path(image).stem]["words"]]

    reader, out = SavedText(), {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        store = Store(folder)
        work = pipeline.Pipeline(store, reader, Core(), today=lambda: date(2026, 12, 26))

        def get_pages(claim, request, problems, most=0):
            place, made = store.folder / "claims" / str(claim["number"]), []
            place.mkdir(parents=True, exist_ok=True)
            for name in reader.pages:
                Image.new("RGB", (8, 8)).save(place / f"{name}.png")
                made.append(place / f"{name}.png")
            return made

        def read_image(image, n, of, claim, notes):
            kind = reader.pages[image.stem]["by_hand"]
            words = reader.read(image)
            return (work.hindi_note(image, words, notes) if kind == "hindi" else words), kind

        work.get_pages, work.read_image = get_pages, read_image
        with mock.patch.object(pipeline, "read_again", lambda r, image: r.read(image)):  # there is no picture for a second reading
            for name, c in claims.items():
                reader.pages = {p["page"]: p for p in c["pages"]}
                store.add(name, c["policy"]["number"], {"files": ["saved"], "network": c["network"], "claim_type": "hospitalisation"}, source="sample")
                work.one()
                row = store.claim(name)
                if row["status"] == "ready":
                    out[name] = json.loads(row["result"])
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", type=Path)
    p.add_argument("--read", action="store_true")
    o = p.parse_args()
    folder = o.data
    claims = json.loads((HERE / "blind_claims.json").read_text(encoding="utf-8"))
    now = read_again() if o.read else {}
    if folder:
        with sqlite3.connect(f"file:{(folder / 'starr.db').as_posix()}?mode=ro", uri=True) as db:
            now = {i: json.loads(text) for i, text in db.execute("SELECT claim_id, result FROM claims WHERE status='ready'")}
    table: dict[tuple, Counter] = {}
    for c in claims:
        got = now.get(c["claim_id"]) if folder or o.read else c["first_try"]
        result = score(c["expected"], got) if got else "not read"
        table.setdefault((c["set"], c["style"]), Counter())[result] += 1
        if result != "right":
            print(f"{c['claim_id']}  {result}: expected {c['expected']}, got {got and {k: got[k] for k in c['expected']}}")
    for (name, style), n in table.items():
        print(f"{name}, {style}: " + ", ".join(f"{v} {k}" for k, v in n.most_common()))
    if o.read and any(k != "right" for n in table.values() for k in n):
        sys.exit("Some claims are not right")


if __name__ == "__main__":
    main()
