"""The whole path with a pretend reader and a pretend core system, so the tests are quick and need no internet."""
import io
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest import mock

import pymupdf
import requests
import uvicorn
from PIL import Image

from starr.api import create_app
from starr.core_system import CoreError, CoreSystem, PolicyNotFound
from starr.files import FileProblem, download, file_name, to_images
from starr.pipeline import Pipeline
from starr.reader import ReaderError
from starr import samples
from starr.store import Store
from tests.test_pages import words

BILL = """CITY HOSPITAL
FINAL BILL
Bill No: {no}
Bill Date: 2026-10-12
Patient: {name}
Age / Sex: 46/F
Policy No: POL1
Admitted: 2026-10-10
Discharged: {out}
Room: Single room @Rs 6,000/day x 2
Particulars  Amount
Room rent  12,000.00
Nursing charges  1,600.00
Doctor visit charges  2,400.00
Pharmacy  5,130.00
Diagnostics  2,210.00
TOTAL  {total}"""
SUMMARY = """CITY HOSPITAL
DISCHARGE SUMMARY
Name: Meera Kulshreshtha
Date of admission: 2026-10-10
Date of discharge: 2026-10-12
Diagnosis: Pneumonia (J18.9)"""


def bill(no="C/1", name="Meera Kulshreshtha", out="2026-10-12", total="23,340.00"):
    return BILL.format(no=no, name=name, out=out, total=total)


class FakeCore:
    def __init__(self, error=None):
        self.error = error

    def policy(self, number):
        if self.error:
            raise self.error
        return {"plan": "FAMILY", "name": "Meera Kulshreshtha", "sex": "F", "date_of_birth": date(1980, 6, 15), "sum_insured": 500000, "policy_start": date(2020, 1, 1)}


class FakeReader:
    """texts: {page name: text for the first reading, or [first, second]}"""
    def __init__(self, texts):
        self.texts, self.count = texts, 0

    def read(self, image):
        self.count += 1
        name = Path(image).stem
        text = self.texts[name.removesuffix(".second")]
        text = text[name.endswith(".second")] if isinstance(text, list) else text
        if isinstance(text, Exception):
            raise text
        return words(text)


def blank_pdf(url):
    if "missing" in url:
        raise FileProblem("the link gives error 404")
    with pymupdf.open() as d:
        d.new_page()
        return d.tobytes()


class PipelineCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.store = Store(self.folder)
        self.addCleanup(lambda: (self.store.db.close(), shutil.rmtree(self.folder, ignore_errors=True)))

    def run_claim(self, texts, claim_id="A1", files=None, core=None, reader=None):
        self.reader = reader or FakeReader(texts)
        self.pipeline = Pipeline(self.store, self.reader, core or FakeCore(), get=blank_pdf, today=lambda: date(2026, 12, 22))
        self.store.add(claim_id, "POL1", {"files": files or [f"http://x/{name.removesuffix('_p1')}.pdf" for name in texts], "network": True})
        while self.pipeline.one():
            pass
        row = self.store.claim(claim_id)
        self.assertIn(row["status"], ("ready", "failed"))
        return json.loads(row["result"])


class SampleClaims(PipelineCase):
    PAGES = {"bill_p1": bill(), "sum_p1": SUMMARY}

    def sample(self, claim_id):
        folder = Path(self.folder) / "in"
        folder.mkdir(exist_ok=True)
        for name in ("bill.pdf", "sum.pdf"):
            (folder / name).write_bytes(blank_pdf("http://x/" + name))
        (folder / "claims.json").write_text(json.dumps([{"claim_id": claim_id, "policy_number": "POL1", "network": True, "files": ["bill.pdf", "sum.pdf"]}]))
        return samples.load(self.store, folder, "SAMPLE")

    def test_a_real_claim_is_never_a_copy_of_a_sample(self):
        self.sample("1")
        r = self.run_claim({f"{n:02}_{k}": v for n, (k, v) in enumerate(self.PAGES.items(), 1)} | self.PAGES, files=["http://x/bill.pdf", "http://x/sum.pdf"])
        self.assertEqual((r["decision"], r["fraud_flags"]), ("approve", []))
        self.assertEqual(self.store.claim("SAMPLE-1")["status"], "ready")
        r = self.run_claim(self.PAGES, claim_id="A2")  # two real claims are still compared
        self.assertEqual(r["fraud_flags"], ["duplicate_bill"])

    def test_samples_are_compared_with_each_other(self):
        self.assertEqual((self.sample("1"), self.sample("1"), self.sample("2")), (1, 0, 1))
        self.run_claim({f"{n:02}_{k}": v for n, (k, v) in enumerate(self.PAGES.items(), 1)} | self.PAGES)
        self.assertEqual(json.loads(self.store.claim("SAMPLE-2")["result"])["fraud_flags"], ["duplicate_bill"])

    def test_samples_wait_for_real_claims(self):
        self.sample("1")
        self.store.add("A1", "POL1", {"files": [], "network": True})
        self.assertEqual(self.store.take()["claim_id"], "A1")


class Claims(PipelineCase):
    def test_a_correct_claim_is_approved(self):
        r = self.run_claim({"bill_p1": bill(), "sum_p1": SUMMARY})
        self.assertEqual((r["decision"], r["payable_amount"], r["fraud_flags"], r["notes"]), ("approve", 23340, [], []))
        self.assertEqual(r["fields"], {"patient_name": "Meera Kulshreshtha", "admission_date": "2026-10-10", "discharge_date": "2026-10-12",
                                       "diagnosis": "Pneumonia", "total_billed": 23340})
        self.assertEqual(self.reader.count, 2)  # nothing was doubtful, so no page was read twice

    def test_a_dead_link_goes_to_the_officer_without_a_fraud_flag(self):
        r = self.run_claim({"bill_p1": bill(), "sum_p1": SUMMARY}, files=["http://x/bill.pdf", "http://x/sum.pdf", "http://x/missing.pdf"])
        self.assertEqual((r["decision"], r["payable_amount"], r["fraud_flags"]), ("query", 23340, []))
        self.assertIn("404", r["notes"][0])

    def test_no_usable_file_still_gives_an_answer(self):
        r = self.run_claim({}, files=["http://x/missing.pdf"])
        self.assertEqual((r["decision"], r["payable_amount"], r["fraud_flags"], r["fields"]["patient_name"]), ("query", 0, [], None))

    def test_core_system_down_or_unknown_policy(self):
        for n, error in enumerate((CoreError("no answer"), PolicyNotFound("POL1"))):
            r = self.run_claim({"bill_p1": bill(no=f"C/{n}0"), "sum_p1": SUMMARY}, claim_id=f"B{n}", core=FakeCore(error))
            self.assertEqual((r["decision"], r["payable_amount"]), ("query", 0))
            self.assertEqual(r["fields"]["total_billed"], 23340)

    def test_wrong_total_on_the_paper_is_fraud(self):
        r = self.run_claim({"bill_p1": bill(total="29,340.00"), "sum_p1": SUMMARY})
        self.assertEqual((r["decision"], r["fraud_flags"]), ("query", ["total_mismatch"]))

    def test_wrong_total_from_a_reading_error_is_not_fraud(self):
        r = self.run_claim({"bill_p1": [bill().replace("5,130.00", "9,130.00"), bill()], "sum_p1": SUMMARY})
        self.assertEqual((r["decision"], r["payable_amount"], r["fraud_flags"]), ("approve", 23340, []))
        r = self.run_claim({"bill_p1": [bill("C/9").replace("5,130.00", "9,130.00"), bill("C/9").replace("5,130.00", "8,130.00")], "sum_p1": SUMMARY}, claim_id="A2",
                           core=FakeCore())
        self.assertEqual(r["decision"], "query")
        self.assertNotIn("total_mismatch", r["fraud_flags"])

    def test_date_that_changes_between_readings_is_not_fraud(self):
        r = self.run_claim({"bill_p1": [bill(out="2026-10-01"), bill()], "sum_p1": SUMMARY})
        self.assertEqual((r["decision"], r["fraud_flags"]), ("query", []))
        r = self.run_claim({"bill_p1": bill("D/5", out="2026-10-01"), "sum_p1": SUMMARY}, claim_id="A2")
        self.assertIn("impossible_dates", r["fraud_flags"])

    def test_another_name(self):
        r = self.run_claim({"bill_p1": bill(name="Anita Sharma"), "sum_p1": SUMMARY})
        self.assertEqual((r["decision"], r["fraud_flags"]), ("query", ["name_age_mismatch"]))
        self.assertEqual(r["fields"]["patient_name"], "Meera Kulshreshtha")  # the member, and not the other person

    def test_duplicate_is_flagged_on_the_later_claim_only(self):
        pages = {"bill_p1": bill(), "sum_p1": SUMMARY}
        self.assertEqual(self.run_claim(pages, "A1")["fraud_flags"], [])
        self.assertEqual(self.run_claim(pages, "A2")["fraud_flags"], ["duplicate_bill"])
        self.store.add("A1", "POL1", {"files": ["http://x/bill.pdf", "http://x/sum.pdf"], "network": False})  # the first claim again, with a change
        self.pipeline.one()
        self.assertEqual(json.loads(self.store.claim("A1")["result"])["fraud_flags"], [])

    def test_two_files_with_the_same_name(self):
        r = self.run_claim({"scan_p1": bill(), "scan-2_p1": SUMMARY}, files=["http://x/a/scan.pdf", "http://x/b/scan.pdf"])
        self.assertEqual((r["decision"], [p["kind"] for p in r["pages"]]), ("approve", ["bill", "discharge"]))


class Failures(PipelineCase):
    def test_unreadable_page(self):
        r = self.run_claim({"bill_p1": bill(), "sum_p1": SUMMARY, "x_p1": ReaderError("slow")})
        self.assertEqual((r["decision"], r["fraud_flags"]), ("query", []))

    def test_an_error_in_our_code_is_tried_three_times_and_the_next_claim_continues(self):
        reader = FakeReader({"bill_p1": ZeroDivisionError("bug")})
        self.assertIn("ZeroDivisionError", self.run_claim({"bill_p1": ""}, reader=reader)["error"])
        self.assertEqual((reader.count, self.store.claim("A1")["status"]), (3, "failed"))
        self.assertEqual(self.run_claim({"bill_p1": bill(), "sum_p1": SUMMARY}, "A2")["decision"], "approve")

    def test_a_restart_in_the_middle_of_a_claim(self):
        self.store.add("A1", "POL1", {"files": ["http://x/bill.pdf", "http://x/sum.pdf"]})
        self.store.take()  # the server stops here
        after = Store(self.folder)
        self.addCleanup(after.db.close)
        self.assertEqual(after.recover(), 1)
        Pipeline(after, FakeReader({"bill_p1": bill(), "sum_p1": SUMMARY}), FakeCore(), get=blank_pdf).one()
        self.assertEqual(after.claim("A1")["status"], "ready")

    def test_a_claim_that_stops_the_server_does_not_block_the_queue(self):
        self.store.add("BAD", "POL1", {"files": ["x"]})
        self.store.add("GOOD", "POL1", {"files": ["y"]})
        for _ in range(3):
            self.assertEqual(self.store.take()["claim_id"], "BAD")
            self.store.recover()
        self.assertEqual((self.store.claim("BAD")["status"], self.store.take()["claim_id"]), ("failed", "GOOD"))

    def test_the_audit_trail_cannot_change(self):
        self.store.log("A1", "system", "x")
        for sql in ("DELETE FROM events", "UPDATE events SET actor='y'", "INSERT OR REPLACE INTO events VALUES (1,'A1','t','y','forged','{}','h')"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.store.run(sql)

    def test_old_result_is_not_saved_for_new_files(self):
        self.store.add("A1", "POL1", {"files": ["old"]})
        old = self.store.take()
        self.store.add("A1", "POL1", {"files": ["new"]})
        self.store.take()
        self.store.finish(old, "ready", {"decision": "approve"})
        self.assertIsNone(self.store.claim("A1")["result"])


class Files(unittest.TestCase):
    def test_private_addresses_are_refused(self):
        with mock.patch.dict(os.environ, {"STARR_ALLOW_LOCAL_FILES": "0"}):
            for url in ("http://127.0.0.1/a", "http://169.254.169.254/latest", "http://10.0.0.1/a", "file:///etc/passwd", "ftp://x/a", "nonsense",
                        "http://127.0.0.1:80\\@1.1.1.1/x", "http://user@1.1.1.1/", "http://1.1.1.1:22/", "http://[64:ff9b::7f00:1]/", "http://168.63.129.16/",
                        "http://x:99999/", "http://" + "a" * 70 + ".com/", "http://1.1.1.1/a b"):
                with self.assertRaises(FileProblem, msg=url):
                    download(url)

    def test_the_name_cannot_change_its_address_after_the_check(self):
        answers = [[(2, 1, 6, "", ("93.184.216.34", 80))], [(2, 1, 6, "", ("127.0.0.1", 80))]]
        with mock.patch("socket.getaddrinfo", side_effect=answers) as lookup, mock.patch("urllib3.HTTPConnectionPool") as pool:
            pool.return_value.urlopen.side_effect = OSError()
            with self.assertRaises(FileProblem):
                download("http://changes.example/a", tries=1)
            self.assertEqual((pool.call_args[0][0], lookup.call_count), ("93.184.216.34", 1))

    def test_bombs(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        with pymupdf.open() as d:
            d.new_page(width=14000, height=14000)
            image = to_images(d.tobytes(), "a.pdf", folder)[0]
            for _ in range(3):
                d.new_page()
            with self.assertRaises(FileProblem):
                to_images(d.tobytes(), "a.pdf", folder, most=3)
        with Image.open(image) as picture:
            self.assertLessEqual(max(picture.size), 3500)
        big = io.BytesIO()
        Image.new("1", (9000, 9000)).save(big, "PNG")
        for data in (big.getvalue(), b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"GIF89a", b"PK\x03\x04"):
            with self.assertRaises(FileProblem):
                to_images(data, "a.png", folder)

    def test_file_name_cannot_leave_the_folder(self):
        for url in ("http://x/..%2f..%2fetc%2fpasswd", "http://x/../../a.pdf", "http://x/.hidden"):
            name = file_name(url, 1)
            self.assertFalse("/" in name or "\\" in name or name.startswith("."), name)
        self.assertEqual(file_name("http://x/", 3), "file_3")


def reply(operation="", code=200, **tags):
    body = "".join(f"<{k}>{v}</{k}>" for k, v in tags.items())
    return mock.Mock(status_code=code, content=f"<Envelope><Body><{operation}Response>{body}</{operation}Response></Body></Envelope>".encode())


class Soap(unittest.TestCase):
    POLICY = dict(Plan="SMART", MemberName="A B", Gender="F", DateOfBirth="1980-06-15", SumInsured="500000", FirstPolicyStartDate="2020-01-01")

    def core(self, *answers):
        self.sent, answers = [], list(answers)

        def post(url, data, headers, **_):
            self.sent.append((headers["SOAPAction"].split("/")[-1], data.decode()))
            if self.sent[-1][0] == "Login":
                return reply("Login", SessionToken="T")
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.waited = []
        return CoreSystem("http://core", "u", "p", post=post, sleep=self.waited.append)

    def names(self):
        return [n for n, _ in self.sent]

    def test_lost_session_busy_and_network_error(self):
        c = self.core(reply(code=500, ErrorCode="SESSION_EXPIRED"), reply(code=500, ErrorCode="SYSTEM_BUSY"), requests.ConnectionError(),
                      reply("GetPolicy", **self.POLICY))
        self.assertEqual(c.policy("P")["sum_insured"], 500000)
        self.assertEqual(self.names(), ["Login", "GetPolicy", "Login", "GetPolicy", "GetPolicy", "GetPolicy"])

    def test_new_session_before_25_calls(self):
        c = self.core(*[reply("GetPolicy", **self.POLICY)] * 30)
        for _ in range(30):
            c.policy("P")
        self.assertEqual(self.names().count("Login"), 2)

    def test_a_retry_keeps_the_request_id(self):
        c = self.core(requests.ReadTimeout(), reply("Submit", ReferenceNumber="R1", Status="OK"))
        self.assertEqual(c.submit("A1", "approve", 100, "a < b & c", "req-1")["reference"], "R1")
        sent = [d for n, d in self.sent if n == "SubmitClaimDecision"]
        self.assertEqual(len(sent), 2)
        self.assertTrue(all("<RequestId>req-1</RequestId>" in d and "a &lt; b &amp; c" in d for d in sent))

    def test_no_policy_is_not_tried_again_and_a_dead_system_stops(self):
        with self.assertRaises(PolicyNotFound):
            self.core(reply(code=500, ErrorCode="POLICY_NOT_FOUND")).policy("P")
        self.assertEqual(self.waited, [])
        with self.assertRaises(CoreError):
            self.core(*[requests.ConnectionError()] * 6).policy("P")


@contextmanager
def running(app):
    """A real server on a free port."""
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(10)


class Api(PipelineCase):
    def test_the_contract_of_the_test_hook(self):
        p = Pipeline(self.store, FakeReader({"bill_p1": bill(), "sum_p1": SUMMARY}), FakeCore(), get=blank_pdf)
        body = {"claim_id": "H/1", "policy_number": "POL1", "files": ["http://x/bill.pdf", "http://x/sum.pdf"], "network": True}
        with mock.patch.dict(os.environ, {"STARR_EVAL_API": "1"}):
            app = create_app(p)
        with running(app) as site:
            answers = [requests.post(site + "/api/eval/claims", json=body).json() for _ in range(3)]
            self.assertTrue(all(a == answers[0] and set(a) == {"status_url"} for a in answers))
            for _ in range(200):
                r = requests.get(answers[0]["status_url"]).json()
                if r["status"] == "ready":
                    break
                self.assertIn(r["status"], ("queued", "processing"))
                time.sleep(0.05)
            self.assertEqual(set(r["result"]), {"decision", "payable_amount", "fields", "fraud_flags", "claim_type"})
            self.assertEqual(r["result"]["decision"], "approve")
            self.assertEqual(sum(e["action"] == "processing started" for e in self.store.events("H/1")), 1)
            self.assertEqual(requests.get(site + "/api/eval/claims/none").status_code, 404)
            self.assertEqual(requests.post(site + "/api/eval/claims", json={"claim_id": "x"}).status_code, 422)

    def test_the_hook_is_off_without_the_flag(self):
        with mock.patch.dict(os.environ, {"STARR_EVAL_API": "0"}):
            app = create_app(Pipeline(self.store, FakeReader({}), FakeCore()))
        with running(app) as site:
            self.assertIn(requests.post(site + "/api/eval/claims", json={}).status_code, (404, 405))


if __name__ == "__main__":
    unittest.main()
