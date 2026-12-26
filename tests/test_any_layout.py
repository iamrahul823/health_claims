"""Bills in shapes that the sample pack does not have. All names and amounts are invented."""
import unittest
from decimal import Decimal

from starr import pages
from starr.rules import line_group


def page(*rows, x=(60, 420, 640, 860, 1000)):
    """Each row is a list of texts (None = empty place), one below the other."""
    words = []
    for n, row in enumerate(rows):
        for k, text in enumerate(row):
            if text:
                left, top = x[k], 60 + 50 * n
                right = left + 11 * len(text)
                words.append({"text": text, "score": 0.99, "box": [[left, top], [right, top], [right, top + 28], [left, top + 28]]})
    return pages.read_page("a", words)


def amounts(read):
    return [int(l.amount) for l in read.lines]


class Shapes(unittest.TestCase):
    def test_no_heading_and_other_names(self):
        r = page(["Blue Lotus Hospital"], ["Bed charges - twin sharing", None, "3 x 4,500", "13,500"], ["Sister's charges", None, None, "2,400"], ["Drugs", None, None, "8,640"], ["Grand Total", None, None, "24,540"])
        self.assertEqual((r.page.kind, amounts(r), r.page.printed_total), ("bill", [13500, 2400, 8640], 24540))
        self.assertEqual((r.page.room_rate, r.page.room_days), (4500, 3))

    def test_amount_first(self):
        r = page(["Rupees", "On account of"], ["14,000.00", "Ward bed, 5 days at 2,800"], ["2,500.00", "Nursing"], ["17,460.00", "Medicines"], ["33,960.00", "Amount due"])
        self.assertEqual(amounts(r), [14000, 2500, 17460])

    def test_two_tables_side_by_side_with_section_totals(self):
        r = page(["Ward", "Amt.", "Operation", "Amt."], ["Bed charges", "8,400", "Surgeon", "28,000"], ["Nursing", "1,600", "Theatre", "12,500"], ["Medicines", "7,430", "Total B", "40,500"], ["Total A", "17,430"], ["Total A + B", "57,930"])
        self.assertEqual((sorted(amounts(r)), r.page.printed_total), ([1600, 7430, 8400, 12500, 28000], 57930))

    def test_rupees_and_paise(self):
        r = page(["Head", None, "Rs.", "Ps."], ["Room rent", None, "15,000", "00"], ["Nursing", None, "2,700", "00"], ["Medicines", None, "6,380", "50"], ["TOTAL", None, "24,080", "50"])
        self.assertEqual([l.amount for l in r.lines], [Decimal("15000"), Decimal("2700"), Decimal("6380.5")])

    def test_struck_out_and_written_again(self):
        r = page(["Room rent", None, None, "7000"], ["Nursing", None, None, "1400"], ["Lab tests", None, None, "3980 2980 VKR"], ["Total", None, None, "12380 11380VKR"])
        self.assertEqual((amounts(r), r.page.printed_total), ([7000, 1400, 2980], 11380))

    def test_a_letter(self):
        r = page(["Our charges are: cabin rent for 3 days at Rs. 3,800/- per day Rs. 11,400/-; nursing Rs. 1,350/-;"], ["medicines Rs. 8,725/-. The whole bill comes to Rs. 21,475/-."])
        self.assertEqual((r.page.kind, amounts(r), r.page.room_rate), ("bill", [11400, 1350, 8725], 3800))

    def test_deposit_after_the_total(self):
        r = page(["Room rent", None, None, "9,000"], ["Nursing", None, None, "3,200"], ["Medicines", None, None, "4,000"], ["TOTAL BILL", None, None, "16,200"], ["Deposit received", None, None, "10,000"], ["NET PAYABLE", None, None, "6,200"])
        self.assertEqual(r.page.printed_total, 16200)


    def test_a_ledger_with_a_running_balance_over_two_pages(self):
        first = page(["Date", "Particulars", "Voucher", "Charge", "Balance"], ["06/10/2026", "ICU bed charges (rate 9,000 per day)", "41249", "9,000", "9,000"], ["07/10/2026", "Room rent (rate 4,500 per day)", "41252", "4,500", "13,500"],
                     ["08/10/2026", "Room rent (rate 4,500 per day)", "41255", "4,500", "18,000"], ["08/10/2026", "Nursing charges", "41258", "2,400", "20,400"], [None, "Carried forward to page 2", None, None, "20,400"], x=(60, 200, 660, 860, 1000))
        second = page(["Date", "Particulars", "Voucher", "Charge", "Balance"], [None, "Brought forward from page 1", None, None, "20,400"], ["08/10/2026", "Medicines", "41261", "6,300", "26,700"], ["08/10/2026", "Laboratory tests", "41264", "1,150", "27,850"],
                      ["08/10/2026", "Telephone charges", "41267", "210", "28,060"], ["TOTAL BILL", None, None, None, "28,060"], x=(60, 200, 660, 860, 1000))
        second.page.file = "b"
        whole = pages.join_bills([(second, []), (first, [])])
        bill = next(r for r in whole if r.page.kind == "bill")
        self.assertEqual((amounts(bill), bill.page.printed_total), ([9000, 4500, 4500, 2400, 6300, 1150, 210], 28060))
        self.assertEqual([(int(rate), days) for _, rate, days in bill.rooms], [(9000, 1), (4500, 1), (4500, 1)])

    def test_a_page_total_and_the_bill_goes_on(self):
        r = page(["Service", None, "Rate", "Amount"], ["Room rent", "9 days", "2,900", "26,100"], ["Nursing charges", "1", "9,900", "9,900"], ["Pharmacy", "1", "46,870", "46,870"], [None, None, None, "Page total Rs 82,870"])
        self.assertEqual((amounts(r), r.page.printed_total, r.page.room_days), ([26100, 9900, 46870], None, 9))

    def test_rate_and_amount_a_little_lower_than_the_name(self):
        r = page(["Room rent - deluxe", "5"], [None, None, "14,000", "70,000"], ["Nursing care charges", "1"], [None, None, "9,000", "9,000"], ["Medicines", "1"], [None, None, "24,380", "24,380"], ["TOTAL BILL AMOUNT", None, None, "1,03,380"])
        self.assertEqual((amounts(r), r.page.printed_total), ([70000, 9000, 24380], 103380))


class NoHiding(unittest.TestCase):
    def test_a_changed_total_is_still_seen(self):
        r = page(["Bed charges", None, None, "13,500"], ["Nursing care", None, None, "2,400"], ["Medicines", None, None, "18,640"], ["Grand Total", None, None, "24,540"])
        self.assertEqual((sum(amounts(r)), r.page.printed_total, r.page.sure_lines), (34540, 24540, True))

    def test_a_second_higher_total_is_not_ignored(self):
        """The items add up to the first total, but nothing explains the last one."""
        r = page(["Room rent", None, None, "9,000"], ["Nursing", None, None, "3,200"], ["Medicines", None, None, "4,000"], ["Total", None, None, "16,200"], ["Net payable", None, None, "26,200"])
        self.assertEqual(r.page.printed_total, 26200)

    def test_zeros_prove_nothing(self):
        r = page(["Room rent", None, None, "0.00"], ["Nursing", None, None, "0.00"], ["Medicines", None, None, "0.00"], ["Total", None, None, "0.00"])
        self.assertFalse(r.page.printed_total and r.lines)


class Fields(unittest.TestCase):
    def test_headings_above_the_values(self):
        r = page(["DISCHARGE NOTE"], ["Patient", "Age / sex"], ["Venkat Iyer", "54 / Male"], ["Date in", "Date out"], ["15.02.2027", "19.02.2027"], ["Illness", "What was done"], ["Cellulitis of left leg", "IV antibiotics"])
        self.assertEqual((r.page.patient, r.page.age, str(r.page.admission), str(r.page.discharge), r.diagnosis), ("Venkat Iyer", 54, "2027-02-15", "2027-02-19", "Cellulitis of left leg"))

    def test_a_letter_with_dates_over_two_lines(self):
        r = page(["DISCHARGE NOTE"], ["Mr. Naveen Iyer (55 years, male), IP 0871, was admitted"], ["under Dr. Lokesh Bishnoi on 30/05/2026 and discharged on"], ["01/06/2026."], ["Final diagnosis: Right inguinal hernia"])
        self.assertEqual((r.page.patient, str(r.page.admission), str(r.page.discharge)), ("Naveen Iyer", "2026-05-30", "2026-06-01"))

    def test_roman_month(self):
        self.assertEqual((pages.date_parts("13-V11-26"), pages.date_parts("11/X/2026"), pages.date_parts("11/11/2026")), ((2026, 7, 13), (2026, 10, 11), (2026, 11, 11)))

    def test_an_inpatient_number_is_not_a_policy_number(self):
        self.assertIsNone(page(["Discharge Summary"], ["IP402230", "Geeta Menon"]).page.policy)


class Names(unittest.TestCase):
    def test_words_that_hospitals_use(self):
        for label, group in {"Drugs and IV fluids": "paid_in_full", "Theatre consumables": "paid_in_full", "Physician visits": "reduced_with_room", "O.T. rent": "reduced_with_room", "Cabin rent": "room",
                             "Diet for attendant": "not_payable", "Exam gloves (1 box)": "not_payable", "Other charges": None, "Miscellaneous": None, "Package charges": None, "Non-consumables": None}.items():
            self.assertEqual(line_group(label), group, label)


class TwoPageBill(unittest.TestCase):
    ITEMS = [("Special room", "26,000.00"), ("Nursing service", "3,600.00"), ("Consultant rounds", "4,800.00"), ("Medicines", "18,940.00")]

    def total_of(self, name):
        return page(["Matruchhaya Hospital"], ["Bill No: MWH/33"], ["Particulars", "Amount"], *self.ITEMS, (name, "53,340.00")).page.printed_total

    def test_an_unreadable_total_is_found_but_carried_forward_is_not_a_total(self):
        self.assertEqual(self.total_of("Tctl"), 53340)
        self.assertIsNone(self.total_of("Carried forward ..."))


class WrittenByHand(unittest.TestCase):
    """Mistakes that the reader made on real handwriting (NIST Special Database 19)."""

    def test_a_one_that_looks_like_a_slash(self):
        from starr.pages import clean
        for read, meant in (("Admitted on /5/6/2026", "Admitted on 15/6/2026"), ("/2/1//2026", "12/11/2026"), ("Age 3/", "Age 31"), ("STH240148o", "STH2401480")):
            self.assertEqual(clean(read), meant)

    def test_times_is_not_lost(self):
        from starr.pages import clean, read_amount
        self.assertEqual(clean("150 × 5"), "150 x 5")  # it was read as 1,505
        self.assertIsNone(read_amount(clean("150 × 5")))

    def test_two_possible_dates_stay_as_they_are(self):
        from starr.pages import clean
        for text in ("1//1/2026", "18/8/2026", "BP 130/80", "1/2/3/4", "SK/2026/11/7"):
            self.assertEqual(clean(text), text)


if __name__ == "__main__":
    unittest.main()
