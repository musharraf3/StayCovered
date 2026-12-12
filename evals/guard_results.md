# Quote guard: old fuzzy match vs. strict check (ClearAnswer)

Real quotes from the recorded model outputs in examples/outputs: 81.

| Quotes | Old guard accepts | Strict check accepts |
|---|---|---|
| Real, as the model wrote them | 80 | 80 |
| Tampered: changed number (30) | 30 | 0 |
| Tampered: dropped negation (23) | 18 | 0 |
| Tampered: added negation (66) | 60 | 0 |
| Tampered: swapped word (44) | 33 | 0 |
| Tampered: flipped sign (30) | 30 | 0 |
| Tampered: added comparison (30) | 30 | 0 |
| Tampered: un-/in- antonym (12) | 11 | 0 |
| Tampered: cut off a negation (7) | 7 | 0 |

Each tampered quote is a real quote with one edit that changes its meaning.
A tampered quote the guard accepts would be shown to a reader as verified.

Reasons the strict check gave: changes_negation 102, changes_number 60, changes_wording 43, changes_operator 30, cuts_off_negation 7
