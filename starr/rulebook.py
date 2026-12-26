"""The rules that the program uses, in words, beside the policy clause each one comes from. For the Rules page.

Every amount, percentage, date and list comes from the settings files that also calculate the money, so the page cannot show another value than the one in use.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from starr import clause_reader
from starr.fraud import SETTINGS as FRAUD
from starr.policy_text import clauses
from starr.rules import CHANGED_FROM, SETTINGS, SETTINGS_2027, VERSIONS, VERSIONS_2027, rules_for, rupees


@dataclass
class Rule:
    text: str
    kinds: tuple                                   # what the clause does, see clause_reader.KINDS
    values: set = field(default_factory=set)       # {(10, 'percent'), (61, 'years')}
    names: list = field(default_factory=list)      # what the rule is for
    not_for: list = field(default_factory=list)
    may_name: list = field(default_factory=list)   # also in the clause, but another rule handles it


def rule_for(plan: str, number: str, settings: dict) -> Rule | None:
    """What the program does because of this clause. None: the clause changes no amount."""
    groups = settings["line_items"]
    if number == "1.3":
        when = "before co-pay" if settings.get("sum_insured_before_copay") else "as the last step"
        return Rule(f"Never pays more than the sum insured. This is checked {when}.", ("limit", "definition"))
    if number == "4.1":
        limit = settings["plans"][plan]["room_limit"]
        if "rupees" in limit:
            normal, icu = limit["rupees"]["normal"], limit["rupees"]["icu"]
            return Rule(f"Room limit {rupees(normal)} a day, ICU {rupees(icu)} a day.", ("limit",), {(normal, "rupees"), (icu, "rupees")})
        normal, icu = limit["percent_of_sum_insured"]["normal"], limit["percent_of_sum_insured"]["icu"]
        return Rule(f"Room limit {normal}% of the sum insured a day, ICU {icu}%.", ("limit",), {(normal, "percent"), (icu, "percent")})
    if number == "4.2":
        return Rule(f"When the room costs more than the limit, these are cut in the same proportion: {', '.join(groups['reduced_with_room'])}.",
                    ("reduction",), names=groups["reduced_with_room"], not_for=groups["paid_in_full"], may_name=groups["room"])
    if number == "5.1":
        return Rule(f"Pays nothing for: {', '.join(groups['not_payable'])}.", ("not_payable",), names=groups["not_payable"])
    if number == settings["excluded"]["clause"]:
        return Rule("Pays nothing when the papers clearly say that the treatment is cosmetic. When it only looks cosmetic, or self-inflicted, an officer decides. A foreign place at the top of a bill or discharge summary, or foreign money on a bill, gives a note to the officer.",
                    ("not_payable",), names=["cosmetic treatment", "self-inflicted injury", "treatment outside India"])
    if number == settings["documents"]["clause"]:
        most = FRAUD["papers_within_days"]
        return Rule("Asks for the bill, discharge summary, prescription and member ID, and for lab reports when tests are billed. "
                    f"Papers uploaded more than {most} days after discharge give a note to the officer.", ("documents",), {(most, "days")})
    for wait in settings["waits"]:
        if number == wait["clause"]:
            unit = "months" if "months" in wait else "days"
            named = wait["for"] if isinstance(wait["for"], list) else []
            what = ", ".join(named).capitalize() if named else "An illness"
            but = f" Not for: {', '.join(wait['not_for'])}." if wait.get("not_for") else ""
            return Rule(f"{what}: not paid in the first {wait[unit]} {unit} of the policy.{but}", ("waiting",), {(wait[unit], unit)}, named, wait.get("not_for", []))
    for limit in settings["sub_limits"]:
        if number == limit["clause"]:
            most = limit["rupees"][plan]
            return Rule(f"{limit['for'].capitalize()}: at most {rupees(most)} for each {limit['per']}.", ("limit",), {(most, "rupees")}, [limit["for"]])
    day_care = settings.get("day_care")
    if day_care and number == day_care["clause"]:
        return Rule(f"Day-care claims have no room limit and no cut in proportion to it. All other rules stay. The papers show dates, not hours, so the program accepts at most {day_care['most_nights']} night.",
                    ("covered",), names=day_care["procedures"], not_for=["room-rent capping and its proportionate deduction"])
    copays = [c for c in settings["plans"][plan]["copays"] if c["clause"] == number]
    if copays:
        c = copays[0]
        rule = Rule(f"Takes a co-pay of {c['percent']}%", ("copay",), {(c["percent"], "percent")})
        if "from_age" in c["when"]:
            rule.text += f" when the patient is {c['when']['from_age']} or older at admission"
            rule.values.add((c["when"]["from_age"], "years"))
        if c["when"].get("network") is False:
            most = settings["copay_most_percent"]
            rule.text += f" when the hospital is outside the network. All co-pays together are at most {most}%"
            rule.values.add((most, "percent"))
        return Rule(rule.text + ".", rule.kinds, rule.values)
    if number == "7.4":
        return Rule("Compares the documents with each other and with earlier claims. A difference gives a warning and stops the claim for an officer. The program never rejects for fraud by itself.", ("fraud",))
    if number == "6.1":
        return Rule("Takes no co-pay.", ("no_copay",))
    return None


def meanings(result: dict, words: dict[str, str], readings: dict) -> dict[str, str]:
    """What the AI read in the clauses of one claim. Only the ones that agree with the rules that made the amount."""
    plan, admission = (result.get("policy") or {}).get("plan"), (result.get("fields") or {}).get("admission_date")
    if plan not in SETTINGS["plans"]:
        return {}
    settings, out = rules_for(date.fromisoformat(str(admission)) if admission else None), {}
    for number, text in words.items():
        reading = readings.get(clause_reader.key(text))
        if clause_reader.compare(text, reading, rule_for(plan, number, settings))["state"] == "agrees":
            out[number] = clause_reader.in_words(reading)
    return out


def book(today: date, readings: dict) -> dict:
    """Everything on the Rules page: both sets of rules, for every plan, with the AI reading of each clause."""
    sets = []
    for settings, versions, start, end in ((SETTINGS, VERSIONS, None, CHANGED_FROM - timedelta(1)), (SETTINGS_2027, VERSIONS_2027, CHANGED_FROM, None)):
        plans = {}
        for plan in settings["plans"]:
            rows = []
            for number, text in (clauses(plan) | settings.get("clause_texts", {})).items():
                rule, reading = rule_for(plan, number, settings), readings.get(clause_reader.key(text))
                rows.append({"number": number, "text": text, "rule": rule.text if rule else None, "new": number in settings.get("clause_texts", {}),
                             "reading": reading and {"words": clause_reader.in_words(reading), "quote": reading["quote"]}, "check": clause_reader.compare(text, reading, rule)})
            plans[plan] = rows
        sets.append({"from": start and str(start), "until": end and str(end), "versions": versions, "plans": plans,
                     "in_use": (start is None or start <= today) and (end is None or today <= end)})
    return {"today": str(today), "sets": sets}
