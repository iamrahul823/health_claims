"""The usual questions, answered by our own code, and the two notes about policy conditions."""
import unittest
from datetime import date

from starr import assistant, fraud
from starr.pipeline import policy_notes
from starr.quick_answers import answer, understand

LABELS = ["Room rent", "Nursing charges", "Gloves", "OT charges", "Pharmacy"]
RESULT = {"decision": "partial", "payable_amount": 41750, "reason": "Hospital stay.", "policy": {"plan": "SENIOR", "name": "A B", "date_of_birth": "1950-01-01", "sum_insured": 500000, "policy_start": "2020-01-01"},
          "fields": {"patient_name": "A B", "admission_date": "2026-11-04", "discharge_date": "2026-11-08", "diagnosis": "Dengue fever", "total_billed": 60000},
          "lines": [{"label": "Room rent", "billed": "32000", "payable": "20000", "reason": "Room limit is ₹5,000 a day, charged ₹8,000", "clause": "4.1"},
                    {"label": "Gloves", "billed": "500", "payable": "0", "reason": "Non-payable item", "clause": "5.1"},
                    {"label": "Pharmacy", "billed": "27500", "payable": "27500", "reason": "Payable in full", "clause": "2.1"}],
          "steps": [{"reason": "Co-pay 20%", "clause": "6.1", "deducted": "5750"}], "signals": [], "notes": [], "missing": [{"kind": "lab", "sure": False}],
          "pages": [{"file": "d", "kind": "discharge", "fields": {"patient": "A B", "diagnosis": "Dengue fever", "procedure": None}, "boxes": {}, "lines": []},
                    {"file": "p", "kind": "prescription", "fields": {"patient": "A B", "note": "Tab Paracetamol 650"}, "boxes": {}, "lines": []}]}
CLAUSES = {"4.1": "Room rent limit.", "5.1": "Non-payable items.", "6.1": "A co-payment of 20% applies.", "7.1": "Submit the final bill."}


def ask(question, **changes):
    result = RESULT | changes
    return answer(question, result, assistant.sources(result, CLAUSES, {}, question))


class Understanding(unittest.TestCase):
    def test_usual_questions_in_both_languages(self):
        for question, subject, items in (("Why was the nursing charge cut?", "cut", ["Nursing charges"]), ("Why was the room rent not paid?", "cut", ["Room rent"]), ("How much is payable?", "payable", []),
                                         ("What was deducted and why?", "cut", []), ("कितनी राशि काटी गई और क्यों?", "cut", []), ("नर्सिंग का पैसा क्यों काटा गया?", "cut", ["Nursing charges"]),
                                         ("कौन से कागज़ नहीं हैं?", None, None), ("कौन से दस्तावेज़ बाकी हैं?", "missing", []), ("Which documents are missing?", "missing", []), ("मरीज़ को क्या बीमारी है?", "diagnosis", []),
                                         ("Is there a problem with this claim?", "problem", []), ("Which medicines were prescribed?", "medicines", []), ("When was the patient admitted?", "stay", []), ("Was a co-pay taken?", "copay", [])):
            found = understand(question, LABELS)
            self.assertEqual(found and found[:2], subject and (subject, items), question)

    def test_anything_else_goes_to_the_ai(self):
        for question in ("Which items were not cut?", "Why was the room rent not cut?", "Is the diagnosis correct?", "Is dialysis covered?", "Which medicines were cut?", "What is the date of the prescription?",
                         "Do the medicines fit the diagnosis?", "Who is the doctor?", "How much would be payable without the co-pay limit?", "Is the treatment covered?", "क्या यह इलाज सही है?", "hello", "???"):
            self.assertIsNone(understand(question, LABELS), question)


class Answers(unittest.TestCase):
    def test_a_cut_item(self):
        a = ask("Why was the room rent cut?")
        self.assertIn("₹20,000 of ₹32,000 is payable, so ₹12,000 was cut", a["answer"])
        self.assertIn("C4.1", [s["id"] for s in a["sources"]])
        self.assertIn("₹12,000 की कटौती", ask("कमरे का किराया क्यों काटा गया?")["answer"])

    def test_an_item_that_was_not_cut_is_not_explained_as_cut(self):
        self.assertIn("Pharmacy was not cut", ask("Why was the pharmacy cut?")["answer"])

    def test_all_cuts_add_up(self):
        a = ask("What was cut?")["answer"]
        for part in ("₹18,250 of ₹60,000", "₹12,000", "₹500", "₹5,750"):
            self.assertIn(part, a)

    def test_the_button_beside_a_deduction_on_the_whole_claim(self):
        a = ask('Explain why clause 6.1 changes "Co-pay 20%" in this claim.')
        self.assertIn("₹5,750", a["answer"])
        self.assertIn("No co-pay", ask("Was a co-pay taken?", steps=[])["answer"])

    def test_missing_warning_and_decision(self):
        self.assertIn("reports of the tests", ask("Which documents are missing?")["answer"])
        self.assertIn("No paper is missing", ask("Which documents are missing?", missing=[])["answer"])
        red = [{"level": "red", "flag": "total_mismatch", "message": "The items add up to ₹1, but the bill says ₹2", "files": []}]
        a = ask("Is there a problem with this claim?", signals=red, decision="query")
        self.assertTrue(a["answer"].startswith("Yes, 1 warning"))
        self.assertIn("officer must check", a["answer"])
        self.assertIn("found no problem", ask("Is there a problem with this claim?")["answer"])
        self.assertIn("officer decides", ask("Should I approve this claim?")["answer"])

    def test_the_other_subjects(self):
        self.assertIn("Dengue fever", ask("What is the diagnosis and the treatment?")["answer"])
        self.assertIn("4 nights", ask("When was the patient admitted?")["answer"])
        self.assertIn("4 नवंबर 2026", ask("मरीज़ कब भर्ती हुआ?")["answer"])
        self.assertIn("words of clause 4.1", ask("What does clause 4.1 say?")["answer"])

    def test_medicines_are_the_lines_of_the_prescription(self):
        words = {"p": [{"text": t, "box": [[0, y], [90, y], [90, y + 8], [0, y + 8]]} for y, t in ((0, "Dr. K. Rao"), (20, "Rx Tab Paracetamol 650 1-0-1"), (40, "Rx Moxifloxacin eye drops"), (60, "Table 4"))]}
        a = answer("Which medicines were prescribed?", RESULT, assistant.sources(RESULT, CLAUSES, words, ""))
        self.assertEqual(a["answer"].split("\n")[1:], ["Rx Tab Paracetamol 650 1-0-1", "Rx Moxifloxacin eye drops"])

    def test_nothing_calculated_means_no_answer_about_money(self):
        for question in ("How much is payable?", "What was cut?", "Was a co-pay taken?"):
            self.assertIsNone(ask(question, policy=None), question)


class Conditions(unittest.TestCase):
    def test_papers_after_30_days(self):
        row = {"source": "upload", "received_at": "2026-12-08T20:00:00+00:00"}  # 9 December in India
        self.assertEqual(policy_notes(row, {}, date(2026, 11, 9)), [])       # day 30
        self.assertIn("31 days", policy_notes(row, {}, date(2026, 11, 8))[0])
        self.assertEqual(policy_notes(row | {"source": "api"}, {}, date(2026, 1, 1)), [])
        self.assertEqual(policy_notes(row, {}, None), [])

    def test_treatment_outside_india(self):
        see = fraud.outside_india
        self.assertEqual(see("bill", ["City Hospital, Dubai"]), "Dubai")
        self.assertEqual(see("bill", ["City Hospital", "Room rent  AED 900"]), "AED")
        self.assertEqual(see("bill", ["City Hospital", "Total $1,200.50"]), "$")
        for kind, rows in (("bill", ["Sunrise Hospital, Pune", "Room rent Rs. 4,000", "INR 5000"]), ("bill", ["x"] * 8 + ["Implant, made in USA"]), ("bill", ["Indiana Hospital, Mangalore"]),
                           ("discharge", ["x"] * 9 + ["Came back from Nepal last week"]), ("lab", ["Kit: Singapore"])):
            self.assertIsNone(see(kind, rows), rows)
        self.assertIn("clause 5.2", policy_notes({"source": "api"}, {"abroad": {"bill_p1": "AED"}}, None)[0])


if __name__ == "__main__":
    unittest.main()
