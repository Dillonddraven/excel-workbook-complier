# Workbook compiler 0.2 adversarial review

The review used synthetic workbooks in temporary directories. The second reviewer was GPT-6.3 Astra High, selected by the user after the available model catalog did not offer NEON. Claude Fable 5.2 ran at High. Initial proposals and votes were separate review tasks. The lead engineer reproduced the findings locally and made the implementation decisions. Acceptance required an observable correctness or data-preservation problem, a general rule and a regression test. The original benchmark and the fresh acceptance sample were excluded from reviewer work.

## Astra proposals and Fable votes

|Proposal|Vote|Decision and guard|
|---|---|---|
|A1 · A title outside the body left a phantom column, hiding a bad total.|Accept|Rebuild column strips after removing titles, including a title bridging two tables. Retain sparse body columns and the original title as metadata. Test both edges.|
|A2 · Scaled percentages and literal percent suffixes shared a signature and could reconcile.|Modify|Store scale separately from units, preserve the raw Decimal, block mixed-scale arithmetic, include non-default scales in approval signatures. Test true, quoted and escaped percent formats and changes in display precision.|
|A3 · A single-record interpretation could suppress a checkable total.|Modify|Prefer an aggregate only against a single-record alternative, after at least two numeric details in the same field. Flag the choice. Check transposed input, correct and incorrect totals, and multi-record tables with a Total column.|

A3 initially appeared to be caused by a single-letter unit hint. Fable showed that a control without that hint could also flip. The implemented check uses the numeric sequence and aggregate label. A true single-record row with a Total column can be indistinguishable from a transposed summary. The test for that case requires an explicit review finding and both layout proposals. It does not assert that the algorithm has inferred the user's intent.

## Additional lead engineer proposals and Fable votes

|Proposal|Vote|Decision and guard|
|---|---|---|
|P1 · Repeated headings biased orientation.|Modify|Detect an exact repeated sequence of labels before scoring in either direction. Require a common numeric body field, preserve sections separately, send a dangling heading to metadata and avoid splitting through merges. All-text repetition is a negative control.|
|P2 · A first observation filled with text placeholders disappeared into the header.|Modify|Check identifier shape and common placeholders before inferring a second tier. Score type consistency by strict majority fraction. Verify all records and both orientations. Maintain tests for real unmerged levels.|
|P3 · CLI outputs could replace the workbook or schema.|Accept|Check resolved destinations and existing file identities before publication. Use a temporary file and rename per output. Verify hard links, symlinks, colliding JSON and CSV names and preservation of an existing audit.|

A warning alone was insufficient for P2 because the observation still disappeared from the detail rows. The revised tests assert the actual labels and rows. The detector retains the selected depth when an inferred tier is vetoed. It does not expose every possible rejected depth. The CLI protects explicit source and destination files in a trusted output directory. It provides per-file replacement, without a multi-file commit.

Reproduction commands are `python -m pytest tests/test_review.py tests/test_cross_review.py -q` and `python -m pytest -q`. See the [release report](release-0.2.md) for corpus-level outcomes.

## Astra votes on Fable's proposed safeguards

|Fable addition|Astra vote|Disposition|
|---|---|---|
|Recognize trailing repeated headings, keep merged regions whole and preserve text-only repetitions.|Accept|Retained the conservative split and negative controls.|
|Use majority-type scoring and protect a first record with the same identifier shape as later rows.|Modify|Astra reproduced a counterexample where ID was the second tier and AB and CD were genuine data. Explicit field-role labels now override the shape veto when other two-tier evidence exists. Both orientations have regression coverage.|
|Check file identities and publish with per-file atomic replacement.|Accept|Retained the checks. A failure publishing a later CSV can leave earlier files updated.|

The lead engineer confirmed the short-identifier counterexample independently before adjusting the rule. The fresh acceptance set had already been scored. After this reviewer-driven change, its case-level results were compared with the earlier run. No fresh sample labels were used to change a rule.

## Final Fable proposals and Astra votes · 0.2.1

|Fable finding|Astra vote|Disposition|
|---|---|---|
|F1 · A merged label consumed the first record as a heading tier.|Modify|Block promotion on occupied nontext cells, formulas and errors. Ignore empty merge continuations. Preserve a narrow exception for distinct years under a spanning parent with a vertical anchor. Keep likely text records below standalone parents and flag uncertain depth. Test both orientations and nested headings.|
|F2 · A compatible currency symbol and code caused a false conflict and hid incorrect totals.|Accept|Use one resolver per observation and its own heading for profiling, validation and reconciliation. Treat € as EUR. Keep isolated dollar, yen and pound symbols ambiguous. Test incompatible currencies, locale-only formats, adjacent rows and incorrect totals with and without a schema.|
|F3 · The one-record score penalty hid genuine ties.|Modify|Warn on near-ties before or after the penalty and keep both proposals. Preserve explicit strategies and aggregate precedence. Avoid an unconditional row-first rule. A two-column list and a transposed single record can have indistinguishable evidence.|

The first 27 regression cases reproduced 20 failures before fixes. The final suite adds 34 cases in `tests/test_fable.py` and passes 154 tests in total. The two additional orientation warnings in the fresh sample are a deliberate review cost. The new warning does not guarantee that the selected orientation is correct. Select an explicit strategy for known source layouts.

Exact decimal comparison remains the default. A configured `total_tolerance` is the reviewed mechanism for accommodating precision differences. The aggregate orientation notice remains a review signal even when the total-bearing layout wins on its initial score.
