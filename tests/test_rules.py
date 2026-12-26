"""Run from the project folder: python -m unittest -v"""
import json
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

from starr.rules import SETTINGS, BillLine, Claim, calculate, line_group

ROOT = Path(__file__).parent.parent
READ_FILE = ROOT / "tests/data/claims_60.json"  # what we read from the claims pack, not stored in this repository
READ = json.loads(READ_FILE.read_text(encoding="utf-8")) if READ_FILE.exists() else {}
GOLD_FILE = ROOT / "dataset/gold_set_20.json"  # from the claims pack, not stored in this repository
GOLD = json.loads(GOLD_FILE.read_text(encoding="utf-8")) if GOLD_FILE.exists() else []


def from_file(d) -> Claim:
    d = dict(d)
    for k in ("date_of_birth", "policy_start", "admission", "discharge"):
        d[k] = date.fromisoformat(d[k])
    d["room_rate"] = Decimal(d["room_rate"])
    d["lines"] = [BillLine(l, Decimal(a), p) for l, a, p in d["lines"]]
    return Claim(**d)


def make(lines=None, **changes) -> Claim:
    """A simple claim with nothing to deduct. Each test changes one thing."""
    base = dict(plan="FAMILY", sum_insured=500000, date_of_birth=date(1980, 6, 15), policy_start=date(2020, 1, 1),
                admission=date(2026, 10, 10), diagnosis="Pneumonia", room_rate=Decimal(6000), room_days=2, is_icu=False)
    lines = lines or {"Room rent": 12000, "Nursing charges": 1600, "Pharmacy": 5000}
    return Claim(**(base | changes), lines=[BillLine(k, Decimal(str(v)), "p1") for k, v in lines.items()])


@unittest.skipUnless(GOLD and READ, "needs the claims pack")
class OfficialAnswers(unittest.TestCase):
    def test_all_20(self):
        self.assertEqual(len(GOLD), 20)
        for g in GOLD:
            with self.subTest(g["claim_id"]):
                r = calculate(from_file(READ[g["claim_id"]]))
                self.assertEqual((r.decision, r.payable, r.billed, r.clauses),
                                 (g["decision"], g["payable_amount"], g["total_billed"], g["policy_clauses"]))


@unittest.skipUnless(READ, "needs the claims pack")
class EveryClaim(unittest.TestCase):
    def test_money_adds_up_and_every_line_has_a_reason(self):
        for cid, d in READ.items():
            with self.subTest(cid):
                r = calculate(from_file(d))
                left = sum(l.payable for l in r.lines) - sum(s.deducted for s in r.steps)
                self.assertLessEqual(abs(left - r.payable), Decimal("0.5"))
                self.assertTrue(all(l.reason and l.clause and l.page for l in r.lines))
                self.assertTrue(0 <= r.payable <= r.billed)


class RoomWithoutRate(unittest.TestCase):
    def test_the_dates_give_the_rate(self):
        r = calculate(make(room_rate=None, room_days=None, discharge=date(2026, 10, 12)))
        self.assertEqual((r.decision, r.payable), ("approve", 18600))
        self.assertIn("2 days", r.notes[0])
        r = calculate(make({"Room rent": 16000, "Nursing charges": 1600}, room_rate=None, room_days=None, discharge=date(2026, 10, 12)))
        self.assertEqual((r.decision, r.payable), ("partial", 13200))  # 8,000 a day, the limit is 6,000

    def test_rent_that_does_not_fit_the_dates_goes_to_the_officer(self):
        for changes in (dict(discharge=date(2026, 10, 17)), dict(discharge=None), dict(room_rate=Decimal(5000), discharge=date(2026, 10, 12))):
            self.assertEqual(calculate(make(**(dict(room_rate=None, room_days=None) | changes))).decision, "query", changes)


class WaitingPeriod(unittest.TestCase):
    def test_one_day_before_24_months_is_rejected(self):
        r = calculate(make(diagnosis="Kidney stones", policy_start=date(2024, 10, 11)))
        self.assertEqual((r.decision, r.payable, r.clauses), ("reject", 0, ["3.2"]))

    def test_exactly_24_months_is_covered(self):
        self.assertGreater(calculate(make(diagnosis="Kidney stones", policy_start=date(2024, 10, 10))).payable, 0)

    def test_illness_on_day_29_is_rejected_and_day_30_is_covered(self):
        self.assertEqual(calculate(make(policy_start=date(2026, 9, 11))).clauses, ["3.1"])
        self.assertGreater(calculate(make(policy_start=date(2026, 9, 10))).payable, 0)

    def test_accident_has_no_initial_wait(self):
        self.assertGreater(calculate(make(diagnosis="Fracture of radius", policy_start=date(2026, 10, 1))).payable, 0)


class RoomRent(unittest.TestCase):
    def test_rate_equal_to_limit_is_not_reduced(self):
        self.assertEqual(calculate(make()).payable, 18600)

    def test_one_rupee_above_limit_is_reduced(self):
        r = calculate(make({"Room rent": 12002, "Pharmacy": 5000}, room_rate=Decimal(6001)))
        self.assertEqual((r.payable, r.clauses), (17000, ["4.1"]))

    def test_rate_above_limit_reduces_nursing_but_not_pharmacy(self):
        r = calculate(make({"Room rent": 24000, "Nursing charges": 1600, "Pharmacy": 5000}, room_rate=Decimal(12000)))
        self.assertEqual([l.payable for l in r.lines], [12000, 800, 5000])
        self.assertEqual(r.clauses, ["4.1", "4.2"])

    def test_icu_has_its_own_limit(self):
        r = calculate(make({"Room rent": 24000, "Nursing charges": 1600}, room_rate=Decimal(12000), is_icu=True))
        self.assertEqual(r.payable, 25600)


    def test_each_reduced_line_is_rounded_to_a_rupee(self):
        r = calculate(make({"Nursing charges": 3200, "Doctor visit charges": 4800}, room_rate=Decimal(10800)))
        self.assertEqual([l.payable for l in r.lines], [1778, 2667])


class CoPay(unittest.TestCase):
    def test_smart_starts_on_the_61st_birthday(self):
        day_before = calculate(make(plan="SMART", sum_insured=1000000, date_of_birth=date(1965, 10, 11)))
        birthday = calculate(make(plan="SMART", sum_insured=1000000, date_of_birth=date(1965, 10, 10)))
        self.assertEqual((day_before.payable, birthday.payable), (18600, 16740))

    def test_senior_copay_comes_after_cataract_limit(self):
        r = calculate(make({"Surgeon fees": 90000}, plan="SENIOR", diagnosis="Cataract", room_rate=Decimal(5000)))
        self.assertEqual((r.payable, r.clauses), (24000, ["4.3", "6.1"]))


class OtherLimits(unittest.TestCase):
    def test_never_more_than_sum_insured(self):
        self.assertEqual(calculate(make({"Pharmacy": 700000})).payable, 500000)

    def test_only_non_payable_items_is_a_reject(self):
        self.assertEqual(calculate(make({"Gloves": 400})).decision, "reject")

    def test_final_amount_rounds_half_up(self):
        self.assertEqual(calculate(make({"Pharmacy": "100.50"})).payable, 101)


class Decisions(unittest.TestCase):
    def cut(self, gloves, rest):
        return calculate(make({"Pharmacy": rest, "Gloves": gloves}))

    def test_small_cut_is_approved_and_large_cut_is_partial(self):
        self.assertEqual(self.cut(2050, 131400).decision, "approve")
        self.assertEqual(self.cut(3000, 29900).decision, "partial")

    def test_approve_limit_is_5_percent(self):
        self.assertEqual(self.cut(5000, 95000).decision, "approve")
        self.assertEqual(self.cut(5001, 94999).decision, "partial")

    def test_sizes_the_official_answers_do_not_cover_get_a_note(self):
        notes = lambda gloves, rest: len(self.cut(gloves, rest).notes)
        self.assertEqual([notes(2050, 131400), notes(2800, 70100), notes(6000, 94000), notes(3000, 29900)], [0, 1, 1, 0])

    def test_fraud_flag_is_a_query_and_keeps_the_amount(self):
        r = calculate(make(fraud_flags=["duplicate_bill"]))
        self.assertEqual((r.decision, r.payable), ("query", 18600))

    def test_unknown_line_goes_to_the_officer(self):
        r = calculate(make({"Pharmacy": 5000, "Robotic arm hire": 9000}))
        self.assertEqual((r.decision, r.payable, len(r.notes)), ("query", 5000, 1))


class Labels(unittest.TestCase):
    def test_ocr_spelling(self):
        self.assertEqual(line_group("Nursingcharges"), "reduced_with_room")
        self.assertEqual(line_group("Toi1etries"), "not_payable")
        self.assertEqual(line_group("Attendant charges"), "not_payable")
        self.assertIsNone(line_group("Ambulance"))

    def test_a_similar_name_is_not_the_same_item(self):
        for label in ("Other charges", "CT charges", "PT charges", "Non-consumables", "Admission charges"):
            self.assertIsNone(line_group(label), label)
        self.assertEqual(line_group("0T charges"), "reduced_with_room")


class DiseaseRecognition(unittest.TestCase):
    """The policy is 12 months old in these tests, so a 24-month disease must never be paid."""
    YEAR_OLD = date(2025, 10, 10)
    DAY_9 = date(2026, 10, 1)

    def result(self, diagnosis, start=YEAR_OLD, **more):
        return calculate(make(diagnosis=diagnosis, policy_start=start, **more))

    def test_other_names_and_spelling_errors(self):
        for name in ("Cataracl", "Renal calculi", "Renal stones", "Ureteric stone", "Urolithiasis", "TKR", "Total knee arthroplasty",
                     "Hernia, inguinal", "Inguinal hernla", "Total abdominal hysterectomy", "मोतियाबिंद", "गुर्दे की पथरी"):
            r = self.result(name)
            self.assertEqual((r.decision, r.payable, r.clauses), ("reject", 0, ["3.2"]), name)

    def test_no_single_wrong_letter_can_hide_a_waiting_period(self):
        for name in ("cataract", "inguinal hernia", "knee replacement", "hysterectomy", "kidney stones"):
            for i, letter in enumerate(name):
                for wrong in ("", "x", "l", letter * 2):
                    text = name[:i] + wrong + name[i + 1:]
                    self.assertIn(self.result(text).decision, ("reject", "query"), text)

    def test_code_works_when_the_name_cannot_be_read(self):
        self.assertEqual(self.result("C@t#r##", icd="H25.9").decision, "reject")
        self.assertEqual(self.result("(K4O.9)").decision, "reject")

    def test_operation_shows_the_disease(self):
        r = self.result("Osteoarthritis of knee (M17.1)", procedure="Total knee replacement")
        self.assertEqual((r.decision, r.clauses), ("reject", ["3.2"]))

    def test_code_and_name_that_disagree_go_to_the_officer(self):
        self.assertEqual(self.result("Pneumonia (H25.9)").decision, "query")
        self.assertEqual(self.result("Cataract (J18.9)").decision, "query")

    def test_missing_or_unknown_disease_goes_to_the_officer(self):
        for name in ("", None, "Hernia", "Renal st", "Something new"):
            self.assertEqual(self.result(name).decision, "query", name)

    def test_unknown_disease_without_a_code_can_be_excluded_treatment(self):
        self.assertEqual(self.result("Something new", date(2020, 1, 1)).decision, "query")
        self.assertEqual(self.result("Something new (L93.0)", date(2020, 1, 1)).decision, "approve")

    def test_another_disease_with_a_code_is_paid_normally(self):
        self.assertEqual(self.result("Umbilical hernia (K42.9)").decision, "approve")
        self.assertEqual(self.result("Acute appendicitis (K35.8)").decision, "approve")

    def test_old_cataract_is_not_a_reason_to_reject(self):
        self.assertEqual(self.result("Pneumonia, history of cataract surgery (J18.9)").decision, "query")

    def test_two_diseases_and_one_is_waiting(self):
        self.assertEqual(self.result("Dengue fever with cataract").decision, "query")

    def test_words_that_only_look_like_an_accident(self):
        for name in ("Heartburn (GERD)", "Acute kidney injury", "Pneumonia, no trauma"):
            r = self.result(name, self.DAY_9)
            self.assertEqual((r.decision, r.clauses), ("reject", ["3.1"]), name)

    def test_accidents_have_no_30_day_wait(self):
        for name in ("Dog bite", "Snake bite", "Burns of hand", "Dislocation of shoulder", "Concussion", "RTA with polytrauma", "Fractureofradius", "Unreadable (S52.5)"):
            self.assertEqual(self.result(name, self.DAY_9).payable, 18600, name)

    def test_excluded_treatment_goes_to_the_officer(self):
        for name in ("Rhinoplasty", "Self-inflicted injury", "Laceration of wrist (X78.9)", "Cosmetic surgery after burn", "Non-cosmetic rhinoplasty", "Breast implant after mastectomy"):
            self.assertEqual(self.result(name, date(2020, 1, 1)).decision, "query", name)

    def test_a_clearly_cosmetic_treatment_is_not_paid(self):
        for name, procedure in (("Cosmetic rhinoplasty", ""), ("Breast augmentation", ""), ("Deformity of nose (M95.0)", "Aesthetic nose correction"), ("Obesity (E66.9)", "Liposuction")):
            r = self.result(name, date(2020, 1, 1), procedure=procedure)
            self.assertEqual((r.decision, r.payable, r.clauses), ("reject", 0, ["5.2"]), name)
        self.assertEqual(self.result("Dengue fever (A90)", date(2020, 1, 1)).decision, "approve")

    def test_the_name_of_a_hospital_is_not_an_accident(self):
        self.assertEqual(self.result("Viral fever, City Trauma Centre", self.DAY_9).decision, "reject")


class CheckTheClaimFirst(unittest.TestCase):
    def test_any_missing_value_is_a_query_and_not_an_error(self):
        for name in ("plan", "sum_insured", "policy_start", "admission", "diagnosis", "room_rate", "room_days"):
            changes = {name: None} | ({"policy_start": date(2025, 10, 10)} if name == "diagnosis" else {})
            self.assertEqual(calculate(make(**changes)).decision, "query", name)
        self.assertEqual(calculate(make(plan="SMART", date_of_birth=None)).decision, "query")
        self.assertEqual(calculate(replace(make(), lines=[])).decision, "query")

    def test_plan_name_can_be_written_differently(self):
        for plan in ("Family", " family ", "Starr Family Floater"):
            self.assertEqual(calculate(make(plan=plan)).payable, 18600)
        self.assertEqual(calculate(make(plan="Gold")).decision, "query")

    def test_admission_before_the_policy_started_is_never_paid(self):
        r = calculate(make(diagnosis="Fracture of radius", policy_start=date(2027, 1, 1)))
        self.assertEqual((r.decision, r.payable), ("query", 0))

    def test_a_discount_never_gives_more_than_the_bill(self):
        r = calculate(make({"Pharmacy": 5000, "Discount": -500}))
        self.assertEqual((r.decision, r.payable), ("query", 4500))

    def test_two_room_lines_share_one_limit(self):
        r = calculate(make({"Room rent": 20000, "Room charges": 30000}, room_rate=Decimal(10000), room_days=5))
        self.assertEqual((r.decision, r.payable), ("partial", 30000))

    def day_by_day(self, rates, limit_changes=None):
        """A bill that prints the room and the nursing again for each day."""
        lines = [BillLine(k, Decimal(a), "p1") for rate in rates for k, a in (("Bed charges - Single room", rate), ("Nursing", 500))]
        return calculate(replace(make(), lines=lines, room_rate=None, room_days=None, rooms=[("Bed charges - Single room", Decimal(r), 1) for r in rates]))

    def test_the_same_room_printed_for_each_day_has_the_limit_each_day(self):
        r = self.day_by_day([2800] * 4)  # below the limit of 6,000 a day
        self.assertEqual((r.decision, r.payable), ("approve", 13200))
        r = self.day_by_day([12000] * 4)  # twice the limit: room 4 x 6,000, nursing half
        self.assertEqual((r.decision, r.payable), ("partial", 25000))

    def test_two_rates_with_one_name_share_the_limits_of_their_days(self):
        r = self.day_by_day([12000, 5000])
        self.assertEqual((r.decision, sum(l.payable for l in r.lines if l.label.startswith("Bed"))), ("query", 11000))

    def test_room_rent_that_does_not_fit_the_days_is_a_query(self):
        self.assertEqual(calculate(make({"Room rent": 51000}, room_rate=Decimal(12000), room_days=2, is_icu=True)).decision, "query")

    def test_both_eyes_go_to_the_officer(self):
        r = calculate(make({"Surgeon fees": 90000}, diagnosis="Cataract, both eyes"))
        self.assertEqual((r.decision, r.payable), ("query", 35000))
        r = calculate(make({"Surgeon fees": 90000}, diagnosis="Cataract, both eyes", procedure="Phacoemulsification with IOL, both eyes"))
        self.assertEqual((r.decision, r.payable), ("partial", 70000))  # the clause says "per eye"
        self.assertEqual(calculate(make({"Surgeon fees": 90000}, diagnosis="Cataract", procedure="Phacoemulsification, right eye")).payable, 35000)


class SettingsOnly(unittest.TestCase):
    """New rules that need a change in the settings file and none in the code. The values are examples."""
    def test_new_wait_limit_and_copay(self):
        new = deepcopy(SETTINGS)
        new["waits"].append({"clause": "3.9", "months": 36, "for": ["gallstones"]})
        new["sub_limits"].append({"clause": "4.9", "for": "dengue", "rupees": {"FAMILY": 9000}})
        new["plans"]["FAMILY"]["copays"] = [{"percent": 10, "clause": "6.9", "when": {"network": False}}]
        self.assertEqual(calculate(make(diagnosis="Gallstones", policy_start=date(2024, 1, 1)), new).clauses, ["3.9"])
        self.assertEqual(calculate(make(diagnosis="Dengue fever"), new).payable, 9000)
        self.assertEqual(calculate(replace(make(), network=False), new).payable, 16740)
        self.assertEqual(calculate(replace(make(), network=True), new).payable, 18600)


if __name__ == "__main__":
    unittest.main()
