"""A bill whose lines do not add up to its printed total is never paid without an officer, also when one line was not understood."""
import unittest
from datetime import date

from starr import any_layout
from starr.fraud import Page, Signal
from starr.pages import PageRead
from starr.pipeline import by_hand_is_no_proof, dates_in_doubt


class Mismatch(unittest.TestCase):
    def test_a_weak_mismatch_is_a_query(self):
        problems = []
        signal = Signal("amber", "", "The lines add up to ₹77,505. The printed total is ₹97,505", ["bill_p1"])
        self.assertEqual(by_hand_is_no_proof([signal], {}, problems)[0].level, "amber")  # no fraud flag
        self.assertEqual(len(problems), 1)  # but it goes to the officer

    def test_other_notes_do_not_stop_the_claim(self):
        problems = []
        by_hand_is_no_proof([Signal("amber", "", "The name is 'Naveen R. Iyer'. The policy is for 'Naveen Iyer'", ["bill_p1"])], {}, problems)
        self.assertEqual(problems, [])


class LookAlikeDigits(unittest.TestCase):
    """11/9/2026 read as 11/7/2026 is a doubt when the reader was not sure, and a real difference in clear print."""
    def doubts(self, first, second, score):
        box = [[0, 0], [9, 0], [9, 9], [0, 9]]
        reads = [PageRead(Page("bill", "bill", discharge=first), boxes={"discharge": box}), PageRead(Page("sum", "discharge", discharge=second), boxes={"discharge": box})]
        return dates_in_doubt(reads, {"bill": [{"box": box, "score": 1.0}], "sum": [{"box": box, "score": score}]})

    def test_an_unsure_look_alike_digit_is_a_doubt(self):
        self.assertIn("sum|discharge", self.doubts(date(2026, 9, 11), date(2026, 7, 11), 0.96))

    def test_clear_print_stays_a_real_difference(self):
        self.assertEqual(self.doubts(date(2026, 9, 11), date(2026, 7, 11), 1.0), [])

    def test_other_digits_stay_a_real_difference(self):
        self.assertEqual(self.doubts(date(2026, 9, 11), date(2026, 9, 12), 0.96), [])


class NamesFromBadPhotos(unittest.TestCase):
    def test_a_badly_read_title_and_a_label_are_not_names(self):
        self.assertEqual(any_layout.plain_name("Mirs, Geeta Menon"), "Geeta Menon")
        self.assertFalse(any_layout.looks_like_name("UHID/Episode"))
        self.assertFalse(any_layout.looks_like_name("Episode"))


if __name__ == "__main__":
    unittest.main()
