"""Hindi pages and pages that are hard to read. Uses pretend models."""
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from starr.handwriting import Handwriting, cells_of, to_english, unsure, with_places
from starr.pages import read_page
from starr.pipeline import Pipeline, sound
from tests.test_pipeline import FakeCore, FakeReader, PipelineCase, blank_pdf

BILL = """सिटी केयर अस्पताल
अस्पताल का बिल
बिल नंबर: CC/2026/7782
मरीज का नाम: गीता मेनन
भर्ती की तारीख: १०/११/२०२६
छुट्टी की तारीख: 14/11/2026
विवरण राशि
कमरा किराया 18000
नर्सिंग शुल्क 3200
| दवाइयाँ | 6,350 |
कुल 27550"""


def seen(rows, score=0.65):
    return [{"text": "??", "score": score, "box": [[80, y], [600, y], [600, y + 30], [80, y + 30]]} for y in range(50, 50 + 60 * rows, 60)]


class Words(unittest.TestCase):
    def test_labels_names_and_digits(self):
        self.assertEqual(to_english("नाम: ललिता भट्ट"), "Name: Lalita Bhatt")
        self.assertEqual(to_english("दिनांक: ०७-१०-२०२६"), "Date: 07-10-2026")
        self.assertEqual(to_english("रोग: मोतियाबिंद"), "Diagnosis: Cataract")
        self.assertEqual(to_english("Bill No: 12"), "Bill No: 12")

    def test_the_same_name_in_other_letters(self):
        self.assertEqual(sound("Gita Menan"), sound("Geeta Menon"))
        self.assertEqual(sound("Lalita Bhatt"), sound("Lalitha Bhat"))
        self.assertNotEqual(sound("Rekha Rao"), sound("Rekha Bhatt"))

    def test_rows_of_a_table(self):
        self.assertEqual(cells_of("<table><tr><td>जाँच</td><td>4175</td></tr></table>"), [["जाँच", "4175"]])
        self.assertEqual(cells_of("उम्र: 52"), [["उम्र: 52"]])

    def test_a_whole_bill(self):
        for rows in (11, 9):  # the usual reader can miss rows
            with self.subTest(rows=rows):
                r = read_page("b", with_places(BILL, seen(rows)))
                self.assertEqual((r.page.kind, r.page.patient, r.page.bill_no), ("bill", "Gita Menan", "CC/2026/7782"))
                self.assertEqual([(l.label, int(l.amount)) for l in r.lines], [("Room rent", 18000), ("Nursing charges", 3200), ("Medicines", 6350)])
                self.assertEqual((str(r.page.admission), r.page.printed_total), ("2026-11-10", 27550))
                self.assertTrue(all(len(l.box) == 4 for l in r.lines))

    def test_when_to_ask(self):
        self.assertTrue(unsure(seen(4)))
        self.assertFalse(unsure(seen(4, 0.96)))


class Model:
    def __init__(self, text): self.text, self.ready = text, bool(text)
    def chat(self, *a, **k): return self.text
    def stop(self): pass


class CutOuts(unittest.TestCase):
    """The Hindi reader gets small sheets of boxes. A line must never land in the box of another line."""

    def read(self, answers, texts, sure=()):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        image = Path(folder.name) / "p.png"
        Image.new("RGB", (400, 400), "white").save(image)
        seen = [{"text": t, "score": 0.5, "box": [[10, 40 * n], [200, 40 * n], [200, 40 * n + 20], [10, 40 * n + 20]]} for n, t in enumerate(texts)]
        doubtful = list(seen)
        seen += [{"text": t, "score": 0.99, "box": [[10, 300], [60, 300], [60, 320], [10, 320]]} for t in sure]
        class Eyes:
            ready = True
            def __init__(self): self.left = list(answers)
            def chat(self, *_, **__): return self.left.pop(0)
        hand = Handwriting(Eyes(), Model(None))
        return [w["text"] for w in hand.read_boxes(image, seen, doubtful)[0]]

    def test_one_line_for_each_box(self):
        self.assertEqual(self.read(["दवा\nजाँच"], ["a", "b"]), ["दवा", "जाँच"])

    def test_another_number_of_lines_is_asked_again_in_halves(self):
        self.assertEqual(self.read(["पता\nदवा\nजाँच", "दवा", "जाँच"], ["a", "b"]), ["दवा", "जाँच"])

    def test_hindi_digits_are_read_again(self):
        """The usual reader is sure of 8,320, but the paper says ४,३२०."""
        self.assertEqual(self.read(["४ दवा\nजाँच", "४,३२०"], ["a", "b"], sure=["8,320"]), ["४ दवा", "जाँच", "४,३२०"])

    def test_a_number_that_we_know_must_be_in_the_line(self):
        self.assertEqual(self.read(["दवा\nमरीज़", "मरीज़ STH2401961", "दवा"], ["qfe: STH2401961", "b"]), ["मरीज़ STH2401961", "दवा"])


class HindiClaim(PipelineCase):
    def run_claim(self, text, latin=""):
        class Reader(FakeReader):
            def read(self, image): return seen(11)
        p = Pipeline(self.store, Reader({}), FakeCore(), get=blank_pdf, hand=Handwriting(Model(text), Model(latin)))
        self.store.add("H1", "POL1", {"files": ["http://x/bill.pdf"], "network": True})
        p.one()
        return json.loads(self.store.claim("H1")["result"])

    def test_hindi_goes_to_the_officer(self):
        r = self.run_claim(BILL)
        self.assertEqual(len(r["lines"]), 3)
        self.assertTrue(any("is in Hindi" in n for n in r["notes"]), r["notes"])

    def test_a_wrong_total_in_handwriting_is_a_query_and_no_fraud_flag(self):
        r = self.run_claim(BILL.replace("27550", "99999"))
        self.assertEqual((r["decision"], r["fraud_flags"]), ("query", []))
        self.assertTrue(any("read from handwriting" in n for n in r["notes"]), r["notes"])

    def test_no_model_on_the_server(self):
        r = self.run_claim("")
        self.assertEqual(r["fraud_flags"], [])
        self.assertTrue(any("hard to read" in n for n in r["notes"]))


if __name__ == "__main__":
    unittest.main()
