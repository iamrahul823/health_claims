"""Change request M7: day-care claims and the co-pay outside the network, for admissions from 1 January 2027."""
import hashlib
import json
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal

from starr import fraud
from starr.pages import read_page
from starr.rules import FOLDER, SETTINGS, SETTINGS_2027, VERSIONS, VERSIONS_2027, calculate, rules_for
from tests.test_corrections import OfficerCase
from tests.test_pages import words
from tests.test_pipeline import PipelineCase
from tests.test_rules import READ, from_file, make

OLD, NEW = date(2026, 12, 31), date(2027, 1, 1)
ROOM_8000 = {"Room rent": 8000, "Surgeon fees": 30000, "Pharmacy": 12000}  # 8,000 a day is over every normal limit used here


def claim(lines=None, nights=0, admission=NEW, network=True, **changes):
    base = dict(admission=admission, discharge=date.fromordinal(admission.toordinal() + nights), network=network,
                diagnosis="Kidney stones", procedure="Lithotripsy", room_rate=Decimal(8000), room_days=max(nights, 1))
    return make(lines or ROOM_8000, **(base | changes))


class TheDateChoosesTheRules(unittest.TestCase):
    def test_the_file_with_the_old_rules_is_not_changed(self):
        data = (FOLDER / "policy_rules.json").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual((SETTINGS["version"], hashlib.sha256(data).hexdigest()[:8]), ("2026-12-22", VERSIONS["policy_rules"].split()[1]))
        self.assertNotIn("day_care", SETTINGS)
        self.assertEqual([c for p in SETTINGS["plans"].values() for c in p["copays"] if "network" in c["when"]], [])

    def test_the_last_old_day_and_the_first_new_day(self):
        self.assertIs(rules_for(OLD), SETTINGS)
        self.assertIs(rules_for(NEW), SETTINGS_2027)
        self.assertIs(rules_for(None), SETTINGS)
        old, new = calculate(claim(admission=OLD, network=False)), calculate(claim(admission=NEW, network=False))
        self.assertEqual((old.claim_type, old.payable, old.clauses), ("inpatient", 6000 + 22500 + 12000, ["4.1", "4.2"]))
        self.assertEqual((new.claim_type, new.payable, new.clauses), ("daycare", 42500, ["2027.1", "2027.2"]))

    def test_admitted_before_and_discharged_after_keeps_the_old_rules(self):
        r = calculate(claim(admission=OLD, nights=3, network=False))
        self.assertNotIn("2027.2", r.clauses)

    def test_a_day_care_choice_on_an_old_claim_changes_no_money(self):
        r = calculate(claim(admission=OLD, claim_type="daycare"))
        self.assertEqual((r.claim_type, r.payable), ("inpatient", 40500))
        self.assertIn("start for admissions from 2027-01-01", " ".join(r.notes))

    @unittest.skipUnless(READ, "needs the claims pack")
    def test_every_sample_claim_with_and_without_a_network_answer(self):
        for cid, d in READ.items():
            c = from_file(d)
            for network in (True, False, None):
                self.assertEqual(calculate(replace(c, network=network)), calculate(c, SETTINGS), cid)

    def test_the_result_shows_which_rules_were_used(self):
        self.assertNotIn("policy_rules_2027", VERSIONS)
        self.assertEqual(VERSIONS_2027["policy_rules"], VERSIONS["policy_rules"])
        self.assertIn("policy_rules_2027", VERSIONS_2027)


class DayCare(unittest.TestCase):
    def test_same_day_or_the_words_make_a_day_care_claim(self):
        self.assertEqual(calculate(claim()).claim_type, "daycare")
        self.assertEqual(calculate(claim(nights=1)).claim_type, "inpatient")
        self.assertEqual(calculate(claim(nights=1, says_day_care=True)).claim_type, "daycare")
        self.assertEqual(calculate(claim(discharge=None)).claim_type, "inpatient")

    def test_no_room_limit_and_no_proportionate_cut(self):
        r = calculate(claim())
        self.assertEqual((r.decision, r.payable), ("approve", 50000))
        self.assertTrue(r.reason.startswith("Day-care claim"))
        self.assertEqual(calculate(claim(nights=1)).payable, 40500)

    def test_a_missing_room_rate_does_not_matter(self):
        self.assertEqual(calculate(claim(room_rate=None, room_days=None)).decision, "approve")

    def test_non_payables_waits_and_the_cataract_limit_stay(self):
        self.assertEqual(calculate(claim(ROOM_8000 | {"Gloves": 6000})).payable, 50000)
        r = calculate(claim(policy_start=date(2025, 6, 1)))
        self.assertEqual((r.decision, r.payable, r.clauses), ("reject", 0, ["3.2"]))
        r = calculate(claim({"Surgeon fees": 60000}, diagnosis="Cataract", procedure="Phacoemulsification"))
        self.assertEqual((r.decision, r.payable, r.clauses), ("partial", 35000, ["2027.1", "4.3"]))

    def test_day_care_words_with_a_long_stay_go_to_the_officer(self):
        self.assertEqual(calculate(claim(nights=4, says_day_care=True)).decision, "query")
        self.assertEqual(calculate(claim(nights=4, says_day_care=True, claim_type="inpatient")).claim_type, "inpatient")

    def test_a_treatment_that_is_not_on_the_list_is_a_note(self):
        r = calculate(claim(diagnosis="Dengue fever", procedure="Medical management"))
        self.assertEqual((r.claim_type, r.decision), ("daycare", "approve"))
        self.assertIn("no treatment from the day-care list", r.notes[0])

    def test_the_six_treatments_are_known(self):
        for diagnosis, procedure, line in (("Carcinoma of breast", "Chemotherapy", "Chemotherapy charges"), ("End stage renal disease", "Haemodialysis", "Dialysis charges"),
                                           ("Chronic tonsillitis", "Tonsillectomy", "Procedure charges"), ("Gastritis", "Upper GI endoscopy", "Endoscopy charges"),
                                           ("Kidney stones", "Lithotripsy", "Lithotripsy charges"), ("Cataract", "Phacoemulsification", "Day care charges")):
            r = calculate(claim({line: 20000, "Pharmacy": 5000}, diagnosis=diagnosis, procedure=procedure))
            self.assertEqual((r.decision, r.payable, r.notes), ("approve", 25000, []), diagnosis)

    def test_a_longer_name_of_a_day_care_treatment(self):
        r = calculate(claim({"Lithotripsy (ESWL) procedure": 24000, "Pharmacy": 5000}, diagnosis="Kidney stones", procedure="Lithotripsy"))
        self.assertEqual((r.decision, r.payable), ("approve", 29000))

    def test_day_care_items_are_unknown_on_a_hospital_stay(self):
        self.assertEqual(calculate(claim({"Procedure charges": 20000, "Pharmacy": 5000}, nights=2)).decision, "query")


class OutsideTheNetwork(unittest.TestCase):
    def test_the_example_of_the_client(self):
        r = calculate(claim({"Pharmacy": 50000}, plan="SENIOR", network=False))
        self.assertEqual((r.decision, r.payable, [int(s.deducted) for s in r.steps]), ("partial", 35000, [10000, 5000]))
        self.assertIn("Only 10% is taken", r.steps[1].reason)

    def test_every_plan_and_age(self):
        for plan, born, inside, outside in (("FAMILY", 1980, 50000, 42500), ("SMART", 1980, 50000, 42500), ("SMART", 1960, 45000, 37500), ("SENIOR", 1960, 40000, 35000)):
            for network, pay in ((True, inside), (False, outside)):
                r = calculate(claim({"Pharmacy": 50000}, plan=plan, date_of_birth=date(born, 1, 1), network=network, nights=2))
                self.assertEqual(r.payable, pay, (plan, born, network))

    def test_co_pay_comes_after_every_other_deduction(self):
        r = calculate(claim({"Surgeon fees": 60000, "Gloves": 500}, plan="SENIOR", diagnosis="Cataract", procedure="Phacoemulsification", network=False))
        self.assertEqual((r.payable, r.clauses), (21000, ["2027.1", "2027.2", "4.3", "5.1", "6.1"]))  # 30,000 less 30%
        r = calculate(claim({"Pharmacy": 600000}, plan="SENIOR", network=False))
        self.assertEqual(r.payable, 350000)  # the sum insured of 5 lakh first, then 30%

    def test_not_known_is_a_query_only_from_2027(self):
        self.assertEqual(calculate(claim(network=None)).decision, "query")
        self.assertEqual(calculate(claim(network=None, admission=OLD, nights=1, room_rate=Decimal(6000), lines={"Pharmacy": 5000})).decision, "approve")


class TheWordsOnThePage(unittest.TestCase):
    def says(self, *lines):
        return read_page("s", words("\n".join(("CITY HOSPITAL", "DISCHARGE SUMMARY", *lines)))).day_care

    def test_spellings(self):
        for text in ("Admission type: Day care", "Type of admission: DAY-CARE", "Daycare procedure done", "Treated on a day care basis"):
            self.assertTrue(self.says("Name: Meera", text), text)
        for text in ("Day care: No", "This was not a day care procedure", "Ward: General"):
            self.assertFalse(self.says("Name: Meera", text), text)

    def test_the_name_of_the_hospital_and_a_bill_do_not_count(self):
        self.assertFalse(read_page("s", words("LOTUS DAY CARE HOSPITAL\nDISCHARGE SUMMARY\nName: Meera")).day_care)
        self.assertFalse(read_page("b", words("CITY HOSPITAL\nFINAL BILL\nWard: Day care")).day_care)


    def test_a_day_care_item_is_a_known_item(self):
        """A bill item that only the 2027 rules name is not a reading mistake, so a wrong total stays a fraud flag."""
        text = "CITY HOSPITAL\nFINAL BILL\nBill No: C/1\nPatient: Meera Iyer\n{head}\n{item}{gap}18,000.00\nPharmacy                      4,000.00\n{end}27,000.00"
        for head, end in (("Particulars                   Amount (Rs)", "TOTAL                         "), ("What we did                   Rupees", "To pay                        ")):
            for item, sure in (("Dialysis charges", True), ("Chemotherapy drugs", True), ("Dxqlvw zzkrt", False)):
                page = read_page("b", words(text.format(head=head, item=item, gap=" " * (30 - len(item)), end=end))).page
                self.assertEqual((len(page.lines), page.printed_total, page.sure_lines), (2, Decimal(27000), sure), (head, item))

BILL = """CITY HOSPITAL
FINAL BILL
Bill No: C/{n}
Bill Date: {d}
Patient: Meera Kulshreshtha
Age / Sex: 46/F
Policy No: POL1
Admitted: {d}
Discharged: {d}
Particulars  Amount
Dialysis charges  {a}
Pharmacy  5,000.00
TOTAL  {t}"""
SUMMARY = """CITY HOSPITAL
DISCHARGE SUMMARY
Name: Meera Kulshreshtha
Date of admission: {d}
Date of discharge: {d}
Diagnosis: Chronic kidney disease (N18.6)
Procedure: Haemodialysis"""


def pages(d="2027-01-05", n=1, a="20,000.00", t="25,000.00"):
    return {"bill_p1": BILL.format(d=d, n=n, a=a, t=t), "sum_p1": SUMMARY.format(d=d)}


class FutureDates(PipelineCase):
    def test_the_test_api_gives_a_note_and_no_fraud_flag(self):
        r = self.run_claim(pages())  # 'today' is 22 December 2026
        self.assertEqual((r["decision"], r["payable_amount"], r["fraud_flags"], r["claim_type"]), ("approve", 25000, [], "daycare"))
        note, = [s for s in r["signals"] if "in the future" in s["message"]]  # one note for the whole claim
        self.assertEqual(note["level"], "amber")
        self.assertIn("for testing", note["message"])
        self.assertEqual(r["versions"], VERSIONS_2027)

    def test_dates_after_2027_and_other_wrong_dates_are_still_flagged(self):
        self.assertEqual(self.run_claim(pages("2028-01-01"))["fraud_flags"], ["impossible_dates"])
        wrong = pages("2027-02-05", 2, "18,000.00", "23,000.00")
        wrong["sum_p1"] = wrong["sum_p1"].replace("discharge: 2027-02-05", "discharge: 2027-02-03")
        self.assertEqual(self.run_claim(wrong, "A2")["fraud_flags"], ["impossible_dates"])

    def test_an_uploaded_claim_keeps_the_fraud_flag(self):
        member = fraud.Member("Meera Kulshreshtha", date(1980, 6, 15), "F", "POL1", date(2020, 1, 1))
        signals = fraud.check_dates(fraud.ClaimPages("U1", member, [fraud.Page("b", "bill", admission=date(2027, 1, 5))]), date(2026, 12, 24))
        self.assertEqual(fraud.flags(signals), ["impossible_dates"])


class NetworkOnTheScreen(OfficerCase):
    def add(self, name, network=None):
        self.store.add(name, "POL1", {"files": ["http://x/bill.pdf", "http://x/sum.pdf"], "network": network})
        self.pipeline.wake.set()
        self.wait(lambda: self.store.claim(name)["status"] == "ready")
        row = self.store.claim(name)
        return row["number"], json.loads(row["result"])

    def test_one_answer_is_remembered_for_the_hospital(self):
        with self.site(pages()) as site:
            s = self.log_in(site)
            n, r = self.add("D1")
            self.assertEqual(r["decision"], "query")
            answer = s.post(f"{site}/api/claims/{n}/correct", json={"round": 1, "page": "", "field": "network", "value": "no", "reason": "Not on the network list"})
            self.assertEqual(answer.status_code, 200)
            c = s.get(f"{site}/api/claims/{n}").json()
            self.assertEqual((c["payable"], c["claim_type"], c["result"]["decision"]), (21250, "daycare", "partial"))
            self.assertIn("15%", c["clauses"]["2027.2"])
            self.assertTrue(any(e["action"] == "hospital network remembered" for e in c["events"]))
            self.pipeline.reader.texts = pages("2027-02-05", 2, "18,000.00", "23,000.00")
            _, r = self.add("D2")
            self.assertEqual((r["payable_amount"], r["work"]["facts"]["network"]), (19550, False))
            self.assertIn("asha", r["work"]["facts"]["network_from"])
            self.pipeline.reader.texts = pages("2027-03-05", 3, "16,000.00", "21,000.00")
            _, r = self.add("D3", True)  # the test API's own answer always wins, and teaches nothing
            self.assertEqual((r["payable_amount"], self.store.hospital("CITY HOSPITAL")["network"]), (21000, False))

    def test_a_claim_saved_by_the_old_version_still_works(self):
        with self.site() as site:
            n, s = self.ready_claim(), self.log_in(site)
            old = json.loads(self.store.claim("A1")["result"])
            del old["claim_type"], old["reason"]
            for p in old["pages"]:
                del p["day_care"]
            self.store.run("UPDATE claims SET result=? WHERE number=?", json.dumps(old), n)
            self.assertEqual(s.get(f"{site}/api/claims/{n}").status_code, 200)
            answer = s.post(f"{site}/api/claims/{n}/correct", json={"round": 1, "page": "", "field": "network", "value": "no", "reason": "Not on the network list"})
            self.assertEqual(answer.status_code, 200)
            c = s.get(f"{site}/api/claims/{n}").json()
            self.assertEqual((c["payable"], c["claim_type"]), (23340, "inpatient"))  # admitted in 2026: the new co-pay does not apply


if __name__ == "__main__":
    unittest.main()
