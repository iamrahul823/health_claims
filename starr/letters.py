"""Letters to the patient: a query, or a decision with its reasons. No AI in this file.

Every sentence comes from settings/letters.json, in English and in Hindi. The code only chooses sentences and fills in
values that are on the officer's screen. The letter never says what we suspect and never names another claim.
"""
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

TEXT = json.loads((Path(__file__).parent / "settings" / "letters.json").read_text(encoding="utf-8"))
MONTHS = {"en": "January February March April May June July August September October November December".split(),
          "hi": "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split()}


def rupees(value) -> str:
    """Indian groups: 1,20,000."""
    whole, _, part = f"{abs(Decimal(value)):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = re.sub(r"(?<=\d)(?=(?:\d\d)+$)", ",", head)
    return ("-" if Decimal(value) < 0 else "") + "₹" + (f"{groups},{tail}" if head else tail) + (f".{part}" if part != "00" else "")


def day(text, language) -> str:
    d = date.fromisoformat(str(text)[:10])
    return f"{d.day} {MONTHS[language][d.month - 1]} {d.year}"


def asks(result: dict, to_check: list[str]) -> tuple[list[dict], list[str]]:
    """What a query letter can ask for: [{id, en, hi, on}], and the warnings that no sentence covers."""
    out, left = {}, []

    def add(key, texts, on=True, values=None):
        values = values or {}
        out.setdefault(key, {"id": key, "on": on} | {lang: texts[lang].format(**{k: v[lang] if isinstance(v, dict) else v for k, v in values.items()}) for lang in ("en", "hi")})

    for d in result.get("missing", []):
        add(f"document:{d['kind']}", TEXT["documents"][d["kind"]], d["sure"])
    flags = {s["message"]: s["flag"] for s in result.get("signals", []) if s["level"] == "red"}
    kinds = {p["file"]: p["kind"] for p in result.get("pages", [])}
    for message in to_check:
        for ask in TEXT["asks"]:
            if message in flags:
                if ask.get("flag") == flags[message]:
                    add(ask["id"], ask)
                    break
                continue
            found = re.search(ask["when"], message) if "when" in ask else None
            if found:
                values = found.groupdict()
                if "page" in values:
                    if values["page"] not in kinds:
                        continue
                    values["page"] = TEXT["pages"][kinds[values["page"]]]
                add(ask["id"] + "".join(f":{v}" for v in found.groupdict().values()), ask, values=values)
                break
        else:
            left.append(message)
    return list(out.values()), left


def table(result: dict, language: str) -> dict:
    """The items that were cut, one row for the rest, the deductions on the whole claim, and the total."""
    w = lambda k: TEXT["words"][k][language]
    reason = lambda x: (TEXT["clauses"].get(x["clause"]) or {}).get(language) or x["reason"]
    clause = lambda x: f"{reason(x)} ({x['clause']})" if x["clause"] else reason(x)
    cut = [l for l in result["lines"] if Decimal(l["payable"]) != Decimal(l["billed"])]
    full = sum((Decimal(l["billed"]) for l in result["lines"] if l not in cut), Decimal(0))
    rows = [[l["label"], rupees(l["billed"]), rupees(l["payable"]), clause(l)] for l in cut]
    if full:
        rows.append([w("other"), rupees(full), rupees(full), ""])
    rows += [[w("whole"), "", rupees(-Decimal(s["deducted"])), clause(s)] for s in result["steps"]]
    return {"head": [w("item"), w("billed"), w("payable"), w("reason")], "rows": rows, "total": [w("total"), rupees(result["fields"]["total_billed"]), rupees(result["payable_amount"]), ""]}


def letter(kind: str, language: str, claim: dict, result: dict, clauses: dict[str, str], today: str, chosen: list[dict] = (), extra="", decision: dict | None = None) -> dict:
    """The letter in parts, so the screen and the printed page show the same. 'claim' has claim_id, policy_number and reference."""
    w = lambda k, **v: TEXT["words"][k][language].format(**v)
    t = lambda k, **v: TEXT["text"][k][language].format(**v)
    f = result["fields"]
    name = f.get("patient_name") or (result.get("policy") or {}).get("name")
    hospital = next((p["fields"]["hospital"] for p in result["pages"] if p["kind"] in ("bill", "discharge") and p["fields"].get("hospital")), None)
    about = [[w("date"), day(today, language)], [w("claim"), claim["claim_id"]], [w("policy"), claim["policy_number"]]]
    about += [[w("patient"), name]] if name else []
    about += [[w("hospital"), hospital]] if hospital else []
    if f.get("admission_date") and f.get("discharge_date") and kind != "query":
        about.append([w("stay"), w("to", a=day(f["admission_date"], language), b=day(f["discharge_date"], language))])
    if claim.get("reference"):
        about.append([w("reference"), claim["reference"]])
    parts, extra = [{"text": w("greeting", name=name or w("customer"))}], " ".join(extra.split())
    if kind == "query":
        parts += [{"text": t("query_start")}, {"list": [a[language] for a in chosen] + ([extra] if extra else [])}, {"text": t("query_end")}]
    else:
        pay, billed = decision["payable"], f["total_billed"]
        parts.append({"text": t(kind, pay=rupees(pay), billed=rupees(billed))})
        usual = kind == result["decision"] and pay == result["payable_amount"]  # otherwise the officer changed it, and our table does not explain the amount
        used = set(result["clauses"]) if usual else {decision["clause"]} - {""}
        if usual and used:
            parts.append({"table": table(result, language)})
        if not usual and kind != "reject":
            parts.append({"text": t("changed", pay=rupees(pay))})
        if extra:
            parts.append({"text": extra})
        quotes = [{"quote": clauses[c], "source": w("clause", n=c)} for c in sorted(used) if c in clauses]
        if quotes and kind != "approve":
            parts += [{"text": t("wording")}, *quotes]
        if kind != "approve" or pay < billed:
            parts.append({"text": t("complain")})
    parts.append({"text": f"{w('close')}\n{w('desk')}"})
    return {"language": language, "kind": kind, "title": TEXT["titles"][kind][language], "about": about, "parts": parts}


def needs_words(kind: str, result: dict, decision: dict | None) -> bool:
    """The officer changed the amount or the decision: the letter must say why in the officer's own words."""
    return kind != "query" and (kind, decision["payable"]) != (result["decision"], 0 if kind == "reject" else result["payable_amount"])
