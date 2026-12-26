"""The Rules page and the AI reading of the policy clauses. Uses a pretend model: only our checks are tested here."""
import json
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import requests

from starr import clause_reader as cr
from starr import rulebook
from starr.api import WEB
from starr.rules import SETTINGS, SETTINGS_2027
from tests.test_officer import OfficerCase

COPAY = "A co-payment of 10% applies when the insured person is aged 61 or above at admission, after all other deductions and sub-limits."
WAIT = "Specific waiting period. Treatment of cataract and hysterectomy is payable only after 24 months of continuous coverage."


def reading(quote="A co-payment of 10% applies", kind="copay", values=((10, "percent"), (61, "years")), names=(), not_for=()):
    return {"quote": quote, "kind": kind, "values": [{"number": n, "unit": u} for n, u in values], "names": list(names), "not_for": list(not_for)}


class FakeModel:
    model = "/models/pretend.gguf"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages, *_):
        self.asked.append(list(messages))
        answer = self.answers.pop(0)
        return answer if isinstance(answer, str) else json.dumps(answer)


class Checking(unittest.TestCase):
    rule = staticmethod(lambda number="6.1", settings=SETTINGS: rulebook.rule_for("SMART", number, settings))

    def test_a_right_reading_agrees(self):
        self.assertEqual(cr.compare(COPAY, reading(), self.rule()), {"state": "agrees", "notes": []})

    def test_a_false_quote_is_not_shown(self):
        self.assertEqual(cr.compare(COPAY, reading("A co-payment of 10% never applies"), self.rule())["state"], "refused")
        self.assertEqual(cr.compare(COPAY, reading("10%"), self.rule())["state"], "refused")  # too short to prove anything

    def test_a_value_that_is_not_in_the_clause_is_not_shown(self):
        self.assertEqual(cr.compare(COPAY, reading(values=((12, "percent"),)), self.rule())["state"], "refused")
        room = "Room rent is payable up to INR 6,000 per day for a normal room."
        self.assertFalse(cr.in_clause(6000, "percent", room))  # the real model read this
        self.assertTrue(cr.in_clause(6000, "rupees", room))
        self.assertFalse(cr.in_clause(600, "rupees", room))
        for n, unit, text in ((24, "hours", "at least 24 consecutive hours"), (24, "hours", "the usual 24-hour rule"), (61, "years", "is aged 61 or above"), (30, "days", "within 30 days of"), (2, "percent", "and 2% of the")):
            self.assertTrue(cr.in_clause(n, unit, text), text)

    def test_a_name_that_is_not_in_the_clause_is_not_shown(self):
        self.assertEqual(cr.compare(COPAY, reading(names=["cataract"]), self.rule())["state"], "refused")

    def test_a_wrong_exception_is_found(self):
        text = SETTINGS_2027["clause_texts"]["2027.1"]  # the real model read that co-pay does not apply to day care
        names = ["cataract surgery", "dialysis", "chemotherapy", "lithotripsy", "tonsillectomy", "endoscopic procedures"]
        r = reading("Room-rent capping and its proportionate deduction do not apply", "covered", (), names, ["Room-rent capping and its proportionate deduction"])
        rule = self.rule("2027.1", SETTINGS_2027)
        self.assertEqual(cr.compare(text, r, rule), {"state": "agrees", "notes": []})
        check = cr.compare(text, r | {"not_for": r["not_for"] + ["co-pay"]}, rule)
        self.assertEqual((check["state"], len(check["notes"])), ("differs", 1))
        self.assertIn("co-pay", check["notes"][0])

    def test_another_kind_of_clause_is_found(self):
        self.assertIn("is not paid", cr.compare(COPAY, reading(kind="not_payable"), self.rule())["notes"][0])

    def test_our_code_writes_the_sentence(self):
        self.assertEqual(cr.in_words(reading()), "The patient pays a part: 10%, age 61.")
        self.assertEqual(cr.in_words(reading(kind="limit", values=((6000, "rupees"),), names=["room rent"], not_for=["pharmacy"])),
                         "Is paid only up to a limit: ₹6,000. About: room rent. Not for: pharmacy.")

    def test_a_claim_shows_only_readings_that_agree(self):
        words, claim = {"6.1": COPAY}, lambda plan: {"policy": {"plan": plan}, "fields": {"admission_date": "2026-11-04"}}
        readings = {cr.key(COPAY): reading()}
        self.assertEqual(rulebook.meanings(claim("SMART"), words, readings), {"6.1": "The patient pays a part: 10%, age 61."})
        self.assertEqual(rulebook.meanings(claim("SENIOR"), words, readings), {})  # another co-pay in the program
        self.assertEqual(rulebook.meanings(claim(None), words, readings), {})

    def test_a_program_with_another_value_is_found(self):
        wrong = json.loads(json.dumps(SETTINGS))
        wrong["plans"]["SMART"]["copays"][0]["percent"] = 20
        check = cr.compare(COPAY, reading(), self.rule(settings=wrong))
        self.assertEqual((check["state"], len(check["notes"])), ("differs", 2))  # 10 is missing in the program, 20 is not in the clause

    def test_a_value_the_ai_left_out_is_found(self):
        self.assertEqual(cr.compare(COPAY, reading(values=((10, "percent"),)), self.rule())["state"], "differs")

    def test_names_are_compared_in_both_directions(self):
        rule = rulebook.Rule("", ("waiting",), {(24, "months")}, ["cataract", "hysterectomy", "kidney stones"])  # kidney stones is not in this clause
        base = dict(quote="payable only after 24 months", kind="waiting", values=((24, "months"),))
        self.assertEqual(cr.compare(WAIT, reading(**base, names=["Cataract", "hysterectomy"]), rule)["state"], "agrees")
        self.assertIn("hysterectomy", cr.compare(WAIT, reading(**base, names=["cataract"]), rule)["notes"][0])
        self.assertIn("continuous coverage", cr.compare(WAIT, reading(**base, names=["cataract", "hysterectomy", "continuous coverage"]), rule)["notes"][0])

    def test_without_a_reading_or_a_rule(self):
        self.assertEqual(cr.compare(COPAY, None, self.rule())["state"], "unread")
        self.assertEqual(cr.compare(COPAY, reading(), None)["state"], "no_rule")


class Reading(unittest.TestCase):
    def test_the_second_try_hears_what_was_wrong(self):
        model = FakeModel(reading("not in the policy at all"), reading("a CO-PAYMENT of  10% applies"))
        self.assertEqual(cr.read_clause(model, COPAY)["quote"], "A co-payment of 10% applies")  # cut from the policy, not from the model
        self.assertIn("quote is not in the policy", model.asked[1][-1]["content"])

    def test_the_model_never_sees_our_rules(self):
        model = FakeModel(reading())
        cr.read_clause(model, COPAY)
        self.assertEqual([m["content"] for m in model.asked[0]], [cr.PROMPT, COPAY])

    def test_two_cut_off_answers_give_no_reading(self):
        out = cr.read_clause(FakeModel('{"quote": "A co', '{"quote": "A co'), COPAY)
        self.assertEqual(cr.compare(COPAY, out, None)["state"], "refused")

    def test_a_clause_is_read_once_and_again_when_its_words_change(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch("builtins.print"):
            path, model = Path(folder) / "r.json", FakeModel(reading(), reading())
            cr.read_all(model, [COPAY], path)
            cr.read_all(model, [COPAY], path)
            self.assertEqual(len(model.asked), 1)
            cr.read_all(model, [COPAY + " New words."], path)
            self.assertEqual(len(cr.saved(path)), 2)


class Book(unittest.TestCase):
    TEXTS = {n: f"Clause {n}" for n in ("1.3", "3.1", "3.2", "4.1", "4.2", "4.3", "5.1", "6.1", "7.2")}

    def book(self, today):
        with mock.patch.object(rulebook, "clauses", return_value=self.TEXTS):
            return rulebook.book(today, {})

    def test_the_date_shows_which_rules_are_in_use(self):
        for today, expected in ((date(2026, 12, 31), [True, False]), (date(2027, 1, 1), [False, True])):
            sets = self.book(today)["sets"]
            self.assertEqual([s["in_use"] for s in sets], expected)
        self.assertEqual((sets[0]["until"], sets[1]["from"]), ("2026-12-31", "2027-01-01"))

    def test_the_changes_are_only_in_the_new_rules(self):
        old, new = [{r["number"]: r for r in s["plans"]["SENIOR"]} for s in self.book(date(2026, 12, 25))["sets"]]
        self.assertNotIn("2027.2", old)
        self.assertIn("15%", new["2027.2"]["rule"])
        self.assertIn("30%", new["2027.2"]["rule"])
        self.assertIsNone(old["7.2"]["rule"])

    def test_the_words_have_the_values_that_calculate_the_money(self):
        for settings in (SETTINGS, SETTINGS_2027):
            self.assertIn("₹12,000", rulebook.rule_for("FAMILY", "4.1", settings).text)
            self.assertIn("₹30,000", rulebook.rule_for("SENIOR", "4.3", settings).text)
            self.assertIn("20%", rulebook.rule_for("SENIOR", "6.1", settings).text)
            self.assertEqual(rulebook.rule_for("FAMILY", "6.1", settings).text, "Takes no co-pay.")


class Site(OfficerCase):
    def test_the_browser_asks_for_a_newer_page_after_an_update(self):
        with self.site() as site:
            first = requests.get(site + "/")
            self.assertEqual(first.headers["cache-control"], "no-cache")
            files = re.findall(r'(?:src|href)="(/v/[0-9a-f]{12}/[a-z]+\.(?:js|css))"', first.text)
            self.assertEqual({f.split("/")[-1] for f in files}, {p.name for p in WEB.iterdir() if p.suffix in (".js", ".css")})
            for path in files:
                r = requests.get(site + path)
                self.assertEqual(r.status_code, 200, path)
                self.assertIn("immutable", r.headers["cache-control"])
            self.assertEqual(requests.get(site + "/v/000000000000/app.js").status_code, 404)
            for path in ("/app.js", "/rules.js", "/app.css"):
                r = requests.get(site + path)
                self.assertEqual((r.status_code, r.headers.get("cache-control")), (200, "no-cache"), path)
                self.assertEqual(requests.get(site + path, headers={"If-None-Match": r.headers["etag"]}).status_code, 304)  # not sent twice
            self.assertEqual(requests.get(site + "/api/rules").headers["cache-control"], "no-store")

    def test_officers_and_supervisors_see_the_rules_and_others_do_not(self):
        with self.site() as site:
            self.assertEqual(requests.get(site + "/api/rules").status_code, 401)
            for name in ("asha", "ravi"):
                r = self.log_in(site, name).get(site + "/api/rules")
                self.assertEqual((r.status_code, len(r.json()["sets"])), (200, 2))
