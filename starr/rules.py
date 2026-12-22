"""Money rules. No AI in this file: the same input always gives the same answer.

Order (policy sections 3 to 6): waiting period, non-payable items, room limit,
proportionate deduction, cataract limit, co-pay, sum insured, rounding.
"""
import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher
from pathlib import Path

SETTINGS = json.loads((Path(__file__).parent / "settings" / "policy_rules.json").read_text(encoding="utf-8"))


@dataclass
class BillLine:
    label: str
    amount: Decimal
    page: str = ""  # the scan this line was read from


@dataclass
class Claim:
    plan: str
    sum_insured: int
    date_of_birth: date
    policy_start: date
    admission: date
    diagnosis: str
    room_rate: Decimal
    room_days: int
    is_icu: bool
    lines: list[BillLine]
    fraud_flags: list[str] = field(default_factory=list)


@dataclass
class LineResult:
    label: str
    billed: Decimal
    payable: Decimal
    reason: str
    clause: str
    page: str


@dataclass
class Step:
    """A deduction made on the whole claim, after the lines."""
    reason: str
    clause: str
    deducted: Decimal


@dataclass
class Result:
    decision: str
    payable: int
    billed: Decimal
    lines: list[LineResult]
    steps: list[Step]
    clauses: list[str]
    notes: list[str]  # things the officer must look at


def rupees(value) -> str:
    return f"₹{Decimal(value).quantize(Decimal('0.01')):,}".removesuffix(".00")


def round_rupee(value: Decimal) -> Decimal:
    return value.quantize(Decimal(1), ROUND_HALF_UP)


def full_years(start: date, end: date) -> int:
    return end.year - start.year - ((end.month, end.day) < (start.month, start.day))


def full_months(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day)


def letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())  # OCR often loses the spaces


def line_group(label: str, settings=SETTINGS) -> str | None:
    """Find which group a bill line belongs to. Allows small OCR spelling errors."""
    best, best_score = None, 0.0
    for group, names in settings["line_items"].items():
        for name in names:
            score = SequenceMatcher(None, letters(label), letters(name)).ratio()
            if score > best_score:
                best, best_score = group, score
    return best if best_score >= settings["label_similarity"] else None


def room_limit(claim: Claim, settings=SETTINGS) -> Decimal:
    rule, kind = settings["plans"][claim.plan]["room_limit"], "icu" if claim.is_icu else "normal"
    if "rupees" in rule:
        return Decimal(rule["rupees"][kind])
    return Decimal(claim.sum_insured) * rule["percent_of_sum_insured"][kind] / 100


def waiting_period(claim: Claim, settings=SETTINGS) -> tuple[str, str] | None:
    """Return (reason, clause) when the illness is not covered yet."""
    illness = letters(claim.diagnosis)
    has = lambda words: any(letters(w) in illness for w in words)
    months, need = full_months(claim.policy_start, claim.admission), settings["specific_wait_months"]
    if has(settings["specific_wait_illnesses"]) and months < need:
        return f"{claim.diagnosis} is covered after {need} months. The policy was {months} months old", "3.2"
    days = (claim.admission - claim.policy_start).days
    if days < settings["initial_wait_days"] and not has(settings["accident_words"]):
        return f"Illness in the first {settings['initial_wait_days']} days. The policy was {days} days old", "3.1"
    return None


def calculate(claim: Claim, settings=SETTINGS) -> Result:
    plan = settings["plans"][claim.plan]
    billed = sum((l.amount for l in claim.lines), Decimal(0))
    lines, steps, notes = [], [], []

    wait = waiting_period(claim, settings)
    if wait:
        lines = [LineResult(l.label, l.amount, Decimal(0), wait[0], wait[1], l.page) for l in claim.lines]
        return finish(claim, billed, Decimal(0), lines, steps, notes, settings)

    limit = room_limit(claim, settings)
    over_limit = claim.room_rate > limit
    share = limit / claim.room_rate if over_limit else Decimal(1)
    for l in claim.lines:
        group = line_group(l.label, settings)
        pay, reason, clause = l.amount, "Payable in full", "2.1"
        if group is None or l.amount < 0:
            pay, reason, clause = Decimal(0), "Item not recognised. Held for the officer", ""
            notes.append(f"Check the bill line '{l.label}' ({rupees(l.amount)})")
        elif group == "not_payable":
            pay, reason, clause = Decimal(0), "Non-payable item", "5.1"
        elif group == "room" and over_limit:
            pay = min(l.amount, limit * claim.room_days)
            reason, clause = f"Room limit is {rupees(limit)} a day, charged {rupees(claim.room_rate)}", "4.1"
        elif group == "reduced_with_room" and over_limit:
            pay = round_rupee(l.amount * share)  # each line is rounded: official answers CLM010 and CLM015 need this
            reason, clause = f"Reduced in proportion to room rent ({rupees(limit)} / {rupees(claim.room_rate)})", "4.2"
        lines.append(LineResult(l.label, l.amount, pay, reason, clause, l.page))
    payable = sum((l.payable for l in lines), Decimal(0))

    def reduce_to(amount, reason, clause):
        nonlocal payable
        if amount < payable:
            steps.append(Step(reason, clause, payable - amount))
            payable = amount

    if "cataract" in letters(claim.diagnosis):
        cap = Decimal(plan["cataract_limit"])
        reduce_to(cap, f"Cataract limit {rupees(cap)}", "4.3")
        if re.search(r"both|bilateral", claim.diagnosis, re.I):
            notes.append("Both eyes are mentioned. The cataract limit is per eye, and one eye was used")
    copay = plan["copay"]
    if copay and full_years(claim.date_of_birth, claim.admission) >= copay["from_age"]:
        reduce_to(payable * (100 - copay["percent"]) / 100, f"Co-pay {copay['percent']}%", "6.1")
    reduce_to(Decimal(claim.sum_insured), f"Sum insured {rupees(claim.sum_insured)}", "1.3")
    return finish(claim, billed, payable, lines, steps, notes, settings)


def finish(claim, billed, payable, lines, steps, notes, settings) -> Result:
    total = int(round_rupee(payable))
    clauses = sorted({x.clause for x in lines + steps if x.clause not in ("", "2.1")})
    if claim.fraud_flags or not claim.lines or any(not l.clause for l in lines):
        decision = "query"
    elif total == 0:
        decision = "reject"
    elif set(clauses) <= {"5.1"}:
        decision = small_cut_decision(billed - payable, billed, notes, settings)
    else:
        decision = "partial"
    return Result(decision, total, billed, lines, steps, clauses, notes)


def small_cut_decision(cut, billed, notes, settings) -> str:
    """Only non-payable items were removed. The share of the bill decides (see docs, 'Approve or partial')."""
    percent = round(cut * 100 / billed, 2)
    limit, proven = Decimal(str(settings["approve_if_cut_at_most_percent"])), settings["gold_set_proves"]
    sure_approve = cut <= proven["approve_up_to"]["rupees"] and percent <= Decimal(str(proven["approve_up_to"]["percent"]))
    sure_partial = percent >= Decimal(str(proven["partial_from_percent"]))
    if not sure_approve and not sure_partial:
        notes.append(f"{rupees(cut)} ({percent}%) of non-payable items was removed. Our approve limit is {limit}%, "
                     "which is an assumption: the official answers do not cover this size")
    return "approve" if cut * 100 <= limit * billed else "partial"
