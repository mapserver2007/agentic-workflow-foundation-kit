#!/usr/bin/env bash
# agentic-workflow-foundation-kit: CLI 依存の導入と確認。
#
# 初回セットアップ専用。foundation の実行が済んだ後は不要（手元の clone から削除してよい）。
# foundation の生成・監査と kit update は、このスクリプトを使わない。
#
# 使い方:
#   ./install.sh           Homebrew 経由で不足している CLI を導入する（macOS）
#   ./install.sh --check   インストール状況を確認する（不足があれば exit 1）
set -euo pipefail

REQUIRED=(python3 git jq gh)

usage() {
  cat <<'EOF'
Usage: ./install.sh [--check]

  (引数なし)  Homebrew 経由で不足している CLI を導入する（macOS）
  --check     インストール状況を確認する（不足があれば exit 1）
  -h, --help  このヘルプを表示する
EOF
}

ensure_brew() {
  if ! command -v brew >/dev/null 2>&1; then
    echo "Homebrew が見つかりません。https://brew.sh からインストールしてください" >&2
    exit 1
  fi
}

install_deps() {
  ensure_brew
  echo "==> Installing dependencies for agentic-workflow-foundation-kit (macOS)"
  local cmd
  for cmd in "${REQUIRED[@]}"; do
    if command -v "$cmd" >/dev/null 2>&1; then
      echo "  ✓ $cmd already installed ($("$cmd" --version 2>&1 | head -1))"
    else
      echo "  → Installing $cmd ..."
      brew install "$cmd"
    fi
  done
  echo ""
  echo "==> All dependencies installed. Run './install.sh --check' to verify."
}

check_deps() {
  echo "==> Checking dependencies"
  local all_ok=true cmd version
  for cmd in "${REQUIRED[@]}"; do
    if command -v "$cmd" >/dev/null 2>&1; then
      if version="$("$cmd" --version 2>&1)"; then
        printf '  ✓ %-10s %s\n' "$cmd" "$(printf '%s\n' "$version" | head -1)"
      else
        printf '  ✗ %-10s --version failed\n' "$cmd"
        all_ok=false
      fi
    else
      printf '  ✗ %-10s missing\n' "$cmd"
      all_ok=false
    fi
  done
  echo ""
  if [ "$all_ok" = true ]; then
    echo "All OK."
  else
    echo "Some dependencies are missing. Run './install.sh' to fix."
    return 1
  fi
}

case "${1:-}" in
  "") install_deps ;;
  --check) check_deps ;;
  -h | --help) usage ;;
  *)
    usage >&2
    exit 2
    ;;
esac
