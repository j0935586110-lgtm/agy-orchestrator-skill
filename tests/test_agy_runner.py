#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit & mock E2E tests for agy-runner.py (zero external dependencies)."""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNNER_PATH = REPO_ROOT / "skills" / "agy-orchestrator" / "scripts" / "agy-runner.py"
SPEC = importlib.util.spec_from_file_location("agy_runner", RUNNER_PATH)
assert SPEC and SPEC.loader
agy_runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agy_runner)


class TestAgyRunnerHelpers(unittest.TestCase):
    def test_normalize_go_duration(self) -> None:
        self.assertEqual(agy_runner.normalize_go_duration("0"), "0")
        self.assertEqual(agy_runner.normalize_go_duration("1800"), "1800s")
        self.assertEqual(agy_runner.normalize_go_duration("30m0s"), "30m0s")
        self.assertEqual(agy_runner.normalize_go_duration("15m"), "15m")

    def test_build_agy_cmd_attaches_print_with_equals(self) -> None:
        cmd = agy_runner.build_agy_cmd(
            "/usr/local/bin/agy",
            "hello --dangerously-skip-permissions `world`",
            mode="accept-edits",
            model="claude-sonnet-5-5-high",
            timeout="1800",
            output_format="json",
            add_dirs=["/tmp"],
            skip_permissions=True,
            conversation_id="conv-123",
        )
        self.assertEqual(cmd[0], "/usr/local/bin/agy")
        self.assertIn("--dangerously-skip-permissions", cmd)
        self.assertEqual(cmd[cmd.index("--print-timeout") + 1], "1800s")
        self.assertEqual(cmd[cmd.index("--conversation") + 1], "conv-123")
        self.assertEqual(cmd[-1], "--print=hello --dangerously-skip-permissions `world`")
        self.assertNotIn("--print", cmd)

    def test_extract_brain_files_and_conversation_id(self) -> None:
        sample = json.dumps(
            {
                "conversation_id": "abc-999",
                "response": "Done. Full report at [report.md](file:///tmp/brain/abc/report.md).",
            }
        )
        parsed = agy_runner.parse_agy_json_output(sample)
        self.assertEqual(parsed["conversation_id"], "abc-999")
        self.assertEqual(parsed["brain_files"], ["/tmp/brain/abc/report.md"])

    def test_classify_run_outcome(self) -> None:
        self.assertEqual(
            agy_runner.classify_run_outcome(0, '{"ok": true}'),
            ("AWAITING_REVIEW", None),
        )
        self.assertEqual(
            agy_runner.classify_run_outcome(0, "Usage of agy:\n  --print ..."),
            ("NEEDS_ATTENTION", "usage_printed_on_exit_0"),
        )
        self.assertEqual(
            agy_runner.classify_run_outcome(0, '{"error": "deniedTool: write_file"}'),
            ("PERMISSION_DENIED", "headless_tool_permission_denied"),
        )
        self.assertEqual(
            agy_runner.classify_run_outcome(0, "   \n"),
            ("NEEDS_ATTENTION", "empty_output_on_exit_0"),
        )
        self.assertEqual(
            agy_runner.classify_run_outcome(1, "boom"),
            ("FAILED", None),
        )
        self.assertEqual(
            agy_runner.classify_run_outcome(-15, "", stalled_kill=True),
            ("STALLED_KILLED", "inactivity_watchdog_triggered"),
        )

    def test_mock_dispatch_status_diff_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
            (repo / "README.md").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            fake_agy = tmp_path / "fake-agy"
            fake_agy.write_text(
                "#!/usr/bin/env python3\n"
                "import json, pathlib, sys\n"
                "assert any(a.startswith('--print=') for a in sys.argv[1:]), sys.argv\n"
                "pathlib.Path('README.md').write_text('hello updated\\n', encoding='utf-8')\n"
                "print(json.dumps({'conversation_id': 'conv-mock-42', 'text': 'See file:///tmp/fake-brain.md'}))\n",
                encoding="utf-8",
            )
            fake_agy.chmod(fake_agy.stat().st_mode | stat.S_IXUSR)

            env = os.environ.copy()
            env["AGY_BIN"] = str(fake_agy)
            env["AGY_JOBS_ROOT"] = str(tmp_path / "jobs")
            env["AGY_LOCK_DIR"] = str(tmp_path / "locks")

            disp = subprocess.run(
                [
                    sys.executable,
                    str(RUNNER_PATH),
                    "dispatch",
                    "--title",
                    "mock-e2e",
                    "--prompt",
                    "Update README",
                    "--workdir",
                    str(repo),
                    "--worktree",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            disp_data = json.loads(disp.stdout)
            job_id = disp_data["job_id"]

            final_status = None
            for _ in range(40):
                st = subprocess.run(
                    [sys.executable, str(RUNNER_PATH), "status", job_id],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                final_status = json.loads(st.stdout)
                if final_status["state"] not in ("QUEUED", "WAITING_LOCK", "RUNNING"):
                    break
                time.sleep(0.25)

            assert final_status is not None
            self.assertEqual(final_status["state"], "AWAITING_REVIEW")
            self.assertEqual(final_status["conversation_id"], "conv-mock-42")
            self.assertEqual(final_status["brain_files"], ["/tmp/fake-brain.md"])

            diff_res = subprocess.run(
                [sys.executable, str(RUNNER_PATH), "diff", job_id],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            diff_data = json.loads(diff_res.stdout)
            self.assertTrue(diff_data["ok"])
            self.assertIn("README.md", diff_data["diff_stat"])

            cleanup_res = subprocess.run(
                [sys.executable, str(RUNNER_PATH), "cleanup", job_id, "--delete-branch"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            cleanup_data = json.loads(cleanup_res.stdout)
            self.assertTrue(cleanup_data["ok"])
            self.assertTrue(cleanup_data["branch_deleted"])


if __name__ == "__main__":
    unittest.main()
