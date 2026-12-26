"""Mistakes that the fourth blind test found. All names and amounts are invented."""
import tempfile
import unittest
from datetime import date
from decimal import Decimal

from starr.fraud import flags
from starr.pages import Line, rooms_in_text
from starr.rules import line_group
from starr.rules import calculate
from starr.store import Store
from tests.test_fraud import claim, run
from tests.test_pages import read
from tests.test_pipeline import SUMMARY, PipelineCase, bill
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
        self.assertEqual(len(rooms_in_text(self.TEXT.replace(" + ", ", "), self.lines())), 2)  # a comma between the rooms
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


class ItemNames(unittest.TestCase):
    def test_words_from_the_fifth_test(self):
        for label, group in {"Sedation charges": "reduced_with_room", "Oncologist fees": "reduced_with_room", "Radiologist reporting": "paid_in_full",
                             "Endoscopy suite charges": "procedure", "Suite room": "room", "Ambulance": None}.items():
            self.assertEqual(line_group(label), group, label)


PHARMACY = """CITY PHARMACY
PHARMACY BILL
Bill No: P/77
Bill Date: {day}
Patient: Meera Kulshreshtha
Particulars  Amount
Tablets and injections  4,200.00
Saline  800.00
TOTAL  {total}"""


class TwoBills(PipelineCase):
    def both(self, main, day="2026-10-11", total="5,000.00", name="A1"):
        return self.run_claim({"bill_p1": main, "drugs_p1": PHARMACY.format(day=day, total=total), "sum_p1": SUMMARY}, claim_id=name)

    def test_a_pharmacy_bill_is_added_when_the_main_bill_has_no_medicines(self):
        without = bill(total="18,210.00").replace("Pharmacy  5,130.00\n", "")
        r = self.both(without)
        self.assertEqual((r["decision"], r["payable_amount"], r["fields"]["total_billed"], r["fraud_flags"]), ("approve", 23210, 23210, []))
        self.assertTrue(any("two different bills" in s["message"] for s in r["signals"]))  # the officer still sees it

    def test_medicines_bought_before_the_stay_are_no_fraud(self):
        early = PHARMACY.replace("Patient:", "Admission Date: 2026-10-10\nPatient:")
        r = self.run_claim({"bill_p1": bill("C/5"), "drugs_p1": early.format(day="2026-10-05", total="5,000.00"), "sum_p1": SUMMARY}, claim_id="E1")
        self.assertEqual((r["decision"], r["fraud_flags"]), ("query", []))
        self.assertTrue(any("is before admission" in s["message"] for s in r["signals"]))

    def test_otherwise_an_officer_decides(self):
        without = bill("C/2", total="18,210.00").replace("Pharmacy  5,130.00\n", "")
        for n, (main, more) in enumerate(((bill("C/9"), {}), (without, {"day": "2026-11-20"}), (without.replace("C/2", "C/3"), {"total": "6,000.00"}))):
            r = self.both(main, name=f"B{n}", **more)
            self.assertEqual(r["decision"], "query", more)


if __name__ == "__main__":
    unittest.main()
