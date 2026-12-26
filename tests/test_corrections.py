"""An officer corrects a value, or adds the hospital's reply. Uses the same local server as the officer tests."""
import io
import json
import unittest
from datetime import date
from types import SimpleNamespace

from starr.corrections import NotPossible, read_value
from starr.core_system import CoreError, Refused
from starr.files import file_name
from starr.officer import Sender, remark, save_files
from starr.fraud import flags
from tests.test_fraud import claim, run
from tests.test_officer import OfficerCase, SendingCore
from tests.test_pipeline import SUMMARY, bill, blank_pdf

WRONG_TOTAL = {"bill_p1": bill(total="29,340.00"), "sum_p1": SUMMARY}


class Correct(OfficerCase):
    def fix(self, s, site, n, **change):
        body = {"round": 1, "page": "bill_p1", "field": "line", "value": "", "reason": "The page shows another value"} | change
        return s.post(f"{site}/api/claims/{n}/correct", json=body)

    def open(self, s, site, n):
        return s.get(f"{site}/api/claims/{n}").json()

    def test_a_bill_line_is_corrected_and_calculated_again(self):
        with self.site({"bill_p1": bill().replace("Pharmacy", "Phrmzxy"), "sum_p1": SUMMARY}) as site:
            n, s = self.ready_claim(), self.log_in(site)
            self.assertEqual(self.open(s, site, n)["proposed"], "query")
            reads = self.pipeline.reader.count
            r = self.fix(s, site, n, line=3, label="Pharmacy", value="5,130")
            self.assertEqual((r.status_code, r.json()["old"], r.json()["new"]), (200, "Phrmzxy: 5130.00", "Pharmacy: 5130"))
            c = self.open(s, site, n)
            self.assertEqual((c["proposed"], c["payable"], c["round"], self.pipeline.reader.count), ("approve", 23340, 2, reads))
            self.assertEqual(c["result"]["work"]["corrections"][0]["officer"], "asha")
            self.assertEqual([e["detail"]["old"] for e in c["events"] if e["action"] == "value corrected"], ["Phrmzxy: 5130.00"])
            self.assertEqual(self.fix(s, site, n, line=3, label="Pharmacy", value="1").status_code, 409)  # the old round

    def test_a_correction_that_removes_a_warning_needs_a_supervisor(self):
        with self.site(WRONG_TOTAL) as site:
            n, a, b = self.ready_claim(), self.log_in(site), self.log_in(site, "ravi")
            self.assertEqual(self.fix(a, site, n, field="printed_total", value="23,340").status_code, 200)
            c = self.open(a, site, n)
            self.assertEqual((c["proposed"], c["flags"], "warning" in c["second_person"]), ("approve", [], True))
            self.assertEqual(a.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT | {"round": 2}).status_code, 200)
            self.assertEqual((self.open(a, site, n)["sent"], self.core.sent), ("committee", {}))
            self.assertEqual(a.post(f"{site}/api/claims/{n}/confirm", json={"round": 2}).status_code, 403)
            self.assertEqual(b.post(f"{site}/api/claims/{n}/confirm", json={"round": 2}).status_code, 200)
            self.wait(lambda: self.open(a, site, n)["sent"] == "confirmed")

    def test_a_correction_can_also_show_a_problem(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            self.assertEqual(self.fix(s, site, n, page="sum_p1", field="discharge", value="2026-10-08").status_code, 200)
            self.assertIn("impossible_dates", self.open(s, site, n)["flags"])

    def test_values_that_make_no_sense_are_refused(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            for bad in ({"field": "admission", "value": "2026-02-31"}, {"field": "age", "value": "400"}, {"field": "printed_total", "value": "many"}, {"field": "lines", "value": "x"},
                        {"page": "nope", "field": "age", "value": "4"}, {"line": 77, "label": "x", "value": "5"}, {"field": "age", "value": "46"}, {"page": "sum_p1", "line": 0, "label": "x", "value": "5"}):
                self.assertEqual(self.fix(s, site, n, **bad).status_code, 422, bad)
            self.assertEqual(self.fix(s, site, n, field="age", value="47", reason="x").status_code, 422)
            self.assertEqual(self.open(s, site, n)["round"], 1)

    def test_a_decided_claim_cannot_be_corrected(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            s.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT)
            self.assertEqual(self.fix(s, site, n, field="age", value="47").status_code, 409)

    def test_network_is_not_on_a_page(self):
        self.assertEqual([read_value("network", x, date(2026, 12, 22)) for x in ("yes", "no", "")], [True, False, None])
        with self.assertRaises(NotPossible):
            read_value("claim_type", "invented", date(2026, 12, 22))

    def test_remove_and_add_a_line(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            self.assertEqual(self.fix(s, site, n, line=4).status_code, 200)
            c = self.open(s, site, n)
            self.assertEqual((c["billed"], c["flags"]), (21130, ["total_mismatch"]))
            self.assertEqual(self.fix(s, site, n, round=2, label="Diagnostics", value="2210").status_code, 200)
            self.assertEqual(self.open(s, site, n)["proposed"], "approve")


class Reply(OfficerCase):
    def reply(self, s, site, n, round=1, data=None):
        return s.post(f"{site}/api/claims/{n}/reply", data={"round": round}, files=[("files", ("new.pdf", data or blank_pdf("")))])

    def test_the_missing_summary_arrives_after_a_query(self):
        with self.site({"bill_p1": bill(), "r1_01_new_p1": SUMMARY}) as site:
            self.store.add("A1", "POL1", {"files": ["http://x/bill.pdf", "http://x/missing.pdf"], "network": True})
            self.pipeline.wake.set()
            self.wait(lambda: self.store.claim("A1")["status"] == "ready")
            n, s = 1, self.log_in(site)
            c = s.get(f"{site}/api/claims/{n}").json()
            self.assertIn("discharge", [d["kind"] for d in c["result"]["missing"]])
            self.assertEqual(c["proposed"], "query")
            s.post(f"{site}/api/claims/{n}/decision", json={"round": 1, "decision": "query", "payable": 0, "checked": c["to_check"]})
            self.wait(lambda: s.get(f"{site}/api/claims/{n}").json()["sent"] == "confirmed")
            count = self.pipeline.reader.count
            self.assertEqual(self.reply(s, site, n).status_code, 200)
            self.wait(lambda: self.store.claim("A1")["status"] == "ready")
            c = s.get(f"{site}/api/claims/{n}").json()
            self.assertEqual((c["proposed"], c["payable"], c["round"], c["final"]), ("approve", 23340, 2, None))
            self.assertEqual(self.pipeline.reader.count, count + 1)  # only the new page was read
            self.assertTrue(any("Before the reply" in x for x in c["to_check"]))
            self.assertEqual(self.store.add("A1", "POL1", {"files": ["http://x/bill.pdf"], "network": True}), "same")  # the test API cannot undo it

    def test_a_correction_stays_after_a_reply(self):
        with self.site({"bill_p1": bill(), "sum_p1": SUMMARY, "r2_01_new_p1": "City Pathology\nHaemoglobin  14.0 g/dL"}) as site:
            n, s = self.ready_claim(), self.log_in(site)
            s.post(f"{site}/api/claims/{n}/correct", json={"round": 1, "page": "bill_p1", "field": "age", "value": "47", "reason": "The page shows 47"})
            self.assertEqual(self.reply(s, site, n, 2).status_code, 200)
            self.wait(lambda: self.store.claim("A1")["status"] == "ready")
            r = json.loads(self.store.claim("A1")["result"])
            self.assertEqual(([p["fields"]["age"] for p in r["pages"] if p["file"] == "bill_p1"], len(r["work"]["corrections"]), len(r["pages"])), ([47], 1, 3))

    def test_a_long_file_name_keeps_its_prefix(self):
        with self.site() as site:
            self.log_in(site)
            upload = lambda name: SimpleNamespace(filename=name, file=io.BytesIO(b"%PDF-1"))
            saved = save_files(self.store, [upload("x" * 200 + ".pdf")], "r1_")[0].split("/")[1]
            self.assertEqual(file_name(saved, 1), saved)  # the page name starts with r1_, so it cannot replace an old page

    def test_no_reply_on_a_paid_claim_or_with_a_wrong_file(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            self.assertEqual(self.reply(s, site, n, data=b"<html>").status_code, 415)
            self.assertEqual(self.reply(s, site, n, round=5).status_code, 409)
            s.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT)
            self.assertEqual(self.reply(s, site, n).status_code, 409)


class Sending(OfficerCase):
    def decision(self, core, decision="query"):
        self.store.add("A1", "POL1", {"files": []})
        self.store.run("INSERT INTO decisions (claim_id, round, decision, payable, proposed_decision, proposed_payable, reason_code, reason, officer, at) "
                       "VALUES ('A1',1,?,0,?,0,'','','asha','t')", decision, decision)
        sender = Sender(self.store, core)
        sender.wake.set()
        return sender

    def test_a_query_is_not_called_accepted(self):
        self.assertNotIn("ccepted", remark({"reason": "", "decision": "query"}))

    def test_an_answer_that_is_not_understood_does_not_stop_the_sender(self):
        class Odd(SendingCore):
            def status(self, claim_id):
                return {"reference": "R1", "status": "x", "payable": "not a number"}
        sender = self.decision(Odd())
        self.assertTrue(sender.one())
        d = self.store.run("SELECT * FROM decisions")[0]
        self.assertEqual((d["sent"], d["tries"], "not understood" in d["problem"]), ("waiting", 1, True))

    def test_a_long_failure_of_the_core_system_loses_no_decision(self):
        core = SendingCore(fail=200)
        sender = self.decision(core)
        for _ in range(200):
            sender.one()
        self.assertEqual(self.store.run("SELECT sent, tries FROM decisions")[0]["sent"], "waiting")
        self.assertEqual(self.store.run("SELECT count(*) n FROM events WHERE action='sending failed'")[0]["n"], 13)  # the first 10, then 60, 120 and 180
        sender.one()
        self.assertEqual((self.store.run("SELECT sent FROM decisions")[0]["sent"], len(core.sent)), ("confirmed", 1))

    def test_a_refused_decision_goes_to_a_person_at_once(self):
        class No(SendingCore):
            def submit(self, *a):
                raise Refused("SubmitClaimDecision: wrong amount")
        self.decision(No()).one()
        d = self.store.run("SELECT * FROM decisions")[0]
        self.assertEqual((d["sent"], d["tries"], "wrong amount" in d["problem"]), ("problem", 1, True))

    def test_send_again(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            s.post(f"{site}/api/claims/{n}/decision", json=self.ACCEPT)
            self.wait(lambda: self.store.run("SELECT sent FROM decisions")[0]["sent"] == "confirmed")
            self.assertEqual(s.post(f"{site}/api/claims/{n}/resend", json={"round": 1}).status_code, 409)
            self.store.run("UPDATE decisions SET sent='problem'")
            self.assertEqual(s.post(f"{site}/api/claims/{n}/resend", json={"round": 1}).status_code, 200)
            self.wait(lambda: self.store.run("SELECT sent FROM decisions")[0]["sent"] == "confirmed")
            self.assertEqual(len(self.core.sent), 1)  # the same request ID: recorded once


class Treatment(unittest.TestCase):
    def signals(self, procedure, *more):
        c = claim()
        c.pages[1].procedure = procedure
        c.pages[0].lines += [(l, a) for l, a in more]
        c.pages[0].printed_total += sum(a for _, a in more)
        return run(c)

    def test_operation_charges_and_the_treatment(self):
        fee = ("Surgeon fees", 20000)
        for procedure, lines, notes in (("Medical management", [], 0), ("Medical management", [fee], 1), (None, [fee], 1), ("Laparoscopic appendectomy", [fee], 0), ("Laparoscopic appendectomy", [], 1)):
            found = self.signals(procedure, *lines)
            self.assertEqual((len(found), flags(found)), (notes, []), (procedure, lines))


if __name__ == "__main__":
    unittest.main()
