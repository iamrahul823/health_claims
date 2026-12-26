"""Login, permissions, upload, decisions and sending. Uses a real local server with a pretend reader and core system."""
import json
import os
import time
import unittest
from unittest import mock

import requests

from starr import auth as auth_module
from starr.api import create_app
from starr.auth import Auth, TooManyTries, hash_password, password_ok
from starr.core_system import CoreError
from starr.officer import Sender
from starr.pipeline import Pipeline
from tests.test_pipeline import SUMMARY, FakeCore, FakeReader, PipelineCase, bill, blank_pdf, running

PASSWORD = "correct horse battery"


class SendingCore(FakeCore):
    def __init__(self, fail=0):
        super().__init__()
        self.fail, self.sent = fail, {}

    def submit(self, claim_id, decision, payable, remarks, request_id):
        self.sent.setdefault(request_id, {"reference": f"R{len(self.sent) + 1}", "status": "RECORDED", "payable": str(payable), "claim": claim_id})
        if self.fail:
            self.fail -= 1
            raise CoreError("the answer was lost")  # the core system saved it, but we did not get the reply
        return self.sent[request_id]

    def status(self, claim_id):
        return [x for x in self.sent.values() if x["claim"] == claim_id][-1] | {"status": "DECIDED"}


class OfficerCase(PipelineCase):
    def setUp(self):
        super().setUp()
        cheap = mock.patch.dict(auth_module.COST, {"n": 2 ** 10, "p": 1})
        cheap.start()
        self.addCleanup(cheap.stop)
        people = Auth(self.store)
        people.add_user("asha", "officer", "Asha Test", PASSWORD)
        people.add_user("ravi", "supervisor", "Ravi Test", PASSWORD)

    def site(self, texts=None, core=None):
        self.core = core or SendingCore()
        self.pipeline = Pipeline(self.store, FakeReader(texts or {"bill_p1": bill(), "sum_p1": SUMMARY}), self.core, get=blank_pdf)
        return running(create_app(self.pipeline))

    def log_in(self, site, name="asha"):
        s = requests.Session()
        r = s.post(site + "/api/login", json={"name": name, "password": PASSWORD})
        self.assertEqual(r.status_code, 200)
        s.headers["X-CSRF-Token"] = r.json()["csrf"]
        return s

    def ready_claim(self, claim_id="A1"):
        self.store.add(claim_id, "POL1", {"files": ["http://x/bill.pdf", "http://x/sum.pdf"], "network": True})
        self.pipeline.wake.set()
        self.wait(lambda: self.store.claim(claim_id)["status"] == "ready")
        return self.store.claim(claim_id)["number"]

    def wait(self, true, seconds=10):
        end = time.time() + seconds
        while not true():
            self.assertLess(time.time(), end, "too slow")
            time.sleep(0.02)

    ACCEPT = {"round": 1, "decision": "approve", "payable": 23340}


class Queue(OfficerCase):
    def test_a_waiting_claim_says_how_many_are_before_it(self):
        self.pipeline = Pipeline(self.store, FakeReader({}), SendingCore(), get=blank_pdf)
        self.pipeline.one = lambda: False  # nothing is processed in this test
        with running(create_app(self.pipeline)) as site:
            for name in ("A1", "A2", "A3"):
                self.store.add(name, "POL1", {"files": ["http://x/bill.pdf"], "network": True})
            self.store.run("UPDATE claims SET status='processing' WHERE claim_id='A1'")
            s = self.log_in(site)
            numbers = {c["claim_id"]: c["number"] for c in s.get(site + "/api/claims").json()["claims"]}
            self.assertEqual([s.get(f"{site}/api/claims/{numbers[n]}").json()["ahead"] for n in ("A1", "A2", "A3")], [0, 1, 2])


class Login(OfficerCase):
    def test_nothing_is_open_without_login(self):
        with self.site() as site:
            n = self.ready_claim()
            for path in ("/api/me", "/api/claims", f"/api/claims/{n}", f"/api/claims/{n}/pages/bill_p1", "/api/metrics", "/api/audit"):
                self.assertEqual(requests.get(site + path).status_code, 401, path)
            for path in ("/api/claims", f"/api/claims/{n}/decision", f"/api/claims/{n}/reopen", "/api/logout"):
                self.assertEqual(requests.post(site + path, json=self.ACCEPT).status_code, 401, path)

    def test_a_change_needs_the_secret_of_the_session(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            for token in ("", "wrong"):
                s.headers["X-CSRF-Token"] = token
                self.assertEqual(s.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT).status_code, 403)
            self.assertEqual(requests.post(site + "/api/login", json={"name": "asha", "password": PASSWORD}, headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)

    def test_cookie_headers_and_logout(self):
        with self.site() as site:
            r = requests.post(site + "/api/login", json={"name": "ASHA ", "password": PASSWORD})
            self.assertTrue(all(x in r.headers["Set-Cookie"] for x in ("HttpOnly", "SameSite=strict")))
            self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
            self.assertNotIn("unsafe", r.headers["Content-Security-Policy"])
            s = self.log_in(site)
            old = dict(s.cookies)
            self.assertEqual(s.post(site + "/api/logout").status_code, 200)
            self.assertEqual(requests.get(site + "/api/me", cookies=old).status_code, 401)

    def test_https_cookie(self):
        with mock.patch.dict(os.environ, {"STARR_PUBLIC_URL": "https://claims.example"}):
            app = create_app(Pipeline(self.store, FakeReader({}), SendingCore()))
        with running(app) as site:
            r = requests.post(site + "/api/login", json={"name": "asha", "password": PASSWORD})
        self.assertTrue(r.headers["Set-Cookie"].startswith("__Host-starr=") and "Secure" in r.headers["Set-Cookie"])

    def test_wrong_passwords_are_slowed_and_sessions_end(self):
        time_now = [1000.0]
        people = Auth(self.store, clock=lambda: time_now[0])
        for _ in range(5):
            self.assertEqual(people.login("asha", "wrong", "1.1.1.1"), ("", {}))
        with self.assertRaises(TooManyTries):
            people.login("asha", PASSWORD, "1.1.1.1")
        token, user = people.login("asha", PASSWORD, "2.2.2.2")  # another address is not locked out
        self.assertEqual(user["role"], "officer")
        time_now[0] += 31 * 60
        self.assertIsNone(people.user(token))
        self.assertTrue(people.login("asha", PASSWORD, "1.1.1.1")[0])

    def test_passwords_are_not_stored(self):
        self.assertNotEqual(hash_password("a" * 12), hash_password("a" * 12))
        self.assertTrue(password_ok("a" * 12, hash_password("a" * 12)))
        with self.assertRaises(ValueError):
            Auth(self.store).add_user("x", "officer", "X", "short")


class Work(OfficerCase):
    def test_accept_a_proposal(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            c = s.get(f"{site}/api/claims/{n}").json()
            self.assertEqual((c["proposed"], c["payable"], c["result"]["pages"][0]["width"] > 100), ("approve", 23340, True))
            r = s.get(f"{site}/api/claims/{n}/pages/bill_p1?size=thumb")
            self.assertEqual((r.status_code, r.headers["Content-Type"], r.content[:2]), (200, "image/jpeg", b"\xff\xd8"))
            self.assertEqual(s.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT).status_code, 200)
            self.wait(lambda: s.get(f"{site}/api/claims/{n}").json()["sent"] == "confirmed")
            c = s.get(f"{site}/api/claims/{n}").json()
            self.assertEqual((c["reference"], c["officer"]), ("R1", "asha"))
            self.assertEqual([e["action"] for e in c["events"]][-3:], ["opened", "proposal accepted", "decision confirmed"])
            self.assertIsNone(self.store.broken_event())
            m = s.get(site + "/api/metrics").json()
            self.assertEqual((m["decided"], m["changed"], m["core"]["confirmed"], m["paid"]), (1, 0, 1, 23340))

    def test_a_change_needs_a_reason_and_a_sensible_amount(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            send = lambda **x: s.post(f"{site}/api/claims/{n}/decision", json={"round": 1, "decision": "partial", "payable": 20000} | x)
            good = {"reason_code": "medical", "reason": "One doctor visit was not needed", "clause": "2.1"}
            self.assertEqual(send().status_code, 422)
            self.assertEqual(send(reason_code="medical", reason="short").status_code, 422)
            self.assertEqual(send(reason_code="invented", reason="A long enough reason").status_code, 422)
            self.assertEqual(send(**good | {"payable": 23341}).status_code, 422)
            self.assertEqual(send(**good | {"payable": -1}).status_code, 422)
            self.assertEqual(send(**good | {"decision": "reject"}).status_code, 422)
            with mock.patch("starr.officer.clauses_for", return_value={"2.1": "In-patient treatment"}):
                self.assertIn("clause", send(**good | {"clause": ""}).json()["detail"])
                self.assertEqual(send(**good).status_code, 200)
            e = [e for e in self.store.events("A1") if e["action"] == "proposal changed"][0]["detail"]
            self.assertEqual((e["proposed_payable"], e["payable"], e["reason"]), (23340, 20000, good["reason"]))

    def test_two_officers_cannot_decide_the_same_claim(self):
        with self.site() as site:
            n, a, b = self.ready_claim(), self.log_in(site), self.log_in(site, "ravi")
            self.assertEqual(a.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT).status_code, 200)
            r = b.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT)
            self.assertEqual((r.status_code, "asha" in r.json()["detail"]), (409, True))
            self.assertEqual(b.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT | {"round": 2}).status_code, 409)

    def test_a_rejection_needs_a_supervisor(self):
        with self.site() as site:
            n, a, b = self.ready_claim(), self.log_in(site), self.log_in(site, "ravi")
            body = {"round": 1, "decision": "reject", "payable": 0, "reason_code": "medical", "reason": "Not a covered treatment", "clause": "5.2"}
            self.assertEqual(a.post(f"{site}/api/claims/{n}/decision", json=body).status_code, 200)
            time.sleep(0.3)
            self.assertEqual((a.get(f"{site}/api/claims/{n}").json()["sent"], self.core.sent), ("committee", {}))
            self.assertEqual(a.post(f"{site}/api/claims/{n}/confirm", json={"round": 1}).status_code, 403)
            self.assertEqual(b.post(f"{site}/api/claims/{n}/confirm", json={"round": 1}).status_code, 200)
            self.wait(lambda: a.get(f"{site}/api/claims/{n}").json()["sent"] == "confirmed")

    def test_warnings_must_be_looked_at_before_a_decision(self):
        with self.site({"bill_p1": bill(total="29,340.00"), "sum_p1": SUMMARY}) as site:
            n, s = self.ready_claim(), self.log_in(site)
            warnings = s.get(f"{site}/api/claims/{n}").json()["to_check"]
            self.assertEqual(len(warnings), 1)
            body = {"round": 1, "decision": "query", "payable": 0}
            self.assertIn("Look at this first", s.post(f"{site}/api/claims/{n}/decision", json=body).json()["detail"])
            self.assertEqual(s.post(f"{site}/api/claims/{n}/decision", json=body | {"checked": warnings}).status_code, 200)

    def test_only_a_supervisor_opens_a_claim_again(self):
        with self.site() as site:
            n, a, b = self.ready_claim(), self.log_in(site), self.log_in(site, "ravi")
            a.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT)
            self.wait(lambda: a.get(f"{site}/api/claims/{n}").json()["sent"] == "confirmed")
            body = {"round": 1, "reason": "The hospital sent a new bill"}
            self.assertEqual(a.post(f"{site}/api/claims/{n}/reopen", json=body).status_code, 403)
            self.assertEqual(b.post(f"{site}/api/claims/{n}/reopen", json=body).status_code, 200)
            self.assertEqual(b.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT | {"round": 2}).status_code, 200)
            self.wait(lambda: a.get(f"{site}/api/claims/{n}").json()["reference"] == "R2")
            self.assertEqual(a.get(site + "/api/audit").status_code, 403)
            self.assertIsNone(b.get(site + "/api/audit").json()["broken"])

    def test_a_lost_reply_does_not_send_the_decision_twice(self):
        n = None
        with self.site(core=SendingCore(fail=1)):
            n = self.ready_claim()
        self.store.run("INSERT INTO decisions (claim_id, round, decision, payable, proposed_decision, proposed_payable, reason_code, reason, officer, at) "
                       "VALUES ('A1',1,'approve',23340,'approve',23340,'','','asha','t')")
        sender = Sender(self.store, self.core)
        sender.wake.set()  # do not wait between tries
        sender.one(), sender.one()
        row = self.store.run("SELECT * FROM decisions")[0]
        self.assertEqual((row["sent"], row["reference"], row["tries"], len(self.core.sent), n), ("confirmed", "R1", 1, 1, 1))

    def test_a_changed_audit_row_is_found(self):
        for n in range(3):
            self.store.log("A1", "x", f"action {n}")
        self.assertIsNone(self.store.broken_event())
        self.store.run("DROP TRIGGER events_no_update")
        self.store.run("UPDATE events SET actor='someone else' WHERE action='action 1'")
        self.assertIsNotNone(self.store.broken_event())


class Upload(OfficerCase):
    def send(self, s, site, files, **data):
        return s.post(site + "/api/claims", data={"policy_number": "POL1"} | data, files=[("files", f) for f in files])

    def test_upload_many_files(self):
        pdf = blank_pdf("")
        with self.site({"01_bill_p1": bill(), "02_sum_p1": SUMMARY}) as site:
            s = self.log_in(site)
            r = self.send(s, site, [("../../bill.pdf", pdf), ("sum.pdf", pdf)], claim_id="new-1")
            self.assertEqual(r.status_code, 200, r.text)
            self.wait(lambda: self.store.claim("NEW-1")["status"] == "ready")
            self.assertEqual(json.loads(self.store.claim("NEW-1")["result"])["decision"], "approve")
            self.assertEqual(self.send(s, site, [("a.pdf", pdf)], claim_id="NEW-1").status_code, 409)

    def test_bad_uploads(self):
        with self.site() as site:
            s = self.log_in(site)
            self.assertEqual(self.send(s, site, [("page.pdf", b"<html><script>")]).status_code, 415)
            self.assertEqual(self.send(s, site, [("a.pdf", b"%PDF-1")], policy_number="<b>").status_code, 422)
            self.assertEqual(self.send(requests.Session(), site, [("a.pdf", b"%PDF-1")]).status_code, 401)
            n = self.ready_claim()
            for name in ("..%2f..%2fstarr.db", "%2e%2e", "x"):
                self.assertEqual(s.get(f"{site}/api/claims/{n}/pages/{name}").status_code, 404, name)

    def test_the_test_api_cannot_read_uploaded_files(self):
        with mock.patch.dict(os.environ, {"STARR_EVAL_API": "1"}), self.site() as site:
            requests.post(site + "/api/eval/claims", json={"claim_id": "E1", "policy_number": "POL1", "files": ["http://x/missing.pdf"], "uploads": ["secret/1.pdf"]})
            self.assertNotIn("uploads", json.loads(self.store.claim("E1")["request"]))


class TestApiLimits(OfficerCase):
    def test_a_stranger_cannot_change_or_read_officer_claims(self):
        with mock.patch.dict(os.environ, {"STARR_EVAL_API": "1"}), self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            s.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT)
            self.store.add("MINE", "POL1", {"uploads": []}, source="upload")
            for claim_id in ("A1", "MINE"):
                r = requests.post(site + "/api/eval/claims", json={"claim_id": claim_id, "policy_number": "POL1", "files": ["http://x/other.pdf"]})
                self.assertEqual(r.status_code, 200)
            self.assertEqual((self.store.claim("A1")["status"], self.store.claim("A1")["round"]), ("ready", 1))
            self.assertIn("uploads", self.store.claim("MINE")["request"])
            self.assertEqual(requests.get(site + "/api/eval/claims/MINE").status_code, 404)


if __name__ == "__main__":
    unittest.main()
