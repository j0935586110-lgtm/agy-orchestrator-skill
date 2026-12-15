# Adversarial Design / Code Review Spec

## Rules
- READ-ONLY review: do NOT modify any files.
- If all context is embedded below, do NOT call external tools.

## Hard Invariants & Security Boundaries
1. <Invariant 1, e.g., No unauthenticated write endpoints>
2. <Invariant 2, e.g., Lock FDs must never leak to child processes>

## Required Attack Question
> **If you wanted to make this design fail or bypass its guardrails, where would you start?**

## Output Format (Strict)
1. **Per-Invariant Verdict Table**: `Invariant | Verdict (PASS / PASS WITH CONDITIONS / FAIL) | Evidence (file:line)`
2. **Severity-Ranked Mandatory Fix List**:
   - `CRITICAL` (blocks merge)
   - `MAJOR` (must fix before release)
   - `MINOR` (follow-up improvement)

## Subject Under Review
<Paste design doc, diff, or list target files here>
