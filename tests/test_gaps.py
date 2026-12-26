"""Planted problems that an earlier version missed, and honest claims that it stopped by mistake. The text is made up."""
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal

from starr.fraud import compare_name, flags, SETTINGS
from tests.test_fraud import claim, run
from tests.test_pages import read
from tests.test_pipeline import SUMMARY, PipelineCase, bill

HEAD = "CITY HOSPITAL\nFINAL BILL\nBill No: 7\nParticulars  Amount\n"


def levels(c, earlier=()):
    return sorted(s.level for s in run(c, earlier))


class BillTotal(unittest.TestCase):
    def page(self, rows):
        return read(HEAD + rows).page

    def test_a_grand_total_after_the_total_counts(self):
        p = self.page("Room rent  12,000.00\nPharmacy  45,250.00\nTotal  57,250.00\nGrand Total  97,250.00")
        self.assertEqual((p.printed_total, len(p.lines)), (97250, 2))

    def test_lines_between_the_total_and_the_net_amount(self):
        for word in ("Discount", "Less: concession"):
            p = self.page(f"Pharmacy  57,250.00\nTotal  57,250.00\n{word}  2,000.00\nNet Amount  55,250.00")
            self.assertEqual((p.printed_total, p.lines[-1][1]), (55250, -2000), word)

    def test_money_already_paid_is_not_a_bill_line(self):
        p = self.page("Pharmacy  57,250.00\nTotal  57,250.00\nAdvance paid  10,000.00\nNet payable  47,250.00")
        self.assertEqual((p.printed_total, len(p.lines)), (57250, 1))
        p = self.page("Pharmacy  57,250.00\nGrand Total  57,250.00\nTotal paid by insurer  50,000.00")
        self.assertEqual(p.printed_total, 57250)

    def test_an_operation_with_total_in_its_name_is_a_line(self):
        p = self.page("Total knee replacement  1,80,000.00\nTotal abdominal hysterectomy  50,000.00\nTotal  2,30,000.00")
        self.assertEqual((p.printed_total, [a for _, a in p.lines]), (230000, [180000, 50000]))

    def test_room_line_with_a_wrong_product(self):
        p = self.page("Room rent  5,000.00  6  50,000.00\nTotal  50,000.00")
        self.assertEqual((p.room_rate, p.room_days), (5000, 6))

    def test_a_row_number_is_not_a_number_of_days(self):
        p = self.page("1  Room rent  4,500.00  18,000.00\nTotal  18,000.00")
        self.assertEqual((p.room_rate, p.room_days), (None, None))


class Dates(unittest.TestCase):
    def test_a_day_that_does_not_exist(self):
        r = read("CITY HOSPITAL\nDISCHARGE SUMMARY\nDate of admission: 31/02/2026\nDate of discharge: 05/03/2026").page
        self.assertEqual((r.admission, r.bad_dates), (None, {"admission": "31/02/2026"}))
        c = claim()
        c.pages[1].admission, c.pages[1].bad_dates = None, {"admission": "31/02/2026"}
        self.assertEqual(flags(run(c)), ["impossible_dates"])

    def test_a_date_that_we_probably_read_wrongly_is_a_note(self):
        for page, text in ((3, "2026-17-28"), (3, "31/02/2026"), (0, "2026-17-12")):  # CLM015: a handwritten 11 was read as 17 twice
            c = claim()
            c.pages[page].page_date, c.pages[page].bad_dates = None, {"page_date": text}
            self.assertEqual(levels(c), ["amber"], text)

    def test_dates_on_two_pages_in_the_wrong_order(self):
        c = claim()
        c.pages[0].discharge = c.pages[1].admission = None
        c.pages[0].admission, c.pages[1].discharge = date(2026, 11, 10), date(2026, 11, 5)
        self.assertEqual(flags(run(c)), ["impossible_dates"])

    def test_a_bill_from_before_the_admission(self):
        c = claim()
        c.pages[0].page_date = date(2026, 10, 1)
        self.assertEqual(flags(run(c)), ["impossible_dates"])

    def test_first_and_last_day_both_counted_is_a_note(self):
        c = claim()
        c.pages[0].room_days, c.pages[0].room_rate = 3, Decimal(4000)
        self.assertEqual(levels(c), ["amber"])

    def test_only_more_room_days_than_the_stay_are_suspicious(self):
        for days, expected in ((1, []), (2, []), (3, []), (4, ["impossible_dates"]), (9, ["impossible_dates"])):  # the stay is two nights
            c = claim()
            c.pages[0].room_days, c.pages[0].room_rate = days, Decimal(12000) / days
            self.assertEqual(flags(run(c)), expected, days)

    def test_two_kinds_of_room_are_a_note(self):
        c = claim()
        c.pages[0].lines[0:1] = [("Room rent", Decimal(6000)), ("ICU charges", Decimal(6000))]
        c.pages[0].room_days = 1
        self.assertEqual(flags(run(c)), [])

    def test_age_in_months(self):
        page = lambda age: read(f"CITY HOSPITAL\nDISCHARGE SUMMARY\nName: A B\nAge / Sex: {age}").page.age
        self.assertEqual([page(x) for x in ("8 months / F", "20 days / M", "1 year 8 months / F", "41 M", "8 Y / M")], [0, 0, 1, 41, 8])


class Duplicates(unittest.TestCase):
    def later(self):
        c = claim("B2")
        c.member.policy, c.pages[0].policy, c.pages[2].policy = "POL9", "POL9", "POL9"
        c.pages[0].bill_no = "GRE/2"
        return c

    def test_two_changed_amounts_give_a_note(self):
        c = self.later()
        c.pages[0].lines[3:] = [("Pharmacy", Decimal(5000)), ("Diagnostics", Decimal(2340))]
        self.assertEqual(levels(c, [claim()]), ["amber"])

    def test_a_short_bill_of_the_same_person_and_days(self):
        old, new = claim(), self.later()
        for c in (old, new):
            c.pages[0].lines = [("Room rent", Decimal(12000)), ("Pharmacy", Decimal(11340))]
        self.assertEqual(flags(run(new, [old])), ["duplicate_bill"])
        for p in new.pages:
            p.patient = "Sunita Rao"
        new.member.name = "Sunita Rao"
        self.assertEqual(flags(run(new, [old])), [])  # two people with the same package

    def test_same_number_and_amounts_with_a_badly_read_hospital(self):
        c = self.later()
        c.pages[0].bill_no = "GRE/1"
        for p in c.pages:
            p.hospital = "Grn Vly" if p.hospital else None
        self.assertEqual(flags(run(c, [claim()])), ["duplicate_bill"])

    def test_the_same_single_day_twice(self):
        old, new = claim(), claim("B2")
        for c in (old, new):
            for p in c.pages[:2]:
                p.discharge = p.admission
            c.pages[0].room_days, c.pages[0].page_date = None, None
        new.pages[0].bill_no = "GRE/2"
        new.pages[0].lines, new.pages[0].printed_total = [("Pharmacy", Decimal(777))], Decimal(777)
        self.assertEqual(flags(run(new, [old])), ["duplicate_bill"])

    def test_two_bills_without_a_number(self):
        c = claim()
        c.pages[0].bill_no = None
        other = deepcopy(c.pages[0])
        other.file, other.lines, other.printed_total, other.room_rate = "bill2", [("Pharmacy", Decimal(900))], Decimal(900), None
        c.pages.append(other)
        self.assertEqual(levels(c), ["amber"])
        other.lines = c.pages[0].lines[:-1] + [("Diagnostics", Decimal(9210))]
        other.printed_total = Decimal(30340)
        self.assertEqual(flags(run(c)), ["total_mismatch"])  # an altered copy


class People(unittest.TestCase):
    def test_short_first_names(self):
        for seen, right, level in (("Raju Chandrasekhar", "Ravi Chandrasekhar", "red"), ("Rami Chandrasekhar", "Ravi Chandrasekhar", "amber"), ("Ram Chandrasekhar", "Rao Chandrasekhar", "amber")):
            self.assertEqual(compare_name(seen, right, SETTINGS), level, seen)

    def test_ages_are_compared_when_the_date_of_birth_is_not_known(self):
        c = claim()
        c.member.date_of_birth, c.pages[2].date_of_birth = None, None
        self.assertEqual(run(c), [])
        c.pages[0].age = 51
        c.pages[1].age = 37
        self.assertEqual(flags(run(c)), ["name_age_mismatch"])


class WholeClaim(PipelineCase):
    def test_a_total_that_cannot_be_read_is_a_query(self):
        text = "\n".join(bill().split("\n")[:-1])
        r = self.run_claim({"bill_p1": text, "sum_p1": SUMMARY})
        self.assertEqual((r["decision"], r["fraud_flags"]), ("query", []))
        r = self.run_claim({"bill_p1": [text.replace("C/1", "C/2"), bill("C/2")], "sum_p1": SUMMARY}, claim_id="A2")
        self.assertNotIn("total", " ".join(r["notes"]))  # the second reading found it

    def test_an_impossible_date_is_confirmed_by_a_second_reading(self):
        wrong = SUMMARY.replace("2026-10-10", "2026-10-32")
        r = self.run_claim({"bill_p1": bill(), "sum_p1": wrong})
        self.assertEqual(r["fraud_flags"], ["impossible_dates"])

    def test_a_reading_error_in_a_date_is_not_fraud(self):
        r = self.run_claim({"bill_p1": bill(), "sum_p1": [SUMMARY.replace("2026-10-10", "2026-10-32"), SUMMARY]})
        self.assertEqual((r["decision"], r["fraud_flags"]), ("approve", []))

    def test_two_different_bills_without_a_number_are_not_paid_silently(self):
        a = bill().replace("Bill No: C/1\n", "")
        b = a.replace("5,130.00", "9,999.00").replace("2,210.00", "3,333.00").replace("1,600.00", "1,111.00").replace("23,340.00", "28,843.00")
        r = self.run_claim({"bill_p1": a, "two_p1": b, "sum_p1": SUMMARY})
        self.assertEqual((r["decision"], r["fraud_flags"]), ("query", []))


if __name__ == "__main__":
    unittest.main()
