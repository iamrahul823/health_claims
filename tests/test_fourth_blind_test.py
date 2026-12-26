"""Mistakes that the fourth blind test found. All names and amounts are invented."""
import tempfile
import unittest
from datetime import date
from decimal import Decimal

from starr.fraud import flags
from starr.pages import Line, rooms_in_text
from starr.rules import calculate
from starr.store import Store
from tests.test_fraud import claim, run
from tests.test_pages import read
from tests.test_rules import make

SIDE = """Bill No.                  SANJEEVANI HOSPITAL
SPC/36822
Patient Name              Charge                 Days x Rate     Amount
Prakash Pillai
Policy No.                Doctor visits                          Rs 7,000
STH2402590                Medicines                              Rs 16,830"""


class Fields(unittest.TestCase):
    def test_a_table_beside_the_labels_is_not_their_value(self):
        p = read("DISCHARGE BILL\n" + SIDE).page
        self.assertEqual((p.patient, p.policy, p.bill_no), ("Prakash Pillai", "STH2402590", "SPC/36822"))

    def test_the_policy_number_ends_after_seven_digits(self):
        self.assertEqual(read("HOSPITAL BILL\nPolicy : STH2402183  Page 1 of 2").page.policy, "STH2402183")

    def test_final_invoice_and_its_number_in_one_text(self):
        self.assertEqual(read("LOTUS HOSPITAL  Final Invoice KTI/27/92890").page.bill_no, "KTI/27/92890")


class Rooms(unittest.TestCase):
    TEXT = "ICU @ Rs 12,500/day x 2 + Single room @ Rs 6,250/day x 4"

    def lines(self, icu=25000, room=25000):
        return [Line("ICU charges", Decimal(icu), "a", []), Line("Room rent", Decimal(room), "a", []), Line("Pharmacy", Decimal(900), "a", [])]

    def test_two_rooms_in_one_text(self):
        self.assertEqual(rooms_in_text(self.TEXT, self.lines()), [("ICU charges", 12500, 2), ("Room rent", 6250, 4)])
        self.assertEqual(rooms_in_text(self.TEXT, self.lines(room=26000)), [])  # the line does not prove the rate
        self.assertEqual(rooms_in_text("Single room @ Rs 6,250/day x 4", self.lines()), [])

    def test_icu_and_room_with_their_own_limits(self):
        c = lambda icu, room: make({"ICU charges": 2 * icu, "Room rent": 4 * room, "Nursing charges": 8000}, room_rate=None, room_days=6,
                                   rooms=[("ICU charges", Decimal(icu), 2), ("Room rent", Decimal(room), 4)])
        inside = calculate(c(5000, 3000))
        self.assertEqual((inside.decision, inside.payable), ("approve", 30000))
        limits = calculate(c(50000, 25000))
        icu, room = (int(l.payable) for l in limits.lines[:2])
        same = calculate(c(icu, room // 2))  # both are 2 times their limit: one share, so no question
        self.assertEqual(same.notes, [])
        self.assertIn("two kinds of room", " ".join(calculate(c(5000, 25000)).notes))


class Items(unittest.TestCase):
    def test_a_procedure_is_paid_unless_the_room_is_above_the_limit(self):
        r = calculate(make({"Room rent": 12000, "Procedure charges - angioplasty": 65000}))
        self.assertEqual((r.decision, r.payable), ("approve", 77000))
        r = calculate(make({"Room rent": 40000, "Procedure charges - angioplasty": 65000}, room_rate=Decimal(20000)))
        self.assertEqual(r.decision, "query")


class NextVisit(unittest.TestCase):
    def visits(self, item):
        old, new = claim(), claim("B2")
        for n, c in enumerate((old, new)):
            for p in c.pages[:2]:
                p.admission = p.discharge = date(2026, 10, 10 + 3 * n)
            for p in c.pages:
                p.page_date = date(2026, 10, 10 + 3 * n) if p.page_date else None
            bill = c.pages[0]
            bill.room_days = bill.room_rate = None
            bill.lines = [(item, Decimal(2400)), ("Nursing charges", Decimal(350)), ("Medicines", Decimal(640)), ("Consumables", Decimal(1450))]
            bill.printed_total, bill.bill_no = Decimal(4840), f"GRE/{n + 1}"
        return flags(run(new, [old]))

    def test_the_next_dialysis_is_no_copy_but_another_treatment_is(self):
        self.assertEqual(self.visits("Dialysis charges"), [])
        self.assertEqual(self.visits("Surgeon fees"), ["duplicate_bill"])


class Samples(unittest.TestCase):
    def test_each_set_of_samples_is_compared_only_with_itself(self):
        store = Store(tempfile.mkdtemp())
        for name, source in (("SAMPLE-CLM001", "sample"), ("TEST-A01", "sample"), ("REAL1", "api"), ("TEST-A02", "sample"), ("REAL2", "api")):
            store.add(name, "POL1", {"files": []}, source=source)
            store.run("UPDATE claims SET evidence=? WHERE claim_id=?", f'{{"claim_id": "{name}"}}', name)
        seen = lambda name: [e["claim_id"] for e in store.earlier(store.claim(name))]
        self.assertEqual((seen("TEST-A02"), seen("REAL2")), (["TEST-A01"], ["REAL1"]))


if __name__ == "__main__":
    unittest.main()
