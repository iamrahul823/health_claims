"""Spaces that the page reader lost in the name of a disease."""
import unittest

from starr.diseases import GROUPS, split_joined
from starr.pages import read_page


class LostSpaces(unittest.TestCase):
    def test_the_spaces_come_back(self):
        for joined, right in (("Denguefever", "Dengue fever"), ("Typhoidfever", "Typhoid fever"), ("Fracture ofradius", "Fracture of radius"),
                              ("Fractureofradius", "Fracture of radius"), ("Kidneystones", "Kidney stones"), ("Inguinalhernia", "Inguinal hernia"),
                              ("Acuteappendicitis", "Acute appendicitis"), ("ACUTEAPPENDICITIS", "ACUTE APPENDICITIS")):
            self.assertEqual(split_joined(joined), right)

    def test_one_word_stays_one_word(self):
        for name in ("Heartburn", "Gallstone", "Pneumonia", "Cataract", "Haemodialysis", "Cholecystitis", "Osteoporosis", "Unknownfever", "मोतियाबिंद", ""):
            self.assertEqual(split_joined(name), name)

    def test_every_name_in_our_list_is_unchanged(self):
        for rule in GROUPS.values():
            for name in rule["names"]:
                self.assertEqual(split_joined(name), name)

    def test_on_a_whole_page(self):
        rows = ["DISCHARGE SUMMARY", "Patient name: Asha Test", "Diagnosis: Denguefever (A90)", "Discharged in stable condition"]
        page = read_page("sum_p1", [{"text": t, "score": 0.99, "box": [[50, y], [600, y], [600, y + 20], [50, y + 20]]} for y, t in zip(range(50, 400, 60), rows)])
        self.assertEqual((page.diagnosis, page.icd), ("Dengue fever", "A90"))


if __name__ == "__main__":
    unittest.main()
