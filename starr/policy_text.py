"""The exact words of each policy clause, read from the policy PDFs. Shown beside every deduction."""
import os
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import pymupdf

from starr.rules import rules_for


def split_clauses(text: str) -> dict[str, str]:
    text = re.sub(r"\s+", " ", text)
    marks = [m for m in re.finditer(r"(?<![\d.])([1-9])\.(\d)\s+(?=[A-Z])", text)]
    out = {}
    for m, after in zip(marks, marks[1:] + [None]):
        words = text[m.end(): after.start() if after else None]
        out[f"{m[1]}.{m[2]}"] = re.sub(r"\s+[1-9]\. [A-Z][a-z]+(?: [a-z]+)*\s*$", "", words).strip()  # the next section title
    return out


@lru_cache
def clauses(plan: str) -> dict[str, str]:
    """{'4.1': 'Room rent limit. ...'} for SMART, FAMILY or SENIOR. Empty when the PDF is not on this server."""
    path = Path(os.environ.get("STARR_POLICIES") or "dataset/policies") / f"{plan.lower()}_policy_wording.pdf"
    if plan not in ("SMART", "FAMILY", "SENIOR") or not path.exists():
        return {}
    with pymupdf.open(path) as document:
        return split_clauses("\n".join(p.get_text() for p in document))


def clauses_for(result: dict) -> dict[str, str]:
    """The clauses for one claim: its policy, and the changes when it was admitted after they started."""
    admission = (result.get("fields") or {}).get("admission_date")
    rules = rules_for(date.fromisoformat(str(admission)) if admission else None)
    return clauses((result.get("policy") or {}).get("plan") or "") | rules.get("clause_texts", {})
