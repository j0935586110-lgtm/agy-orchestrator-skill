#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""agy-runner: Zero-dependency async/sync orchestrator for Antigravity CLI (agy).

Features:
  - Safe `--print=<prompt>` attachment (prevents flag-swallowing bug)
  - Go duration normalization for `--print-timeout`
  - flock serialization with close_fds=True (prevents quota collisions & FD leaks)
  - Optional isolated `git worktree` per job (`agy/<job_id>`)
  - 3-signal inactivity watchdog (log growth + workdir mtime + process-group CPU)
  - Anti-false-success classifier (Usage-on-exit-0, deniedTool, empty output)
  - JSON output parsing: extracts `conversation_id` and `brain` `file://` links
  - Full lifecycle: `doctor`, `run`, `dispatch`, `status`, `list`, `tail`, `diff`, `resume`, `cancel`, `cleanup`
  - Optional webhook notification on job completion (`--webhook-url` / `AGY_WEBHOOK_URL`)
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

JOBS_ROOT = Path(
    os.environ.get("AGY_JOBS_ROOT", str(Path.home() / ".local" / "share" / "agy-runner" / "jobs"))
)
LOCK_DIR = Path(
    os.environ.get("AGY_LOCK_DIR", str(Path.home() / ".cache" / "agy-runner"))
)
KNOWN_BIN_DIRS = [
    d
    for d in os.environ.get(
        "AGY_KNOWN_DIRS",
        f"{Path.home() / '.local' / 'bin'}:/usr/local/bin:/usr/bin:{Path.home() / 'bin'}:{Path.home() / '.npm-global' / 'bin'}",
    ).split(":")
    if d
]

BRAIN_LINK_RE = re.compile(r"file://(/[^\s)\"'>]+)")
USAGE_EXIT0_RE = re.compile(r"(^|\n)Usage of agy:", re.IGNORECASE)
PERMISSION_DENIED_RE = re.compile(
    r"(deniedTool|tool permission request was denied|requires approval in non-interactive mode)",
    re.IGNORECASE,
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def normalize_go_duration(raw: str) -> str:
    s = str(raw).strip()
    if not s or s == "0":
        return "0"
    if s.isdigit():
        return f"{s}s"
    return s


def resolve_agy_bin() -> str:
    override = os.environ.get("AGY_BIN", "").strip()
    if override:
        p = Path(override)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p.resolve())
        raise FileNotFoundError(f"AGY_BIN={override!r} is not an executable file")

    found = shutil.which("agy")
    if found:
        return found

    for d in KNOWN_BIN_DIRS:
        cand = Path(d) / "agy"
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)

    raise FileNotFoundError(
        f"Executable 'agy' not found in PATH or known dirs ({':'.join(KNOWN_BIN_DIRS)}). "
        "Install Antigravity CLI or set AGY_BIN=/abs/path/to/agy."
    )


def slugify(text: str, max_len: int = 32) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return (s[:max_len] or "job").strip("-")


def make_job_id(title: str) -> str:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    rand = secrets.token_hex(2)
    return f"agy-{ts}-{slugify(title, 20)}-{rand}"


def read_status(job_dir: Path) -> dict[str, Any]:
    p = job_dir / "status.json"
    if not p.exists():
        raise FileNotFoundError(f"status.json not found in {job_dir}")
    return json.loads(p.read_text(encoding="utf-8"))


def write_status(job_dir: Path, data: dict[str, Any]) -> None:
    tmp = job_dir / "status.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(job_dir / "status.json")


def extract_brain_files(text: str) -> list[str]:
    seen: list[str] = []
    for match in BRAIN_LINK_RE.findall(text):
        cleaned = match.rstrip(".,;:")
        if cleaned not in seen:
            seen.append(cleaned)
    return seen


def parse_agy_json_output(raw_text: str) -> dict[str, Any]:
    """Best-effort parse of agy --output-format json output."""
    info: dict[str, Any] = {"conversation_id": None, "brain_files": extract_brain_files(raw_text)}
    stripped = raw_text.strip()
    if not stripped:
        return info

    candidates = [stripped]
    for line in reversed(stripped.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            candidates.append(line)

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except Exception:
            continue
        if isinstance(obj, dict):
            cid = (
                obj.get("conversation_id")
                or obj.get("conversationId")
                or obj.get("session_id")
                or obj.get("sessionId")
            )
            if cid and not info["conversation_id"]:
                info["conversation_id"] = str(cid)
            info["parsed"] = obj
            break
    return info


def classify_run_outcome(exit_code: int | None, raw_output: str, stalled_kill: bool = False) -> tuple[str, str | None]:
    """Classify worker outcome to catch silent false-successes on exit 0."""
    if stalled_kill:
        return "STALLED_KILLED", "inactivity_watchdog_triggered"
    if exit_code != 0:
        if PERMISSION_DENIED_RE.search(raw_output):
            return "PERMISSION_DENIED", "headless_tool_permission_denied"
        return "FAILED", None

    if USAGE_EXIT0_RE.search(raw_output):
        return "NEEDS_ATTENTION", "usage_printed_on_exit_0"
    if PERMISSION_DENIED_RE.search(raw_output):
        return "PERMISSION_DENIED", "headless_tool_permission_denied"
    if not raw_output.strip():
        return "NEEDS_ATTENTION", "empty_output_on_exit_0"
    return "AWAITING_REVIEW", None


def setup_worktree(repo_dir: Path, job_dir: Path, job_id: str, base_ref: str | None) -> tuple[Path, str, str, str]:
    chk = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if chk.returncode != 0:
        raise RuntimeError(f"--worktree requires a git repository: {repo_dir}")
    toplevel = Path(chk.stdout.strip())

    effective_base = (base_ref or "").strip()
    if not effective_base:
        head = subprocess.run(
            ["git", "-C", str(toplevel), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
        )
        effective_base = head.stdout.strip() or "HEAD"

    sha_res = subprocess.run(
        ["git", "-C", str(toplevel), "rev-parse", "--verify", f"{effective_base}^{{commit}}"],
        capture_output=True,
        text=True,
    )
    if sha_res.returncode != 0:
        raise RuntimeError(f"Cannot resolve base ref {effective_base!r}: {sha_res.stderr.strip()}")
    base_sha = sha_res.stdout.strip()

    branch = f"agy/{job_id}"
    wt_path = job_dir / "repo"
    res = subprocess.run(
        ["git", "-C", str(toplevel), "worktree", "add", "-b", branch, str(wt_path), base_sha],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git worktree add failed: {res.stderr.strip()}")

    (job_dir / "base.sha").write_text(base_sha + "\n", encoding="utf-8")
    return wt_path, branch, effective_base, base_sha


def build_agy_cmd(
    bin_path: str,
    prompt: str,
    *,
    mode: str = "accept-edits",
    model: str | None = None,
    timeout: str = "30m0s",
    output_format: str = "json",
    add_dirs: list[str] | None = None,
    skip_permissions: bool = True,
    conversation_id: str | None = None,
    sandbox: bool = False,
) -> list[str]:
    cmd = [bin_path]
    if skip_permissions:
        cmd.append("--dangerously-skip-permissions")
    if sandbox:
        cmd.append("--sandbox")
    if mode:
        cmd += ["--mode", mode]
    if model:
        cmd += ["--model", model]
    if conversation_id:
        cmd += ["--conversation", conversation_id]
    for d in add_dirs or []:
        cmd += ["--add-dir", str(Path(d).resolve())]
    cmd += ["--print-timeout", normalize_go_duration(timeout)]
    if output_format:
        cmd += ["--output-format", output_format]
    # Critical: attach prompt with '=' so agy never swallows adjacent flags.
    cmd.append(f"--print={prompt}")
    return cmd


def workdir_latest_mtime(root: str) -> float:
    latest = 0.0
    skip = {".git", "node_modules", "target", ".venv", "venv", "__pycache__", ".next", "dist"}
    try:
        gi = os.path.join(root, ".git", "index")
        if os.path.exists(gi):
            latest = max(latest, os.stat(gi).st_mtime)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip]
            try:
                latest = max(latest, os.stat(dirpath).st_mtime)
            except OSError:
                pass
            for fn in filenames:
                try:
                    latest = max(latest, os.stat(os.path.join(dirpath, fn)).st_mtime)
                except OSError:
                    pass
    except OSError:
        pass
    return latest


def pgid_cputime(pgid: int) -> int:
    try:
        out = subprocess.check_output(
            ["ps", "-o", "cputimes=", "-g", str(pgid)],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        )
        return sum(int(x) for x in out.split() if x.isdigit())
    except Exception:
        return -1


def send_webhook(url: str, payload: dict[str, Any]) -> tuple[bool, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "agy-runner/1.0"},
        method="POST",
    )
    last_err = ""
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if 200 <= resp.status < 300:
                    return True, f"http_{resp.status}"
                last_err = f"http_{resp.status}"
        except Exception as exc:
            last_err = str(exc)[:160]
        if attempt < 2:
            time.sleep(2**attempt)
    return False, last_err


def read_prompt_from_args(args: argparse.Namespace) -> str:
    if getattr(args, "spec_file", None):
        return Path(args.spec_file).read_text(encoding="utf-8")
    if getattr(args, "prompt", None):
        return str(args.prompt)
    if not sys.stdin.isatty():
        text = sys.stdin.read()
        if text.strip():
            return text
    raise ValueError("Provide --prompt, --spec-file, or pipe prompt text on stdin.")


def cmd_doctor(args: argparse.Namespace) -> int:
    report: dict[str, Any] = {"ok": True, "checks": {}}
    try:
        bin_path = resolve_agy_bin()
        report["checks"]["agy_bin"] = bin_path
    except FileNotFoundError as exc:
        report["ok"] = False
        report["checks"]["agy_bin"] = f"MISSING: {exc}"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    ver = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=10)
    report["checks"]["agy_version"] = (ver.stdout or ver.stderr).strip()

    git_bin = shutil.which("git")
    report["checks"]["git"] = git_bin or "MISSING"

    models = subprocess.run([bin_path, "models"], capture_output=True, text=True, timeout=15)
    model_lines = [
        ln.strip()
        for ln in models.stdout.splitlines()
        if ln.strip() and not ln.lower().startswith("fetching")
    ]
    report["checks"]["models_count"] = len(model_lines)
    report["checks"]["models_sample"] = model_lines[:8]

    if getattr(args, "check_mcp", False):
        try:
            mcp_res = subprocess.run([bin_path, "mcp", "list"], capture_output=True, text=True, timeout=10)
            mcp_lines = [ln.strip() for ln in (mcp_res.stdout or mcp_res.stderr).splitlines() if ln.strip()]
            report["checks"]["mcp_servers"] = mcp_lines[:20]
        except Exception as exc:
            report["checks"]["mcp_servers"] = [f"error: {exc}"]

    report["note"] = "agy models is a static list; run 'agy usage' to verify active login & quota pools."
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    prompt = read_prompt_from_args(args)
    bin_path = resolve_agy_bin()
    workdir = str(Path(args.workdir).resolve())
    add_dirs = list(args.add_dir or [])
    if workdir not in [str(Path(d).resolve()) for d in add_dirs]:
        add_dirs.insert(0, workdir)

    cmd = build_agy_cmd(
        bin_path,
        prompt,
        mode=args.mode,
        model=args.model,
        timeout=args.timeout,
        output_format=args.output_format,
        add_dirs=add_dirs,
        skip_permissions=not args.no_skip_permissions,
        conversation_id=args.conversation,
        sandbox=args.sandbox,
    )

    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    lock_file = LOCK_DIR / "agy.lock"
    with open(lock_file, "w") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        proc = subprocess.run(
            cmd,
            cwd=workdir,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            close_fds=True,
        )

    combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    parsed = parse_agy_json_output(proc.stdout or "")
    state, reason = classify_run_outcome(proc.returncode, combined, stalled_kill=False)
    ok = proc.returncode == 0 and state == "AWAITING_REVIEW"
    summary = {
        "ok": ok,
        "state": state,
        "warning_reason": reason,
        "exit_code": proc.returncode,
        "conversation_id": parsed.get("conversation_id"),
        "brain_files": parsed.get("brain_files", []),
        "stdout_bytes": len(proc.stdout or ""),
        "stderr_bytes": len(proc.stderr or ""),
    }
    if args.output_format == "json":
        summary["result"] = parsed.get("parsed", (proc.stdout or "").strip())
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(combined)
        if parsed.get("brain_files"):
            sys.stderr.write(f"\n[agy-runner] brain_files={parsed['brain_files']}\n")
    return 0 if ok else (proc.returncode or 1)


def cmd_dispatch(args: argparse.Namespace) -> int:
    prompt = read_prompt_from_args(args)
    JOBS_ROOT.mkdir(parents=True, exist_ok=True)
    LOCK_DIR.mkdir(parents=True, exist_ok=True)

    job_id = make_job_id(args.title)
    job_dir = JOBS_ROOT / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    base_workdir = Path(args.workdir).resolve()
    exec_workdir = base_workdir
    wt_branch = None
    base_ref = None
    base_sha = None
    if args.worktree:
        exec_workdir, wt_branch, base_ref, base_sha = setup_worktree(
            base_workdir, job_dir, job_id, args.base
        )

    (job_dir / "TASK_SPEC.md").write_text(prompt, encoding="utf-8")

    add_dirs = [str(Path(d).resolve()) for d in (args.add_dir or [])]
    if str(exec_workdir) not in add_dirs:
        add_dirs.insert(0, str(exec_workdir))

    webhook_url = args.webhook_url or os.environ.get("AGY_WEBHOOK_URL", "").strip() or None
    status: dict[str, Any] = {
        "job_id": job_id,
        "title": args.title,
        "state": "QUEUED",
        "warning_reason": None,
        "created_at": now_iso(),
        "started_at": None,
        "ended_at": None,
        "duration_sec": None,
        "exit_code": None,
        "workdir": str(exec_workdir),
        "base_workdir": str(base_workdir),
        "worktree": bool(args.worktree),
        "worktree_branch": wt_branch,
        "base_ref": base_ref,
        "base_sha": base_sha,
        "add_dirs": add_dirs,
        "mode": args.mode,
        "model": args.model,
        "timeout": normalize_go_duration(args.timeout),
        "idle_timeout_sec": int(args.idle_timeout),
        "output_format": args.output_format,
        "skip_permissions": not args.no_skip_permissions,
        "sandbox": bool(args.sandbox),
        "conversation_id": args.conversation,
        "parent_job_id": getattr(args, "parent_job_id", None),
        "brain_files": [],
        "webhook_url": webhook_url,
        "webhook_ok": None,
        "worker_pid": None,
        "agy_pid": None,
        "job_dir": str(job_dir),
    }
    write_status(job_dir, status)

    worker_cmd = [sys.executable, str(Path(__file__).resolve()), "_worker", str(job_dir)]
    worker_log = open(job_dir / "worker.stderr.log", "w", encoding="utf-8")
    proc = subprocess.Popen(
        worker_cmd,
        stdin=subprocess.DEVNULL,
        stdout=worker_log,
        stderr=worker_log,
        start_new_session=True,
        close_fds=True,
    )
    worker_log.close()

    status["worker_pid"] = proc.pid
    write_status(job_dir, status)

    print(
        json.dumps(
            {
                "ok": True,
                "job_id": job_id,
                "worker_pid": proc.pid,
                "workdir": str(exec_workdir),
                "worktree_branch": wt_branch,
                "job_dir": str(job_dir),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    job_dir = Path(args.job_dir).resolve()
    status = read_status(job_dir)
    workdir = status["workdir"]
    idle_limit = int(status.get("idle_timeout_sec", 600))
    prompt = (job_dir / "TASK_SPEC.md").read_text(encoding="utf-8")
    log_path = job_dir / "task.log"

    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    lock_file = LOCK_DIR / "agy.lock"
    with open(lock_file, "w") as lf:
        try:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            status["state"] = "WAITING_LOCK"
            write_status(job_dir, status)
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)

        t0 = time.monotonic()
        status["state"] = "RUNNING"
        status["started_at"] = now_iso()
        write_status(job_dir, status)

        try:
            bin_path = resolve_agy_bin()
        except FileNotFoundError as exc:
            log_path.write_text(f"[agy-runner] ERROR (exit 127): {exc}\n", encoding="utf-8")
            status["state"] = "FAILED"
            status["exit_code"] = 127
            status["ended_at"] = now_iso()
            write_status(job_dir, status)
            return 127

        cmd = build_agy_cmd(
            bin_path,
            prompt,
            mode=status.get("mode", "accept-edits"),
            model=status.get("model"),
            timeout=status.get("timeout", "30m0s"),
            output_format=status.get("output_format", "json"),
            add_dirs=status.get("add_dirs", []),
            skip_permissions=bool(status.get("skip_permissions", True)),
            conversation_id=status.get("conversation_id"),
            sandbox=bool(status.get("sandbox", False)),
        )

        stalled_kill = False
        with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
            proc = subprocess.Popen(
                cmd,
                cwd=workdir,
                stdin=subprocess.DEVNULL,
                stdout=logf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
            status["agy_pid"] = proc.pid
            write_status(job_dir, status)

            last_size = 0
            last_mtime = workdir_latest_mtime(workdir)
            last_cpu = pgid_cputime(proc.pid)
            last_activity = time.monotonic()
            tick = 0

            while True:
                rc = proc.poll()
                if rc is not None:
                    break
                tick += 1
                active = False

                cur_size = log_path.stat().st_size if log_path.exists() else 0
                if cur_size != last_size:
                    last_size = cur_size
                    active = True

                if tick % 3 == 0:
                    cur_mtime = workdir_latest_mtime(workdir)
                    if cur_mtime > last_mtime:
                        last_mtime = cur_mtime
                        active = True
                    cur_cpu = pgid_cputime(proc.pid)
                    if cur_cpu > last_cpu:
                        last_cpu = cur_cpu
                        active = True

                if active:
                    last_activity = time.monotonic()
                elif idle_limit > 0 and (time.monotonic() - last_activity) >= idle_limit:
                    stalled_kill = True
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        rc = proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        rc = proc.wait(timeout=5)
                    break

                time.sleep(5)

        duration = round(time.monotonic() - t0, 1)
        raw_log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        parsed = parse_agy_json_output(raw_log)
        if parsed.get("conversation_id"):
            status["conversation_id"] = parsed["conversation_id"]
        status["brain_files"] = parsed.get("brain_files", [])
        if "parsed" in parsed:
            (job_dir / "result.json").write_text(
                json.dumps(parsed["parsed"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )

        # Preserve CANCELLED if cmd_cancel already marked it.
        latest = read_status(job_dir)
        status["duration_sec"] = duration
        status["exit_code"] = rc
        status["ended_at"] = now_iso()
        if latest.get("state") == "CANCELLED":
            status["state"] = "CANCELLED"
            status["warning_reason"] = "cancelled_by_user"
        else:
            state, reason = classify_run_outcome(rc, raw_log, stalled_kill=stalled_kill)
            status["state"] = state
            status["warning_reason"] = reason

        webhook_url = status.get("webhook_url")
        if webhook_url:
            ok, detail = send_webhook(
                webhook_url,
                {
                    "event": "agy_job_finished",
                    "job_id": status["job_id"],
                    "title": status["title"],
                    "state": status["state"],
                    "warning_reason": status.get("warning_reason"),
                    "exit_code": rc,
                    "duration_sec": duration,
                    "conversation_id": status.get("conversation_id"),
                    "worktree_branch": status.get("worktree_branch"),
                    "brain_files": status.get("brain_files", []),
                    "job_dir": str(job_dir),
                },
            )
            status["webhook_ok"] = ok
            status["webhook_detail"] = detail

        write_status(job_dir, status)
        return int(rc or 0)


def cmd_status(args: argparse.Namespace) -> int:
    job_dir = JOBS_ROOT / args.job_id
    status = read_status(job_dir)
    print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    if not JOBS_ROOT.exists():
        print("[]")
        return 0
    rows = []
    for d in sorted(JOBS_ROOT.iterdir(), reverse=True):
        if not d.is_dir() or not (d / "status.json").exists():
            continue
        try:
            st = read_status(d)
            rows.append(
                {
                    "job_id": st.get("job_id"),
                    "title": st.get("title"),
                    "state": st.get("state"),
                    "warning_reason": st.get("warning_reason"),
                    "exit_code": st.get("exit_code"),
                    "duration_sec": st.get("duration_sec"),
                    "conversation_id": st.get("conversation_id"),
                    "worktree_branch": st.get("worktree_branch"),
                }
            )
        except Exception:
            continue
        if len(rows) >= args.limit:
            break
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


def cmd_tail(args: argparse.Namespace) -> int:
    log_path = JOBS_ROOT / args.job_id / "task.log"
    if not log_path.exists():
        print(f"Log not found: {log_path}", file=sys.stderr)
        return 1
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    for ln in lines[-args.lines :]:
        print(ln)
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    job_dir = JOBS_ROOT / args.job_id
    status = read_status(job_dir)
    workdir = Path(status["workdir"])
    if not workdir.exists():
        print(json.dumps({"ok": False, "error": f"workdir no longer exists: {workdir}"}), file=sys.stderr)
        return 1

    base_sha = status.get("base_sha")
    stat_cmd = ["git", "-C", str(workdir), "diff", "--stat"] + ([base_sha] if base_sha else [])
    stat_res = subprocess.run(stat_cmd, capture_output=True, text=True)
    porcelain_res = subprocess.run(["git", "-C", str(workdir), "status", "--short"], capture_output=True, text=True)
    out = {
        "ok": stat_res.returncode == 0,
        "job_id": args.job_id,
        "workdir": str(workdir),
        "worktree_branch": status.get("worktree_branch"),
        "base_sha": base_sha,
        "diff_stat": stat_res.stdout.strip(),
        "git_status_short": porcelain_res.stdout.strip(),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


def cmd_cancel(args: argparse.Namespace) -> int:
    job_dir = JOBS_ROOT / args.job_id
    status = read_status(job_dir)
    agy_pid = status.get("agy_pid")
    killed = False
    if agy_pid:
        try:
            os.killpg(int(agy_pid), signal.SIGTERM)
            killed = True
            time.sleep(1.5)
            try:
                os.killpg(int(agy_pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
        except ProcessLookupError:
            pass
    status["state"] = "CANCELLED"
    status["warning_reason"] = "cancelled_by_user"
    status["ended_at"] = now_iso()
    write_status(job_dir, status)
    print(json.dumps({"ok": True, "job_id": args.job_id, "signaled_pgid": agy_pid if killed else None}, indent=2))
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    prev_dir = JOBS_ROOT / args.job_id
    prev = read_status(prev_dir)
    cid = prev.get("conversation_id")
    if not cid:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"Job {args.job_id} has no saved conversation_id (was --output-format json used?)",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2

    args.title = args.title or f"resume-{prev.get('title', args.job_id)}"
    args.workdir = prev["workdir"]
    args.worktree = False
    args.base = None
    args.add_dir = prev.get("add_dirs", [])
    args.mode = args.mode or prev.get("mode", "accept-edits")
    args.model = args.model or prev.get("model")
    args.timeout = args.timeout or prev.get("timeout", "30m0s")
    args.idle_timeout = args.idle_timeout or prev.get("idle_timeout_sec", 600)
    args.output_format = prev.get("output_format", "json")
    args.no_skip_permissions = not bool(prev.get("skip_permissions", True))
    args.sandbox = bool(prev.get("sandbox", False))
    args.conversation = cid
    args.parent_job_id = args.job_id
    args.webhook_url = args.webhook_url or prev.get("webhook_url")

    if args.sync:
        return cmd_run(args)
    return cmd_dispatch(args)


def cmd_cleanup(args: argparse.Namespace) -> int:
    job_dir = JOBS_ROOT / args.job_id
    status = read_status(job_dir)
    if not status.get("worktree"):
        print(json.dumps({"ok": True, "note": "Job did not use a git worktree."}))
        return 0

    wt_path = Path(status["workdir"])
    base_repo = Path(status["base_workdir"])
    branch = status.get("worktree_branch")

    if wt_path.exists():
        res = subprocess.run(
            ["git", "-C", str(base_repo), "worktree", "remove", "--force", str(wt_path)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            print(json.dumps({"ok": False, "error": res.stderr.strip()}), file=sys.stderr)
            return 1

    branch_deleted = False
    if args.delete_branch and branch:
        del_res = subprocess.run(
            ["git", "-C", str(base_repo), "branch", "-D", branch],
            capture_output=True,
            text=True,
        )
        branch_deleted = del_res.returncode == 0

    status["cleaned_up_at"] = now_iso()
    write_status(job_dir, status)
    print(
        json.dumps(
            {"ok": True, "job_id": args.job_id, "removed_worktree": str(wt_path), "branch_deleted": branch_deleted},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agy-runner", description="Production-grade orchestrator for Antigravity CLI (agy).")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_doc = sub.add_parser("doctor", help="Check agy binary, version, git, model list, and optional MCP servers.")
    sp_doc.add_argument("--check-mcp", action="store_true", help="Also run `agy mcp list` to inspect configured MCP servers.")
    sp_doc.set_defaults(func=cmd_doctor)

    def add_common_exec_flags(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--prompt", help="Prompt text (alternative to --spec-file or stdin).")
        sp.add_argument("--spec-file", help="Path to Markdown/text task specification file.")
        sp.add_argument("--workdir", default=".", help="Target working directory (default: current dir).")
        sp.add_argument("--add-dir", action="append", default=[], help="Extra workspace dir for agy (repeatable).")
        sp.add_argument("--mode", default="accept-edits", choices=["accept-edits", "auto", "plan"], help="agy execution mode.")
        sp.add_argument("--model", default=None, help="Model slug from `agy models`.")
        sp.add_argument("--timeout", default="30m0s", help="Go duration for --print-timeout (e.g. 30m0s or 0).")
        sp.add_argument("--output-format", default="json", choices=["json", "text", "stream-json"], help="agy output format.")
        sp.add_argument("--conversation", default=None, help="Resume an existing agy conversation ID.")
        sp.add_argument("--no-skip-permissions", action="store_true", help="Do NOT pass --dangerously-skip-permissions.")
        sp.add_argument("--sandbox", action="store_true", help="Pass --sandbox to agy.")

    sp_run = sub.add_parser("run", help="Run agy synchronously with flock serialization.")
    add_common_exec_flags(sp_run)
    sp_run.set_defaults(func=cmd_run)

    sp_disp = sub.add_parser("dispatch", help="Dispatch an async background agy job (<1s return).")
    sp_disp.add_argument("--title", required=True, help="Short human-readable job title.")
    add_common_exec_flags(sp_disp)
    sp_disp.add_argument("--worktree", action="store_true", help="Isolate edits in a dedicated git worktree.")
    sp_disp.add_argument("--base", default=None, help="Base git ref for --worktree (default: current HEAD).")
    sp_disp.add_argument("--idle-timeout", type=int, default=600, help="Watchdog idle kill threshold in seconds (0=off).")
    sp_disp.add_argument("--webhook-url", default=None, help="Optional webhook URL to POST completion JSON.")
    sp_disp.set_defaults(func=cmd_dispatch)

    sp_st = sub.add_parser("status", help="Inspect JSON status of a dispatched job.")
    sp_st.add_argument("job_id")
    sp_st.set_defaults(func=cmd_status)

    sp_ls = sub.add_parser("list", help="List recent dispatched jobs.")
    sp_ls.add_argument("-n", "--limit", type=int, default=20)
    sp_ls.set_defaults(func=cmd_list)

    sp_tail = sub.add_parser("tail", help="Tail task.log for a dispatched job.")
    sp_tail.add_argument("job_id")
    sp_tail.add_argument("-n", "--lines", type=int, default=50)
    sp_tail.set_defaults(func=cmd_tail)

    sp_diff = sub.add_parser("diff", help="Show git diff --stat and status for a job's workdir.")
    sp_diff.add_argument("job_id")
    sp_diff.set_defaults(func=cmd_diff)

    sp_cancel = sub.add_parser("cancel", help="Terminate a running background job's process group.")
    sp_cancel.add_argument("job_id")
    sp_cancel.set_defaults(func=cmd_cancel)

    sp_res = sub.add_parser("resume", help="Resume a previous job's agy conversation in the same workdir.")
    sp_res.add_argument("job_id")
    sp_res.add_argument("--prompt", help="Follow-up prompt text.")
    sp_res.add_argument("--spec-file", help="Follow-up spec file path.")
    sp_res.add_argument("--title", default=None)
    sp_res.add_argument("--mode", default=None, choices=["accept-edits", "auto", "plan"])
    sp_res.add_argument("--model", default=None)
    sp_res.add_argument("--timeout", default=None)
    sp_res.add_argument("--idle-timeout", type=int, default=None)
    sp_res.add_argument("--webhook-url", default=None)
    sp_res.add_argument("--sync", action="store_true", help="Run continuation synchronously instead of async.")
    sp_res.set_defaults(func=cmd_resume)

    sp_cl = sub.add_parser("cleanup", help="Remove a job's git worktree.")
    sp_cl.add_argument("job_id")
    sp_cl.add_argument("--delete-branch", action="store_true", help="Also delete the job's git branch.")
    sp_cl.set_defaults(func=cmd_cleanup)

    sp_w = sub.add_parser("_worker", help=argparse.SUPPRESS)
    sp_w.add_argument("job_dir")
    sp_w.set_defaults(func=cmd_worker)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
