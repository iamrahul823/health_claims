# Architecture

The [README](README.md) says what the program does and how well. This page explains how it is built, what it stores and what we gave up for it.

## Diagram

![Architecture: five steps from scanned pages to a proposal, the AI models they use, and the links to the officer and the core system](docs/images/architecture.svg)

*Architecture. Yellow marks the only places where an AI model works.*

## From files to a proposal

1. The files go into a queue, and claims are handled in order of arrival. A duplicate bill is therefore found on the later claim. Sample claims (`starr/samples.py`) wait behind all others and are compared only with their own set, so they cannot make a new claim look like a duplicate.
2. PaddleOCR reads each page and returns the text with its position.
3. Code finds the page type, the fields and the bill lines by their labels. For an unknown layout it tries whole columns of amounts and accepts one when the items add up to the printed total. A page of a longer bill is accepted when its items add up to its page total or to the amount carried forward. It never leaves out a single line to make the sum fit, because that would hide a wrong total.
4. The policy comes from the core system. It is requested while the pages are being read, to save time.
5. The fraud checks compare the pages with each other, with the policy and with earlier claims.
6. The rules run in a fixed order: waiting period, non-payable items, room limit, proportionate deduction, disease limit, co-pay, sum insured. From 2027 the sum insured comes before the co-pay, because the change request puts the co-pay after all other deductions.

Limits and item names are in `starr/settings/policy_rules.json`. The changes for 2027 are in a second file that holds only the differences. Each result stores a fingerprint of the rules that made it.

## Data model

One SQLite database, `starr.db`. The tables are created in `starr/store.py` and `starr/auth.py`. Page images are files beside it.

| Table | One row is | Main columns |
|---|---|---|
| `claims` | A claim, in order of arrival | `claim_id`, `policy_number`, `status` (queued, processing, ready, failed), `round`, `result`, `evidence` for fraud checks on later claims |
| `decisions` | The decision in one round of a claim | What the program proposed, what the officer decided, the reason and clause, whether the core system confirmed it |
| `events` | One step in the audit log | Time, person, action, and a hash made from this row and the one before |
| `questions` | A question to the assistant | Claim, officer, question, answer, seconds |
| `letters` | A letter as it was printed or copied | Claim, officer, kind, language, text |
| `hospitals` | A hospital that an officer has marked | In the network or not, who said so and when |
| `users`, `sessions` | A login | Role, hashed password, hashed session token |

A claim starts a new round when the hospital sends more papers or a supervisor opens it again. It can have one decision in each round, so earlier decisions are kept. The database refuses to change or delete a row in `events`.

## Trade-offs

| We chose | Instead of | What we gained | What it costs |
|---|---|---|---|
| Models that read, and code that calculates | A model that decides the claim | The same claim always gives the same amount, and each deduction has a clause | Every new rule has to be written and tested |
| Open models on our own server | A paid AI service | No page leaves the server and there is no charge for a page | Slow without a graphics card: about four minutes for a Hindi claim |
| Sending a doubtful bill to an officer | Using the most likely reading | No wrong payment in the final tests | More work for officers when the layout is new |
| Finding amounts by checking that they add up | A template for each hospital | A new hospital needs no setup | A bill without a readable total goes to an officer |
| A second bill is added only when it is surely separate: a pharmacy or laboratory bill from the days of the stay, and the main bill has no such item | Adding every bill | A pharmacy bill is often already inside the main hospital bill. Adding it would pay for it twice | In all other cases only the first bill is calculated and an officer decides |
| SQLite and one queue | PostgreSQL and several workers | One file to back up, and duplicates are always found in order | One claim is read at a time. This is not enough for 40,000 claims a month |
| A second model only for unclear Hindi parts | Reading every page with it | Less waiting | A mistake that PaddleOCR is sure about can stay |
| The larger handwriting model switched off on the live server | Switching it on | Saves about 145 seconds on a page with difficult handwriting | Difficult English handwriting goes to an officer more often |

## What counts as a warning

| Flag | Raised when |
|---|---|
| `duplicate_bill` | The bill number is in an earlier claim, at least 80% of the amounts match an earlier bill of the same hospital, a short bill of the same person and days is equal, or the patient was already in hospital on those days |
| `impossible_dates` | Discharge before admission, a day that does not exist, more room days than the stay had, a bill from before the admission, a future date, admission before the policy started, or pages that disagree |
| `total_mismatch` | The lines do not add up to the printed total, the room rent is not rate times days, or two copies of a bill differ |
| `name_age_mismatch` | Another name, age, sex, date of birth or policy number on any page |

A page that seems to show fraud is read a second time at another size. If the readings differ, or if the reader was unsure of the value, the officer is asked to look and no flag is raised. Small differences, such as one misread letter in a name, are notes.

On the test API a date up to 31 December 2027 is a note and not a flag, because the 2027 rules cannot be tested without future dates. An uploaded claim keeps the flag.

## Hindi and handwriting

PaddleOCR reads every page first. On a Hindi page, code cuts out the parts it was unsure of, puts twelve on a sheet, and IndicOCR reads the sheet. If a page has Hindi digits, all its numbers are read again, because PaddleOCR reads some of them as other digits without noticing (४,३२० became 8,320). Code then translates labels, item names and common diseases.

The officer is told to compare every Hindi page with the paper.

## What the officer controls

- Every warning must be ticked before a decision, and changing a proposal needs a reason.
- An officer can recommend a rejection. A supervisor confirms it before it goes to the core system.
- "Correct" beside a value opens the page at that place. The claim is calculated again at once, without reading the pages again. If a correction removes a fraud warning or raises the amount, a supervisor must confirm the payment.
- After a query, the letter asks for the missing papers in English or Hindi. It never says what is suspected. When the hospital replies, the new pages go into the same claim.
- Each audit record seals the one before it, so a changed record is noticed. Someone who controls the whole server could still rebuild the chain.

## The assistant

Code answers the usual questions about a claim immediately. Other questions go to Qwen3-VL-4B on our own server, which takes 29 to 96 seconds without a graphics card.

In an early test the model said that the policy covers dental implants. It does not. So the model may not write quotes. It returns an answer and the numbers of the lines it used, and code shows the real text of those lines. An answer is held back when it contains a number that is not in the claim, or calls an amount payable when the calculation does not. The model can still draw a wrong conclusion from a real line, which is why the lines are always shown.

## Interpreting the policy clauses

Qwen3-VL-4B read each policy clause once, without seeing our rules (`starr/clause_reader.py`). It returns what the clause does, its limits and a quote. Code refuses the reading when the quote or a number is not in the clause, and writes the sentence that the officer sees from the checked parts. The reading stands beside our rule on the Rules page and beside the clause in a claim. It never changes an amount.

Comparing the two found two model errors and two gaps in our program, which are now closed: papers sent more than 30 days after discharge, and treatment outside India.

## When something fails

| Problem | What happens |
|---|---|
| A dead link or a broken file | The other pages are used, and the claim becomes a query with the reason |
| The core system is busy, slow or ends the session | New login and up to five more tries, then a query |
| A decision was sent but no answer came | It is sent again with the same request number until the core system answers, also after a restart. Then it is checked against the core's record |
| The core system refuses a decision | The officer sees the reason at once and can send it again |
| The server stops during a claim | The claim goes back to the queue at the next start |
| An error in our program | Three tries, then the status is `failed` and the next claim continues |

## Security

| Risk | Protection |
|---|---|
| Stolen or guessed passwords | scrypt hashes, a limit on wrong attempts, sessions that end after 30 idle minutes or 10 hours |
| Code hidden in a document or a name | A strict content security policy. Values are shown only as text |
| A file link that points into our own network | The address is checked once, and the connection goes to that same address |
| Huge or broken files | Limits on size, pages, pixels and time |
| A claim changed through the test API | The API cannot change uploaded or decided claims |

The brief defines the test API without a login. It is on only when `STARR_EVAL_API=1`.
