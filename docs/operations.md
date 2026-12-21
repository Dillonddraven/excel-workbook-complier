# Operating boundaries and troubleshooting

## Supported input

The reader supports a subset of transitional XLSX with conventional workbook, style, shared string and worksheet part names. It retains explicit cell coordinates, storage types, decoded strings, numeric text, formula text and attributes, cached values, style indexes, number formats, style XML, merges, explicit row and column hiding, sheet visibility, date epoch, core properties, member names and workbook fingerprint. Rich text runs are flattened. The lexical value of a shared string cell is its table index. A raw formula is prefixed with an equals sign.

Keep the original bytes. Formatting is recorded as evidence without rendering Excel's conditional styles, row height, widths or themes. The compiler does not model comments, drawings, pivot caches, embedded objects, chart sheets or linked workbook contents. It ignores unmodeled parts or rejects an unsupported layout. It cannot round-trip an XLSX. The file-based reader also accepts read-only XLSM. VBA is ignored. Macro-driven values may be stale or unavailable. Legacy XLS, XLSB, encrypted packages, strict OOXML and macro execution are outside scope.

- Blank rows and columns can split a logical dataset. Touching regions can fuse without Excel declarations. Undeclared one-column regions stay in metadata. Standard declared tables with headers use the worksheet’s local table parts and support a single column. A singleton leading row can be a title or an incomplete header. Sparse internal rows, repeated sections, unmerged levels and free-form notes require review.
- Labels in the first field matching Total, Grand Total or Subtotal are reserved by the heuristic. A legitimate record with one of those labels can be misclassified. Subtotals sum detail rows since the last aggregate. Totals sum all preceding detail rows. Reconciliation defaults to exact equality. An explicitly bound numeric field can allow an absolute decimal tolerance. Arithmetic reconciliation uses row roles. Formula tracing is independent of reconciliation. Mixed observed tags, nulls or nonnumeric inputs can prevent checks. Absent tags do not establish compatible units.
- The default audit and trace leave formulas inert. The opt-in [report](report.md) uses a restricted evaluator. Cache freshness is unknowable. The [formula trace](formulas.md) can reconstruct supported shared followers while preserving their original formula attributes and empty bodies. Caches can feed profiles and checks and always produce warnings. Treat missing caches as unknown. Excel serial 60 under the 1900 system is flagged. Numeric date conversion uses the openpyxl date convention with millisecond rounding. Ambiguous date strings remain text.
- Tokens and symbols are limited hints. No exchange rates, inferred currency from locale, fuzzy aliases, scale adjustments or automatic parsing of text numbers. Ambiguous symbols and mixed columns require review. A selected schema can make missing values, wrong types, duplicates, ambiguous matches or unit conflicts validation errors.
- `valid` only reports whether an error finding exists. False positives may survive. Never publish an unreviewed inferred schema on this signal alone.

## Debug from the source outward

|Symptom|Inspect first|Next step|
|---|---|---|
|InputError|File size, actual package type, part list, sheet kinds and the exception chain|Reproduce with a small synthetic input. A rejected book has no partial success result.|
|Missing table|Compare sheet cell coordinates with metadata and `unclassified` findings|Check for separator gaps, missing text labels or singleton rows. Run the two proposals on the same region in a debugger.|
|Wrong direction|Table bounds, strategy name, path references and first two records|Pass only `Labels()` or `Labels(True)` from structure for a controlled experiment. Scope an override to reviewed evidence.|
|Unexpected null|Observation reference and `raw.lookup`|Distinguish absent storage, styled blank, merged follower, Excel error and missing formula cache.|
|Unmapped key|Ordered labels, contract version and `dataset.bindings`|Test aliases with `Field.matches`. Inspect duplicate aliases and the source identity before approving.|
|Schema drift|Compare current and previously approved `registry.signature` values|Check changed field order, kind, unit, strategy or schema. Review, then explicitly replace the approval.|
|Incorrect total|Review `roles`, amounts and formula evidence in source order|Confirm the scope and unit assumptions. Preserve the exception and original evidence.|

For a failing run use `python -m pytest -x --pdb` or `python -m pdb examples/demo.py`. Start at `compile_workbook` and step into the smallest failing stage. Make a failing synthetic test independent of the production parser. Capture both expected dimensions and a few exact addresses before changing any heuristic. Run all mutations after a change.

## Trust boundary and resource costs

Workbooks are untrusted. Configuration, paths, registry files, plugin code and output locations are caller-controlled and trusted. Do not let a workbook choose a file path, SQL identifier, strategy import or registry identity. Keep the digest with your original and secure outputs like the original, since hidden cells, author metadata and formulas can contain sensitive information.

The reader opens bounded bytes and reads selected ZIP members in memory. It checks declared expanded sizes and duplicate names, rejects recognized macro packages mislabeled as XLSX, uses defusedxml with DTDs forbidden, skips external workbook relationships, never extracts files and performs no formula execution. SQL uses parameters. CSV protects common formula-like strings after leading whitespace. Spreadsheet import behavior varies. Use JSON for fidelity and load CSV columns as text when values are untrusted.

Defaults in `Limits` are 16,000,000 input bytes, 48,000,000 declared expanded bytes, 1,000 parts, 100 worksheets, 150,000 stored cells, 500,000 total merge and candidate positions, 65,536 characters per value or formula and 5,000 merges per sheet. Example usage is `compile_workbook(path, limits=Limits(cells=25000, grid=75000))`. Additional text budgets limit repeated formats and labels. A format code above 1,024 characters is rejected.

These checks are incomplete isolation. ZIP directory parsing and XML trees consume memory before some limits are enforced. The parser reads a full sheet tree and materializes observations for blank positions inside candidate rectangles. For untrusted uploads, run in a separate low-privilege process with enforced CPU, memory, wall-clock and output limits, no network and a private working directory. Keep libraries current, restrict retention, and use review queues. The optional bounded worker provides one layer of protection. It uses a fresh POSIX interpreter, an environment with private temporary storage and limited numeric library threads, and a file for the audit response. Default ceilings are 30 seconds of wall time, 20 CPU seconds, 64,000,000 bytes of output and, on Linux only, 768,000,000 bytes of virtual address space. The memory ceiling is applied after library import. On macOS there is no hard memory ceiling. The output cap covers serialization to disk, while JSON construction still materializes the audit in memory. The worker does not drop user privileges or prevent network access. Use a separately isolated account or container to enforce those policies. There is no upload service.

```python
from pathlib import Path
from workbook_compiler.worker import Budget, bounded_audit

payload, valid = bounded_audit(Path("fixtures/dev/dispatch.xlsx"),
                               budget=Budget(seconds=20, output_bytes=2_000_000))
assert valid
```

The API returns a UTF-8 JSON string and a separate validity flag. Passing `trace="Sheet!A1"` returns a text trace with the same flag. A validation failure still yields the audit. A timeout, oversized response, input rejection or process failure raises InputError without returning a partial document. Launch the installed package in a virtual environment because isolated mode does not inherit PYTHONPATH.

For C occupied cells, G admitted grid and merge positions and F schema fields, geometry sorting is roughly O(C log C), built-in proposal scans and table construction scale with G, and direct alias matching scans each field against every column and alias. These estimates assume bounded token lengths. Reconciliation uses running sums. Memory includes ZIP bytes, XML, raw and parsed structures, plus a second nested object graph and JSON text during audit export. Large shared strings and repeated headers can dominate. SQLite writes append and repeat on retries. The registry appends one SQLite row per approval and checks the expected revision inside an immediate transaction when supplied. Without that argument, writes are unconditional. Reviewer names are caller-supplied. Local database owners can edit history outside the API.

## Isolated audits

With Docker running in Linux container mode, build the image once and run it on a local workbook. Use a new output path because shell redirection truncates existing files.

```sh
docker build -t uwc-local:0.8.0 .
scripts/isolated-audit fixtures/dev/mixed.xlsx > isolated.json
python -m evaluation.check_container
```

The wrapper feeds a regular file over stdin. No host directories are mounted. The container runs as an unprivileged user with a read-only root filesystem, no network, dropped capabilities, one CPU, a 1 GiB memory limit and 96 MiB of temporary space. It uses the bounded worker with strict layout review. The audit uses the placeholder filename `input.xlsx` and preserves the source digest. Exit codes 0, 1 and 2 follow the CLI. Docker itself may return other codes. The image build needs network access. Runtime requires a local image and a Docker host that enforces resource limits.

The container test exercises accepted, deferred, malformed and oversized expanded inputs. The worker deadline starts after the input has arrived. A public upload service would also need request limits, authentication, host hardening, retention controls and monitoring.

## Prioritized roadmap

1. **P0 · Calibrate review decisions.** Collect independently labeled workbooks to measure the precision and coverage of strict layout review and styled headings.
2. **P0 · Validate any future upload service.** Test host-specific isolation, admission controls, concurrency and peak memory before deploying an endpoint.
3. **P1 · Make approvals auditable.** Add authenticated reviewer identity, schema diffs, an explicit approval queue and replayable configuration snapshots to the local revision history.
4. **P1 · Extend semantic contracts.** Introduce reviewed scale and unit transformations with conversion provenance, richer date policies, relationship constraints, subtotal scopes and documented rounding tolerances. Keep finance vocabulary in extensions.
5. **P2 · Scale ingestion and export.** Benchmark representative large sheets, stream XML and audit events, add chunked typed storage, idempotent database loads and batch-level reconciliation. Keep raw evidence independently addressable.
