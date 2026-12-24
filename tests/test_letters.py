"""Letters: only fixed sentences, no suspicion, no other claim, and a final letter only after the decision."""
import json
import re
import unittest
from unittest import mock

from starr import letters
from tests.test_officer import OfficerCase
from tests.test_pipeline import SUMMARY, bill

HINDI = re.compile(r"[\u0900-\u097f]")
CLAUSES = {"5.1": "Non-payable items. Gloves.", "2.1": "In-patient treatment."}


def words(letter) -> str:
    return json.dumps(letter, ensure_ascii=False)


class Text(unittest.TestCase):
    def test_every_sentence_exists_in_both_languages(self):
        def look(x, path=""):
            if isinstance(x, dict):
                if "en" in x or "hi" in x:
                    self.assertTrue(x.get("en") and HINDI.search(x.get("hi", "")), path)
                    self.assertEqual(sorted(re.findall(r"{\w+}", x["en"])), sorted(re.findall(r"{\w+}", x["hi"])), path)  # the same values
                else:
                    for k, v in x.items():
                        look(v, f"{path}/{k}")
            elif isinstance(x, list):
                for v in x:
                    look(v, f"{path}/{v.get('id')}")
        look({k: v for k, v in letters.TEXT.items() if k != "about"})

    def test_indian_numbers_and_dates(self):
        self.assertEqual([letters.rupees(x) for x in (250, 5130, 97250, 120000, 12345678, "1200.5", -400)], ["₹250", "₹5,130", "₹97,250", "₹1,20,000", "₹1,23,45,678", "₹1,200.50", "-₹400"])
        self.assertEqual((letters.day("2026-10-09", "en"), letters.day("2026-10-09", "hi")), ("9 October 2026", "9 अक्टूबर 2026"))

    def test_what_to_ask_for(self):
        result = {"missing": [{"kind": "discharge", "sure": True}, {"kind": "lab", "sure": False}], "pages": [{"file": "sum_p1", "kind": "discharge"}],
                  "signals": [{"level": "red", "flag": "duplicate_bill", "message": "Bill 7 is already in claim CLM001"}]}
        checks = ["Bill 7 is already in claim CLM001", "File x.pdf could not be used: the link gives error 404", "Check the bill line 'Kit {0}' (₹500)", "sum_p1: two readings of the admission differ: a and b. Look at the page",
                  "No text was found on page sum_p1", "The room rate or the number of room days is missing", "Something nobody thought of"]
        asks, left = letters.asks(result, checks)
        self.assertEqual([a["id"] for a in asks], ["document:discharge", "document:lab", "original", "file:x.pdf", "item:Kit {0}:₹500", "copy:sum_p1", "room"])
        self.assertEqual(([a["id"] for a in asks if not a["on"]], left), (["document:lab"], ["Something nobody thought of"]))
        self.assertNotIn("CLM001", words(asks))


class OnTheSite(OfficerCase):
    def make(self, s, site, n, **more):
        return s.post(f"{site}/api/claims/{n}/letter", json={"round": 1, "language": "en"} | more)

    def test_a_query_letter(self):
        with self.site({"bill_p1": bill(total="29,340.00"), "sum_p1": SUMMARY}) as site:
            n, s = self.ready_claim(), self.log_in(site)
            c = s.get(f"{site}/api/claims/{n}/letter").json()
            self.assertEqual((c["kind"], c["final"], c["left"]), ("query", False, []))
            ids = [a["id"] for a in c["asks"] if a["on"]]
            self.assertEqual(ids, ["total", "document:prescription", "document:id"][1:] + ["total"])
            self.assertEqual(self.make(s, site, n, asks=ids, save=True).status_code, 409)  # not decided yet
            checks = s.get(f"{site}/api/claims/{n}").json()["to_check"]
            s.post(f"{site}/api/claims/{n}/decision", json={"round": 1, "decision": "query", "payable": 0, "checked": checks})
            self.assertEqual(self.make(s, site, n, save=True).status_code, 422)  # asks for nothing
            for language in ("en", "hi"):
                r = self.make(s, site, n, asks=ids, language=language, save=True)
                self.assertEqual((r.status_code, len(r.json()["parts"][2]["list"])), (200, 3))
                for word in ("fraud", "mismatch", "29,340", "suspect", "CLM"):
                    self.assertNotIn(word, words(r.json()))
            self.assertEqual([r["language"] for r in self.store.run("SELECT language FROM letters")], ["en", "hi"])

    def test_a_decision_letter_explains_every_cut(self):
        text = bill(total="23,840.00").replace("TOTAL", "Gloves  500.00\nTOTAL")
        with mock.patch("starr.officer.clauses_for", return_value=CLAUSES), self.site({"bill_p1": text, "sum_p1": SUMMARY}) as site:
            n, s = self.ready_claim(), self.log_in(site)
            checks = s.get(f"{site}/api/claims/{n}").json()["to_check"]
            self.assertEqual(s.post(f"{site}/api/claims/{n}/decision", json={"round": 1, "decision": "partial", "payable": 23340, "checked": checks, "reason_code": "limit", "reason": "Company rule for gloves"}).status_code, 200)
            self.assertTrue(s.get(f"{site}/api/claims/{n}/letter").json()["needs_words"])
            self.assertEqual(self.make(s, site, n, save=True).status_code, 422)
            r = self.make(s, site, n, save=True, extra="Gloves are not covered by your policy.").json()
            self.assertIn("Ombudsman", words(r))
            self.assertNotIn("Company rule", words(r))  # the officer's note is not for the patient

    def test_the_table_of_an_unchanged_decision(self):
        text = bill(total="23,840.00").replace("TOTAL", "Gloves  500.00\nTOTAL")
        with mock.patch("starr.officer.clauses_for", return_value=CLAUSES), self.site({"bill_p1": text, "sum_p1": SUMMARY}) as site:
            n, s = self.ready_claim(), self.log_in(site)
            r = self.make(s, site, n, language="hi").json()
            t = next(p["table"] for p in r["parts"] if "table" in p)
            self.assertEqual(t["rows"], [["Gloves", "₹500", "₹0", "यह मद कवर नहीं है (5.1)"], ["अन्य मदें, पूरी राशि देय", "₹23,340", "₹23,340", ""]])
            self.assertEqual(t["total"], ["कुल", "₹23,840", "₹23,340", ""])


if __name__ == "__main__":
    unittest.main()
