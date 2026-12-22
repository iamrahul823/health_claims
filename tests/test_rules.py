"""Run from the project folder: python -m unittest -v"""
import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from starr.rules import BillLine, Claim, calculate, line_group

ROOT = Path(__file__).parent.parent
READ = json.loads((ROOT / "tests/data/claims_60.json").read_text(encoding="utf-8"))
GOLD_FILE = ROOT / "dataset/gold_set_20.json"  # from the claims pack, not stored in this repository
GOLD = json.loads(GOLD_FILE.read_text(encoding="utf-8")) if GOLD_FILE.exists() else []


def from_file(d) -> Claim:
    d = dict(d)
    for k in ("date_of_birth", "policy_start", "admission"):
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


@unittest.skipUnless(GOLD, "put the claims pack in dataset/ to run this test")
class OfficialAnswers(unittest.TestCase):
    def test_all_20(self):
        self.assertEqual(len(GOLD), 20)
        for g in GOLD:
            with self.subTest(g["claim_id"]):
                r = calculate(from_file(READ[g["claim_id"]]))
                self.assertEqual((r.decision, r.payable, r.billed, r.clauses),
                                 (g["decision"], g["payable_amount"], g["total_billed"], g["policy_clauses"]))


class EveryClaim(unittest.TestCase):
    def test_money_adds_up_and_every_line_has_a_reason(self):
        for cid, d in READ.items():
            with self.subTest(cid):
                r = calculate(from_file(d))
                left = sum(l.payable for l in r.lines) - sum(s.deducted for s in r.steps)
                self.assertLessEqual(abs(left - r.payable), Decimal("0.5"))
                self.assertTrue(all(l.reason and l.clause and l.page for l in r.lines))
                self.assertTrue(0 <= r.payable <= r.billed)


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


if __name__ == "__main__":
    unittest.main()
