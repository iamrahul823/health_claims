# Starr claims copilot

Helps a health insurance officer decide a hospital claim. It works out the payable amount and gives a reason and a policy clause for every deduction. The officer makes the final decision.

AI reads the pages, ordinary code calculates the money, a person decides.

## What works today

This is work in progress. The money rules and the fraud checks are finished. They are not connected to page reading yet.

| Part | State |
|---|---|
| Money rules (`starr/rules.py`) | Built. Matches all 20 claims in the official gold set on decision, payable amount, total and clauses |
| Disease recognition (`starr/diseases.py`) | Built. Uses the ICD-10 code, the name and the operation |
| Fraud checks (`starr/fraud.py`) | Built. Finds the 7 problem claims we identified in the 60 sample claims and flags no other |
| Page reading, officer screen, core system adapter, test API | Not built yet |

## How an amount is calculated

The claim is checked first. Missing or conflicting information gives `query`, never a payment without an officer. Then the rules run in a fixed order: waiting period, non-payable items, room limit, proportionate deduction, disease limit, co-pay, sum insured. No AI is involved, so the same claim always gives the same answer.

Limits, percentages and item names are in `starr/settings/policy_rules.json`, separate from the code.

One value there is our assumption, because the policy does not give it. A claim is approved instead of marked partial when non-payable items are the only cut and they are at most 5% of the bill.

## How fraud is found

| Flag | Raised when |
|---|---|
| `duplicate_bill` | The bill number is already in an earlier claim, at least 80% of the amounts match an earlier bill from the same hospital, or the same patient was already in hospital on those days |
| `impossible_dates` | Discharge before admission, room days that do not fit the dates, a future date, admission before the policy started, or pages that disagree on the dates |
| `total_mismatch` | The lines do not add up to the printed total, or two copies of a bill differ |
| `name_age_mismatch` | Another name, age, sex, date of birth or policy number on any page |

A red signal makes the claim a `query`. Small differences, such as one misread letter in a name, are notes for the officer.

## Run the tests

Python 3.13, with no packages to install.

```
python -m unittest -v
```

The gold set test needs the challenge claims pack in `dataset/`, with `gold_set_20.json` directly inside. The two fraud tests on the 60 sample claims need page data made from the pack. Without these files those tests are skipped and the others still run. `tests/data/claims_60.json` holds the claim details we read from the pack.
