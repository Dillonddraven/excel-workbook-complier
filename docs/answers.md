# Study guide answers

These are reference arguments. Other designs are defensible when their trade-offs and evidence are explicit.

## I · Trace one observation

1. The normalized observation carries a sheet and address. The enclosing book carries a SHA-256 digest and a display name. Together the digest, Dispatch and D4 identify the input observation. Archive the input bytes to resolve the digest beyond this process.
2. All three can project to a null. A missing physical cell returns None from lookup. A styled blank resolves to a stored cell with a style and no value. An uncached formula resolves to a cell with formula text and null value. The audit preserves these differences.
3. The parent label explains what the leaf measures. Opening points to C2 and C3. Closing points to C2 and D3. Both share the merge anchor at C2. Taking D2 literally would lose the parent.
4. Two records with three fields, two records with two fields and three rows with two fields give 6 + 4 + 6 = 16. The final quantity row is a total. Even when its cache is available it should be excluded from detail-only sums.

## II · Interrogate the boundaries

5. The byte digest, coordinates, table ID and observation references change. An externally assigned source identity stays stable. The approval signature stays stable if ordered headers, strategy, profiles and contract are unchanged. A position-derived approval key would break that property.
6. Duplicate labels can represent distinct periods or measures. First-match behavior is sensitive to reordering. Automatic matching reports ambiguity and retains both observations. An analyst can approve a specific parsed index and leave the other unbound or assign it to another reviewed target. A swap between indistinguishable columns can evade drift detection.
7. Preserve both stored types and report the mismatch. The leading zeros might be meaningful identifiers. A reviewed transformation needs a field definition, locale and precision policy, source references and a record of the original text. This version intentionally omits conversion.
8. Let the left table contain A twice and B once, and the right table also contain A twice and B once. A join on ID yields four A rows and one B row. Equal sets reveal neither uniqueness nor the intended grain. Confirm key constraints, period and multiplicity first.

## III · Challenge the algorithms

9. An Owner and Region row above Lee and West can be a record or a document annotation. Styles, repeated neighboring records, an explicit Excel table range and a reviewed template can help. Where evidence stays weak, retain metadata and request review. A score gap cannot prove the chosen semantics.
10. Implement a narrow Strategy with a predicate over Region, return a Layout with depth two, and return None elsewhere. Register it ahead of the defaults and test negative examples. Strategies only operate on a candidate. Splitting a fused region requires a segmentation change.
11. It establishes arithmetic agreement for the observed numeric values and the assumed scope. The cache may be stale, the expression may reference unrelated cells, displayed amounts may be rounded or the business scope may differ. Reading a cache is separate from evaluating dependencies.
12. The first metric conditions on emitted observations. An incorrect transposition and an extra table can still point to real cells. The second compares logical slots to independently specified positions. Gate a known import with expected positions, schema checks, approved structure, reconciliations and review findings. Use resolvability as a separate audit invariant.

## IV · Redesign under constraints

13. ZIP metadata and decompression, XML tree construction, expanded grid positions and audit serialization all allocate separately. Check package sizes, parse with bounded streaming events, cap grid and repeated labels, and stream audit output to a bounded sink. Place process limits around the entire reader because some allocations precede application checks.
14. Write append-only revisions containing source identity, contract and parser versions, ordered signature, bindings, reviewer, timestamp, rationale and parent ID. Compare the expected parent inside an atomic transaction. Restore a prior configuration by creating another revision. Store the applied revision and input digest with each run.
15. Sample by independent workbook family and time period. Partition before tuning so mutations of one source stay together. Predefine acceptable precision, recall, unresolved cases and time per review. Cost an incorrect accepted mapping using likely downstream remediation and compare it with review cost. Run a blinded holdout and a limited shadow deployment before enabling writes.
16. Table boundaries, final header choices, type consistency and totals can depend on later rows. Spool raw events keyed by digest, sheet and coordinate, maintain bounded sketches and candidate ranges, then replay selected ranges in a second pass. Record revised decisions separately. Recompute affected outputs without overwriting evidence.

## V · Review the 0.2 changes

17. SQLite serializes the two writes. The first commits revision 4. The next sees a changed revision and raises ApprovalConflict before inserting anything. Without an expectation, both append, and revision 5 becomes active. Both remain available in history.
18. A tolerance applies only to complete, comparable inputs in a single scope. Conflicting currencies produce an unchecked total. A field contract with an explicit currency also reports the mismatching detail separately. The compiler performs no conversion.
19. Interpreter startup and imports precede resource setup. On Linux the address-space ceiling applies after setup. On macOS the worker can exhaust memory building XML trees, observations or a JSON string despite the file-size limit. Additional OS isolation and enforced memory limits are needed for an upload service.
