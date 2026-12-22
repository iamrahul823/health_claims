# Starr claims copilot

Helps a health insurance officer decide a hospital claim. It works out the payable amount and gives a reason and a policy clause for every deduction. The officer makes the final decision.

AI reads the pages, ordinary code calculates the money, a person decides.

## What works today

This is work in progress. Only the money rules are finished.

| Part | State |
|---|---|
| Money rules (`starr/rules.py`) | Built. Matches all 20 claims in the official gold set on decision, payable amount, total and clauses |
| Page reading, fraud checks, officer screen, core system adapter, test API | Not built yet |

## How an amount is calculated

The rules run in a fixed order: waiting period, non-payable items, room limit, proportionate deduction, cataract limit, co-pay, sum insured. No AI is involved, so the same claim always gives the same answer.

Limits, percentages and item names are in `starr/settings/policy_rules.json`, separate from the code.

One value there is our assumption, because the policy does not give it. A claim is approved instead of marked partial when non-payable items are the only cut and they are at most 5% of the bill.

## Run the tests

Python 3.13, with no packages to install.

```
python -m unittest -v
```

The gold set test needs the challenge claims pack in `dataset/`, with `gold_set_20.json` directly inside. Without it that test is skipped and the others still run. `tests/data/claims_60.json` holds the claim details we read from the pack.
