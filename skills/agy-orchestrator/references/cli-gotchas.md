# agy CLI Gotchas & Engineering Guardrails

Hard-earned lessons from running `agy` in production headless pipelines.

---

## 1. `--print` Must Attach the Prompt with `=`

**Symptom**: `Error: --print took "--dangerously-skip-permissions" as its prompt, so the intended prompt was left as an argument and ignored.` (exit `2`)

- **Cause**: Bare `--print "<prompt>"` parses the next flag token as its value depending on flag ordering.
- **Fix**: Always attach the prompt with `=`:
  ```bash
  # Good (order does not matter when using =)
  agy --dangerously-skip-permissions --print-timeout 30m0s --print="$(cat task.md)"
  agy --print="$(cat task.md)" --mode accept-edits --dangerously-skip-permissions
  ```
- In Python `subprocess.run` / `Popen`, pass `"--print=" + prompt_text` as a single argv element. This also eliminates shell backtick/quote expansion bugs.

---

## 2. `--print-timeout` Requires Go Duration Format

- **Valid**: `30m0s`, `15m`, `1h`, `0` (unlimited — wait until the turn finishes).
- **Invalid**: `1800` (bare integer). `agy` prints usage and exits with code **`0`** without running anything!
- `scripts/agy-runner.py` automatically normalizes bare digits (e.g. `1800` → `1800s`, keeping `0` as `0`).

---

## 3. Avoid Hardcoding `--effort`

- Many models do not accept `--effort max` or `--effort high` (e.g., models whose reasoning tier is already encoded in the model slug).
- Passing an unsupported `--effort` exits immediately with `rc=1` and ~128 bytes of output, looking superficially like an empty run.
- **Fix**: Run `agy models` first, pick the desired tier directly from the model slug, and omit `--effort` unless verified for that specific model.

---

## 4. Long Outputs Spill Into `brain/` (`file://` Links)

- When asked to produce a long report, contract, or analysis, `agy` may write the full document to:
  `~/.gemini/antigravity-cli/brain/<uuid>/<filename>.md`
  and print only a brief summary + `[filename.md](file:///.../<filename>.md)` to `stdout`.
- **Fix**: Never assume `stdout` contains the entire deliverable. Parse `file://` links from `stdout` and read the referenced files. (`scripts/agy-runner.py` automatically extracts `brain_files` into `status.json`.)

---

## 5. `agy models` Is Static — It Does Not Prove Login

- `agy models` reads a static model list and succeeds even when the machine is not logged in or onboarding is incomplete.
- Verify authentication with `agy usage` or a real 1-line `--print="reply OK" --output-format json` smoke call.

---

## 6. Quota Pools Are Independent

- Different model families draw from **separate quota pools** with independent weekly reset schedules (e.g., Gemini pool vs. Claude pool).
- Switching models within the **same** pool (e.g., Sonnet vs. Opus) only changes burn rate—it does not restore an exhausted pool.
- Always check `agy usage` before picking a model for a long batch.

---

## 7. Preventing `flock` FD Leaks in Subprocesses

- If a wrapper script holds an exclusive `flock` on FD `9` and spawns `agy` (or background sub-processes started by `agy`) without closing FD `9`, any surviving child process inherits the open lock FD and **permanently blocks future runs**.
- **Fix**:
  - In Bash: close the FD on child commands (`9>&-`).
  - In Python: `subprocess.Popen(..., close_fds=True)` (default on Python 3) ensures child processes never inherit the lock file descriptor.

---

## 8. Process-Group Isolation & 3-Signal Inactivity Watchdog

- Never use a naive `pgrep agy` to check if your job is still running—other background `agy` sessions or `agy remote-control` daemons will cause false `RUNNING` positives. Always track the exact spawned `pid` and `pgid` (`start_new_session=True`).
- A naive stdout-only timeout kills jobs that are silently thinking or running tests that write files. `scripts/agy-runner.py` tracks **three independent activity signals**:
  1. Log file byte growth (`task.log`)
  2. Working directory latest file `mtime` (excluding `.git`, `node_modules`, `.venv`, `target`, `__pycache__`)
  3. Process-group cumulative CPU time (`ps -o cputimes= -g <pgid>`)
- Only when **all three** signals stay idle past `--idle-timeout` does the watchdog cleanly terminate the entire process group (`SIGTERM` → grace period → `SIGKILL`).

---

## 9. MCP & ACP Capabilities

`agy` is also a versatile integration hub:
- `agy mcp list / add / remove / enable / disable`: Attach external MCP servers so `agy` can access databases, docs, or custom tools.
- Watch out for **startup latency**: if a configured MCP server hangs on startup, every `agy --print` invocation waits for it to time out. Disable unused or broken MCP servers.
- `agy acp`: Start an Agent Client Protocol stdio server for editor/IDE integration.
- `agy remote-control start|status|stop`: Connect a machine to web/mobile remote control.
