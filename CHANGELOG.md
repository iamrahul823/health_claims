# Changelog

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
