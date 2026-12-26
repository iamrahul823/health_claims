# Results

Measured on 26 December 2026 on the live version: one Google Cloud server in Mumbai with four processors, 15 GB of memory and no graphics card.

On new claims in the style of the challenge, the program was right on 74 of 80 at the first try and sent the other 6 to an officer. With other bill designs it was right on 16 of 26 and sent 10 to an officer. None of the 106 claims was paid or rejected wrongly. Handwritten Hindi is still the weak part: half of those claims needed an officer.

## New claims, first try

AI agents wrote 106 claims in three rounds: 36, 40 and 30. The third round tests the change request: 24 of its claims were admitted in 2027, and 6 in late 2026, when the old rules still apply. They had the policy, a guide and pages from five sample claims, but not our code or the official answers. For each round a second agent solved the claims from the pages alone and agreed with every decision, amount and warning. We saved each first score before we changed anything.

| First try on the live server | Claims | Right | To an officer | Paid or rejected wrongly |
|---|---:|---:|---:|---:|
| Round 1, style of the challenge | 24 | 24 | 0 | 0 |
| Round 1, other designs | 12 | 9 | 3 | 0 |
| Round 2, style of the challenge | 26 | 22 | 4 | 0 |
| Round 2, other designs | 14 | 7 | 7 | 0 |
| Round 3, change request, style of the challenge | 30 | 28 | 2 | 0 |
| **All rounds** | **106** | **90** | **16** | **0** |

Of the 16 claims that went to an officer, 4 also had a false fraud warning, all in round 2 with a new bill design.

| Also measured | Result |
|---|---:|
| Planted problems found | 18 of 18 |
| Admitted in 2027, with the changed rules | 31 of 39 right, 8 to an officer. In round 3 alone, 22 of 24 |
| Fields right: name, both dates, diagnosis, total | 521 of 530 |
| Median time for a claim | 24 s, 25 s and 26 s |

What went wrong, and what we repaired:

| Round | Cause | Kind |
|---|---|---|
| 1 | The same room printed again for each day: the limit was counted for one day | Calculation |
| 1 | "Lithotripsy (ESWL) procedure" not recognised as a day-care treatment | Item name |
| 1 | The Hindi word before "(Diagnosis)" was lost | Reading |
| 2 | ICU and ward on one bill, with both rates in one line of text | Reading |
| 2 | "Procedure charges", "CT angiography" and "Dialyser" not recognised | Item name |
| 2 | A bill over two pages with a page total or a running balance | Reading, false warning |
| 2 | Text from the next column taken for the name or the policy number | Reading, false warning |
| 2 | The next dialysis of the same patient called a copy of the last one | Fraud check, false warning |
| 3 | ICU and ward on one bill, with a comma between them | Reading |
| 3 | "Sedation charges" not recognised | Item name |

After the repairs all 106 are right, but they are no longer unseen.

Three limits of this test. In round 1 the writing agent could see the titles of our working notes, though not their content or the code. In round 2, four claims used an invented person who was in hospital on the same days in an older test set, so the server also called them duplicates; we count them as compared only with their own set. And three of the nine field differences are deliberate: when the printed discharge date is before the admission, we give the admission date plus the room days, as the official answer to CLM016 does.

## Sample claims from the challenge pack

All 60 claims were read again from their scans on the server. Official answers exist for 20 of them.

| The 20 claims with an official answer | Result |
|---|---:|
| Decision right | 20 of 20 |
| Payable amount right | 20 of 20, error ₹0 |
| Policy clauses cited, the same set as the official answer | 20 of 20 |
| Fields right: name, both dates, diagnosis, total | 100 of 100, F1 1.00 for each field |
| Problems named in the official reasons | 2 of 2 flagged, no other flags |

| Time for one claim, all 60 | Median | 9 of 10 within | Longest |
|---|---:|---:|---:|
| Fetching the files | 1.8 s | 2.3 s | 2.8 s |
| Reading the pages | 21.9 s | 28.0 s | 35.9 s |
| Waiting for the core system after the reading | 0.0 s | 0.0 s | 0.1 s |
| Fraud checks | 0.0 s | 0.0 s | 17.9 s |
| Money rules | 0.1 s | 0.2 s | 0.2 s |
| Whole claim | 24.8 s | 32.1 s | 39.3 s |

The longest fraud check includes reading a suspicious page a second time.

We had these claims while we wrote the program, so they show that the rules are right. The new claims above show how it handles a bill it has never seen.

## Harder claims: unusual, handwritten and Hindi

These were our first two blind tests, and they went badly. The first showed that the bill reader depended on column headings it knew, so we rebuilt it. The second led to more repairs. Separate AI agents wrote these claims without seeing our code. Another agent then solved the first 38 from the papers alone and agreed with every expected decision, amount and warning. All patients and hospitals are invented.

| Set | Claims | Right | Right decision, other amount | To an officer | Wrong |
|---|---:|---:|---:|---:|---:|
| **First try, never seen** | | | | | |
| English, Hindi and trick claims, old bill reader | 38 | 1 | 4 | 18 | 15 |
| Second set, new bill reader | 18 | 2 | 2 | 11 | 3 |
| **After repairs, seen before** | | | | | |
| English, unfamiliar layouts | 14 | 14 | 0 | 0 | 0 |
| Trick claims: upside-down pages, corrections, unusual rules | 14 | 13 | 1 | 0 | 0 |
| Hindi, printed and handwritten | 10 | 5 | 0 | 4 | 1 |
| Real handwritten digits | 8 | 8 | 0 | 0 | 0 |
| Second set * | 18 | 7 | 2 | 7 | 2 |
| Bad photos * | 48 | 33 | 0 | 13 | 2 |

One trick claim, a purely cosmetic operation, counted as right when it was a query. The program now proposes to reject it, because clause 5.2 excludes it.

\* Saved page text run through the present code. The other rows were read from the pictures on the server. One English claim (EN06) failed in that run and is counted after its repair and a new reading.

The handwritten digits come from eight writers in NIST Special Database 19. The 48 bad photos were made with code from two claims, with eight kinds of damage at three strengths. Glare and shadow did no harm (12 of 12 right). Blur did the most (2 of 6 right).

## One decision through the real core system

On 25 December we uploaded a copy of sample claim CLM010 to the live site and accepted its proposal, ₹44,145. The program sent the decision to Starr's test core, received a reference number and asked for the status. The core answered `DECIDED` with the same reference and amount. This took about 7 seconds and needed no second try. Lost answers, long failures and refusals are covered by unit tests with a simulated core.

## What failed

**A payment that should not have happened.** On its first try, claim XS11 was approved for ₹77,505. The bill was ₹91,505. One line had not been read, and the program noted the difference without stopping. A bill whose lines do not add up now always goes to an officer.

**A fault we added ourselves.** A rule for totals that cannot be read also took "Carried forward" for the final total. A correct two-page bill (EN06) then looked wrong. We found it by reading every picture again on the server, and we now replay all saved claims after each change to the reader.

**A missing warning that is still open.** In HI07, a Hindi laboratory report belongs to another man. The amount is right and the claim goes to an officer, who is told that the age does not fit. The "different person" warning itself is missing, because the page is handwritten and the reader is not sure enough.

## Time and cost

| | English | Hindi |
|---|---:|---:|
| Claims measured | 36 | 10 |
| Median time for a claim | 33 s | 3 min 53 s |
| Longest | 3 min 2 s | 5 min 40 s |
| Of that, reading the pages (median) | 31 s | 3 min 37 s |

Most of these claims have four to six pages. Some took longer than they should, because other claims were being uploaded to the same server.

There is no charge for each page or model call. The server costs about ₹370 a day whether it is busy or not. If it worked without a pause, one sample claim would cost about ₹0.11 and a typical Hindi test claim about ₹1. With few claims the real cost is higher, because the server is paid for either way.

## Not tested

- Papers of real patients. We used none.
- Photos taken with a real phone.
- Many officers working at the same time, or the 40,000 claims a month that Starr receives.
- An altered amount where the total was altered to match.

## Repeat it

With the challenge pack in `dataset/` and the server started with `STARR_EVAL_API=1` and `STARR_ALLOW_LOCAL_FILES=1`:

```
python evals/sample_claims.py http://127.0.0.1:8000 --data data --rupees-per-day 370
python evals/change_request.py http://127.0.0.1:8000
```

The claims we made are on the live site under **Test claims**. Their answers and the first result of the program are in [`evals/blind_claims.json`](../evals/blind_claims.json), without names. This prints the table above and every claim that was not right:

```
python evals/blind_claims.py
```

The text read from the pages of these 106 claims is in `evals/blind_pages.json.gz`, with changed first names and policy numbers. This command calculates all 106 again with the current code and compares them with the answers. It takes about a minute and needs no server, AI model or challenge pack. It stops with an error if one claim is not right, and GitHub runs it on each push:

```
python evals/blind_claims.py --read
```

It checks everything after the reading of the pages, not the reading itself. All 106 are right today, because we repaired the faults that the first try showed. The first try is the fair measure.
