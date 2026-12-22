"""Fraud and mismatch checks. No AI in this file.

red    stops the claim. It becomes a query and carries one of the four flags in the brief.
amber  a note for the officer. The decision does not change.
Every copy of every page is compared, so a second, altered copy is not missed.
"""
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

from starr.rules import rupees

SETTINGS = json.loads((Path(__file__).parent / "settings" / "fraud_rules.json").read_text(encoding="utf-8"))


@dataclass
class Page:
    """What was read from one page. None means that the page does not show it."""
    file: str
    kind: str  # bill, discharge, id, prescription, lab, other
    hospital: str | None = None
    patient: str | None = None
    age: int | None = None
    sex: str | None = None
    date_of_birth: date | None = None
    policy: str | None = None
    admission: date | None = None
    discharge: date | None = None
    page_date: date | None = None  # bill date, prescription date or sample date
    bill_no: str | None = None
    room_rate: Decimal | None = None
    room_days: int | None = None
    lines: list[tuple[str, Decimal]] = field(default_factory=list)
    printed_total: Decimal | None = None


@dataclass
class Member:
    """The policy holder in the core system."""
    name: str
    date_of_birth: date | None
    sex: str | None
    policy: str
    policy_start: date


@dataclass
class ClaimPages:
    claim_id: str
    member: Member
    pages: list[Page]


@dataclass
class Signal:
    level: str  # red or amber
    flag: str   # one of the brief's four names for red, "" for amber
    message: str
    files: list[str]


def code(text) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def name_words(text) -> list[str]:
    # OCR mixes I, l and 1. Titles are not part of the name.
    found = re.findall(r"[a-z]+", str(text or "").lower().replace("1", "l").replace("0", "o"))
    found = [SETTINGS["name_short_forms"].get(w, w) for w in found]
    return [w.replace("i", "l") for w in found if w not in ("mr", "mrs", "ms", "miss", "dr", "shri", "smt", "master", "baby")]


def like(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def compare_name(seen, right, settings) -> str:
    """'' = same, 'amber' = small difference, 'red' = another name."""
    if not re.search(r"[A-Za-z]", str(seen)):
        return "amber"  # for example a name in Hindi letters: an officer compares it
    a, b = sorted(name_words(seen)), sorted(name_words(right))
    if "".join(a) == "".join(b) or "".join(name_words(seen)) == "".join(name_words(right)):
        return ""
    if len(a) == len(b) and all(x == y or (min(len(x), len(y)) == 1 and x[0] == y[0]) for x, y in zip(a, b)):
        return "amber"  # an initial: "R Iyer" for "Ramesh Iyer"
    if set(a) and (set(a) < set(b) or set(b) < set(a)):
        return "amber"  # a part is left out: "Ramesh Iyer" for "Ramesh Kumar Iyer"
    joined = max(like("".join(a), "".join(b)), like("".join(name_words(seen)), "".join(name_words(right))))
    if joined < settings["name_red_below"]:
        return "red"
    if len(a) == len(b) and any(len(y) >= 5 and like(x, y) < settings["name_word_red_below"] for x, y in zip(name_words(seen), name_words(right))):
        return "red"  # "Rajesh Iyer" for "Ramesh Iyer": the long names are close, the first names are not
    return "amber"


def age_on(birth: date, day: date) -> int:
    return day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))


def identity_problems(page: Page, member: Member, day: date, settings) -> dict[str, tuple[str, str]]:
    """Compare one page with the core system. Returns {field: (level, message)}."""
    found = {}
    if page.patient:
        level = compare_name(page.patient, member.name, settings)
        if level:
            found["patient"] = level, f"The name is '{page.patient}'. The policy is for '{member.name}'"
    if page.age is not None and member.date_of_birth:
        right = age_on(member.date_of_birth, day)
        if abs(page.age - right) > settings["age_years_allowed"]:
            found["age"] = "red", f"The age is {page.age}. From the date of birth it is {right}"
    if page.date_of_birth and member.date_of_birth and page.date_of_birth != member.date_of_birth:
        found["date_of_birth"] = "red", f"The date of birth is {page.date_of_birth}. The core system has {member.date_of_birth}"
    if page.sex and member.sex and page.sex[0].upper() != member.sex[0].upper():
        found["sex"] = "red", f"The sex is {page.sex}. The core system has {member.sex}"
    if page.policy and code(page.policy) != code(member.policy):
        found["policy"] = "red", f"The policy number is {page.policy}. The claim is for {member.policy}"
    return found


def check_identity(claim: ClaimPages, second: dict[str, Page], day: date, settings) -> list[Signal]:
    """A red difference is confirmed by a second reading of the page. If the readings disagree, the officer decides."""
    signals = []
    for page in claim.pages:
        first = identity_problems(page, claim.member, day, settings)
        again = second.get(page.file)
        for name, (level, message) in first.items():
            if level == "red" and again and getattr(again, name) is not None:
                other = identity_problems(again, claim.member, day, settings).get(name, ("", ""))[0]
                if other != "red":
                    level = "amber"
                    message += f". A second reading gives '{getattr(again, name)}'. Look at the page"
            signals.append(Signal(level, "name_age_mismatch" if level == "red" else "", message, [page.file]))
    return signals


def stay(claim: ClaimPages) -> tuple[date, date] | None:
    """Admission and discharge. When the discharge date is impossible, the room days give it."""
    pages = [p for p in claim.pages if p.kind in ("discharge", "bill") and p.admission]
    if not pages:
        return None
    first = min(p.admission for p in pages)
    last = max((p.discharge for p in pages if p.discharge), default=None)
    if last is None or last < first:
        last = first + timedelta(days=max((p.room_days or 1 for p in pages), default=1))
    return first, last


def check_dates(claim: ClaimPages, today: date) -> list[Signal]:
    signals = []
    red = lambda message, *files: signals.append(Signal("red", "impossible_dates", message, list(files)))
    amber = lambda message, *files: signals.append(Signal("amber", "", message, list(files)))
    for p in claim.pages:
        if p.admission and p.discharge:
            if p.discharge < p.admission:
                red(f"Discharge {p.discharge} is before admission {p.admission}", p.file)
            elif p.room_days and (p.discharge - p.admission).days != p.room_days and not (p.room_days == 1 and p.discharge == p.admission):
                red(f"The bill has {p.room_days} room days. The dates give {(p.discharge - p.admission).days}", p.file)
        if p.admission and p.admission < claim.member.policy_start:
            red(f"Admission {p.admission} is before the policy started on {claim.member.policy_start}", p.file)
        for label, day in (("admission", p.admission), ("discharge", p.discharge), ("page", p.page_date)):
            if day and day > today:
                red(f"The {label} date {day} is in the future", p.file)
        if p.kind == "bill" and p.page_date and p.discharge and p.page_date < p.discharge:
            amber(f"The bill date {p.page_date} is before discharge {p.discharge}. It may be an interim bill", p.file)
    with_dates = [p for p in claim.pages if p.kind in ("bill", "discharge")]
    for i, a in enumerate(with_dates):
        for b in with_dates[i + 1:]:
            for label in ("admission", "discharge"):
                x, y = getattr(a, label), getattr(b, label)
                if x and y and x != y:
                    red(f"The {label} dates differ: {x} and {y}", a.file, b.file)
    period = stay(claim)
    if period:
        for p in claim.pages:
            if p.kind in ("prescription", "lab") and p.page_date and p.page_date <= today and not period[0] <= p.page_date <= period[1]:
                amber(f"The {p.kind} date {p.page_date} is outside the stay ({period[0]} to {period[1]})", p.file)
    return signals


def check_totals(claim: ClaimPages, settings) -> list[Signal]:
    signals, tolerance = [], settings["money_tolerance"]
    bills = [p for p in claim.pages if p.kind == "bill"]
    for p in bills:
        total = sum((a for _, a in p.lines), Decimal(0))
        if p.printed_total is None:
            signals.append(Signal("amber", "", "The printed total was not found", [p.file]))
        elif abs(total - p.printed_total) > tolerance:
            signals.append(Signal("red", "total_mismatch", f"The lines add up to {rupees(total)}. The printed total is {rupees(p.printed_total)}", [p.file]))
        rent = sum((a for label, a in p.lines if re.search(r"room|icu", label, re.I)), Decimal(0))
        if rent and p.room_rate and p.room_days and abs(p.room_rate * p.room_days - rent) > tolerance:
            signals.append(Signal("red", "total_mismatch", f"Room rent is {rupees(rent)}. {rupees(p.room_rate)} x {p.room_days} days is {rupees(p.room_rate * p.room_days)}", [p.file]))
        for (label, amount), times in Counter((re.sub(r"\W", "", l.lower()), a) for l, a in p.lines).items():
            if times > 1:
                signals.append(Signal("amber", "", f"The line '{label}' of {rupees(amount)} is on the bill {times} times", [p.file]))
        for label, amount in p.lines:
            if amount <= 0:
                signals.append(Signal("amber", "", f"The line '{label}' has the amount {rupees(amount)}", [p.file]))
    for i, a in enumerate(bills):
        for b in bills[i + 1:]:
            if code(a.bill_no) != code(b.bill_no):
                signals.append(Signal("amber", "", f"The claim has two different bills: {a.bill_no} and {b.bill_no}", [a.file, b.file]))
            elif sorted(x for _, x in a.lines) != sorted(x for _, x in b.lines) or a.printed_total != b.printed_total:
                signals.append(Signal("red", "total_mismatch", f"Two copies of bill {a.bill_no} have different amounts", [a.file, b.file]))
    return signals


def same_hospital(a, b, settings) -> bool:
    x, y = code(a), code(b)
    return bool(x and y) and like(x, y) >= settings["hospital_similarity"]


def share_of_equal_amounts(a: Page, b: Page) -> tuple[float, int]:
    x, y = Counter(v for _, v in a.lines), Counter(v for _, v in b.lines)
    same = sum((x & y).values())
    return same / max(len(a.lines), len(b.lines), 1), same


def check_duplicates(claim: ClaimPages, earlier: list[ClaimPages], settings) -> list[Signal]:
    """Compare with claims that arrived before this one. The caller gives them in order of arrival."""
    signals, mine = [], [p for p in claim.pages if p.kind == "bill"]
    for old in earlier:
        if old.claim_id == claim.claim_id:
            continue  # the same claim sent again
        found = {}
        for a in mine:
            for b in (p for p in old.pages if p.kind == "bill"):
                hospital = same_hospital(a.hospital, b.hospital, settings)
                share, same = share_of_equal_amounts(a, b)
                if code(a.bill_no) and code(a.bill_no) == code(b.bill_no):
                    found.setdefault("red" if hospital or not (a.hospital and b.hospital) else "amber", (f"Bill {a.bill_no} is already in claim {old.claim_id}", a.file))
                elif hospital and share >= settings["same_bill_share"]:
                    # A short bill can be equal by chance, for example two cataract packages.
                    level = "red" if same >= settings["same_bill_min_lines"] else "amber"
                    found.setdefault(level, (f"{share:.0%} of the amounts are the same as bill {b.bill_no} in claim {old.claim_id}, with another bill number", a.file))
        # Family members can share a policy, so the patient must be the same person too.
        x, y = stay(claim), stay(old)
        person = compare_name(patient(claim), patient(old), settings) != "red"
        if x and y and code(claim.member.policy) == code(old.member.policy) and person and x[0] < y[1] and y[0] < x[1]:
            found.setdefault("red", (f"The same patient was already in hospital from {y[0]} to {y[1]} in claim {old.claim_id}", mine[0].file if mine else ""))
        level = "red" if "red" in found else "amber"
        if found:
            message, file = found[level]
            signals.append(Signal(level, "duplicate_bill" if level == "red" else "", message, [file] if file else []))
    return signals


def patient(claim: ClaimPages) -> str:
    return next((p.patient for p in claim.pages if p.kind in ("bill", "discharge") and p.patient), claim.member.name)


def check_hospital(claim: ClaimPages, settings) -> list[Signal]:
    pages = [p for p in claim.pages if p.hospital and p.kind in ("bill", "discharge", "prescription")]
    return [Signal("amber", "", f"The hospital is '{p.hospital}' here and '{pages[0].hospital}' on another page", [pages[0].file, p.file])
            for p in pages[1:] if not same_hospital(p.hospital, pages[0].hospital, settings)]


def check(claim: ClaimPages, earlier: list[ClaimPages], today: date, second: dict[str, Page] | None = None, settings=SETTINGS) -> list[Signal]:
    """Run all checks. 'second' holds another reader's result for a page, by file name."""
    period = stay(claim)
    signals = (check_identity(claim, second or {}, period[0] if period else today, settings) + check_dates(claim, today)
               + check_totals(claim, settings) + check_duplicates(claim, earlier, settings) + check_hospital(claim, settings))
    return sorted(signals, key=lambda s: s.level != "red")


def flags(signals: list[Signal]) -> list[str]:
    """Only the flag names in the brief, for the money rules and the test API."""
    return sorted({s.flag for s in signals if s.level == "red"})
