# agy Capabilities & Battle-Tested Prompt Patterns

Beyond basic coding, `agy` excels at five high-leverage workflows when prompted with strict constraints and verification gates.

---

## 1. Autonomous Headless Coding

Best for multi-file implementation, refactoring, and test-driven bug fixes.

- **Flags**: `--mode accept-edits --dangerously-skip-permissions --add-dir <repo> --print-timeout 30m0s --output-format json`
- **Isolation**: Always run inside a dedicated `git worktree` (`agy-runner.py dispatch --worktree`).
- **Prompt Structure**:
  ```markdown
  # Task: <Short Title>

  ## Context & Scope
  - Target repo: <path>
  - Only modify files under: <directories/files>

  ## Requirements
  1. ...
  2. ...

  ## Hard Constraints
  - Do NOT modify unrelated files or lockfiles.
  - Add a permanent regression test reproducing the original failure before fixing.

  ## Verification Gate (Must Run & Report)
  - Run: `<test command>`
  - Run: `<linter/formatter command>`
  - Output a concise summary listing changed files, exact commands run, and any untested scope.
  ```

---

## 2. Adversarial Design & Code Review

Reviewing at the **design stage** is an order of magnitude cheaper than fixing after implementation.

- **Two Review Modes**:
  1. **Strict Pure-Reasoning Review (No Tools)**: Embed the full spec/diff in the prompt and explicitly add:
     `RULES: Do NOT call any tools. All required context is embedded below.`
     Ideal for reviewing public-facing actions (PR comments, release notes, security specs).
  2. **Repo-Grounded Read-Only Review**: Use `--mode plan --add-dir <repo>` and verify `git status --porcelain` is empty afterward.
- **4 Rules That Make Reviews 10x Sharper**:
  1. **Always ask the attack question**: *"If you wanted to make this design fail or bypass its guardrails, where would you start?"* — this surfaces real exploit/failure paths instead of generic checklists.
  2. **Force structured verdicts per item**: `PASS` / `PASS WITH CONDITIONS` / `FAIL` (no vague prose).
  3. **Require a severity-ranked mandatory fix list** (`CRITICAL` / `MAJOR` / `MINOR`) so the output immediately serves as the next coding task spec.
  4. **State hard invariants explicitly**: List exact API names, boundaries, and non-goals. Hit rate comes from concrete invariant violations, not "please review if this is good."

---

## 3. UI / Visual Inspection

Use `agy` to audit screenshots (layout overflow, broken alignment, contrast, missing states) without consuming separate vision API budget.

- **Key Prompt Rule**: Force `agy` to **anchor the exact region first** (*"First state which component/region and exact visible text you are inspecting before critiquing it."*). Without region-anchoring, visual critiques tend to be generic and hard to verify.
- Ask for a structured defect table: `Region | Observed Issue | Severity | Concrete CSS/Layout Fix`.

---

## 4. Batch LLM-as-Judge Evaluation

When grading many Q&A pairs, RAG answers, or compliance outputs in one batch:

1. **Pre-filter deterministically first**: Run a fast script for exact number/code/regex checks before calling `agy`. **Strip URLs before extracting numbers** (IDs inside URLs cause massive false positives).
2. **Lock the verdict ladder**:
   - `wrong`: Directly contradicts authoritative evidence for the **same entity** — must cite `(a) answer claim`, `(b) evidence quote`, `(c) exact discrepancy`.
   - `suspect`: Not verifiable from provided evidence.
   - `ok`: Consistent with evidence.
   - Explicitly state: *"Do NOT mark an answer `suspect` just because it could be more detailed."*
3. **Entity-Alignment Rule (Anti-False-Positive)**:
   - Explicitly state: *"If retrieved evidence belongs to a different product/file/entity ID, you MUST NOT mark `wrong`—mark `suspect` and note which entity needs verification."*
4. **Embed Authoritative Full Text & Ban Parametric Memory**:
   - *"Do NOT rely on your own domain memory. Judge strictly against the provided authoritative text. If a cited clause/number is absent from the provided text, mark as needing human review—never `wrong`."*
5. **Spot-check the judge**: Always manually verify a sample of `wrong` verdicts against primary sources.

---

## 5. Deep Research & Feasibility Assessment

For `RESEARCH ONLY` tasks (evaluating libraries, APIs, architectures):

- Pass `--dangerously-skip-permissions` so `agy` can use its built-in web search and URL fetch tools—you can pass URLs directly in the prompt.
- **Verification Gate**: Never trust researched URLs or claims blindly.
  - Check HTTP status (`curl -sL -o /dev/null -w '%{http_code}' <url>`) and spot-check key quotes against primary pages.
  - Ignore internal grounding redirect URLs (e.g. `vertexaisearch.cloud.google.com/grounding-api-redirect/...`) as final citations; resolve to canonical source URLs.

---

## 6. Checkpoint-Based Long Tasks & Resumption

For multi-phase work that might exceed a single turn:

1. Instruct `agy` to maintain `PLAN.md` and `status.json` (`completed_phases`, `next_phase`, `status`) inside the workdir.
2. Set explicit **stop conditions** (only write inside allowed directories; stop and save state if blocked or repeating retries).
3. Always run with `--output-format json` so `conversation_id` is captured.
4. When a phase completes or review finds issues, continue the exact session:
   ```bash
   python3 scripts/agy-runner.py resume <job_id> --prompt "Proceed to Phase 2 and fix item #1 from review."
   ```
