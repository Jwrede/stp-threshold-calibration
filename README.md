# stp-threshold-calibration

Built with Claude Code: the code, the measurement runs and the review in
`data/top_score_errors_review.json` were done by Claude in one session; Jonathan Wrede owns the
repository.

A work sample and measurement, not a customer project. It covers one step in taking an LLM agent from
pilot to production: deciding which cases it may process **without a person**
(straight-through processing, in German *Dunkelverarbeitung*). The threshold is not a number someone
picks. It is calibrated on labelled cases so that the error rate of the straight-through cases stays
below a target with a stated confidence. A person approves it in PostgreSQL, and production is
watched by an audit sample and a label-free monitor.

The agent here is an LLM router for incoming customer messages of a retail bank: 72 back-office
processes (Banking77 intents, public, CC BY 4.0) plus `other` for a person. It runs through
`claude -p` with structured output. Five routing policies (Haiku 5.5, Sonnet 5.6, self-consistency,
two models agreeing) are compared on accuracy, cost per 1,000 messages and how many messages
they can send straight through at a 2 %, 5 % or 10 % error target.

## Why

- Agents rarely leave the pilot: in the Lünendonk/Hossenfelder study "Agentic AI: vom Copiloten zum
  Autopiloten" (2026, 180 CIOs and IT leads in Germany, Austria and Switzerland), 66 % of companies
  say fewer than a quarter of their piloted agents make it out of the test lab
  ([produktion.de](https://www.produktion.de/wirtschaft/ki-agenten-80-prozent-sind-noch-nicht-im-regelbetrieb/2739785)).
- Straight-through processing is the figure the business case rests on. A freelancermap search for
  "Dunkelverarbeitung" on 28.12.2026 returned four open listings, for example "Senior Product Owner /
  Prozessarchitekt Schaden (Kfz/Sach)" (München, posted 27.11.2026) and "Senior Business Analyst /
  Lead Business Architect, Versicherung KFZ" (posted 03.07.2026)
  ([search](https://www.freelancermap.de/projekte?query=Dunkelverarbeitung)).
- The usual rule, "process automatically when the model says it is confident", has no error bound.
  Methods that do give one exist: Learn then Test (Angelopoulos et al. 2021,
  [arXiv 2110.01052](https://arxiv.org/abs/2110.01052)) and, for LLM and human annotation,
  HyPAC ([arXiv 2602.02550](https://arxiv.org/abs/2602.02550)). They assume that production looks
  like the calibration data, so production has to be monitored.
- Labels are not ground truth either: Ying and Thomas (2022) flag 965 Banking77 utterances as
  possibly mislabelled ([ACL Anthology](https://aclanthology.org/2022.insights-1.19)).

## What is in the repository

```
eval/make_items.py      820 messages from the Banking77 test split: 72 known processes x 10,
                        5 held-out "new product" intents x 20 (virtual and disposable cards,
                        cash/cheque top-up), correct route for those: other
src/stp/classify.py     the router: claude -p, process list in the system prompt, JSON schema
                        {process, confidence: high|medium|low}, recorded per call
src/stp/llm.py          claude -p wrapper with record/replay (key: system prompt, schema, model,
                        effort, prompt, repetition)
src/stp/policies.py     five policies -> (process, score); "other" never goes straight through
src/stp/stats.py        exact binomial tail, Clopper-Pearson bounds, Learn-then-Test threshold
                        (fixed-sequence testing), naive threshold, calibration sample size
src/stp/measure.py      accuracy, 1,000 random calibration samples per policy and target,
                        deployed thresholds, sample sizes, monitoring study
src/stp/monitor.py      production stream with drift, audit-sample monitor, label-free monitor
sql/schema.sql          PostgreSQL: threshold proposals and approvals, decisions, audits, roles
src/stp/db.py, cli.py   propose -> approve -> route a stream -> audit -> monitor, from SQL
recordings/             3,280 recorded claude -p answers (raw data of the measurement)
results/                summary.json and decisions.jsonl (per message and policy)
```

How a threshold gets into production:

1. `propose`: on a labelled calibration sample, Learn then Test walks the score levels from strict
   to permissive. At each level it tests "error rate of the straight-through cases > target" with
   the exact binomial p-value and stops at the first level it cannot reject. The stored proposal
   carries the evidence: sample size, straight-through cases, errors, one-sided 95 % Clopper-Pearson
   upper bound.
2. `approve`: role `stp_approver` activates it. A CHECK constraint refuses activation when the
   upper bound is above the target or when the approver is the proposer; a trigger writes
   `current_user` as approver. Only one threshold is active.
3. Routing: role `stp_router` may only insert decisions. A trigger refuses `auto` for a score below
   the active threshold, for `other`, and for decisions that cite an inactive threshold. The router
   cannot change thresholds or write audits.
4. Audit: a random 10 % of straight-through decisions go to role `stp_reviewer`.
5. Monitoring: the audit monitor alarms when the 99 % lower bound of the error rate over the last
   150 audits exceeds the target. The label-free monitor alarms when the 99.9 % lower bound of the
   share of messages *not* sent straight through, over the last 500 messages, exceeds the 99 %
   upper bound of that share on the calibration sample.

## Measurement

Models: `claude-haiku-5-5` (Claude Code default effort) and `claude-sonnet-5-6` with `--effort low`,
through Claude Code 2.1.358 (`claude -p --tools "" --strict-mcp-config --setting-sources ""
--json-schema ...`). Haiku answered each message three times, Sonnet once: 3,280 calls, 3.53 USD at
list price, about 13 minutes with 12 parallel calls. All numbers below are recomputed from
`recordings/` by `stp measure`, and CI checks that they match.

### Routing policies

<!-- table:policies -->
| policy | calls per message | USD per 1,000 messages | correct process (720 known) | new-product messages sent to `other` (100) |
|---|---|---:|---:|---:|
| `haiku-verbal` | 1 Haiku | 0.23 | 78.8 % | 59 % |
| `haiku-vote3` | 3 Haiku | 0.69 | 80.0 % | 60 % |
| `sonnet-verbal` | 1 Sonnet | 3.62 | 85.1 % | 18 % |
| `haiku+sonnet` | 1 Haiku + 1 Sonnet | 3.85 | 85.1 % | 18 % |
| `haiku3+sonnet` | 3 Haiku + 1 Sonnet | 4.31 | 85.1 % | 18 % |
<!-- /table:policies -->

Sonnet routes 85 % of known-process messages to the labelled process, Haiku 79 %. Sonnet sends only
18 of the 100 new-product messages to `other`; it maps most of them onto the nearest known process
(`My payments from my virtual card keep getting rejected.` goes to `declined_card_payment`, with
high confidence from Sonnet and medium from Haiku).

### How the score levels behave

The models' scores are coarse. For `haiku+sonnet` (both models agree and Sonnet says `high`), the top
level holds 425 of the 720 known-process messages with 15 errors (3.5 %). The next level (agree,
Sonnet `medium`) holds 182 messages with 46 errors (25 %). Three Haiku answers plus Sonnet
(`haiku3+sonnet`) give the same top level (424 messages, 15 errors). A threshold can only choose
between these levels, so the straight-through share is either about 59 % or close to zero.

I (Claude) read the 15 top-level errors (`data/top_score_errors_review.json`). In all 15, the
routed process is at least as plausible as the label, for example `Someone stole my cards!` labelled
`lost_or_stolen_phone`, or `How long does a UK transfer take?` labelled
`balance_not_updated_after_bank_transfer`. Measured against these labels, the router's errors in
the top level are mostly ambiguous or wrong labels. In production, the reviewers' decisions take
the place of the labels, and their consistency limits what can be certified in the same way.

### Calibrated threshold against the usual rules

The 720 known-process messages are treated as the population of production traffic. For each
policy and target, 1,000 random calibration samples of 360 messages were drawn. Each rule sets its
threshold on the sample and is then judged by the error rate of that threshold on all 720 messages.
Rules: *top score only* (process automatically when the score is at its top level, no
calibration), *calibration error <= target* (most permissive threshold whose error on the sample is
at or below the target), *Learn then Test* (delta 0.05, so at most 5 % of calibrations may end above
the target).

Target 10 %:

<!-- table:cal10 -->
| policy | rule | straight through (mean) | error of straight-through on all 720 (mean over splits with any) | splits where that error > target | splits with nothing straight through |
|---|---|---:|---:|---:|---:|
| `haiku-verbal` | top score only, no calibration | 40.6 % | 3.42 % | 0.0 % | 0.0 % |
| `haiku-verbal` | calibration error <= target | 40.6 % | 3.42 % | 0.0 % | 0.0 % |
| `haiku-verbal` | Learn then Test (delta 0.05) | 39.9 % | 3.42 % | 0.0 % | 1.6 % |
| `haiku-vote3` | top score only, no calibration | 33.3 % | 2.50 % | 0.0 % | 0.0 % |
| `haiku-vote3` | calibration error <= target | 33.5 % | 2.54 % | 0.3 % | 0.0 % |
| `haiku-vote3` | Learn then Test (delta 0.05) | 33.3 % | 2.50 % | 0.0 % | 0.2 % |
| `sonnet-verbal` | top score only, no calibration | 59.9 % | 3.71 % | 0.0 % | 0.0 % |
| `sonnet-verbal` | calibration error <= target | 70.1 % | 5.93 % | 32.1 % | 0.0 % |
| `sonnet-verbal` | Learn then Test (delta 0.05) | 59.9 % | 3.72 % | 0.1 % | 0.0 % |
| `haiku+sonnet` | top score only, no calibration | 59.0 % | 3.53 % | 0.0 % | 0.0 % |
| `haiku+sonnet` | calibration error <= target | 71.8 % | 6.84 % | 49.6 % | 0.0 % |
| `haiku+sonnet` | Learn then Test (delta 0.05) | 59.2 % | 3.58 % | 0.7 % | 0.0 % |
| `haiku3+sonnet` | top score only, no calibration | 58.9 % | 3.54 % | 0.0 % | 0.0 % |
| `haiku3+sonnet` | calibration error <= target | 74.7 % | 7.66 % | 8.6 % | 0.0 % |
| `haiku3+sonnet` | Learn then Test (delta 0.05) | 59.4 % | 3.67 % | 0.0 % | 0.0 % |
<!-- /table:cal10 -->

Target 5 %:

<!-- table:cal05 -->
| policy | rule | straight through (mean) | error of straight-through on all 720 (mean over splits with any) | splits where that error > target | splits with nothing straight through |
|---|---|---:|---:|---:|---:|
| `haiku-verbal` | top score only, no calibration | 40.6 % | 3.42 % | 0.0 % | 0.0 % |
| `haiku-verbal` | calibration error <= target | 38.0 % | 3.42 % | 0.0 % | 6.3 % |
| `haiku-verbal` | Learn then Test (delta 0.05) | 2.6 % | 3.42 % | 0.0 % | 93.6 % |
| `haiku-vote3` | top score only, no calibration | 33.3 % | 2.50 % | 0.0 % | 0.0 % |
| `haiku-vote3` | calibration error <= target | 33.1 % | 2.50 % | 0.0 % | 0.6 % |
| `haiku-vote3` | Learn then Test (delta 0.05) | 5.3 % | 2.50 % | 0.0 % | 84.1 % |
| `sonnet-verbal` | top score only, no calibration | 59.9 % | 3.71 % | 0.0 % | 0.0 % |
| `sonnet-verbal` | calibration error <= target | 55.1 % | 3.71 % | 0.0 % | 7.9 % |
| `sonnet-verbal` | Learn then Test (delta 0.05) | 5.0 % | 3.71 % | 0.0 % | 91.6 % |
| `haiku+sonnet` | top score only, no calibration | 59.0 % | 3.53 % | 0.0 % | 0.0 % |
| `haiku+sonnet` | calibration error <= target | 56.2 % | 3.53 % | 0.0 % | 4.8 % |
| `haiku+sonnet` | Learn then Test (delta 0.05) | 6.9 % | 3.53 % | 0.0 % | 88.3 % |
| `haiku3+sonnet` | top score only, no calibration | 58.9 % | 3.54 % | 0.0 % | 0.0 % |
| `haiku3+sonnet` | calibration error <= target | 56.1 % | 3.54 % | 0.0 % | 4.8 % |
| `haiku3+sonnet` | Learn then Test (delta 0.05) | 6.7 % | 3.54 % | 0.0 % | 88.6 % |
<!-- /table:cal05 -->

Target 2 %:

<!-- table:cal02 -->
| policy | rule | straight through (mean) | error of straight-through on all 720 (mean over splits with any) | splits where that error > target | splits with nothing straight through |
|---|---|---:|---:|---:|---:|
| `haiku-verbal` | top score only, no calibration | 40.6 % | 3.42 % | 100.0 % | 0.0 % |
| `haiku-verbal` | calibration error <= target | 3.2 % | 3.42 % | 7.8 % | 92.2 % |
| `haiku-verbal` | Learn then Test (delta 0.05) | 0.0 % | 0.00 % | 0.0 % | 100.0 % |
| `haiku-vote3` | top score only, no calibration | 33.3 % | 2.50 % | 100.0 % | 0.0 % |
| `haiku-vote3` | calibration error <= target | 11.7 % | 2.50 % | 35.0 % | 65.0 % |
| `haiku-vote3` | Learn then Test (delta 0.05) | 0.0 % | 0.00 % | 0.0 % | 100.0 % |
| `sonnet-verbal` | top score only, no calibration | 59.9 % | 3.71 % | 100.0 % | 0.0 % |
| `sonnet-verbal` | calibration error <= target | 1.7 % | 3.71 % | 2.9 % | 97.1 % |
| `sonnet-verbal` | Learn then Test (delta 0.05) | 0.0 % | 0.00 % | 0.0 % | 100.0 % |
| `haiku+sonnet` | top score only, no calibration | 59.0 % | 3.53 % | 100.0 % | 0.0 % |
| `haiku+sonnet` | calibration error <= target | 2.9 % | 3.53 % | 4.9 % | 95.1 % |
| `haiku+sonnet` | Learn then Test (delta 0.05) | 0.0 % | 0.00 % | 0.0 % | 100.0 % |
| `haiku3+sonnet` | top score only, no calibration | 58.9 % | 3.54 % | 100.0 % | 0.0 % |
| `haiku3+sonnet` | calibration error <= target | 2.9 % | 3.54 % | 4.9 % | 95.1 % |
| `haiku3+sonnet` | Learn then Test (delta 0.05) | 0.0 % | 0.00 % | 0.0 % | 100.0 % |
<!-- /table:cal02 -->

At 10 %, "calibration error <= target" ends above the target in up to half of the calibrations
(`haiku+sonnet`): when the sample happens to look good, it adds the 25 % level and the population
error becomes 6.8 % on average, above 10 % in half of the samples. Learn then Test keeps the top level
and ends above the target in at most 0.7 % of samples. At 2 %, "top score only" misses the target
in every sample (its error is 3.4 % to 3.7 %); Learn then Test sends nothing straight through,
which is the correct answer for these scores. At 5 %, 360 calibration messages are too few:
Learn then Test certifies the top level in 6 % to 16 % of samples, depending on the policy.

### Threshold from all 720 messages, and the new products

<!-- table:deployed -->
| policy | target | threshold | straight through | errors / straight-through cases | 95 % upper bound | new-product messages straight through |
|---|---:|---:|---:|---:|---:|---:|
| `haiku-verbal` | 2 % | none certifiable | 0 % | | | 0 % |
| `haiku-verbal` | 5 % | none certifiable | 0 % | | | 0 % |
| `haiku-verbal` | 10 % | 2 | 40.6 % | 10 / 292 | 5.74 % | 3 % |
| `haiku-vote3` | 2 % | none certifiable | 0 % | | | 0 % |
| `haiku-vote3` | 5 % | 11 | 33.3 % | 6 / 240 | 4.87 % | 1 % |
| `haiku-vote3` | 10 % | 11 | 33.3 % | 6 / 240 | 4.87 % | 1 % |
| `sonnet-verbal` | 2 % | none certifiable | 0 % | | | 0 % |
| `sonnet-verbal` | 5 % | none certifiable | 0 % | | | 0 % |
| `sonnet-verbal` | 10 % | 2 | 59.9 % | 16 / 431 | 5.58 % | 3 % |
| `haiku+sonnet` | 2 % | none certifiable | 0 % | | | 0 % |
| `haiku+sonnet` | 5 % | none certifiable | 0 % | | | 0 % |
| `haiku+sonnet` | 10 % | 5 | 59.0 % | 15 / 425 | 5.38 % | 3 % |
| `haiku3+sonnet` | 2 % | none certifiable | 0 % | | | 0 % |
| `haiku3+sonnet` | 5 % | none certifiable | 0 % | | | 0 % |
| `haiku3+sonnet` | 10 % | 11 | 58.9 % | 15 / 424 | 5.40 % | 3 % |
<!-- /table:deployed -->

### How many labelled cases a target needs

Straight-through cases needed in the calibration sample so that Learn then Test (delta 0.05)
certifies the target with 80 % probability, given the true error among them:

<!-- table:samples -->
| true error among straight-through cases | target 2 % | target 5 % | target 10 % |
|---:|---:|---:|---:|
| 1.0 % | 970 | 130 | 50 |
| 2.5 % | not possible | 390 | 80 |
| 3.5 % | not possible | 1,150 | 110 |
<!-- /table:samples -->

With 3.5 % error and a 5 % target, that is 1,150 straight-through cases; at a 59 % straight-through
share, about 1,950 labelled messages. With 2.5 % error (`haiku-vote3`, top level) 390 cases suffice.

### Monitoring a stream with drift

`haiku+sonnet` with a 10 % target, threshold calibrated on 360 messages (top level, 228
straight-through cases with 5 errors, upper bound 4.6 %). 200 streams of 9,000 messages each, drawn
from the 720; from message 3,000 on, the traffic changes. Scenarios: 5 % or 15 % of messages
about the new products, or an incident in which 80 % of messages come from the ten transfer-related
processes, which the router confuses most (14.6 % error at the top level).

<!-- table:monitoring -->
| traffic after the drift point | error of straight-through after drift | monitor | streams with alarm | median delay (messages) | 90th percentile delay | wrong straight-through decisions on drifted messages before alarm (median) |
|---|---:|---|---:|---:|---:|---:|
| unchanged (false alarms) | | audit sample | 0.0 % | | | |
| unchanged (false alarms) | | label-free | 0.5 % | | | |
| 5 % new-product messages | 3.8 % | audit sample | 0.0 % |  |  | 9 |
| 5 % new-product messages | 3.8 % | label-free | 17.5 % | 3999 | 5349 | 8 |
| 15 % new-product messages | 4.4 % | audit sample | 0.0 % |  |  | 27 |
| 15 % new-product messages | 4.4 % | label-free | 100.0 % | 549 | 1549 | 3 |
| 80 % transfer messages (incident) | 12.0 % | audit sample | 26.0 % | 3943 | 5623 | 328.5 |
| 80 % transfer messages (incident) | 12.0 % | label-free | 100.0 % | 499 | 1099 | 29 |
<!-- /table:monitoring -->

The new products do not break the guarantee: the threshold keeps 97 of the 100 new-product
messages away from straight-through processing, and the error of straight-through cases rises
from 3.5 % to 4.4 % at most. The audit sample therefore raises no alarm, which is correct for
a 10 % target. The label-free monitor sees the extra manual work at 15 % new-product traffic in
every stream (median 549 messages after the change) but rarely at 5 %. The transfer incident does
break the guarantee (12.0 % error). With 10 % of straight-through cases audited, the audit monitor
detects it in only 26 % of streams within 6,000 messages. The label-free monitor detects it in every
stream after a median of 499 messages, with 29 wrong straight-through decisions on drifted messages
before the alarm. In this setup, the label-free signal is the trigger to recalibrate. The audit
sample confirms the error level, slowly.

## Limits

- Banking77 is an English benchmark with known label noise, not a bank's real inbox. The 720
  known-process messages stand in for the population; the streams draw from them with replacement,
  so they contain repeats.
- One prompt, one process list without descriptions, one run of Sonnet per message. The
  verbalized confidence has three levels; finer scores (more samples, log-probabilities, a trained
  verifier) were not tried.
- The guarantee holds for traffic that looks like the calibration sample. The monitors are tuned for
  this simulation (window sizes, bounds); their delays are not transferable to other traffic.
- The review of the 15 top-level errors was done by Claude, the same model family that routes,
  and not by a bank employee.
- The PostgreSQL part enforces the threshold, the approval and the roles. It does not deliver
  messages to back-office systems, and audits are simulated from the labels.

## Installation

```
pip install -e .[dev]
pytest                      # statistics, replay; PostgreSQL tests need STP_TEST_DB=1 and STP_DSN
stp measure                 # replay all recordings, write results/ (about 40 s)
python scripts/update_readme.py
```

PostgreSQL for the tests and the example:

```
docker run --rm -d --name stp-pg -e POSTGRES_PASSWORD=pw -e POSTGRES_DB=stp \
  -p 127.0.0.1:15510:5432 --tmpfs /var/lib/postgresql/data postgres:16-alpine
export STP_DSN=postgresql://postgres:pw@127.0.0.1:15510/stp STP_TEST_DB=1
pytest
```

New recordings (needs Claude Code, logged in): `python scripts/record.py haiku sonnet`. A changed
prompt, schema or process list changes the recording keys.

## Example

```
$ stp demo
proposed v1: threshold=5 calibration n=360 auto=228 errors=5 upper bound=0.0456 (target 0.1)
approved by stp_approver
routed 9000 messages: 4774 straight through, 517 of them audited
audited error rate before drift point: 0.0464, after: 0.1115
label-free monitor (share not straight through): alarm at message 3499 (+499 relative to the drift point)
audit monitor: no alarm

$ stp show m0097
m0097  label=other  pool=new_product
  My payments from my virtual card keep getting rejected.
  haiku   declined_card_payment (medium), declined_card_payment (medium), declined_card_payment (medium)
  sonnet  declined_card_payment (high)
  policy haiku-verbal   process=declined_card_payment score=1.0 error=1
  policy haiku-vote3    process=declined_card_payment score=10.0 error=1
  policy sonnet-verbal  process=declined_card_payment score=2.0 error=1
  policy haiku+sonnet   process=declined_card_payment score=5.0 error=1
  policy haiku3+sonnet  process=declined_card_payment score=11.0 error=1
```

## Data and licence

Banking77 by PolyAI (Casanueva et al. 2020, "Efficient Intent Detection with Dual Sentence
Encoders", [arXiv 2003.04807](https://arxiv.org/abs/2003.04807)), CC BY 4.0, from
[PolyAI-LDN/task-specific-datasets](https://github.com/PolyAI-LDN/task-specific-datasets); the
test split is in `data/raw/` with its licence. Code: MIT.
