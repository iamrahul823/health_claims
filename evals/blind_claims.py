"""The answers of our blind claims, and what the program gave on its first try, before any repair.

    python evals/blind_claims.py                 scores the saved first try
    python evals/blind_claims.py --data FOLDER   scores what the program gives now, from the server's STARR_DATA folder

blind_claims.json holds the answers without names. The pages are on the live site under "Test claims"."""
import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path


def score(want: dict, got: dict) -> str:
    """'to an officer' is a query that raises no false flag. Everything else that differs is wrong."""
    flags = sorted(want["fraud_flags"]) == sorted(got["fraud_flags"])
    amount = abs((got["payable_amount"] or 0) - want["payable_amount"]) <= 2  # two rupees for rounding
    if flags and amount and want["decision"] == got["decision"]:
        return "right"
    careful = got["decision"] == "query" and want["decision"] != "query" and not set(got["fraud_flags"]) - set(want["fraud_flags"])
    return "to an officer" if careful else "wrong"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", type=Path)
    folder = p.parse_args().data
    claims = json.loads(Path(__file__).with_name("blind_claims.json").read_text(encoding="utf-8"))
    now = {}
    if folder:
        with sqlite3.connect(f"file:{(folder / 'starr.db').as_posix()}?mode=ro", uri=True) as db:
            now = {i: json.loads(text) for i, text in db.execute("SELECT claim_id, result FROM claims WHERE status='ready'")}
    table: dict[tuple, Counter] = {}
    for c in claims:
        got = now.get(c["claim_id"]) if folder else c["first_try"]
        result = score(c["expected"], got) if got else "not read"
        table.setdefault((c["set"], c["style"]), Counter())[result] += 1
        if result != "right":
            print(f"{c['claim_id']}  {result}: expected {c['expected']}, got {got and {k: got[k] for k in c['expected']}}")
    for (name, style), n in table.items():
        print(f"{name}, {style}: " + ", ".join(f"{v} {k}" for k, v in n.most_common()))


if __name__ == "__main__":
    main()
