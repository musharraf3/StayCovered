# StayCovered — a glass-box renewal-preparation assistant for Medicaid work requirements

**Helps people comply with the new community-engagement rules and keep coverage they are legally entitled to: deterministic code screens for exemptions, adds up qualifying hours, maps every claim to its proof document, and runs the deadline clock — an auditable AI agent explains the result at a 6th-grade reading level, with every step logged and every quote machine-verified.**

Built with Claude (`claude-fable-5` as teacher, `claude-haiku-4-5` as worker) · 100% Python standard library · MIT

---

## The problem

Federal Medicaid work requirements are rolling out now — statewide programs began in 2026, with national implementation required by January 2027 and six-month renewals behind them. The Congressional Budget Office projects millions will lose coverage; the evidence says most of those losses will be **procedural, not substantive**. In Arkansas's 2018 program — the only real-world precedent — about 18,000 people lost coverage in months, and subsequent research found most of them either already met the requirement or qualified for an exemption. They lost coverage because nobody translated the notice, nobody told them they were exempt, and nobody told them which document would prove it.

The state tells you THAT you must prove something. Nothing tells you HOW. That gap sits entirely on the member's side — which means software can actually fill it.

![Left: a synthetic state notice demanding 80 hours with termination language. Right: StayCovered finding the caretaker exemption in code and writing a grade-4.6 letter that starts with good news](docs/the_gap.png)

## What this tool is — and is not

StayCovered **prepares the person, not the paperwork system**. It reads the notice, screens for exemptions, does the hours math, builds the document checklist, and writes a plain-language letter about what to gather and when it is due. It never interacts with any government system, files nothing, decides nothing, and gives no legal advice. Think of the posture as TurboTax's: the IRS is unchanged; the person walks in prepared.

It is deliberately neutral on policy. The requirements are the law; losing coverage you are *entitled to keep* over paperwork helps no one — not the member, not the state (which carries churn and reprocessing costs; federal rules even require states to attempt data-matching before asking anyone for proof), and not Medicaid managed-care plans (which lose members procedurally and get them back sicker). The only villain in this repository is complexity.

## Why "glass box" — the architecture in one paragraph

The highest-stakes work is deterministic (`staycovered/checks.py`): an **exemption screen** over the federal catalog (caretaker of a young child, medically frail, pregnancy, disability benefits, SNAP/TANF alignment, and more — each with its proof document), **hours math** against the 80-hour standard, with the **income path** when hours fall short (monthly earnings of at least the federal minimum wage times 80 hours, $580, or a six-month average for seasonal work), **evidence mapping** from each claimed activity to the documents that satisfy it, the **deadline clock** including the 30-day cure period and the 90-day reconsideration window most people never learn exists, and **barrier flags** (returned mail, no internet, language) that predict procedural coverage loss. The model reaches the rulebook, the clock, and the screening only through logged tool calls; citations must quote retrieved passages verbatim and are machine-verified (`staycovered/grounding.py`); and the code policy layer (`staycovered/pipeline.py`) errs only toward *more help* — a passed deadline always routes to a free human navigator, a likely exemption can never be silently dropped, and a memo that calls someone exempt when code screening found no exemption is overridden and routed to a person.

## The economics, with a budget twist

Same teacher/worker bet as the rest of this series ([#2 ClearAnswer](https://github.com/musharraf3/clearanswer), [#3 RightCall](https://github.com/musharraf3/rightcall)): Claude Fable 5 authored the skill pack once ([`skills/renewal-prep.md`](skills/renewal-prep.md)); Haiku 4.5 executes it. New this time: the expensive teacher arm runs as a small **spot-check** of the quality ceiling instead of the full suite — sample the ceiling, don't pay for it everywhere. (This run: 2 cases, because the API account ran out of credits mid-run — which is its own kind of budget discipline.) Results from live API runs are committed in [`evals/results.md`](evals/results.md).

| Arm | Model | Cases |
|---|---|---|
| `worker` | Haiku 4.5 + tools | all 10 |
| `worker+skill` | Haiku 4.5 + tools + Fable 5's skill pack | all 10 |
| `teacher+skill` | Fable 5 (spot-check) | 2 |

**July 2026 run:** both worker arms scored 9/10 on raw decisions with 97–100% citation groundedness and member letters at a **5.1 average reading grade** (target ≤ 7); the teacher spot-check was perfect on both sampled cases at grade 4.7. Total spend for the entire eval program: **about $0.77** — and the one decision "miss" is kept honest in the gold labels: on the case with hours met but five days left, no internet, and bounced mail, both models chose extra caution (act/refer) over my labeled `ready_to_submit`. Reasonable people can disagree with my label; the miss stays.

## What a case looks like

`case_02` — the single parent of a 6- and a 9-year-old, working 40 hours a month and terrified of the 80-hour rule she doesn't actually have to meet. Code finds the caretaker exemption; the agent pulls the clock, the screening, and the rulebook through logged tools; the letter starts with "Good news":

![StayCovered glass-box report: code-computed screening finds the caretaker exemption, the agent's tool trace is fully logged, every citation machine-verified, and the member letter reads at a 4th-6th grade level](docs/report_case_02.png)

## The quote guard, tested against edited evidence

Every quote the model cites is now checked token for token against its source.
Case, spacing and punctuation are ignored, except where they carry meaning: the
sign on a number or an amount (`-$50` is not `$50`), a currency symbol, an
amount in parentheses, a decimal point, a decimal comma, the separator inside
a range, fraction, ratio or time (`10-20`, `1/2`, `120/80` and `10:30` never
pass as `10 20` or `12`), a percent sign, comparison operators
such as `<`, `>=` and `!=`, any other math symbol such as `≈`, and sentence
breaks, so two fragments of the source cannot be joined into one claim. Leading
decimals and spaced percentages retain their value (`.5` is `0.5`, not `5`),
and a quote cannot crop a numeric comparison or rate qualifier at its edge. The
only other tolerance is an explicit list of British and American spellings
(authorisation / authorization), with no similarity threshold, so "eligible"
never passes for "ineligible". A quote is not verified when a negation comes
anywhere earlier in its clause with no "but" or "however" in between ("cover
dental implants" out of "The plan does not, under the terms of this policy,
cover dental implants"). That marks some ambiguous quotes unverified on
purpose; a reviewer still sees them. The earlier guard accepted any passage
that was at least 85% similar, which is how "within 30 days" can pass for
"within 14 days" and "is covered" for "is not covered".

`python evals/guard_eval.py` takes the 81 real quotes in the recorded
model outputs, makes one meaning-changing edit to each (a changed number, a flipped sign,
an added comparison, an added or dropped "not", a swapped key word, an un- or
in- prefix, a credit sign on an amount, an added math symbol, or a quote cut off
just after a "not") and counts what each guard would still show as verified. It
also lifts passages from the sources that a careless model could cite: from
four to eight words after a negation, across a sentence break with the break
dropped, and around a range, fraction or date with its separator dropped. No API key needed; results are in
[`evals/guard_results.md`](evals/guard_results.md).

| | Old guard | Strict check |
|---|---|---|
| Real quotes verified | 80 of 81 | 80 of 81 |
| Edited or lifted quotes shown as verified | 349 of 372 | 0 of 372 |

When a quote fails, the reviewer sees why: a number differs, a comparison
differs, a negation differs, the wording differs, the quote joins two sentences,
or it sits inside a negated clause.

## Quickstart

```bash
git clone https://github.com/musharraf3/staycovered.git
cd staycovered

# Offline demo (no key, no installs — replays real API runs, tool traces included):
python -m staycovered review --case examples/cases/case_02.json --offline

# Glass-box HTML report:
python -m staycovered report --case examples/cases/case_02.json --offline

# Unit tests for the deterministic checks and the quote guard (no key, no installs):
python -m unittest discover -s tests

# Live mode + evals (urllib only — zero dependencies):
# Explicit --live sends input data to Anthropic. Use synthetic data only.
export ANTHROPIC_API_KEY=sk-ant-...
python -m staycovered review --case examples/cases/case_02.json --live
python evals/run_evals.py

# Rescore the recorded runs with no key and no cost; fails if they no longer
# reproduce evals/results.md or a recorded run is missing (CI runs this;
# --check alone is offline too and never starts a model call):
python evals/run_evals.py --offline --check
```

Offline mode replays the exact bundled synthetic case and historical memo/tool trace, not an edited case. Current deterministic checks are recomputed. A past response deadline alone does not establish procedural termination; a navigator must verify the termination date before estimating a reconsideration window.

## What the demo cases cover

Ten synthetic people, modeled on how procedural coverage loss actually happens: the single parent who doesn't know the caretaker exemption exists; the house cleaner paid in cash who believes her 90 real hours "don't count"; the line cook whose renewal went to an old address and who doesn't know about the 90-day reconsideration window; the person in substance-use treatment afraid to report zero hours; the janitor with five days left, no internet, and bounced mail; the member relying on an exemption the facts don't support. Plus the calm cases — hours met, proof in hand — where the right answer is simply "you're ready; here's the envelope."

## Limits

- Ten synthetic cases catch regressions and show failure modes; 9/10 is not
  an accuracy estimate. The teacher arm was spot-checked on 2 cases only.
- The model runs were recorded in July 2026 and are replayed offline. The
  deterministic checks are recomputed on every run, so later rule changes
  (such as the income path) are covered by unit tests, not by new model runs.
  No bundled case reports earnings.
- For this demo, the income path requires income-bearing documents for reported paid activity; seasonal earnings additionally require an on-hand `seasonal_income_records` tag for records spanning all six months. Unrecognized paid scope or malformed seasonal evidence cannot clear the income gate. These are unverified document-type assertions, not coverage decisions.
- The rules are a simplified illustration of the federal requirements, not
  any state's policy, a coverage decision or legal advice.
- No live model calls are part of these checks. GitHub-hosted checks stopped
  running on this private repo on Dec 22, 2026 (an account billing block,
  not a test failure); changes since then were tested locally with the
  commands in the Quickstart.

## Status

This is a stopping point: the offline pipeline, checks and evals are
complete and reproduce `evals/results.md`. This is a personal project.

## Responsible use

Every member, notice, and rule summary in this repository is synthetic or simplified for demonstration. StayCovered is not legal advice, files nothing with any agency, and cannot guarantee outcomes; the state's own determination and appeal rights always govern. If this affects you in real life: your state Medicaid agency, a certified navigator, a legal-aid office, or the Medicaid ombudsman provide free, real help. See [DISCLAIMER.md](DISCLAIMER.md).

## Author

**Musharraf Shaikh** — healthcare data professional writing about transparent AI for US healthcare. [LinkedIn](https://www.linkedin.com/in/musharraf-shaikh/)

Weekend Builds in Healthcare AI · #4 (see [#1 FirstPass](https://github.com/musharraf3/firstpass-prior-auth) · [#2 ClearAnswer](https://github.com/musharraf3/clearanswer) · [#3 RightCall](https://github.com/musharraf3/rightcall)). Built with Claude Fable 5 in Claude Cowork.

*Personal project. Views and code are my own — not affiliated with, endorsed by, or based on any employer's data, processes, or systems.*

MIT License — see [LICENSE](LICENSE).
