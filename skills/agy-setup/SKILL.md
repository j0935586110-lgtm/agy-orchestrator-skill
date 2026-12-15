---
name: agy-setup
description: >-
  Diagnose and configure Antigravity CLI (`agy`) environments: verify binary
  and login state, inspect independent model quota pools (`agy usage`), list
  available model slugs (`agy models`), and detect slow or broken MCP servers
  (`agy mcp list`) that cause headless startup timeouts. Use when setting up
  `agy` on a new machine or troubleshooting hangs/auth errors. DO NOT USE for
  general coding tasks once `agy` is healthy.
license: Apache-2.0
compatibility: Requires `agy` CLI and Python 3.9+.
metadata:
  version: "1.0.0"
  author: "j0935586110-lgtm"
---

# agy Setup & Diagnostics

Verify that `agy` is installed, authenticated, has available quota, and has no hanging MCP servers before dispatching headless jobs.

## 1. Run One-Command Doctor

```bash
python3 ../agy-orchestrator/scripts/agy-runner.py doctor --check-mcp
```

Or run manual checks directly:

```bash
which agy && agy --version
agy models
agy usage
agy mcp list
```

## 2. Verify Real Authentication (Not Just `agy models`)

`agy models` reads a static list and succeeds even when unauthenticated. Always confirm login via `agy usage` or a minimal smoke call:

```bash
agy --mode plan --print-timeout 60s --output-format json --print="Reply with the single word OK."
```

If not logged in, run `agy login` interactively first.

## 3. Understand Independent Quota Pools

- Model families draw from **separate quota pools** with independent reset schedules (e.g., Gemini pool vs. Claude pool).
- Switching models inside the same pool only changes burn rate; it does not restore an exhausted pool.
- Always check `agy usage` before kicking off long background jobs.

## 4. Fix Headless Startup Hangs (MCP Latency)

Every `agy --print` invocation initializes enabled MCP servers. If an MCP server is dead or slow, every headless job stalls at startup.

```bash
agy mcp list
agy mcp disable <slow-or-unused-server>
```
