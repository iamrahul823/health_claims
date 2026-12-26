"""The assistant: which lines the model sees, and what happens with a wrong answer. Uses a pretend model."""
import json
import unittest
from unittest import mock

from starr import assistant
from starr.local_model import Card
from tests.test_officer import OfficerCase, running
from starr.api import create_app

LINES = {"R1": {"kind": "result", "text": "Proposed decision: query. Billed Rs 57250. Payable Rs 43743"},
         "R2": {"kind": "result", "text": "Nursing charges: billed Rs 3200, payable Rs 1778. Reduced. Clause 4.2"},
         "C2.1": {"kind": "clause", "clause": "2.1", "text": "In-patient treatment: room rent, medicines, implants"},
         "C4.2": {"kind": "clause", "clause": "4.2", "text": "Nursing is paid in proportion"},
         "P1.1": {"kind": "page", "page": "bill", "title": "Hospital bill", "text": "Bill No: SHR/2026/11443", "box": [[0, 0]] * 4}}


def reply(answer, lines=(), found=True):
    return {"answer": answer, "lines": list(lines), "found": found}


class Checking(unittest.TestCase):
    def check(self, *a, question="Why?"):
        return assistant.check(reply(*a), LINES, question)

    def test_real_lines_are_shown_and_false_ones_are_dropped(self):
        a = self.check("Nursing is reduced.", ["R2", "P9.9"])
        self.assertEqual([s["id"] for s in a["sources"]], ["R2"])
        self.assertTrue(a["found"])

    def test_a_number_that_is_not_in_the_claim_holds_the_answer_back(self):
        a = self.check("The room limit is Rs 6,000.", ["R2"])
        self.assertFalse(a["found"])
        self.assertNotIn("room limit", a["answer"])

    def test_a_real_number_with_a_false_meaning(self):
        self.assertFalse(self.check("Only ₹57,250 is payable.", ["R1"])["found"])
        self.assertTrue(self.check("₹43,743 is payable.", ["R1"])["found"])

    def test_the_program_finds_a_line_that_the_model_forgot(self):
        self.assertEqual(self.check("The bill number is SHR/2026/11443.")["sources"][0]["id"], "P1.1")
        self.assertIn("C4.2", [s["id"] for s in self.check("It follows clause 4.2.", ["R2"])["sources"]])

    def test_not_mentioned_is_not_an_answer(self):
        a = self.check("Dental implants are not mentioned, so they are not covered.", ["C2.1"], question="Are dental implants covered?")
        self.assertFalse(a["found"])
        self.assertEqual([s["id"] for s in a["sources"]], ["C2.1"])  # the closest line helps the officer


class Choosing(unittest.TestCase):
    def test_a_long_claim_keeps_the_pages_that_fit_the_question(self):
        page = lambda n, text: {"file": f"p{n}", "kind": "other", "fields": {}, "lines": [], "boxes": {}}
        words = {f"p{n}": [{"text": ("haemoglobin " if n == 30 else "filler ") * 100, "box": [[0, y], [9, y], [9, y + 5], [0, y + 5]]} for y in (0, 20)] for n in range(40)}
        result = {"decision": "query", "lines": [], "pages": [page(n, "") for n in range(40)]}
        lines = assistant.sources(result, {}, words, "What was the haemoglobin?")
        self.assertIn("p30", {s.get("page") for s in lines.values()})
        self.assertLess(sum(len(s["text"]) for s in lines.values()), assistant.MOST_LETTERS)


    def test_a_slow_server_gives_the_model_only_the_lines_that_fit(self):
        lines = {"R1": {"kind": "result", "text": "Proposed decision: query"}} | {f"P1.{n}": {"kind": "page", "title": "Lab report", "text": "filler " * 10 + ("haemoglobin 9.1" if n == 90 else "")} for n in range(99)}
        kept = assistant.fewer(lines, "What was the haemoglobin?", 500)
        self.assertTrue({"R1", "P1.90"} <= set(kept))
        self.assertLess(sum(len(s["text"]) for s in kept.values()), 500)


class Turns(unittest.TestCase):
    def test_only_one_model_is_loaded(self):
        class Model:
            stopped = 0
            def stop(self): self.stopped += 1
        a, b, card = Model(), Model(), Card()
        with card.use():
            with card.use(a): pass
            with card.use(a): pass
            with card.use(b): pass
        self.assertEqual((a.stopped, b.stopped), (1, 0))


class FakeModel:
    ready, seen = True, None

    def chat(self, messages, most_words, schema, wait):
        self.seen = messages
        return json.dumps(reply("The patient is on the bill.", ["P1.1"]))


class Asking(OfficerCase):
    def test_ask_needs_login_and_is_saved(self):
        import requests
        self.site()  # makes self.pipeline
        model = FakeModel()
        with running(create_app(self.pipeline, model)) as site:
            n = self.ready_claim()
            url = f"{site}/api/claims/{n}/ask"
            self.assertEqual(requests.post(url, json={"question": "Who is it?"}).status_code, 401)
            s = self.log_in(site)
            r = s.post(url, json={"question": "Who is it?"})
            self.assertEqual((r.status_code, r.json()["by"]), (200, "ai"), r.text)
            self.assertEqual(r.json()["sources"][0]["kind"], "page")
            self.assertIn("PAGE 1", model.seen[0]["content"])
            claim = s.get(f"{site}/api/claims/{n}").json()
            self.assertEqual(claim["questions"][0]["question"], "Who is it?")
            asked = next(e for e in claim["events"] if e["action"] == "asked the assistant")
            self.assertNotIn("Who is it?", json.dumps(asked))  # the audit trail keeps line numbers, not medical text
            self.assertIsNone(claim["decision"])
            model.ready = False
            r = s.post(url, json={"question": "Who is it?"}).json()
            self.assertEqual((r["found"], r["by"]), (False, "program"))  # without the AI: only the closest lines
            r = s.post(url, json={"question": "How much is payable?"}).json()
            self.assertEqual((r["found"], r["by"]), (True, "program"))
            self.assertIn("₹23,340", r["answer"])
            model.ready = True
            with mock.patch("starr.officer.claims_waiting", return_value=True):
                self.assertEqual(s.post(url, json={"question": "Who is it?"}).status_code, 503)  # new claims go first
                self.assertEqual(s.post(url, json={"question": "How much is payable?"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
