# Changelog

## 26 December 2026: second bills, and a check that anyone can repeat

### What changed

- **Second bill:** a pharmacy or laboratory bill is added to the hospital bill when it is surely separate. It must be from the days of the stay, both bills must add up, and the hospital bill must have no such item. In all other cases only the first bill is calculated and an officer decides.
- **Early bills:** a pharmacy or laboratory bill from before the stay is a note and no longer a warning about impossible dates.
- **ICU and ward:** the two rates are also read when a comma stands between them.
- **Item names:** sedation and the fees of more specialists are known. An endoscopy suite is not taken for a hospital room.
- **Repeatable check:** `python evals/blind_claims.py --read` calculates our 106 test claims again from the saved page text. GitHub runs it on each push.

### Result

A third round of 30 new claims tests the change request. On the first try 28 were right and 2 went to an officer. After the repairs all 106 claims are right, and no saved result of an earlier claim changed.

## 26 December 2026: 40 more new claims

### What changed

- **ICU and ward on one bill:** each has its own rate, days and limit, also when both stand in one line of text. When both are cut by the same share there is no question for the officer.
- **Bills over two pages:** a page is accepted when its items add up to its page total or to the amount carried forward. This also works for a ledger with a running balance.
- **Side panels:** text from the next column is no longer taken for the patient's name or the policy number.
- **Item names:** angiography, dialyser and tubing are known. A "procedure charge" is paid, unless the room is above its limit. Then an officer decides, because the policy does not say if it is reduced.
- **Repeated treatment:** the next dialysis or chemotherapy of the same patient, on another day and with another bill number, is a note and not a duplicate.
- **Test claims:** each set of test claims is compared only with itself.

### Result

On 40 new claims, 29 were right on the first try and 11 went to an officer, 4 of them with a false fraud warning. After the repairs all 40 are right. The saved pages of all earlier claims and the 60 sample claims gave the same decisions and warnings as before. One amount changed, on a claim that goes to an officer either way.

## 26 December 2026: 36 new claims, and test claims on the live site

### What changed

- **Room rent:** when a bill prints the same room again for each day, the limit now counts for every day.
- **Day care:** a longer name such as "Lithotripsy (ESWL) procedure" is recognised.
- **Patient name:** when a page of another person is in the claim, the result gives the name of the member, and the warning stays.
- **Cosmetic treatment:** a claim that is clearly for cosmetic treatment gets the proposal to reject it (clause 5.2). An unclear one stays a query.
- **Cataract:** when the operation was on both eyes, the limit counts for each eye, as clause 4.3 says.
- **Room days:** fewer room days than nights are a question for the officer and no longer a fraud flag. More days than the stay had are still flagged.
- **Core system:** a decision is sent again until the core system answers. Before, it stopped after ten tries.
- **Hindi pages:** a label in two languages is found when only its English half was read.
- **Test claims:** the 60 sample claims and our own test claims are on the live site, under their own tab. They are compared only with each other, wait behind all other claims and do not count in the turnaround numbers.
- **Tests on GitHub:** every push runs them.

### Result

On 36 new claims, 33 were right on the first try and 3 went to an officer. After the repairs all 36 are right. We ran the saved pages of all earlier test claims and of the 60 sample claims through the old and the new code: no decision, amount or warning changed.

## 26 December 2026: bills in any layout, and the live server

### Why

On 38 claims that the program had never seen, it got one fully right. It found amounts by column headings that it knew, and a new hospital uses other headings.

### What changed

- **Bill reading:** for an unknown layout the program tries whole columns of amounts and accepts one only when the items add up to the printed total.
- **Unclear readings:** a bill whose lines do not add up always goes to an officer. So does a claim where the dates on two pages differ by one digit that is easily misread and the reader was unsure.
- **Policy:** two gaps are closed: papers sent more than 30 days after discharge, and treatment outside India.
- **Rules page:** each clause is shown beside what the program does, before and after 1 January 2027.
- **Assistant:** code answers the usual questions immediately. The model gets only the others.
- **Claim list:** it shows which uploaded claims are waiting and their place in the queue, so an officer can leave the page.
- **Server:** Docker and Caddy files for the live version.
- **Measurement:** `evals/sample_claims.py` repeats our test on the sample claims.

### Result

Of the same 38 claims, 32 are now fully right. They are no longer unseen, so this shows the repairs and not how the program does on new layouts. All sets are in [docs/results.md](docs/results.md).

## 24 December 2026: change request M7

Starr Health approved two changes for its new policy year. They apply to claims with an admission date on or after 1 January 2027.

### What changed

| Change | Before | Now, for admissions from 1 January 2027 |
|---|---|---|
| Day-care claims | No such claim type. A same-day stay had the room limit | A claim is day care when the discharge summary says so or when admission and discharge are on the same date. No room limit and no proportionate deduction. Non-payable items, waiting periods, the cataract limit and co-pay still apply |
| Hospital outside the network | No co-pay | 15% co-pay after all other deductions, added to the age co-pay, at most 30% in total |
| Order at the end | Co-pay, then sum insured | Sum insured, then co-pay, because the request puts co-pay after all other deductions |
| Officer screen | Claim type could not be chosen | Shows the claim type, where it came from, and the decision in words. The type can be corrected |
| Network hospital | Set for each claim | An officer's answer is remembered for that hospital, with the name of the officer. The answer sent through the test API always comes first |
| Test API | | The result has `claim_type`: `inpatient` or `daycare` |

Also added: the diseases and bill lines that day-care claims bring, such as chemotherapy, dialysis and tonsillectomy.

### Why

Today's rules would cut a day-care bill for a room that nobody stayed in, and could not take the new co-pay.

### How old claims are protected

- The admission date chooses the rules, not the day of the calculation. A claim that is already in the queue keeps its own rules.
- `starr/settings/policy_rules.json` did not change. The new rules are in `policy_rules_2027.json`, which holds only the differences.
- Every result stores which rule files made it, with a fingerprint.
- A test calculates all 60 sample claims with the old rules and with the date rule, and the results must be equal.

### Our decisions where the request leaves a question open

- **Day care on the page, but a stay of more than one night:** the claim goes to an officer.
- **Same-day claim with a treatment that is not on the list:** it is a day-care claim, as the request says, with a note for the officer.
- **Admitted before 2027:** the claim type is `inpatient`, also for a same-day stay, because the day-care type did not exist.
- **Network not known:** the claim is a query. We have no list of Starr's network hospitals and did not invent one.

### Testing before 1 January 2027

A date in the future is normally the fraud signal `impossible_dates`. The change request can be tested before the new year only with such dates. So on the test API a date up to 31 December 2027 gives a note, which says that it is there for testing. Uploads by an officer keep the fraud signal. The limit is `test_api_accepts_dates_until` in `fraud_rules.json`: remove it when the tests are over.
