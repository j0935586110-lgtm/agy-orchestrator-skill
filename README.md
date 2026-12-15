# agy-orchestrator-skill

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

> **讓任何 AI Coding Agent（Claude Code、Codex、Gemini CLI、Cursor、OpenCode、Hermes Agent、Antigravity）都能穩定、安全、非同步調度 `agy`（Antigravity CLI）的泛用開源技能包。**
>
> *Production-grade, vendor-neutral Agent Skills & zero-dependency Python async runner for Antigravity CLI (`agy`).*

---

## 為什麼需要這個技能包？ / Why This Exists

直接用 shell 呼叫 `agy --print` 跑長任務時，實戰上常踩到五種隱形地雷：
1. **旗標吞噬 Bug**：裸寫 `--print "<prompt>"` 會把下一個旗標（例如 `--dangerously-skip-permissions`）吃成 prompt，必須用 `--print="<prompt>"`。
2. **假成功陷阱**：`--print-timeout 1800`（未用 Go duration `30m0s`）會印出 Usage 後回傳 **`exit 0`**；長報告也會寫入 `~/.gemini/antigravity-cli/brain/`，stdout 只留 `file://` 連結。
3. **額度碰撞與鎖檔洩漏**：多工同時跑 `agy` 會撞額度池，普通 `flock` 若未關閉子行程 FD 會永久卡死。
4. **長任務卡死或誤殺**：只看 stdout 會誤殺正在深度思考或跑測試的 `agy`。
5. **污染主分支**：直接在主目錄改碼，失敗時很難乾淨回滾。

本專案把這些實戰經驗封裝成 **3 個標準 Agent Skills + 零相依 Python 3 編排器 (`agy-runner.py`)**，開箱即用。

---

## 包含內容 / What's Included

| 元件 | 路徑 | 用途 |
| :--- | :--- | :--- |
| **主技能 `agy-orchestrator`** | `skills/agy-orchestrator/SKILL.md` | 完整調度規則：自主寫碼、UI 視覺審查、批次判官（LLM-as-judge）、深度研究、非同步派工與續接 |
| **伴隨技能 `agy-review`** | `skills/agy-review/SKILL.md` | 純只讀對抗式設計／PR 程式碼審查（強制輸出 `PASS / PASS WITH CONDITIONS / FAIL` 與嚴重度必修清單） |
| **伴隨技能 `agy-setup`** | `skills/agy-setup/SKILL.md` | 環境檢查、登入與獨立額度池（`agy usage`）確認、MCP 冷啟動延遲排查 |
| **零相依編排器 `agy-runner.py`** | `skills/agy-orchestrator/scripts/agy-runner.py` | 非同步背景派工（`<1s` 返回）、`git worktree` 隔離、`flock` 防撞鎖、3-signal 閒置看門狗、反假成功偵測、`diff` / `cancel` / `resume` / Webhook 通知 |
| **實戰範本與踩坑手冊** | `skills/agy-orchestrator/{assets/templates,references}/` | 寫碼規格、對抗式審查、批次判官可直接套用的 `.md` 範本與完整 CLI 排雷文件 |

---

## 快速安裝 / Quick Start

### 方式一：`npx skills`（推薦，支援 40+ 款 AI 代理）

```bash
npx skills add j0935586110-lgtm/agy-orchestrator-skill
```

### 方式二：Claude Code Plugin Marketplace

```text
/plugin marketplace add j0935586110-lgtm/agy-orchestrator-skill
```

### 方式三：一鍵腳本（免 Node.js，自動偵測本機代理並安裝 `agy-runner`）

```bash
git clone https://github.com/j0935586110-lgtm/agy-orchestrator-skill.git
cd agy-orchestrator-skill
./install.sh          # 或指定：./install.sh claude | codex | gemini | hermes | cursor | opencode
```

---

## 常用指令範例 / Usage Examples

### 1. 檢查環境、模型與 MCP 狀態

```bash
agy-runner doctor --check-mcp
agy usage
```

### 2. 非同步背景派工 + Git Worktree 隔離（推薦）

```bash
agy-runner dispatch \
  --title "fix-auth-race" \
  --spec-file skills/agy-orchestrator/assets/templates/coding-spec.md \
  --workdir /path/to/your-repo \
  --worktree \
  --mode accept-edits \
  --timeout 30m0s
```

### 3. 追蹤、檢視 Diff、同上下文續修與清理

```bash
agy-runner list
agy-runner status <job_id>
agy-runner tail <job_id> -n 50
agy-runner diff <job_id>

# 審查發現缺漏時，沿用同一 conversation_id 繼續修
agy-runner resume <job_id> --prompt "Fix the 2 failing edge cases in tests/auth_test.py"

# 隨時中止或清理 worktree
agy-runner cancel <job_id>
agy-runner cleanup <job_id> --delete-branch
```

### 4. 同步單次執行（快速審查 / 問答）

```bash
agy-runner run \
  --workdir /path/to/your-repo \
  --mode plan \
  --prompt "Review src/auth.py for race conditions. Output PASS/FAIL and a severity-ranked fix list."
```

### 5. 完成通知（選填 Webhook）

設定環境變數 `AGY_WEBHOOK_URL` 或傳入 `--webhook-url https://...`，背景任務結束後會自動 POST 結構化 JSON 收據（含 `state`、`exit_code`、`duration_sec`、`conversation_id`、`worktree_branch`、`brain_files`）。

---

## 前置需求 / Prerequisites

- [Antigravity CLI (`agy`)](https://antigravity.google/) 已安裝並完成 `agy login`
- Python 3.9+（純標準函式庫，**零外部套件相依**）
- `git`（使用 `--worktree` 與 `diff` 時需要）
- Linux / macOS / WSL

## 授權 / License

本專案採用 [Apache License 2.0](LICENSE) 開源授權，歡迎自由分享、改作與商業使用。
