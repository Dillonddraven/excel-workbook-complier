# Socratic study guide

Use the demo and synthetic fixtures. Predict an outcome first, then locate the line of code that explains it. Keep a list of assumptions your experiment did not test. Consult the separate answer key only after you can defend a prediction.

## I · Trace one observation

1. Follow the closing stock of five backward from a normalized record. Which objects are essential to locate the source when two workbooks share the same filename?
2. Compare a missing body cell, a styled blank and a formula without a cache. Which distinctions survive in a DataFrame? How would you recover the others?
3. Why does a hierarchical column need multiple header references? Draw the references for the two stock columns in the demo.
4. Predict the number of SQLite observations in the demo. Which rows could lead an analyst to double count?

## II · Interrogate the boundaries

5. A workbook changes only by inserting three rows above the table. Which identifiers and signatures should change? Which should be stable?
6. Two source columns have the same name. Why is choosing the first one dangerous? How can an analyst resolve the conflict while preserving both columns?
7. A field contains the text 0012 and the number 12. Should a canonical numeric contract coerce either value? What evidence would justify a conversion?
8. Two tables share the same complete set of item IDs. Can a join still inflate quantities? Construct a minimal counterexample.

## III · Challenge the algorithms

9. Create a two-by-two grid of text that can describe either metadata or a table. What could a better parser observe, and when should it abstain?
10. How would you introduce an unfamiliar two-level heading pattern without changing the finance extension or the compiler entry point? Where would a strategy alone fall short?
11. A cached total equals the detail sum. What does that establish about the formula? What remains uncertain?
12. In the held-out report, all 61 emitted references resolve but only 49 of 55 expected body positions are correct. How can both statements be true? Which metric would you use for a downstream import gate?

## IV · Redesign under constraints

13. A small compressed file expands to a huge worksheet. Identify three distinct sources of peak memory and propose a boundary at which each can be limited.
14. Design a registry that supports two simultaneous reviewers, rollback and exact replay. Which data belong in an immutable revision?
15. A new strategy improves recall but doubles the review queue. Design an experiment that could justify deployment. Define the unit of sampling, a false-positive cost and how to prevent test leakage.
16. Sketch a streaming implementation. Which decisions require future rows? How would you preserve evidence and stable lineage if your first interpretation changes?

## V · Review the 0.2 changes

17. Two reviewers both read revision 3, make different edits and call approve. What can each observe if both supply expected_revision=3? How does the result change if neither does?
18. A total is off by 0.005, and the approved numeric contract allows 0.01. Can it pass if only one input is in a different currency? Which evidence takes precedence?
19. What memory can the bounded worker consume before it enforces limits? Which promises would you be comfortable making to users uploading arbitrary workbooks on macOS?
