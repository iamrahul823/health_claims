"""An officer corrects a value that was read wrongly. The claim is then calculated again from the corrected pages.

The value on the page image never changes. Every correction keeps the old value, the new value, the reason and the name.
"""
import re
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from starr.diseases import read_code
from starr.pages import Line, PageRead, read_amount
from starr.pipeline import Work
from starr.rules import SETTINGS_2027

DATES = ("admission", "discharge", "page_date", "date_of_birth")
WHOLE = {"age": 120, "room_days": 365}  # the largest value that makes sense
MONEY = ("room_rate", "printed_total")
TEXT = ("patient", "hospital", "policy", "bill_no", "diagnosis", "icd", "procedure")
FIELDS = DATES + tuple(WHOLE) + MONEY + TEXT + ("sex",)
FACTS = ("network", "claim_type")  # not on a page


class NotPossible(ValueError):
    """The message is for the officer."""


def money(text) -> Decimal:
    value = read_amount(text)
    if value is None or abs(value) > 100_000_000:
        raise NotPossible("Write the amount in rupees, for example 12,500")
    return value


def read_value(field: str, text: str, today: date):
    """The typed text as a value. Empty means that the page does not show it."""
    text = " ".join(text.split())
    if field in FACTS:
        if field == "network" and text in ("yes", "no", ""):
            return {"yes": True, "no": False}.get(text)
        if field == "claim_type" and text in SETTINGS_2027["claim_types"]:
            return text
        raise NotPossible("Choose one of the values in the list")
    if not text:
        return None
    if field in DATES:
        try:
            value = date.fromisoformat(text)
        except ValueError:
            raise NotPossible("Choose a date that exists")
        if not date(1900, 1, 1) <= value <= today + timedelta(days=366):
            raise NotPossible("Check the year of this date")
        return value
    if field in WHOLE:
        if not text.isascii() or not text.isdigit() or int(text) > WHOLE[field]:
            raise NotPossible(f"Write a whole number up to {WHOLE[field]}")
        return int(text)
    if field in MONEY:
        value = money(text)
        if value < 0:
            raise NotPossible("This amount cannot be below zero")
        return value
    if field == "sex":
        if text not in ("M", "F"):
            raise NotPossible("Choose male or female")
        return text
    if field == "icd":
        if not read_code(text):
            raise NotPossible("Write the disease code, for example J18.9")
        return read_code(text)
    return text


def correct_line(read: PageRead, number: int | None, label: str, amount: str) -> tuple[PageRead, str, str]:
    """Change, remove (empty label and amount) or add (no number) one line of the bill. Returns the page, the old and the new text."""
    lines, show = list(read.lines), lambda l: f"{l.label}: {l.amount}"
    label = " ".join(label.split())
    if number is not None and not 0 <= number < len(lines):
        raise NotPossible("This line is not on the bill. Load the claim again")
    old = show(lines[number]) if number is not None else ""
    if number is not None and not label and not amount.strip():
        del lines[number]
        new = ""
    else:
        if not re.search(r"[A-Za-z]", label):
            raise NotPossible("Write the name of the bill line")
        place = lines[number] if number is not None else Line("", Decimal(0), read.page.file, None)
        line = replace(place, label=label, amount=money(amount))
        new = show(line)
        if number is None:
            lines.append(line)
        else:
            lines[number] = line
    return replace(read, lines=lines, page=replace(read.page, lines=[(l.label, l.amount) for l in lines])), old, new


def correct(work: Work, change: dict, today: date) -> dict:
    """Put one correction into the work. 'change' has page, field, value, and for a bill line also line and label."""
    page, name = change["page"], change["field"]
    if name in FACTS:
        value = read_value(name, change["value"], today)
        old, work.facts[name] = work.facts[name], value
        if name == "network":
            work.facts["network_from"] = "this claim"  # so an earlier answer for the hospital does not replace it
        return finish(work, "", name, old, value)
    n = next((n for n, r in enumerate(work.reads) if r.page.file == page), None)
    if n is None:
        raise NotPossible("This page is not in the claim. Load the claim again")
    read = work.reads[n]
    if name == "line":
        if read.page.kind != "bill":
            raise NotPossible("Bill lines can be corrected only on a bill")
        work.reads[n], old, new = correct_line(read, change.get("line"), change.get("label", ""), change["value"])
        return finish(work, page, name, old, new)
    if name not in FIELDS:
        raise NotPossible("This value cannot be corrected")
    value = read_value(name, change["value"], today)
    if name in ("diagnosis", "icd"):
        old = getattr(read, name)
        work.reads[n] = replace(read, **{name: value or ("" if name == "icd" else None)})
    else:
        bad = {k: v for k, v in read.page.bad_dates.items() if k != name}
        old = read.page.bad_dates.get(name) or getattr(read.page, name)
        work.reads[n] = replace(read, page=replace(read.page, **{name: value}, bad_dates=bad))
        if name == "procedure":
            work.reads[n].procedure = value or ""
    if page in work.second and hasattr(work.second[page], name):
        work.second[page] = replace(work.second[page], **{name: None})  # the officer's value is not compared with the second reading
    work.problems = [p for p in work.problems if (p.page, p.field) != (page, name)]
    return finish(work, page, name, old, value)


def finish(work: Work, page, name, old, new) -> dict:
    text = lambda v: "" if v is None else {True: "yes", False: "no"}.get(v, str(v)) if isinstance(v, bool) else str(v)
    if text(old) == text(new):
        raise NotPossible("This is the value that we have already")
    entry = {"page": page, "field": name, "old": text(old), "new": text(new)}
    work.corrections.append(entry)
    return entry


def second_person(result: dict) -> str:
    """Why a supervisor must confirm. A correction can hide a real problem, so one person alone cannot remove a warning or raise the amount."""
    first = result.get("work", {}).get("first")
    if not first:
        return ""
    if set(first["fraud_flags"]) - set(result["fraud_flags"]):
        return "A correction removed a fraud warning"
    if result["payable_amount"] > first["payable_amount"]:
        return "A correction raised the amount to pay"
    return ""
