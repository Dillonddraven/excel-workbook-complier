# Evaluation report for 0.1.0

This is a small synthetic benchmark. Eight files contain nine expected tables and a negative example. The generator and hand-written labels in `evaluation/corpus.py` import no compiler code. The expected cell values come from the source matrices. Table bounds, ordered labels, canonical column names and body coordinates were specified separately. One author designed the software and corpus, so this is an internal holdout with limited independence.

The truth manifest and evaluation schema were checksummed before development hardening. The manifest includes the hash of every input. The scoring command verifies those checksums. Development used a distinct corpus in `fixtures/dev`, generated mutations and temporary adversarial files. Pytest collection is limited to `tests`. The compiler was left unchanged after the held-out run. Treat this set as a historical benchmark for later work. Use a fresh independent holdout for future claims.

## Measured outcomes

|Measure|Observed|Definition|
|---|---:|---|
|Exact table recall|9/9 · 100%|Expected rectangles located in the correct file. All examples contain one worksheet.|
|Exact table precision|9/10 · 90%|Detected rectangles that were labeled as tables.|
|Files with exact table set|7/8 · 87.5%|No missing or extra rectangles.|
|Header detection|8/9 · 88.9%|Entire ordered label list correct for an expected rectangle.|
|Raw cell extraction|88/88 · 100%|Correct coordinate and typed value, or exact formula text for the formula case.|
|Body extraction|49/55 · 89.1%|Expected logical row and field position, address and value including expected blanks. Formula text is checked at its source.|
|Mapping recall|15/18 · 83.3%|Expected bindings recovered at the right table and field index.|
|Mapping precision|15/15 · 100%|Correct bindings among those emitted. Unknown or deliberately ambiguous columns have no expected binding.|
|Data preservation|88/88 · 100%|Expected populated cells extracted correctly and accounted for as headers, body or metadata. This measure excludes formatting, relationships and empty cells.|
|Emitted lineage completeness|61/61 · 100%|Every output observation resolved to the input digest, worksheet and matching source value or an absent blank.|
|Expected position coverage|49/55 · 89.1%|Expected body slots with the right reference. Resolving a reference does not prove correct interpretation.|
|False positives|1 table, 0 bindings|One notes block became a table. Its four emitted body observations had no expected records. One other table had an incorrect layout.|
|Validation status|7/8 without error findings|A duplicate heading caused the expected mapping error. This is separate from accuracy.|

**Unresolved findings.** One orientation was marked provisional. One duplicate heading generated one ambiguous mapping error. There were 12 unmapped-field warnings, including intentionally out-of-schema fields. One missing formula cache left one total unchecked. One metadata warning accounted for a memo. One total matched. These counts overlap and should not be summed as unique errors. The two important semantic failures below had no specific orientation or table warning.

- **notes** contained key-value metadata in A1:B3. Its geometry looked like a valid text table. The parser accepted it and reported two unmapped columns.
- **panels** contained two unmerged header rows. The parser selected column labels in B2:D5, missed all three expected bindings and misplaced six expected body slots. It emitted eight observations in that region. All source values remain traceable.

## Timing

One untimed compilation per file preceded 15 timed calls on the same file. The 120 warm calls measured local reading, digesting, parsing, mapping against a preloaded schema and validation with `perf_counter_ns`. Median **0.485 ms/file**, nearest-rank p95 **0.642 ms/file**, aggregate **1,972.6 files/s**. The environment was arm64 macOS with Python 3.12.13, openpyxl 3.1.5 and defusedxml 0.7.1. Inputs were roughly 5 KB each. OS caches, small inputs and a warm interpreter influence these numbers. They exclude process startup, registry access and output serialization. No large-file, parallel, server capacity or real-world performance estimate is justified.

## Reproduce and diagnose

```sh
python -m pytest -q
python -m evaluation.run > demo-output/recheck.json
```

Create `demo-output` with the demo first. Compare counts, per-file findings and source hashes with `evaluation/results.json`. Timing varies. The archived input binaries matter because ZIP timestamps can change on regeneration. To create a new benchmark, copy the generator to a separate location, revise the independent labels, freeze the new inputs and record a fresh checksum manifest. Running `python -m evaluation.corpus` in place replaces the original corpus and invalidates the checksums.

The initial development run produced 42 passes and 18 failures. Sixteen mutations exposed unstable orientation ties, one irregular table exposed weak label evidence, and one test failed to populate an alternate empty XML cache representation. The implementation now rounds strategy scores, considers descriptive labels, annotates close scores and preserves sparse final rows. The cache test handles both XML spellings. After the fixes all 60 tests passed. The expanded suite passed 71 tests, including 32 origin, visibility, field order and transposition combinations, guard checks, mapping drift, cache behavior, adapters and relationship inference. Static checks cover the library with mypy and the repository with Ruff.
