"""Pages in layouts that are not in the claims pack. The text is made up."""
import unittest
from datetime import date
from decimal import Decimal

from starr.pages import BOTH_LANGUAGES, join_bills, read_amount, read_date, read_page, with_spaces


def words(text):
    """Make OCR boxes from plain text. Two or more spaces start a new box."""
    out = []
    for n, row in enumerate(text.strip("\n").split("\n")):
        start = 0
        for part in row.split("  "):
            if part.strip():
                x = (start + len(part) - len(part.lstrip())) * 10
                w = len(part.strip()) * 10
                out.append({"text": part.strip(), "score": 0.99, "box": [[x, n * 40], [x + w, n * 40], [x + w, n * 40 + 24], [x, n * 40 + 24]]})
            start += len(part) + 2
    return out


def read(text, file="a_p1"):
    return read_page(file, words(text))


TWO_COLUMNS = """
SUNRISE MULTISPECIALITY HOSPITAL
12 Lake Road, Pune   Phone: 020 5550100
IN-PATIENT BILL
Patient Name: Mr. Kabir Anand   Invoice No.: SMH-0091/26
Age/Gender: 41 Y / Male   Invoice Date: 14-Nov-2026
Policy No.: STH9990001   Consultant Name: Dr. V. Shah
Date of Admission: 10/11/2026   Date of Discharge: 14/11/2026
Ward: Semi-private
S.No   Description   Qty   Rate   Amount (Rs.)
1   Room rent   4   4,500.00   18,000.00
2   Nursing charges   4   800.00   3,200.00
3   Pharmacy   1   6,410.50   6,410.50
Sub Total   27,610.50
Discount   (610.50)
Grand Total   27,000.00
Amount in words: Rupees twenty seven thousand only
"""

LABEL_ABOVE = """
CITY CARE NURSING HOME
DISCHARGE CARD
Patient Name        Age / Sex        IPD No
Leela Fernandes        67 / F        8812
DOA               DOD
03.10.2026        07.10.2026
Final Diagnosis
Acute appendicitis (K35.8)
Operation Performed: Laparoscopic appendectomy
"""


class Values(unittest.TestCase):
    def test_dates(self):
        for text in ("2026-11-05", "05/11/2026", "5-11-26", "05.11.2026 10:30 AM", "5 Nov 2026", "05-NOV-2026", "5th November, 2026", "Nov 5, 2026", "2O26-11-O5"):
            self.assertEqual(read_date(text), date(2026, 11, 5), text)
        for text in ("2026-71-05", "31/02/2026", "IP402230", "", None):
            self.assertIsNone(read_date(text), text)

    def test_amounts(self):
        for text, value in (("Rs 30,000.00", 30000), ("1,200,00", 1200), ("1,23,456", 123456), ("4500/-", 4500), ("(610.50)", "-610.5"), ("Rs. -250", -250)):
            self.assertEqual(read_amount(text), Decimal(str(value)), text)
        for text in ("Single room", "14.0g/dL", "2026-11-05", "", "12 days"):
            self.assertIsNone(read_amount(text), text)


    def test_joined_item_names(self):
        self.assertEqual(with_spaces("OTcharges"), "OT charges")
        self.assertEqual(with_spaces("Doctorvisit charges"), "Doctor visit charges")
        self.assertEqual(with_spaces("Robotic surgery kit"), "Robotic surgery kit")  # not a known name: unchanged


class Layouts(unittest.TestCase):
    def test_two_columns_with_quantity_and_discount(self):
        r = read(TWO_COLUMNS)
        p = r.page
        self.assertEqual((p.kind, p.hospital, p.patient, p.age, p.sex), ("bill", "SUNRISE MULTISPECIALITY HOSPITAL", "Mr. Kabir Anand", 41, "M"))
        self.assertEqual((p.bill_no, p.page_date, p.policy), ("SMH-0091/26", date(2026, 11, 14), "STH9990001"))
        self.assertEqual((p.admission, p.discharge, p.room_rate, p.room_days), (date(2026, 11, 10), date(2026, 11, 14), 4500, 4))
        self.assertEqual(p.lines, [("Room rent", 18000), ("Nursing charges", 3200), ("Pharmacy", Decimal("6410.50")), ("Discount", Decimal("-610.50"))])
        self.assertEqual(p.printed_total, 27000)

    def test_values_below_the_labels(self):
        r = read(LABEL_ABOVE)
        p = r.page
        self.assertEqual((p.kind, p.patient, p.age, p.sex), ("discharge", "Leela Fernandes", 67, "F"))
        self.assertEqual((p.admission, p.discharge), (date(2026, 10, 3), date(2026, 10, 7)))
        self.assertEqual((r.diagnosis, r.icd, r.procedure), ("Acute appendicitis", "K358", "Laparoscopic appendectomy"))

    def test_a_label_in_two_languages_when_the_hindi_word_was_not_read(self):
        self.assertEqual(BOTH_LANGUAGES.fullmatch("I (Diagnosis)")[1], "Diagnosis")
        self.assertIsNone(BOTH_LANGUAGES.fullmatch("DOB / Age"))  # a birth date is not an age
        self.assertIsNone(BOTH_LANGUAGES.fullmatch("Dr (Patient)"))

    def test_the_doctor_is_not_the_patient(self):
        p = read("CITY HOSPITAL\nFINAL BILL\nDoctor Name: Dr. A. Rao\nHospital Name: City Hospital\nName: Leela Fernandes").page
        self.assertEqual(p.patient, "Leela Fernandes")

    def test_other_pages(self):
        self.assertEqual(read("Dr. P. Sinha MBBS\nCity Clinic\nName: A B\nTab Paracetamol 500").page.kind, "prescription")
        self.assertEqual(read("Starr Health Insurance\nMember: A B\nSum insured: Rs 5,00,000").page.kind, "id")
        self.assertEqual(read("City Pathology\nHaemoglobin  14.0 g/dL").page.kind, "lab")
        self.assertEqual(read("Parking ticket").page.kind, "other")
        self.assertEqual(read("").page.kind, "other")

    def test_every_value_has_a_place_on_the_page(self):
        r = read(TWO_COLUMNS)
        for name in ("patient", "admission", "discharge", "policy", "bill_no", "page_date", "printed_total", "age", "sex", "hospital"):
            self.assertEqual(len(r.boxes[name]), 4, name)
        self.assertTrue(all(len(l.box) == 4 for l in r.lines))


class LongBill(unittest.TestCase):
    ONE = "CITY HOSPITAL\nFINAL BILL\nBill No: 77\nParticulars  Amount\nRoom rent  12,000.00\nPharmacy  3,000.00\nCarried forward  15,000.00"

    def join(self, *pages):
        return join_bills([(read(t, f), words(t)) for f, t in pages])

    def test_second_page_without_a_heading(self):
        a, b = self.join(("scan_p1", self.ONE), ("scan_p2", "Brought forward  15,000.00\nDiagnostics  2,000.00\nTotal  17,000.00"))
        self.assertEqual([x for _, x in a.page.lines], [12000, 3000, 2000])
        self.assertEqual((a.page.printed_total, b.page.kind, a.lines[2].page), (17000, "bill_continued", "scan_p2"))

    def test_second_page_in_another_file_with_the_same_number(self):
        a, _ = self.join(("one_p1", self.ONE), ("two_p1", "CITY HOSPITAL\nBill No: 77\nParticulars  Amount\nDiagnostics  2,000.00\nTotal  17,000.00"))
        self.assertEqual((len(a.page.lines), a.page.printed_total), (3, 17000))

    def test_two_complete_copies_stay_apart(self):
        whole = self.ONE.replace("Carried forward", "Total")
        a, b = self.join(("one_p1", whole), ("two_p1", whole))
        self.assertEqual((a.page.kind, b.page.kind, len(a.page.lines)), ("bill", "bill", 2))


if __name__ == "__main__":
    unittest.main()
