#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# One-command installer for agy-orchestrator-skill (for environments without `npx skills`).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${1:-auto}"

install_skills_to() {
  local dest="$1"
  mkdir -p "$dest"
  for skill in agy-orchestrator agy-review agy-setup; do
    rm -rf "$dest/$skill"
    cp -R "$REPO_DIR/skills/$skill" "$dest/$skill"
    echo "[installed] $dest/$skill"
  done
}

case "$TARGET" in
  claude)   install_skills_to "$HOME/.claude/skills" ;;
  codex)    install_skills_to "$HOME/.agents/skills" ;;
  gemini)   install_skills_to "$HOME/.gemini/skills" ;;
  hermes)   install_skills_to "$HOME/.hermes/skills" ;;
  cursor)   install_skills_to "$HOME/.cursor/skills" ;;
  opencode) install_skills_to "$HOME/.config/opencode/skills" ;;
  auto)
    installed=0
    for pair in \
      "$HOME/.claude:$HOME/.claude/skills" \
      "$HOME/.agents:$HOME/.agents/skills" \
      "$HOME/.gemini:$HOME/.gemini/skills" \
      "$HOME/.hermes:$HOME/.hermes/skills" \
      "$HOME/.cursor:$HOME/.cursor/skills" \
      "$HOME/.config/opencode:$HOME/.config/opencode/skills"; do
      base="${pair%%:*}"
      dest="${pair##*:}"
      if [ -d "$base" ]; then
        install_skills_to "$dest"
        installed=1
      fi
    done
    if [ "$installed" -eq 0 ]; then
      install_skills_to "$HOME/.agents/skills"
    fi
    ;;
  *)
    echo "Usage: ./install.sh [auto|claude|codex|gemini|hermes|cursor|opencode]" >&2
    exit 2
    ;;
esac

mkdir -p "$HOME/.local/bin"
ln -sf "$REPO_DIR/skills/agy-orchestrator/scripts/agy-runner.py" "$HOME/.local/bin/agy-runner"
chmod +x "$REPO_DIR/skills/agy-orchestrator/scripts/agy-runner.py"
echo "[installed] $HOME/.local/bin/agy-runner"
echo "Done! Run 'agy-runner doctor --check-mcp' to verify your setup."
