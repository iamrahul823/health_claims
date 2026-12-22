# Starr claims copilot

Helps a health insurance officer decide a hospital claim. It works out the payable amount and gives a reason and a policy clause for every deduction. The officer makes the final decision.

AI reads the pages, ordinary code calculates the money, a person decides.

## What works today

This is work in progress. An officer can upload a claim, check every number against the scanned page and send a decision to the core system. There is no public server yet.

| Part | State |
|---|---|
| Money rules (`starr/rules.py`) | Built. Matches all 20 claims in the official gold set on decision, payable amount, total and clauses |
| Disease recognition (`starr/diseases.py`) | Built. Uses the ICD-10 code, the name and the operation |
| Fraud checks (`starr/fraud.py`) | Built. Finds the 7 problem claims we identified in the 60 sample claims and flags no other |
| Page reading (`starr/reader.py`, `starr/pages.py`) | Built. PaddleOCR reads the text, ordinary code finds the page type, fields and bill lines with their place on the page |
| Core system adapter (`starr/core_system.py`) | Built. Gets the policy, sends the officer's decision once and reads its status back |
| Queue, retries, audit trail (`starr/pipeline.py`, `starr/store.py`) | Built |
| Test API (`starr/api.py`) | Built |
| Officer screen (`starr/web/`, `starr/officer.py`) | Built. Claim list, upload, review, decision, turnaround and audit trail |
| Login and roles (`starr/auth.py`) | Built. Officer and supervisor |
| AI explanations of clauses, handwritten Hindi, public server | Not built yet |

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

## The officer screen

The scanned pages lie on the left, the numbers on the right. Choose a number, and its page comes forward with the exact place marked. Each deduction shows its clause, quoted from the policy PDF.

- The officer must tick every warning before deciding, and must give a reason to change a proposal.
- An officer can only recommend a rejection. A supervisor confirms it, and only then does it go to the core system.
- A supervisor can open a decided claim again. The earlier decision stays in the record.
- Turnaround shows how long claims take. The audit trail is for supervisors.

It is plain HTML, CSS and JavaScript, with no framework and no files from other sites. Animations stop when the computer asks for reduced motion.

## Security

| Risk | Protection |
|---|---|
| Guessed or stolen passwords | scrypt hashes, a limit on wrong attempts, sessions that end after 30 idle minutes or 10 hours |
| Code hidden in a document or a name | Strict content security policy, and values are shown only as text |
| A file link that points into our own network | The address is checked once and the connection goes to that same address |
| Huge or broken files | Limits on size, pages, pixels and time |
| A changed audit record | Each record seals the one before it, and the database refuses changes and deletions. Someone who controls the whole server could still rebuild the chain |
| A changed result through the test API | The API cannot change uploaded or decided claims |

The test API has no login, because the brief defines it that way. Keep `STARR_EVAL_API=0` unless it is needed.

## When something goes wrong

A failure on our side is never reported as fraud.

| Problem | What happens |
|---|---|
| A dead link, a broken file or an unreadable page | The other pages are used, and the claim becomes a `query` with the reason |
| A page seems to show fraud | It is read a second time at another size. If the two readings differ, the officer looks at it and no fraud flag is raised |
| The core system loses the session, is busy or does not answer | New login and up to five more tries. After that the claim is a `query` |
| The server stops during a claim | The claim goes back to the queue at the next start |
| The same claim is sent twice | The first result is returned |
| An error in our program | Three tries, then the status is `failed`, and the next claim continues |

## Run the server

Python 3.13. Copy `.env.example` to `.env` and fill it in.

```
python -m pip install -r requirements.txt -r requirements-reader.txt
python -m uvicorn starr.api:app --env-file .env
```

Open http://127.0.0.1:8000. Accounts are made on the server only, and the command asks for the password:

```
python -m starr.auth add asha officer "Asha Verma"
python -m starr.auth add ravi supervisor "Ravi Nair"
```

If you changed `STARR_DATA`, set it in the shell for this command too. Clause quotes need the three policy PDFs, see `STARR_POLICIES`. On a public server, use HTTPS and set `STARR_PUBLIC_URL`, so that the login cookie is sent only over HTTPS.

The first claim takes longer, because the reading model must load. Use one server process: claims are handled in order of arrival, so that a duplicate is found on the later claim.

## Run the tests

```
python -m unittest -v
```

The tests use a pretend reader and a pretend core system. They need `requirements.txt`, but not the reading model or the internet.

On 22 December 2026, all 60 sample claims went through the test API with the real reading model and the SOAP sandbox. The 20 official claims were right on decision, amount and all five fields. Half of the claims took 7 seconds or less and the slowest took 16.3, with a GTX 1650 graphics card.

The gold set test needs the challenge claims pack in `dataset/`, with `gold_set_20.json` directly inside. The two fraud tests on the 60 sample claims need page data made from the pack. Without these files those tests are skipped and the others still run. `tests/data/claims_60.json` holds the claim details we read from the pack.
