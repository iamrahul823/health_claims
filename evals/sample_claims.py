"""Send the claims of the challenge pack through the test API, one after another, and compare the 20 gold claims with the official answers.

Start the server with STARR_EVAL_API=1 and STARR_ALLOW_LOCAL_FILES=1 (only on your own computer) and an empty STARR_DATA folder, then:
    python evals/sample_claims.py http://127.0.0.1:8000 [--gold] [--data FOLDER] [--rupees-per-day N] [--save FILE]
--gold sends only the 20 gold claims. --data is the server's STARR_DATA folder and adds the time of each step and the check of the policy clauses.
--rupees-per-day is what your server costs. The claims pack must be in dataset/. It is not in this repository."""
import argparse
import functools
import http.server
import json
import sqlite3
import statistics
import threading
import time
from pathlib import Path

import requests

PACK = Path(__file__).resolve().parent.parent / "dataset"
FIELDS = ("patient_name", "admission_date", "discharge_date", "diagnosis", "total_billed")


def same(a, b) -> bool:
    return str(a).strip().lower() == str(b).strip().lower()


def f1(pairs) -> float:
    """pairs: (read, official). A wrong value counts twice: a false value was given and the right one was missed."""
    right = sum(a is not None and same(a, b) for a, b in pairs)
    given, wanted = sum(a is not None for a, _ in pairs), len(pairs)
    return 2 * right / (given + wanted) if given + wanted else 0.0


def send(base, claim, files_at) -> dict:
    begun = time.time()
    body = {"claim_id": claim["claim_id"], "policy_number": claim["policy_number"], "network": True, "files": [f"{files_at}/{claim['claim_id']}/{f}" for f in claim["files"]]}
    url = requests.post(f"{base}/api/eval/claims", json=body, timeout=30).json()["status_url"]
    while (answer := requests.get(url, timeout=30).json())["status"] in ("queued", "processing"):
        time.sleep(0.3)
    return {"claim_id": claim["claim_id"], "seconds": round(time.time() - begun, 1), "result": answer["result"]}


def spread(values) -> str:
    v = sorted(values)
    return f"median {statistics.median(v):.1f} s, 9 of 10 within {v[max(0, -(-9 * len(v) // 10) - 1)]:.1f} s, longest {v[-1]:.1f} s"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("base")
    p.add_argument("--gold", action="store_true")
    p.add_argument("--data", type=Path)
    p.add_argument("--rupees-per-day", type=float)
    p.add_argument("--save", type=Path)
    o = p.parse_args()

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    files = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(PACK / "claims")))
    threading.Thread(target=files.serve_forever, daemon=True).start()

    gold = {g["claim_id"]: g for g in json.loads((PACK / "gold_set_20.json").read_text(encoding="utf-8"))}
    claims = [c for c in json.loads((PACK / "claims_index.json").read_text(encoding="utf-8")) if not o.gold or c["claim_id"] in gold]
    done = []
    for c in claims:
        done.append(r := send(o.base.rstrip("/"), c, f"http://127.0.0.1:{files.server_port}"))
        x = r["result"] or {}
        print(r["claim_id"], x.get("decision"), x.get("payable_amount"), x.get("fraud_flags"), f"{r['seconds']} s", flush=True)

    checked = [(r["result"] or {}, gold[r["claim_id"]]) for r in done if r["claim_id"] in gold]
    errors = [abs((x.get("payable_amount") or 0) - g["payable_amount"]) for x, g in checked]
    print(f"\nGold claims: {len(checked)}")
    print(f"Decision right: {sum(x.get('decision') == g['decision'] for x, g in checked)} of {len(checked)}")
    print(f"Payable amount right: {sum(e == 0 for e in errors)} of {len(errors)}. Mean error Rs {statistics.mean(errors):.2f}, largest Rs {max(errors):.2f}")
    for name in FIELDS:
        pairs = [((x.get("fields") or {}).get(name), g[name]) for x, g in checked]
        print(f"{name}: {sum(same(a, b) for a, b in pairs)} of {len(pairs)}, F1 {f1(pairs):.2f}")
    print(f"\nAll claims: {len(done)}. Sent to an officer with a fraud flag: {', '.join(r['claim_id'] for r in done if (r['result'] or {}).get('fraud_flags')) or 'none'}")
    print("Time for one claim:", spread([r["seconds"] for r in done]))
    if o.data:
        steps: dict[str, list] = {}
        with sqlite3.connect(o.data / "starr.db") as db:
            cited = {i: json.loads(text)["clauses"] for i, text in db.execute("SELECT claim_id, result FROM claims WHERE status='ready'") if i in gold}
            print(f"Policy clauses the same as in the official answer: {sum(sorted(v) == sorted(gold[i]['policy_clauses']) for i, v in cited.items())} of {len(cited)}")
            for (text,) in db.execute("SELECT result FROM claims WHERE status='ready'"):
                for step, seconds in (json.loads(text).get("seconds") or {}).items():
                    steps.setdefault(step, []).append(seconds)
        for step, values in steps.items():
            print(f"  {step}: {spread(values)}")
    if o.rupees_per_day:
        each = o.rupees_per_day * statistics.mean(r["seconds"] for r in done) / 86400
        print(f"Server cost of one claim: Rs {each:.2f} if the server is busy all day. Its fixed cost is Rs {o.rupees_per_day:.0f} a day")
    if o.save:
        o.save.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
