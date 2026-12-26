"""Recognise the disease from its ICD-10 code, its name and the operation. No AI in this file.

The code is trusted first, because one wrong letter in a name can hide a waiting period.
When the code and the name disagree, the result is a doubt for the officer, not a guess.
"""
import json
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

DISEASES = json.loads((Path(__file__).parent / "settings" / "diseases.json").read_text(encoding="utf-8"))
GROUPS = DISEASES["groups"]


@dataclass
class Disease:
    groups: set[str]       # everything the claim shows, for example {"cataract"}
    main: set[str]         # proved by the code or the operation, or by the name when there is no code
    code: str              # "H25.9" is kept as "H259"; "" when there is no readable code
    doubts: list[str]      # reasons why we are not sure


def plain(text) -> str:
    """Lower case. Inside a word, the digits 0 and 1 are read as the letters o and l (an OCR error)."""
    text = unicodedata.normalize("NFC", str(text or "")).lower()
    return re.sub(r"[^\W\d_]*[01][^\W\d_]+|[^\W\d_]+[01]", lambda m: m[0].replace("0", "o").replace("1", "l"), text)


def squash(text) -> str:
    return re.sub(r"[^a-z\u0900-\u097F]", "", plain(text))


def words(text) -> list[str]:
    return re.findall(r"[a-z\u0900-\u097F]+", plain(text))


def known_words() -> set[str]:
    named = [n for rule in GROUPS.values() for key in ("names", "short", "operations") for n in rule.get(key, [])]
    found = {w for n in named for w in words(n) if len(w) >= 4}
    return found | {w + "s" for w in found} | set(DISEASES["joining_words"])


KNOWN = known_words()


def split_joined(name: str) -> str:
    """Put back spaces lost in reading: 'Denguefever' becomes 'Dengue fever'. No letter is changed.

    A word is split only when all its parts are known words. 'Heartburn' is a known word itself, so it stays."""
    def split(word: str) -> list[str] | None:
        if word.lower() in KNOWN:
            return [word]
        for end in range(len(word) - 2, 1, -1):  # the longest known word first
            if word[:end].lower() in KNOWN and (rest := split(word[end:])):
                return [word[:end], *rest]
        return None
    return re.sub(r"[A-Za-z]{6,}", lambda m: " ".join(split(m[0]) or [m[0]]), name)


def read_code(text) -> str:
    """Find an ICD-10 code. Letters O, I and L in the number part are read as 0 and 1."""
    found = re.search(r"\b([A-Z])\s?([0-9OIL]{2})(?:\s?\.\s?([0-9OIL]{1,2}))?\b", str(text or "").upper())
    if not found or not re.search(r"\d", found[0]):
        return ""
    number = (found[2] + (found[3] or "")).translate(str.maketrans("OIL", "011"))
    return found[1] + number


@lru_cache(maxsize=20000)
def contains(text: str, name: str) -> bool:
    """Is the name in the text? Spaces do not matter and a small spelling error is allowed."""
    text, name = squash(text), squash(name)
    if name in text:
        return True
    for size in range(len(name) - 1, len(name) + 2):
        for start in range(max(1, len(text) - size + 1)):
            if SequenceMatcher(None, text[start:start + size], name).ratio() >= DISEASES["name_similarity"]:
                return True
    return False


def has_word(text: str, word: str) -> bool:
    # A long word may be joined to its neighbour ("Fractureofradius"). A short one must stand alone:
    # "burn" is not in "heartburn".
    return word in words(text) or (len(word) >= 8 and word in squash(text))


def groups_in(text: str, names_key="names", short_key="short") -> set[str]:
    found = set()
    for group, rule in GROUPS.items():
        checked = text
        for phrase in rule.get("not_when", []):
            checked = re.sub(phrase, " ", plain(checked))
        if any(contains(checked, n) for n in rule.get(names_key, [])) or any(has_word(checked, w) for w in rule.get(short_key, [])):
            found.add(group)
    return found


def split_past(text: str) -> tuple[str, str]:
    """Separate what the patient has now from old or absent conditions ('no trauma', 'history of cataract')."""
    now, past = [], []
    for part in re.split(r"[,;&+]|\bwith\b|\band\b", plain(text)):
        is_past = any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", part) for w in DISEASES["past_or_absent"])
        (past if is_past else now).append(part)
    return " ".join(now), " ".join(past)


def identify(diagnosis, icd="", procedure="", important=frozenset()) -> Disease:
    """'important' names the groups that change the money. A doubt is raised only when one of them is involved."""
    code = read_code(icd) or read_code(diagnosis)
    name = re.sub(r"\(.*?\)", " ", str(diagnosis or ""))
    name = re.sub(r"(?<!\S)#\s*(?=[A-Za-z])", "fracture ", name)  # doctors write # for a fracture
    now, past = split_past(name)
    by_code = {g for g, rule in GROUPS.items() if any(code.startswith(c) for c in rule["icd"])} if code else set()
    by_name = groups_in(now)
    by_operation = groups_in(str(procedure or ""), "operations", "operations_short") if procedure else set()
    doubts = []

    if not code and not squash(name):
        doubts.append("The diagnosis is missing")
    elif not code and not by_name and not by_operation:  # the operation can say enough: "TLH" for "multiple fibroid uterus"
        if set(words(name)) & set(DISEASES["unclear_names"]):
            doubts.append(f"'{name.strip()}' does not say which kind it is, and there is no disease code")
        else:
            doubts.append(f"The disease '{name.strip()}' was not recognised, and there is no disease code")
    if code:
        # Knee replacement and hysterectomy have no code of their own, so any code can go with them.
        named = {g for g in by_name if GROUPS[g]["icd"]}
        if named and not named & by_code and (named | by_code) & important:
            doubts.append(f"The code {code} and the name '{name.strip()}' do not describe the same disease")
    proved = by_operation & important
    if proved and by_code & important and not proved & by_code:
        doubts.append(f"The operation '{procedure}' does not fit the code {code}")
    old = groups_in(past) & important - by_code - by_name if squash(past) else set()
    if old - {"accident"}:
        doubts.append(f"'{past.strip()}' is mentioned as old or absent. Check that it was not treated now")

    main = by_operation | (by_code if code else by_name)
    return Disease(by_code | by_name | by_operation, main, code, doubts)
