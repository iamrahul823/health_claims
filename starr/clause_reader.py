"""An AI model reads each policy clause once, and our code checks what it read.

The model sees only the clause, never our rules. So it is a second opinion: if the program and the policy differ, the Rules page shows it.
The reading never changes an amount. It is always shown beside the exact words of the policy.

Run it once for a new policy:  python -m starr.clause_reader
"""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

from starr.assistant import model_from_settings
from starr.diseases import squash

UNITS = {"percent": r"{n}\s*(?:%|percent)", "rupees": r"(?:INR|Rs\.?|₹)\s*{n}", "days": r"{n}[\s-]+(?:\w+\s+)?days?", "months": r"{n}[\s-]+months?",
         "hours": r"{n}[\s-]+(?:\w+\s+)?hours?", "years": r"(?:aged?\s+(?:of\s+)?{n}|{n}[\s-]+years?)"}  # how the policy writes each unit
KINDS = {"definition": "Explains a word", "covered": "Is paid by the policy", "waiting": "Is not paid at the start of the policy", "limit": "Is paid only up to a limit",
         "reduction": "Is paid in part", "not_payable": "Is not paid", "copay": "The patient pays a part", "no_copay": "The patient pays no part",
         "documents": "Papers to send", "payment_time": "Time for the payment", "fraud": "False or copied papers"}
PROMPT = """You read ONE clause of an Indian health insurance policy. Use only its words.

Return:
- "quote": the most important sentence or part of a sentence, copied from the clause letter by letter.
- "kind": what the clause does. One of:
  definition (explains a word), covered (says what is paid), waiting (not paid until the policy is old enough), limit (paid only up to an amount),
  reduction (charges are paid in proportion), not_payable (items or treatments that are never paid), copay (the patient pays a percentage),
  no_copay (the patient pays no percentage), documents (papers to send), payment_time (when the company pays), fraud (false or copied papers).
- "values": every amount, percentage, age and time in the clause, with its unit. INR is rupees, % is percent, an age is in years. Empty when there is none.
- "names": every illness, treatment or bill item that this clause is about, one by one, in its own words. In a not_payable clause these are the things that are not paid. Empty when it names none.
- "not_for": only the ones that the clause says it does NOT touch, for example "does not apply to" or "are not reduced". Empty when there is none."""
NAMES = {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 80}}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["quote", "kind", "values", "names", "not_for"], "properties": {
    "quote": {"type": "string", "maxLength": 400}, "kind": {"type": "string", "enum": list(KINDS)},
    "values": {"type": "array", "maxItems": 8, "items": {"type": "object", "additionalProperties": False, "required": ["number", "unit"], "properties": {
        "number": {"type": "number"}, "unit": {"type": "string", "enum": list(UNITS)}}}},
    "names": NAMES, "not_for": NAMES}}


def key(text: str) -> str:
    """A reading belongs to the exact words of a clause. When the policy changes, the old reading is not used."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ---------- checking ----------

def find_quote(quote: str, text: str) -> str | None:
    """The same words in the policy, or None. What we show is always cut from the policy, not from the model."""
    words = quote.strip().strip("\"'“”").split()
    found = re.search(r"\s+".join(map(re.escape, words)), text, re.I) if len(words) >= 3 else None
    return found[0] if found else None


def in_clause(number: float, unit: str, text: str) -> bool:
    n = rf"(?<![\d.]){number:g}(?![\d]|\.\d)"
    return bool(re.search(UNITS[unit].replace("{n}", n), re.sub(r"(?<=\d),(?=\d)", "", text), re.I))


def problem(reading: dict, text: str) -> str | None:
    """Why this reading cannot be shown: a part of it is not in the clause."""
    if not find_quote(reading["quote"], text):
        return "its quote is not in the policy"
    for v in reading["values"]:
        if not in_clause(v["number"], v["unit"], text):
            return f"it has the value {v['number']:g} {v['unit']}, which is not in the clause"
    for name in reading["names"] + reading["not_for"]:
        if not squash(name) or squash(name) not in squash(text):
            return f"it has the name '{name}', which is not in the clause"
    return None


def shown(n: float, unit: str) -> str:
    return {"percent": f"{n:g}%", "rupees": f"₹{n:,.0f}"}.get(unit, f"age {n:g}" if unit == "years" else f"{n:g} {unit}")


def in_words(reading: dict) -> str:
    """Our code writes the sentence from the checked parts. The model's own sentences were sometimes the opposite of the policy."""
    out = KINDS[reading["kind"]]
    if reading["values"]:
        out += ": " + ", ".join(dict.fromkeys(shown(v["number"], v["unit"]) for v in reading["values"]))
    out += "."
    if reading["names"]:
        out += f" About: {', '.join(reading['names'])}."
    if reading["not_for"]:
        out += f" Not for: {', '.join(reading['not_for'])}."
    return out


def same(a: str, b: str) -> bool:
    a, b = squash(a), squash(b)
    return bool(a and b) and (a in b or b in a)


def compare(text: str, reading: dict | None, rule) -> dict:
    """Does the program do what the AI read? 'agrees', 'differs', 'no_rule', 'refused' or 'unread'."""
    if reading is None:
        return {"state": "unread", "notes": []}
    if why := problem(reading, text):
        return {"state": "refused", "notes": [f"The AI reading is not shown, because {why}."]}
    if rule is None:
        return {"state": "no_rule", "notes": []}
    notes, read = [], {(v["number"], v["unit"]) for v in reading["values"]}
    if reading["kind"] not in rule.kinds:
        notes.append(f"The AI read this clause as '{KINDS[reading['kind']].lower()}', and the program uses it as '{KINDS[rule.kinds[0]].lower()}'.")
    notes += [f"The clause has {shown(*v)}, and the program does not use this value." for v in sorted(read - rule.values)]
    notes += [f"The program uses {shown(*v)}, but the AI did not read it in the clause." for v in sorted(rule.values - read)]
    for names, ours, allowed, what in ((reading["names"], rule.names, rule.names + rule.may_name, "is about"), (reading["not_for"], rule.not_for, rule.not_for, "is not for")):
        if not ours and names is reading["names"]:  # this rule has no list, for example a co-pay
            continue
        more = [n for n in names if not any(same(n, o) for o in allowed)]
        less = [o for o in ours if squash(o) in squash(text) and not any(same(n, o) for n in names)]
        notes += [f"The AI read that the clause {what} {', '.join(more)}. The program does not have this."] if more else []
        notes += [f"In the program the clause {what} {', '.join(less)}. The AI did not read this."] if less else []
    return {"state": "differs" if notes else "agrees", "notes": notes}


# ---------- reading ----------

def read_clause(model, text: str) -> dict:
    """Two tries. The second one tells the model what was wrong."""
    messages = [{"role": "system", "content": PROMPT}, {"role": "user", "content": text}]
    for attempt in (1, 2):
        answer = model.chat(messages, 700, SCHEMA)
        try:
            reading = json.loads(answer)
            why = problem(reading, text)
        except ValueError:  # the answer was cut off
            reading, why = None, "the answer was too long"
        if why is None:
            break
        messages += [{"role": "assistant", "content": answer}, {"role": "user", "content": f"This is wrong: {why}. Read the clause again and copy its words letter by letter."}]
    if reading and (quote := find_quote(reading["quote"], text)):
        reading["quote"] = quote
    return reading or {"quote": "", "kind": "definition", "values": [], "names": [], "not_for": []}


def place() -> Path:
    return Path(os.environ.get("STARR_DATA") or "data") / "clause_readings.json"


def saved(path: Path | None = None) -> dict:
    path = path or place()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def read_all(model, texts: list[str], path: Path, again=False) -> dict:
    """Read the clauses that have no reading yet. Saved after every clause, so a stop loses nothing."""
    readings = {} if again else saved(path)
    for n, text in enumerate(texts, 1):
        if key(text) in readings:
            continue
        start = time.monotonic()
        readings[key(text)] = read_clause(model, text) | {"model": Path(model.model).name, "seconds": round(time.monotonic() - start, 1)}
        part = path.with_suffix(".part")
        part.write_text(json.dumps(readings, ensure_ascii=False, indent=1), encoding="utf-8")
        part.replace(path)
        print(f"{n} of {len(texts)}: {readings[key(text)]['seconds']} s", flush=True)
    return readings


if __name__ == "__main__":
    from starr.policy_text import clauses
    from starr.rules import SETTINGS_2027

    every = dict.fromkeys(t for plan in SETTINGS_2027["plans"] for t in clauses(plan).values())  # the same clause in three policies is read once
    qwen = model_from_settings()
    try:
        read_all(qwen, list(every) + list(SETTINGS_2027["clause_texts"].values()), place(), "again" in sys.argv[1:])
    finally:
        qwen.stop()
