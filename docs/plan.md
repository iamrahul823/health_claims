# Discovery, architecture and rollout plan

Starr's officers handle 40,000 claims a month. Each has 10 to 40 pages, and a decision takes four days. This plan covers a four-week pilot with five officers, how we decide whether to expand, and how claim data stays in India.

The targets below are starting points to agree with Starr. They are not results.

## What we need to find out first

In the first week we sit with each of the five officers for at least two claims and time every step: waiting, reading, checking the policy, asking the hospital and entering the decision. Four days cannot be mostly reading time, so we must learn where a claim waits before promising a faster turnaround.

| Question | Who answers | Why it matters |
|---|---|---|
| When may a claim with a small cut still be called approved? | Claims head | The policy does not say. We use 5% of the bill when non-payable items are the only cut. The 20 sample answers allow any value from 1.54% to 9.12% |
| When does the regulator's clock start and stop? | Compliance | It decides how we measure turnaround |
| Who may confirm a rejection or a large payment? | Claims head | We ask for a supervisor on every rejection |
| How much of the sum insured is already used this year? | Core system team | The core system does not return it, so an officer must check it |
| How many claims can the core system take at busy hours? | Core system team | It answers in 2 to 6 seconds and its sessions expire |
| How long are pages kept, and who may see them? | Compliance | It sets the deletion and access rules |

## Architecture

```mermaid
flowchart LR
    A[Upload or test API] --> Q[(Queue)]
    Q --> R[Read pages<br/>local AI models]
    Q --> S[Get policy<br/>SOAP core]
    R --> F[Fraud checks<br/>code]
    S --> F
    F --> M[Money rules<br/>code]
    M --> O[Officer screen]
    P[Policy PDFs] --> O
    L[Assistant<br/>local AI model] -.explains.-> O
    O --> D[Send decision<br/>SOAP core]
    O --> T[(Audit trail)]
    M --> T
```

| Work | Done by | Reason |
|---|---|---|
| Reading scans, photos and Hindi pages | AI models | Layouts and print quality vary too much for fixed code |
| Finding fields and bill lines, fraud checks | Code | Each finding must point to a place on a page |
| Every rupee, waiting period and age | Code | The same claim must always give the same answer |
| Explaining a clause or answering a question | AI model | It helps the officer read faster. It cannot change an amount or a decision, and the real policy text is always shown with the answer |
| The decision | Officer | Missing or conflicting information becomes a query, never an automatic payment |

**How an officer can trust a number.** Choosing a number opens its page with the place marked. Every cut names its policy clause. A bill must add up to its printed total, and a doubtful page is read twice. When a page is hard to read, a problem on it becomes a question for the officer and not a fraud flag. In our tests a very bad photo could still cause a false flag.

## Data stays in India

- Pages, extracted values, backups and logs stay on servers in an Indian region.
- The AI models have open weights and run on the same server. No page goes to an outside AI service.
- The only outside connections are the file links of the test API, Starr's core system and the service that renews the HTTPS certificate.
- Officers have their own logins. Rejections need a supervisor. The audit trail shows when a record was changed.
- Before real claims are used, Starr's compliance team confirms the region, disk encryption, how long data is kept and how it is deleted.

The present build runs on one server in Mumbai. It uses only invented claims: the ones supplied for the challenge and test claims that we made. No real patient's papers were used.

## Installing it: the week before the pilot

| Day | Work | Finished when | Owner |
|---|---|---|---|
| 1 | Server in an Indian region, encrypted disk, access only from Starr's network | Compliance signs the hosting check | Starr IT |
| 2 | Connect to a test copy of the core system. Send 20 decisions, including repeats and a cut connection | 20 recorded once each | Core system team and our engineer |
| 3 | Load 50 closed claims, with approval from compliance. Compare the proposals with what was paid | Every difference has a written cause | Claims head and our engineer |
| 4 | Create logins and train the five officers for two hours on closed claims | Each officer has decided five practice claims | Team leader |
| 5 | Restore a backup, switch the copilot off and on, and call the support contact | The team has done each step once | Starr IT and our engineer |

## Four-week pilot

| Week | What happens | Move on when |
|---|---|---|
| 1. Silent | Officers work as today. The copilot runs beside them and they do not see its proposals. This gives the baseline | No data left the region, and every wrong proposal has a known cause |
| 2 and 3. Assisted | The five officers see each proposal beside the pages and make every decision. Two of the five are senior | No wrong payment is traced to the copilot, and nothing is posted twice |
| 4. Decide | We compare with week 1 and review the misses | The targets below are met |

After the pilot we add one team at a time. The sample audit continues.

### When we stop

The team leader checks these numbers every morning and may stop the pilot without asking anyone. Like the targets, they are proposals to agree with Starr.

| What we see | What happens | Start again when |
|---|---|---|
| One page or value leaves the Indian region | Everything stops the same hour | Compliance agrees in writing |
| One decision is posted twice, or with another amount | Sending stops. Officers enter decisions by hand | The cause is fixed and 20 test decisions pass |
| One wrong payment that the copilot proposed without a warning | That type of claim goes back to today's process | The cause is fixed and all saved claims give the right answer again |
| Fewer than 85% of the last 100 proposed amounts were right | Proposals are hidden, as in week 1 | 95% of the next 100 are right |
| More than 3 of the last 10 fraud warnings were wrong | That warning becomes a plain note | Its rule is corrected and tested |
| A claim waits more than 30 minutes for its proposal, twice in one day | New claims skip the copilot | The queue is empty and the cause is known |

## How we measure success

| Measure | Target to expand |
|---|---|
| Payable amount equals the officer's final figure, within ₹1 | 95% of claims |
| Decision equals the officer's | 90% of claims |
| Officer time on a claim | Half of the week 1 baseline |
| Fraud warnings that the officer confirms | 80% |
| Decisions posted twice to the core system | 0 |

Agreement with officers can hide shared mistakes. So a senior officer also checks a random 5% of the claims that had no warning, and we report every miss each week.

## Risks

| Risk | What we do | Owner |
|---|---|---|
| Officers accept proposals without looking | Every warning must be ticked, changes need a reason, and there is no bulk approval | Team leader |
| Real scans are worse than the samples | The silent week shows it before any officer relies on a proposal. Doubtful pages go to an officer. Handwritten Hindi is our weakest part, so the pilot counts these claims separately | Our engineer |
| An honest hospital or patient is flagged | A flag only sends the claim to an officer. Letters ask for papers and never say what we suspect | Fraud team lead |
| The core system is slow or down | The decision is saved and sent again, with the same request number, until the core system answers. Then it is checked against the core's record. A refused decision goes back to the officer at once | Core system team |
| The policy changes | Limits are in a settings file with a version, and every result records the version that made it. The change for 1 January 2027 is built this way: the admission date chooses the rules | Claims head |
| Too many claims for one server | See below | Starr IT |

**Going back.** Officers can return to today's process at any time. We stop new uploads, finish or check every decision that is waiting for the core system, and keep the audit trail.

## Capacity

40,000 claims a month is 4 to 16 lakh pages. We measured about 1.25 seconds a page on a small graphics card (GTX 1650), which gives about 140 to 560 hours of reading. A month has about 720 hours, so one such card covers the average and a second one covers busy hours and failures. Two cards also need a shared queue and database, because today's build uses one server process. We would load-test this before going beyond the pilot.

Today's demonstration server has four processors and no graphics card. It needs about 5 seconds a page on average, and 2 to 5 minutes for most Hindi claims. That is enough to show the product, not for 40,000 claims a month. The share of Hindi pages is the number we need first, because they decide how many graphics cards are necessary.

## After the pilot: a smaller reader for Hindi

This is an idea for later. It is not built.

Handwritten Hindi is our slowest and weakest part. In our tests a Hindi claim took about four minutes on the demonstration server, and only five of ten were fully right. A small model trained only on hospital bills could be quicker and make fewer mistakes.

The method is called knowledge distillation. A large model, the teacher, reads many pages. A small model, the student, learns from its answers. The student also learns the teacher's mistakes, so an officer's corrections come first and the teacher only fills the gaps. The program already records each value that an officer corrects.

| Question | Before we start |
|---|---|
| Is it needed? | The pilot shows that Hindi pages are common and that reading them is what holds claims back |
| May we use the pages? | Starr's compliance team agrees in writing, names are removed, and training stays in India |
| May we use the teacher? | Its licence allows its answers to train another model |
| Is the student better? | On pages from hospitals that neither model has seen, it makes no more mistakes than today's reader and needs less than half the time |

If one answer is no, we keep the present reader. The student would only read. Rules in code would still calculate the amount, and the officer would still decide.
