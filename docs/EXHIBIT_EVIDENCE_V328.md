# Numbered exhibit subjects in v328

A printed row name can contain an identifier. Treating the identifier as a
measurement can reject a faithfully copied decision question. Adding the
identifier to the set of supported numbers would let an unrelated claim
borrow it. This version binds the occurrence to its original role and page.

## What qualifies

* The two-stage author selected a decision subject and cited its evidence.
  The wording identifies the complete subject once, with an exact name link
  and character offsets in the original decision. Short names, references,
  paraphrases and case changes cannot supply this binding.
* The supported form is a hyphenated alphabetic classifier with a short
  numeric suffix followed by a word in the name, as in *Regional class-7
  depots*. Other digits in the decision disable this path. The ordinary
  checks for amounts, dates, reporting periods and assurance still apply.
* Every primary observation identifies the same physical row. Its full
  label, column, raw cell, period and value must agree with the reported
  evidence. Check the table against its raw grid and available extraction
  snapshot. A companion row alone cannot establish the subject.
* The complete row must be unique on the original page and covered by the
  decision's own citations. A wrapped name can span adjacent excerpts only
  when the actual intervening page text contains whitespace alone. The
  complete sequence of printed values must remain on one line.

## Verification and reuse

The decision record preserves the original wording, mention offsets,
passage offsets and raw values. Its additional `numbered_subject` proof
identifies the table, row, page span and primary cells. A validation buffer
masks only the digits at the verified location. The value pool, displayed
copy, direction checks, reviewer inputs and source records stay intact.
Qualification limits retain their own independent evidence.

On restoration, reconstruct the proof from the current document and primary
observations and compare it with the stored facts. Before validating the
page, rebuild its title and captions, check the interim cells and verify
the entire original message. The printed title, an identical question and
the corresponding theme may use the same complete label on the verified
finding. Match the complete generated captions again for reader-facing
period expansions. A changed title, caption or extra number has no inherited
permission. No identifier becomes an input to a calculation.

## Offline regression

Run the synthetic checks with the development dependencies installed.

~~~powershell
python -m pytest tests/test_exhibit_numbered_subject.py tests/test_exhibit_restatements.py tests/test_qualification_terms.py
~~~

For private replays, freeze the original PDF, archived answers and previous
code, then reproduce the previous rejection. Compare unchanged responses,
request plans, budgets and source coordinates against that baseline. Reopen
the saved page and inject individual faults into separate copies. Check
earlier failures at their recorded boundaries, including rejection of an
empty truncated answer. A locally accepted selection still needs independent
review, deck generation and final presentation checks.
