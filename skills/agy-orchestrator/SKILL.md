---
name: agy-orchestrator
description: >-
  Production-grade headless orchestration for Antigravity CLI (agy). Supports
  autonomous coding, adversarial design/code review, UI visual audits, batch
  LLM-as-judge evaluation, deep research, async background job dispatch with
  git worktree isolation, flock quota serialization, 3-signal inactivity
  watchdog, anti-false-success detection, and multi-turn conversation resume.
  Use when delegating coding, review, analysis, or long-running tasks to `agy`.
  DO NOT USE for trivial 1-line edits or quick questions better answered inline.
license: Apache-2.0
compatibility: >-
  Requires Antigravity CLI (`agy`, logged in), Python 3.9+, and `git` (for
  `--worktree` / `diff`). Tested on Linux, macOS, and WSL.
metadata:
  version: "1.0.0"
  author: "j0935586110-lgtm"
---

# agy Orchestrator

Use Antigravity CLI (`agy`) reliably as an autonomous headless worker across coding, adversarial review, UI/visual inspection, batch evaluation, and research—while avoiding common CLI pitfalls, quota collisions, false-success exits, and working-tree corruption.

## When to Use

- Delegating multi-file coding, refactoring, bug fixes, or test suites to `agy` in headless mode.
- Dispatching long-running `agy` jobs asynchronously in the background with isolated `git worktree` branches so the main conversation stays free.
- Running UI/visual screenshot audits, batch LLM-as-judge evaluations, or deep web research.
- Resuming a previous `agy` session via `--conversation <ID>` to fix review findings in the same context.
- For dedicated read-only PR/design reviews, see companion skill `agy-review`. For environment/quota/MCP diagnostics, see `agy-setup`.

## Pre-Flight Checks

```bash
python3 scripts/agy-runner.py doctor --check-mcp
```

Verify available model slugs (`agy models`) and active quota pools (`agy usage`). Never treat `agy models` alone as proof of login—it reads a static list.

## Core Invocation Rules (Non-Negotiable)

1. **Always attach prompt with `=`**: Use `--print="<prompt>"` (or `-p="<prompt>"`). Never write bare `--print "<prompt>"` followed by other flags—`agy` will swallow the next flag as the prompt. Pass long prompts via `scripts/agy-runner.py` (Python argv) to avoid shell quoting bugs.
2. **Go duration format for `--print-timeout`**: Always pass Go durations like `30m0s` or `0` (unlimited until turn completes). Never pass a bare integer like `1800` (prints usage and exits `0` without doing work).
3. **Do not force `--effort` blindly**: Many models reject unsupported `--effort` values and exit immediately with `rc=1`. Express reasoning strength via the model slug from `agy models`.
4. **1x Quota & Serialization Rule**: Never pass `--agent` unless explicitly intended. Serialize concurrent `agy` runs with `flock` (`close_fds=True` so child processes never inherit and leak the lock FD).
5. **Workdir Hygiene (`cwd` + `--add-dir` + `git worktree`)**: Set both process `cwd` and `--add-dir` to the target repository. Always use `--worktree` when mutating a Git repo so changes stay on `agy/<job_id>`.
6. **Anti-False-Success Gate (Never Trust `exit 0` Alone)**:
   - Flag mistakes can print `Usage:` and exit `0`; headless permission denials (`deniedTool`) can silently block writes. `agy-runner.py` flags these as `NEEDS_ATTENTION` / `PERMISSION_DENIED`.
   - Long outputs may be written to `~/.gemini/antigravity-cli/brain/<uuid>/<file>.md` while `stdout` only prints a `file://` link. Inspect `brain_files` in `status.json`.
   - Independently verify `diff <job_id>`, tests, and linters before declaring work complete.
7. **Resume Instead of Restarting**: Always pass `--output-format json` to capture `conversation_id`, then use `agy-runner.py resume <job_id>` to address review findings in the exact same context.

## Quick-Start Commands

### Async Background Dispatch (Recommended)

```bash
python3 scripts/agy-runner.py dispatch \
  --title "fix-auth-race" \
  --spec-file assets/templates/coding-spec.md \
  --workdir /path/to/repo \
  --worktree \
  --mode accept-edits \
  --timeout 30m0s
```

Lifecycle commands:

```bash
python3 scripts/agy-runner.py status <job_id>
python3 scripts/agy-runner.py tail <job_id> -n 50
python3 scripts/agy-runner.py diff <job_id>
python3 scripts/agy-runner.py resume <job_id> --prompt "Fix the 2 failing edge cases in tests/auth_test.py"
python3 scripts/agy-runner.py cancel <job_id>
python3 scripts/agy-runner.py cleanup <job_id>
```

### Synchronous Single-Shot Run

```bash
python3 scripts/agy-runner.py run \
  --workdir /path/to/repo \
  --mode plan \
  --prompt "Review src/auth.py for race conditions. Output PASS/FAIL and a severity-ranked fix list."
```

## Bundled References & Templates

- **[`references/capabilities-and-prompts.md`](references/capabilities-and-prompts.md)**: Prompt patterns for coding, adversarial review, UI audit, batch LLM-as-judge, research, and checkpoints.
- **[`references/cli-gotchas.md`](references/cli-gotchas.md)**: Deep-dive on `--print=`, `brain/` `file://` outputs, quota pools, `flock` FD leaks, 3-signal watchdog, and MCP/ACP.
- **`assets/templates/`**: Ready-to-use `coding-spec.md`, `design-review-spec.md`, and `batch-judge-spec.md`.
