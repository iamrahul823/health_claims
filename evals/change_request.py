"""Ten made-up claims for the change request M7. Each is drawn as scanned pages and sent through the test API of a running server.

    python evals/change_request.py http://127.0.0.1:8000 [result.json] [first case, for example 10]

It needs dataset/claims_index.json from the claims pack for policy numbers, and the STARR_CORE_ settings to look the policies up.
The expected amounts were worked out by hand from the text of the change request. The sum is written beside each case.
"""
import functools
import http.server
import io
import json
import random
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import pymupdf
import requests
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).parent.parent))
from starr.core_system import CoreSystem  # noqa: E402

PACK, OUT = Path("dataset"), Path(tempfile.mkdtemp())
random.seed(27)
ILLNESS = {  # diagnosis, treatment
    "stones": ("Kidney stones (N20.0)", "Lithotripsy"), "dialysis": ("Chronic kidney disease (N18.6)", "Haemodialysis"), "cataract": ("Cataract (H25.9)", "Phacoemulsification with IOL"),
    "chemo": ("Carcinoma of breast (C50.9)", "Chemotherapy"), "tonsils": ("Chronic tonsillitis (J35.0)", "Tonsillectomy"), "dengue": ("Dengue fever (A90)", "Medical management"),
}
ROOM = lambda rate, days: ("Room rent", rate * days)
# name, plan, older than 60, months of cover (at least, below), sum insured, admission, nights, words "day care", illness, room rate, lines, network,
# expected: decision, payable, claim type, flags
CASES = [
    ("1 day care, same date, room over the limit", "SMART", False, (24, 999), 300000, "2027-01-05", 0, False, "stones", 5000,
     [ROOM(5000, 1), ("Surgeon fees", 20000), ("Pharmacy", 6000)], True, "approve", 31000, "daycare", []),                         # nothing is cut
    ("2 day care by the words, one night", "FAMILY", False, (24, 999), 500000, "2027-01-08", 1, True, "tonsils", 9000,
     [ROOM(9000, 1), ("Surgeon fees", 24000), ("Pharmacy", 4200)], True, "approve", 37200, "daycare", []),                         # nothing is cut
    ("3 day care cataract, limit and age co-pay", "SENIOR", True, (24, 999), 500000, "2027-01-11", 0, True, "cataract", None,
     [("Surgeon fees", 26000), ("IOL implants", 18000), ("Gloves", 300)], True, "partial", 24000, "daycare", []),                  # 30,000 x 80%
    ("4 hospital stay outside the network", "SMART", False, (24, 999), 500000, "2027-01-14", 4, False, "dengue", 4000,
     [ROOM(4000, 4), ("Nursing charges", 3200), ("Pharmacy", 10800)], False, "partial", 25500, "inpatient", []),                   # 30,000 x 85%
    ("5 outside the network, SMART, 61 or older", "SMART", True, (24, 999), 300000, "2027-01-18", 3, False, "dengue", 3000,
     [ROOM(3000, 3), ("Doctor visit charges", 3000), ("Pharmacy", 8000)], False, "partial", 15000, "inpatient", []),               # 20,000 x 75%
    ("6 the client's example: day care, outside, SENIOR", "SENIOR", True, (24, 999), 300000, "2027-01-21", 0, True, "stones", 8000,
     [ROOM(8000, 1), ("Surgeon fees", 30000), ("Pharmacy", 12000)], False, "partial", 35000, "daycare", []),                       # 50,000 x 70%
    ("7 the same bill admitted on 31 December 2026", "SENIOR", True, (24, 999), 500000, "2026-12-31", 0, True, "stones", 8000,
     [ROOM(8000, 1), ("Surgeon fees", 30000), ("Pharmacy", 12000)], False, "partial", 28600, "inpatient", []),                     # (5,000 + 18,750 + 12,000) x 80%
    ("8 day care inside the 24-month wait", "SENIOR", True, (2, 23), 500000, "2027-01-25", 0, True, "cataract", None,
     [("Surgeon fees", 22000), ("Pharmacy", 3000)], False, "reject", 0, "daycare", []),                                            # clause 3.2
    ("9 day care chemotherapy, outside, new bill lines", "FAMILY", False, (2, 999), 300000, "2027-01-28", 0, True, "chemo", None,
     [("Chemotherapy charges", 28000), ("Pharmacy", 12000), ("Admission kit", 800)], False, "partial", 34000, "daycare", []),      # 40,000 x 85%
    ("10 planted fraud: the total is changed", "SMART", False, (24, 999), 1000000, "2027-02-02", 0, True, "dialysis", None,
     [("Dialysis charges", 18000), ("Pharmacy", 4000)], False, "query", None, "daycare", ["total_mismatch"]),
]


def policies() -> dict:
    cache = PACK / "policy_cache.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    core = CoreSystem()
    out = {n: core.call("GetPolicy", PolicyNumber=n) for n in sorted({c["policy_number"] for c in json.loads((PACK / "claims_index.json").read_text(encoding="utf-8"))})}
    cache.write_text(json.dumps(out), encoding="utf-8")
    return out


def scan(rows, name):
    """Text at places on a page -> an image-only PDF with a small tilt and blur, like an office scanner makes."""
    with pymupdf.open() as page_doc, pymupdf.open() as out:
        page = page_doc.new_page(width=595, height=842)
        for x, y, text, *size in rows:
            page.insert_text((x, y), text, fontsize=size[0] if size else 10)
        picture = Image.open(io.BytesIO(page.get_pixmap(dpi=170).tobytes("png"))).convert("L")
        picture = picture.rotate(random.uniform(-0.8, 0.8), expand=True, fillcolor=250).filter(ImageFilter.GaussianBlur(0.5))
        data = io.BytesIO()
        picture.save(data, "JPEG", quality=75)
        sheet = out.new_page(width=picture.width * 72 / 170, height=picture.height * 72 / 170)
        sheet.insert_image(sheet.rect, stream=data.getvalue())
        out.save(OUT / name)
    return name


def draw(n, case, number, p):
    _, _, _, _, _, start, nights, words, ill, rate, lines, *_, flags = case
    a = date.fromisoformat(start)
    b, born = a + timedelta(nights), date.fromisoformat(p["DateOfBirth"])
    age = a.year - born.year - ((a.month, a.day) < (born.month, born.day))
    show = lambda d: d.strftime("%d-%b-%Y")
    hospital, (illness, treatment) = f"{('Neelkanth', 'Kaveri', 'Girija', 'Ashwini', 'Tulsi')[n % 5]} Hospital", ILLNESS[ill]
    top = [(200, 50, hospital, 14)]
    who = [(50, 120, f"Patient Name: {p['MemberName']}"), (330, 120, f"Age / Sex: {age} / {p['Gender']}"), (50, 140, f"Date of Admission: {show(a)}"), (330, 140, f"Date of Discharge: {show(b)}")]
    bill = top + who + [(230, 85, "FINAL BILL", 12), (50, 160, f"Bill No: M7/{n:02}/{a:%d%m}"), (330, 160, f"Bill Date: {show(b)}"), (50, 180, f"Policy No: {number}")]
    if rate:
        bill.append((50, 200, f"Room: Single room @Rs {rate:,}/day x {max(nights, 1)}"))
    y = 240
    bill += [(50, y, "Particulars"), (430, y, "Amount (Rs)")]
    for label, amount in lines:
        y += 20
        bill += [(50, y, label), (430, y, f"{amount:,}.00")]
    total = sum(x for _, x in lines) + (5000 if "total_mismatch" in flags else 0)
    bill += [(50, y + 24, "TOTAL"), (430, y + 24, f"{total:,}.00")]
    summary = top + who + [(210, 85, "DISCHARGE SUMMARY", 12), (50, 165, f"Diagnosis: {illness}"), (50, 185, f"Procedure: {treatment}"), (50, 235, "Condition at discharge: Stable")]
    if words:
        summary.append((50, 205, "Admission type: Day care"))
    return [scan(bill, f"{n}_bill.pdf"), scan(summary, f"{n}_summary.pdf")]


def choose(case, all_policies, used):
    _, plan, older, (low, high), insured, start, *_ = case
    a = date.fromisoformat(start)
    for number, p in all_policies.items():
        born, begun = date.fromisoformat(p["DateOfBirth"]), date.fromisoformat(p["FirstPolicyStartDate"])
        if number not in used and p["Plan"] == plan and int(p["SumInsured"]) == insured and ((a - born).days / 365.25 >= 61.5) == older and low + 1 <= (a - begun).days / 30.44 <= high:
            used.add(number)
            return number, p
    raise SystemExit(f"No policy in the pack fits case {case[0]}")


def main():
    base, results, all_policies, used = sys.argv[1].rstrip("/"), [], policies(), set()

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    files = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(OUT)))
    threading.Thread(target=files.serve_forever, daemon=True).start()
    run = int(time.time())
    for n, case in enumerate(CASES, 1):
        network, decision, payable, kind, flags = case[-5:]
        number, p = choose(case, all_policies, used)
        if len(sys.argv) > 3 and n < int(sys.argv[3]):
            continue
        sent, begun = draw(n, case, number, p), time.time()
        url = requests.post(f"{base}/api/eval/claims", json={"claim_id": f"M7-{run}-{n}", "policy_number": number, "network": network,
                            "files": [f"http://127.0.0.1:{files.server_port}/{f}" for f in sent]}, timeout=30).json()["status_url"]
        while (r := requests.get(url, timeout=30).json())["status"] in ("queued", "processing"):
            time.sleep(0.3)
        x = r["result"] or {}
        got = {"decision": x.get("decision"), "payable": x.get("payable_amount"), "claim_type": x.get("claim_type"), "flags": x.get("fraud_flags")}
        want = {"decision": decision, "payable": payable, "claim_type": kind, "flags": flags}
        wrong = [k for k in want if want[k] != got[k] and not (k == "payable" and payable is None)]
        results.append({"case": case[0], "want": want, "got": got, "wrong": wrong, "seconds": round(time.time() - begun, 1)})
        print("ok   " if not wrong else "WRONG", case[0], got, f"{results[-1]['seconds']}s", "" if not wrong else f"wanted {want}", flush=True)
    paid = [r for r in results if r["want"]["payable"] is not None]
    print(json.dumps({"cases": len(results), "decision right": sum("decision" not in r["wrong"] for r in results), "amount right": sum("payable" not in r["wrong"] for r in paid), "amounts checked": len(paid),
                      "claim type right": sum("claim_type" not in r["wrong"] for r in results), "flags right": sum("flags" not in r["wrong"] for r in results), "all right": sum(not r["wrong"] for r in results)}))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
