"""Run from the project folder: python -m unittest -v"""
import json
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path

from starr.fraud import ClaimPages, Member, Page, check, compare_name, flags, SETTINGS

FILE = Path(__file__).parent / "data/pages_60.json"  # made from the claims pack, not stored in this repository
PACK = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}
TODAY = date(2026, 12, 22)
PLANTED = {"CLM008": ["total_mismatch"], "CLM041": ["total_mismatch"], "CLM016": ["impossible_dates"], "CLM023": ["name_age_mismatch"],
           "CLM049": ["name_age_mismatch"], "CLM032": ["duplicate_bill"], "CLM056": ["duplicate_bill"]}


def day(text):
    return date.fromisoformat(text) if text else None


def from_file(claim_id, d) -> ClaimPages:
    m, pages = d["member"], []
    for p in d["pages"]:
        p = dict(p)
        for k in ("date_of_birth", "admission", "discharge", "page_date"):
            p[k] = day(p[k])
        for k in ("room_rate", "printed_total"):
            p[k] = Decimal(p[k]) if p[k] else None
        p["lines"] = [(label, Decimal(a)) for label, a in p["lines"]]
        pages.append(Page(**p))
    return ClaimPages(claim_id, Member(m["name"], day(m["date_of_birth"]), m["sex"], m["policy"], day(m["policy_start"])), pages)


def claim(claim_id="A1") -> ClaimPages:
    """A correct claim. Each test changes one thing."""
    who = dict(patient="Meera Kulshreshtha", age=46, sex="F")
    when = dict(admission=date(2026, 10, 10), discharge=date(2026, 10, 12), hospital="Green Valley Hospital")
    lines = [("Room rent", 12000), ("Nursing charges", 1600), ("Doctor visit charges", 2400), ("Pharmacy", 5130), ("Diagnostics", 2210)]
    return ClaimPages(claim_id, Member("Meera Kulshreshtha", date(1980, 6, 15), "F", "POL1", date(2020, 1, 1)), [
        Page("bill", "bill", policy="POL1", page_date=date(2026, 10, 12), bill_no="GRE/1", room_rate=Decimal(6000), room_days=2,
             lines=[(l, Decimal(a)) for l, a in lines], printed_total=Decimal(23340), **who, **when),
        Page("summary", "discharge", **who, **when),
        Page("card", "id", patient="Meera Kulshreshtha", policy="POL1", date_of_birth=date(1980, 6, 15)),
        Page("rx", "prescription", patient="Meera Kulshreshtha", hospital="Green Valley Hospital", page_date=date(2026, 10, 12))])


def run(c, earlier=(), second=None):
    return check(c, list(earlier), TODAY, second)


@unittest.skipUnless(PACK, "put the claims pack in dataset/ and run research/make_page_data.py")
class ThePack(unittest.TestCase):
    def test_finds_the_7_planted_claims_and_no_other(self):
        earlier = []
        for claim_id, d in PACK.items():
            c = from_file(claim_id, d)
            self.assertEqual(flags(run(c, earlier)), PLANTED.get(claim_id, []), claim_id)
            earlier.append(c)

    def test_a_copy_of_any_claim_with_a_new_bill_number_and_policy_is_found(self):
        for claim_id, d in PACK.items():
            old, new = from_file(claim_id, d), from_file("NEW", d)
            new.member.policy = "OTHER"
            for p in new.pages:
                p.bill_no = "NEW/1" if p.bill_no else None
                p.lines = p.lines[:-1] + [(p.lines[-1][0], p.lines[-1][1] + 5000)] if p.lines else []
            self.assertIn("duplicate_bill", flags(run(new, [old])), claim_id)


class Identity(unittest.TestCase):
    def test_correct_claim_has_no_signal(self):
        self.assertEqual(run(claim()), [])

    def test_each_identity_field_on_any_page(self):
        for page, name, wrong in ((0, "patient", "Sunita Rao"), (3, "patient", "Sunita Rao"), (1, "age", 58), (0, "sex", "M"),
                                  (2, "policy", "POL2"), (2, "date_of_birth", date(1981, 6, 15))):
            c = claim()
            setattr(c.pages[page], name, wrong)
            self.assertEqual(flags(run(c)), ["name_age_mismatch"], name)

    def test_names(self):
        for seen, right, level in (("Calitha Bhatt", "Lalitha Bhatt", "amber"), ("Ramesh lyer", "Ramesh Iyer", ""), ("Mrs. Bhatt Lalitha", "Lalitha Bhatt", ""),
                                   ("R Iyer", "Ramesh Iyer", "amber"), ("Rajesh Iyer", "Ramesh Iyer", "red"), ("Ramesh Kr. Iyer", "Ramesh Kumar Iyer", ""),
                                   ("Ramesh Iyer", "Ramesh Kumar Iyer", "amber"), ("Mohd Arif Khan", "Mohammed Arif Khan", ""), ("Rekha Rao", "Rekha Bhatt", "red"), ("ललिता भट्ट", "Lalitha Bhatt", "amber")):
            self.assertEqual(compare_name(seen, right, SETTINGS), level, seen)

    def test_age_one_year_different_is_normal(self):
        c = claim()
        c.pages[0].age = 47
        self.assertEqual(run(c), [])

    def test_second_reading_confirms_or_gives_a_note(self):
        c = claim()
        c.pages[0].sex = "M"
        agree, disagree = Page("bill", "bill", sex="M"), Page("bill", "bill", sex="F")
        self.assertEqual(flags(run(c, second={"bill": agree})), ["name_age_mismatch"])
        self.assertEqual([(s.level, "second reading" in s.message) for s in run(c, second={"bill": disagree})], [("amber", True)])


class Dates(unittest.TestCase):
    def test_impossible_dates(self):
        for page, name, wrong in ((1, "discharge", date(2026, 10, 9)), (0, "room_days", 4), (1, "admission", date(2026, 10, 9)), (3, "page_date", date(2027, 1, 5))):
            c = claim()
            setattr(c.pages[page], name, wrong)
            self.assertIn("impossible_dates", flags(run(c)), name)

    def test_the_reason_says_that_discharge_is_before_admission(self):
        c = claim()
        c.pages[1].discharge = date(2026, 10, 9)
        self.assertTrue(any("is before admission" in s.message for s in run(c)))

    def test_admission_before_the_policy(self):
        c = claim()
        c.member.policy_start = date(2026, 11, 1)
        self.assertEqual(flags(run(c)), ["impossible_dates"])

    def test_prescription_outside_the_stay_is_a_note(self):
        c = claim()
        c.pages[3].page_date = date(2026, 9, 1)
        self.assertEqual([s.level for s in run(c)], ["amber"])


class Totals(unittest.TestCase):
    def test_wrong_total(self):
        c = claim()
        c.pages[0].printed_total = Decimal(33340)
        self.assertEqual(flags(run(c)), ["total_mismatch"])

    def test_second_copy_of_the_bill(self):
        c = claim()
        c.pages.append(deepcopy(c.pages[0]))
        self.assertEqual(run(c), [])
        copy = c.pages[-1]
        copy.lines[3] = ("Pharmacy", Decimal(9130))
        copy.printed_total = Decimal(27340)
        self.assertEqual(flags(run(c)), ["total_mismatch"])


class Duplicates(unittest.TestCase):
    def other(self, **bill):
        """A later claim by another person, with a different bill."""
        c = claim("B2")
        c.member.policy, c.pages[0].policy, c.pages[2].policy = "POL9", "POL9", "POL9"
        c.pages[0].bill_no = "GRE/2"
        for k, v in bill.items():
            setattr(c.pages[0], k, v)
        return c

    def test_same_bill_number(self):
        self.assertEqual(flags(run(self.other(bill_no="gre-1"), [claim()])), ["duplicate_bill"])

    def test_new_bill_number_but_same_amounts(self):
        self.assertEqual(flags(run(self.other(), [claim()])), ["duplicate_bill"])

    def test_same_amounts_at_another_hospital_are_not_a_duplicate(self):
        c = self.other()
        for p in c.pages:
            p.hospital = "City Lake Clinic" if p.hospital else None
        self.assertEqual(run(c, [claim()]), [])

    def test_the_first_claim_and_the_same_claim_again_are_not_flagged(self):
        self.assertEqual(run(claim("A1"), [claim("A1")]), [])

    def second_stay(self, start, patient="Meera Kulshreshtha"):
        c = claim("B2")
        c.pages = c.pages[:2]
        c.pages[0].bill_no = "GRE/2"
        c.pages[0].lines = [("Room rent", Decimal(12000)), ("Pharmacy", Decimal(777))]
        c.pages[0].printed_total = Decimal(12777)
        for p in c.pages:
            p.admission, p.discharge, p.patient = date(2026, 10, start), date(2026, 10, start + 2), patient
        c.pages[0].page_date = None
        c.member.name = patient
        return c

    def test_overlapping_stays_of_one_patient(self):
        self.assertEqual(flags(run(self.second_stay(11), [claim()])), ["duplicate_bill"])
        self.assertEqual(run(self.second_stay(12), [claim()]), [])  # moved to another hospital on the day of discharge

    def test_two_family_members_in_hospital_at_the_same_time_is_allowed(self):
        self.assertEqual(run(self.second_stay(11, "Arjun Kulshreshtha"), [claim()]), [])


if __name__ == "__main__":
    unittest.main()
