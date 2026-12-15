---
name: agy-review
description: >-
  Run read-only adversarial design reviews, architecture audits, and PR code
  reviews using Antigravity CLI (`agy --mode plan`). Produces structured
  PASS / PASS WITH CONDITIONS / FAIL verdicts and severity-ranked fix lists
  while verifying the working tree remains untouched. Use when reviewing specs,
  diffs, or pull requests before merging. DO NOT USE when edits are requested.
license: Apache-2.0
compatibility: Requires `agy` CLI (logged in) and `git`.
metadata:
  version: "1.0.0"
  author: "j0935586110-lgtm"
---

# agy Adversarial Review (Read-Only)

Use `agy` in strict read-only mode to catch architectural flaws, security regressions, and edge-case bugs **before** code is written or merged.

## Two Review Modes

1. **Pure-Reasoning Embedded Review (Highest Determinism)**
   - Embed the full spec, diff, or public draft directly in the prompt.
   - Include: `RULES: Do NOT call any tools. All required context is embedded below.`
   - Ideal for reviewing public PR comments, release notes, or security contracts.
2. **Repo-Grounded Read-Only Review**
   - Invoke with `--mode plan --add-dir <repo>`.
   - Verify `git -C <repo> status --porcelain` is unchanged after `agy` exits.

## Mandatory Prompt Elements

Always include these four elements in your review prompt:

1. **The Attack Question**: *"If you wanted to make this design fail or bypass its guardrails, where would you start?"*
2. **Hard Invariants**: List exact API names, security boundaries, and non-goals explicitly.
3. **Structured Verdicts**: Require `PASS`, `PASS WITH CONDITIONS`, or `FAIL` per requirement (never vague prose).
4. **Severity-Ranked Fix List**: Group findings into `CRITICAL`, `MAJOR`, and `MINOR` with exact file/line references so the output directly serves as the next coding spec.

## Quick Command

```bash
agy --mode plan \
    --add-dir /path/to/repo \
    --print-timeout 0 \
    --output-format json \
    --print="$(cat review-spec.md)"
```

After running, check `git status --porcelain` and inspect any `file://` links under `~/.gemini/antigravity-cli/brain/` if `stdout` only returned a summary.
