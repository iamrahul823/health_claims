"""Puts sample claims in the list, so that a visitor can see what the program was tested with.

They have their own tab. They are never compared with other claims, they wait for all others and they do not count in the turnaround numbers.

    python -m starr.samples FOLDER PREFIX
FOLDER has claims.json: a list of {"claim_id", "policy_number", "network", "files"}, and the files are named from FOLDER.
"""
import json
import os
import secrets
import sys
from pathlib import Path

from starr.store import Store


def load(store: Store, folder: Path, prefix: str) -> int:
    """Returns how many claims are new. A claim that is already in the list is left as it is."""
    new = 0
    for claim in json.loads((folder / "claims.json").read_text(encoding="utf-8")):
        claim_id = f"{prefix}-{claim['claim_id']}"
        if store.claim(claim_id):
            continue
        batch, names = secrets.token_hex(8), []
        (store.folder / "uploads" / batch).mkdir(parents=True)
        for n, file in enumerate(claim["files"], 1):
            names.append(f"{batch}/{n:02}_{Path(file).name}")
            (store.folder / "uploads" / names[-1]).write_bytes((folder / file).read_bytes())
        store.add(claim_id, claim["policy_number"], {"uploads": names, "network": claim.get("network"), "claim_type": "hospitalisation", "policy_number": claim["policy_number"]}, source="sample")
        new += 1
    return new


if __name__ == "__main__":
    print(load(Store(os.environ.get("STARR_DATA", "data")), Path(sys.argv[1]), sys.argv[2]), "new sample claims")
