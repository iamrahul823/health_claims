# Starr claims copilot

A health insurance officer opens a hospital claim and finds the pages already read, the payable amount worked out, and every deduction tied to a policy clause and a place on the bill. The officer decides.

**Live: https://starr-claims.duckdns.org**

![A claim open on the officer screen. The nursing charge is selected, marked on the bill, and shown with clause 4.2](docs/images/claim.png)

*An invented claim. The room cost ₹9,000 a day and the policy pays ₹6,000, so nursing is paid in the same proportion: ₹2,400 of ₹3,600.*

## The problem

Starr's officers read 40,000 claims a month, 10 to 40 pages each, and a decision takes four days. Most of the work is finding a few numbers, applying the same clauses to them and noticing when two pages disagree. A tool that does this is only useful if the officer can check it faster than doing the work again.

## How it works

![Architecture: five steps from scanned pages to a proposal, the AI models they use, and the links to the officer and the core system](docs/images/architecture.svg)

*Architecture. Yellow marks the only places where an AI model works.*

Models turn pictures into text and answer the officer's questions. They never calculate an amount or decide a claim. Ordinary code does the arithmetic, so the same claim always gives the same answer and every step can be tested.

A bill has to prove that it was read correctly: its lines must add up to its printed total. If they do not, or if a value is missing or two pages disagree, the claim goes to the officer as a query. When the reader itself was unsure, the program asks the officer to look and does not call it fraud.

Everything runs on one server in Mumbai. No page is sent to an outside AI service.

## Try it

Test logins for the live link:

| Role | Name | Password | Can do |
|---|---|---|---|
| Officer | `judge` | `local-demo-only-1` | Upload, correct and decide claims |
| Supervisor | `judge2` | `local-demo-only-1` | Also confirm a rejection and see the audit trail |

Every patient on the site is invented. Please do not upload papers of real patients.

1. Open a claim and choose any amount. Its place on the bill is marked, and the clause opens as quoted text.
2. Open the claim for policy STH2402368. One of its pages belongs to another person.
3. Open **Rules** to see each clause beside what the program does, before and after 1 January 2027.
4. Upload your own files under **New claim**. An English claim takes about half a minute, a Hindi one about four minutes.

## Results

"Right" means that the decision, the amount and the warnings all match the expected answer. "To an officer" means that the program did not trust its own reading and asked for a person. "Wrong" means a false or missing warning, or a wrong payment.

| Claims | Seen while building? | Right | Right decision, other amount | To an officer | Wrong |
|---|---|---:|---:|---:|---:|
| Official gold set, 20 | Yes | 20 | 0 | 0 | 0 |
| Blind test, first try, 38 | No | 1 | 4 | 18 | 15 |
| Second blind test, first try, 18 | No | 2 | 2 | 11 | 3 |
| The 38 blind claims again, after repairs | Yes | 32 | 1 | 4 | 1 |

The gold set made the program look finished. The first blind test, with bill layouts it had never met, showed that it was not: it found the amounts by column headings that it knew. We rebuilt that part and tested again with new claims. It read more of them, and it still sent most to an officer.

One claim in the second test was approved for ₹77,505 when the bill was ₹91,505. A line had not been read, and the program only noted that the total did not match. Such a bill now always goes to an officer. Since then no test claim has been approved with a wrong amount.

[docs/results.md](docs/results.md) has every set, the time and cost of a claim, and how to repeat the measurement.

### Change request: day care and hospitals outside the network

For admissions from 1 January 2027, day care has no room limit and a hospital outside the network adds a 15% co-pay, with at most 30% in total. The admission date chooses the rules, so claims already in the queue keep theirs. Details are in the [changelog](CHANGELOG.md).

| Ten new claims, 24 December 2026 | Before | After |
|---|---:|---:|
| Fully right | 0 | 10 |
| Decision right | 1 | 10 |
| Amount right, of the 9 with a fixed amount | 3 | 9 |
| Sample claims with a changed result, of 60 | | 0 |

## Feature status

| Part of the brief | Status | Not done |
|---|---|---|
| M1 Discovery and pilot plan | [Written](docs/plan.md) | Talks with real officers |
| M2 Reading pages | Works for scans, photos, PDFs and new bill layouts | Tests with photos from a real phone |
| M3 Payable amount | Works for all three policies, with a clause for each deduction | Starr's answer on the 5% line (see Limits) |
| M4 Fraud checks | All four flags of the brief | An altered amount with a matching altered total |
| M5 Officer screen | Works, with corrections, letters and hospital replies | |
| M6 Core system | Policy lookup, retries, and each decision sent once | |
| M7 Change request | Works, by admission date | |
| G1 Measurement | Two scripts in `evals/` | The blind claims are not published |
| G2 Audit trail | Works, sealed row by row | |
| Bonus: Hindi handwriting | Partly. The weakest feature | |
| Bonus: assistant for one claim | Works, 29 to 96 seconds when the model is needed | |
| Bonus: Docker Compose | Works. The live version runs this way | |

## Limits

- Handwritten Hindi is the weakest part. Of ten Hindi test claims, five were right, four went to an officer and one missed a warning.
- A blurred or distant photo can cause a false warning. Photos taken with a real phone have not been tested.
- If someone alters an amount and also the total, the bill still adds up and the program does not notice.
- The policy does not say when a small deduction still counts as "approve". We use 5% of the bill. Starr has to confirm it.
- One server with four processors is enough for a demonstration, not for 40,000 claims a month. [The plan](docs/plan.md) covers the pilot and capacity.

## Run it

Python 3.13. Copy `.env.example` to `.env` and fill it in. The policy PDFs and sample claims come from the challenge pack and go in `dataset/`.

```
python -m pip install -r requirements.txt -r requirements-reader.txt
python -m starr.auth add asha officer "Asha Rao"
python -m uvicorn starr.api:app --env-file .env
python -m unittest
```

On a server, set `STARR_SITE` in `.env` and run `docker compose up -d --build`. The Hindi reader and the assistant need model files in `models/`; without them the rest still works.

## AI usage log

This project was built with Claude Code. It wrote most of the code, tests and text. The author chose the scope and the models, and decided the open policy questions.

| Date | What AI did | How it was checked |
|---|---|---|
| Until 22 Dec | Wrote the money rules, page reading, SOAP link, officer screen, assistant and Hindi reading | The 20 official answers and unit tests |
| 24 Dec | Wrote the change request | Ten new claims, before and after. The 60 sample claims had to give the same result |
| 25 Dec | Separate agents wrote 56 blind claims without seeing the code | Another agent solved the first 38 from the papers alone and agreed with every answer |
| 25 to 26 Dec | Rebuilt the bill reader, set up the server and wrote these pages | All tests, and every blind claim read again |

The program itself uses PaddleOCR, IndicOCR and Qwen3-VL-4B, all on our own server.

## Where to look

| File | What is there |
|---|---|
| [`starr/rules.py`](starr/rules.py) | Every rupee. Limits are in `starr/settings/` |
| [`starr/any_layout.py`](starr/any_layout.py) | Reading a bill with an unknown layout |
| [`starr/fraud.py`](starr/fraud.py) | Duplicate bills, impossible dates, wrong totals, another person |
| [`starr/pipeline.py`](starr/pipeline.py) | The queue and the order of the steps |
| [`starr/core_system.py`](starr/core_system.py) | SOAP sessions, retries, one decision sent once |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Diagram, data model, trade-offs, fraud rules, security, failures |
