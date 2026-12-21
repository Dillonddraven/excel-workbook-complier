# Architecture and scope

The first customer is a local analyst combining inconsistent, untrusted XLSX files under a reviewed data contract. A successful run must account for every stored cell, locate every emitted value in the source, and distinguish evidence, interpretation and approval. An unsupported input may fail explicitly. A review finding must travel with the result. No network service, credentials, training data or formula evaluator are required.

Version 1 targets rectangular datasets with row or column labels and visible gaps between datasets. Non-goals include format conversion, rendering, recalculation, automatic currency conversion, identity resolution, lossless workbook rewriting and running untrusted Python extensions.

```mermaid
flowchart TD
  X[XLSX bytes] --> G[ZIP and XML guard]
  G --> R[Raw book]
  R --> S[Split sheet into candidate regions]
  S --> D{Strategy selection}
  D --> H[Row headers]
  D --> V[Column headers]
  D --> C[Custom strategy]
  H & V & C --> P[Parsed tables and source references]
  P --> I[Type and unit profiles]
  I --> N[Exact mapping]
  A[Approved mappings in SQLite] --> N
  F[Optional domain schema] --> N
  N --> T[Normalized records]
  T --> Q[Validation and reconciliation]
  R & P & Q --> B[Versioned compilation and findings]
  B --> O[Audit JSON / CSV / pandas / SQLite]
```

## Component contracts

The package lives in `src/workbook_compiler`. Dependencies point toward `model.py`, the typed vocabulary shared by the stages. The composition root is `compiler.py`. Tests and synthetic source generators live outside the installable package. Evaluation has its own corpus and scoring program.

|Module|Input → output|Reason for the boundary|
|---|---|---|
|ingest|Path → Book or InputError|Contain format handling and resource limits. Keep the workbook fingerprint, parts, formats, lexical values, formulas and caches.|
|structure|Sheet → regions → Table objects and metadata references|Keep geometry independent of field names. Strategies score the same region and return a header layout or abstain.|
|semantics|Column observations → Profile and findings|Separate evidence about values and units from canonical policy.|
|normalize|Table + optional Schema + optional approved mapping → Dataset|Apply explicit names, carry unknown columns and report conflicts. No implicit type conversion.|
|registry|Trusted approval + source identity + schema → durable, comparable signature and bindings|Keep human decisions out of parsing and detect changes before reuse.|
|validate|Parsed and normalized data → findings|Check values against expectations, detect contradictions and check totals where possible.|
|outputs|Compilation or Dataset → audit document or row projections|Allow downstream storage and analysis without coupling parsing to a database.|
|extensions|Domain configuration → Schema|Keep industry vocabulary outside the default parser.|

A compilation contains three independent views. The raw layer stores sparse source evidence, including styled blanks. The parsed layer assigns header paths and source positions to ordered fields and records, including subtotal candidates. The normalized layer assigns unique keys to observations with references. A reference is resolved in the enclosing book by worksheet and A1 address. The book digest distinguishes identically named files. Empty positions inside a table carry coordinates even when no cell was serialized. Output order is deterministic for a fixed input, strategy order, registry and schema.

## Decisions

1. **ADR 001 — Offline, bounded OOXML reading.** Read a limited subset of XML from ZIP members in memory. Retain lexical values and formula caches together. A DataFrame-first reader loses important geometry. Full Excel automation has a larger execution surface. The cost is explicit support boundaries and the need for format regression tests.
2. **ADR 002 — Typed, versioned snapshots.** Dataclasses allow direct inspection and a single audit serialization. A mutable grid shared across stages would make it hard to explain changes. Snapshots cost memory. Breaking wire changes require a new IR version and reader migration.
3. **ADR 003 — Scored strategies and abstention.** A deterministic rule can be debugged against one region. Plugins can implement the same contract, including a user-supplied model behind a local adapter. No automatic external interpretation. Weak evidence generates review work. A trained classifier would need representative labeled data and calibration.
4. **ADR 004 — Explicit canonical contracts.** Prefer exact, normalized aliases to fuzzy matching. Ambiguous matches stay separate. Store approvals in SQLite with a caller-owned source identity. A workbook digest alone would prevent reuse after ordinary data edits. Layout changes require review. Concurrent multi-host approval workflows are out of scope.
5. **ADR 005 — Audit first.** Keep original evidence in JSON. Row-oriented exports are projections with a narrower fidelity contract. This makes ordinary SQL and pandas workflows possible without treating a CSV as an archive.

## Trace one compilation

```mermaid
sequenceDiagram
  actor Analyst
  participant C as compile_workbook
  participant R as Reader
  participant P as Structural parser
  participant S as Strategy candidates
  participant N as Schema and registry
  participant V as Validation
  Analyst->>C: Path, optional contracts and identities
  C->>R: Read within configured limits
  R-->>C: Book and source findings
  C->>P: Parse each sheet
  loop Each rectangular candidate
    P->>S: Propose a header layout
    S-->>P: Score, direction and depth or abstention
    P->>P: Build header paths, observations and profiles
  end
  P-->>C: Tables, remaining references and candidate relationships
  loop Each table
    C->>N: Select contract and check approved signature
    alt Drift
      N-->>C: Preserve original fields and raise review error
    else Approved or unregistered
      N-->>C: Approved bindings or exact alias matches
    end
    C->>V: Verify contract and arithmetic
    V-->>C: Findings with severity and location
  end
  C-->>Analyst: Compilation with all three representations
```

Follow `examples/demo.py` in a debugger. Lineage runs backward through the same objects.

1. **Bytes to evidence.** The reader hashes the exact bytes of `dispatch.xlsx`. The numeric XML value at `Dispatch!D4` becomes a Decimal equal to five. Its raw cell retains the string `5`, source storage type, style index and number format. A hidden row and a hidden column intersect here. Visibility never suppresses extraction.
2. **Geometry to tables.** Empty row bands and column gaps separate three regions. The single occupied title cell B1 remains in metadata. In B2:D5 the C2:D2 merge provides the shared parent label Stock. D3 supplies Close. Column 2, using zero-based indexes, has the path `("Stock", "Close")` and header references C2 and D3. Only headers inherit merged anchors.
3. **Tables to meaning.** The two closing observations are numeric. The parser links equal sets of Item ID values in the stock and quantity tables as a candidate relationship. It preserves the two tables independently because matching identifiers alone do not establish business meaning.
4. **Meaning to records.** The demo selects the stock contract only for a table containing Stock / Open. The Stock / Close alias selects `closing`. Inspect `result.normalized[0].records[0]["closing"].ref`, then call `result.raw.lookup` with that reference. For an absent physical cell, lookup returns None. A formula without a cache has a real raw cell with a formula and a null value.
5. **Checks to output.** Quantity total C11 contains `=SUM(C9:C10)` without a cached value. Two findings explain the missing cache and unchecked total. Two other warnings account for the title and a plausible alternative orientation for the City and Bins table. SQLite receives 16 observations, including the unresolved total. No formula is evaluated.

## Why the strategies disagree

The parser groups adjacent occupied row numbers, splits each band across absent columns and splits again across absent rows. It skips leading singleton rows and ignores one-dimensional regions. Repeated complete text headings in either orientation can split an unmerged candidate before scoring. At least one common field must be numeric at the first and last body position of each populated section. A trailing repeated heading without a body stays in metadata. The result carries a review finding because repeated pages might belong to one logical table. A repeated row of ordinary text has insufficient evidence. Merged candidates containing a repeated header remain whole with a warning. These conventions favor reports with whitespace separators or repeated page headings. Notes and data with the same geometry may be indistinguishable.

The default detector retains likely key-value blocks as metadata with a finding. A candidate with two text tiers can use the second level when at least two columns change to consistent typed observations and there is supporting evidence from repeated parent labels or descriptive expansions of short labels. Inferred tiers generate a review warning. Each accepted table exposes the scored proposals, orientation, reason and header depth through `table.proposals`.

Both built-ins evaluate the first logical line and up to 32 observations per field in their own orientation. A text label is required. A merge spanning siblings can add a header tier, up to five levels. Nontext children normally veto promotion. A narrow exception allows distinct numeric years under a spanning parent alongside a vertically anchored field. This exception and unanchored text tiers require review. Text below a standalone parent can instead be the first observation, so the parser keeps it in the body and flags the depth. Each field receives credit for the fraction of observations belonging to a strict majority type. A tied type distribution receives zero credit. Scores also combine text coverage, merged structure, descriptive words and recognized units. The parser rejects an unmerged second tier when it appears to begin a series of similarly shaped identifiers or contains recognized placeholders in measurement fields. Those observations remain available to mixed-type validation. A one-record layout with more than two fields incurs a small penalty. These scores rank hypotheses and have no probability interpretation. Below 0.5 the parser abstains. Below 0.75 it marks weak evidence. A gap below 0.08 before or after the one-record penalty marks a provisional orientation. The penalty influences selection but cannot eliminate a tie warning. Stable strategy order breaks exact ties. The default strategies have one override. If a single-record interpretation competes with a numeric series of at least two details and an explicit final total, prefer the latter and record `aggregate_orientation`. The selected layout is always listed first, even if the override defeats a higher score. Passing an explicit strategy list bypasses default metadata and section rules, allowing trusted templates to override them.

Type inference observes stored types and date formats. A numeric-looking string stays text. Unit and currency tags come from a small vocabulary in labels, numeric text and format literals. They are evidence, never conversion instructions. The euro sign denotes EUR. A dollar, pound or yen sign needs one compatible explicit currency code in the same observation or its heading. An adjacent row, a schema expectation or a locale alone cannot disambiguate a symbol. The resolver is shared by column profiles, contract checks and reconciliation. Raw format strings remain available for review. A changed currency profile can invalidate older approvals. Fields named with identifier tokens can form relationship candidates across tables if they share a case-folded label, kind and identical complete domains of at least two values. This excludes null identifiers. Duplicate values can still exist. The output records a group of table IDs and column indexes.

## Add a strategy

Use a narrow predicate with explicit abstention. This example supports a known report family that uses two unmerged heading rows. The engine handles coordinates and missing cells. A high score deliberately gives the trusted rule priority.

```python
from workbook_compiler import compile_workbook
from workbook_compiler.structure import DEFAULT, Layout, Region

class WarehouseHeadings:
    name = "warehouse-v1"

    def propose(self, region: Region) -> Layout | None:
        height, width = region.shape()
        if height < 3 or width < 2:
            return None
        a, b = region.at(0, 0), region.at(1, 0)
        if a and b and (a.value, b.value) == ("Warehouse", "Location"):
            return Layout(score=2.0, depth=2)
        return None

result = compile_workbook("fixtures/dev/dispatch.xlsx",
                          strategies=(WarehouseHeadings(), *DEFAULT))
```

Test the positive case, a similar negative case, transposition, a shifted origin and one incomplete body row. Check every emitted reference against the raw layer. A strategy can choose orientation and depth inside the supplied bounds. Changing segmentation requires a new structural stage. A trusted adapter could obtain a proposal from a local model through this same interface. Keep network access disabled unless explicitly authorized, record the adapter version, validate its output and keep deterministic fallback tests.

## Mapping and reproducibility

A registry signature includes the schema, strategy name, ordered header paths, observed kinds, units, currencies and non-default percentage scaling. The default zero tolerance and ordinary scale are omitted for compatibility. Existing approvals for scaled percentages require review on migration. A numeric observation keeps its raw Decimal and a display multiplier of 100 for an unescaped percent marker or 1 for a literal suffix. A conflict across numeric format sections is unresolved. The parser does not render conditional Excel formats. Row count, workbook name, physical position and raw values are excluded. This lets a table move without losing its identity. A newly empty column can cause conservative drift. An undetectable meaning change under an identical signature still requires human oversight. A registered approval takes precedence over all alias matching. The absence of a registered decision permits exact matching. The dataset records the revision used for a successful approval. The registry serializes updates with BEGIN IMMEDIATE. Passing an expected revision turns an unconditional append into a compare-and-set operation. A stale reviewer can reload history and reassess the newer decision. A mismatched signature blocks the entire mapping.

The IR is versioned independently of package and schema versions. Frozen dataclasses prevent attribute reassignment but their contained dictionaries are mutable. Consumers should treat snapshots as read-only. The JSON audit records the resolved bindings and findings. Archive input bytes, code version, strategy configuration, schema and registry snapshot separately when full replay is required.
