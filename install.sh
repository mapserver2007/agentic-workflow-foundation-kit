#!/usr/bin/env bash
# agentic-workflow-foundation-kit: CLI 依存の導入と確認。
#
# 初回セットアップ専用。foundation の実行が済んだ後は不要（手元の clone から削除してよい）。
# foundation の生成・監査と kit update は、このスクリプトを使わない。
#
# 使い方:
#   ./install.sh           Homebrew 経由で不足している CLI を導入する（macOS）
#   ./install.sh --check   インストール状況を確認する（不足があれば exit 1）
#
# 確認の対象: python3（3.9 以上）/ git / jq / gh と、PyYAML（Python モジュール）。
# PyYAML は Homebrew に formula が無いため、導入はせず確認と案内だけを行う。
set -euo pipefail

REQUIRED=(python3 git jq gh)
MIN_PYTHON="3.9"

usage() {
  cat <<'EOF'
Usage: ./install.sh [--check]

  (引数なし)  Homebrew 経由で不足している CLI を導入する（macOS）
  --check     インストール状況を確認する（不足があれば exit 1）
  -h, --help  このヘルプを表示する

python3 は 3.9 以上が必要。PyYAML（生成される bin/quality-gate と step artifact ゲートが使う）は、
導入せず確認と案内だけを行う。
EOF
}

python_version_ok() {
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1
}

pyyaml_available() {
  python3 -c 'import yaml' >/dev/null 2>&1
}

pyyaml_guidance() {
  echo "    導入: python3 -m pip install pyyaml" >&2
  echo "    Homebrew の Python は PEP 668 により、仮想環境（python3 -m venv）内での導入が必要です。" >&2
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
    if command -v "$cmd" >/dev/null 2>&1 && { [ "$cmd" != python3 ] || python_version_ok; }; then
      echo "  ✓ $cmd already installed ($("$cmd" --version 2>&1 | head -1))"
    else
      if command -v "$cmd" >/dev/null 2>&1; then
        echo "  ! $cmd は ${MIN_PYTHON} 未満です ($("$cmd" --version 2>&1 | head -1))。${MIN_PYTHON} 以上を導入します"
      fi
      echo "  → Installing $cmd ..."
      brew install "$cmd"
    fi
  done
  if ! python_version_ok; then
    echo "  ! PATH 上の python3 がまだ ${MIN_PYTHON} 未満です。PATH の先頭に $(brew --prefix)/bin を置き、シェルを再起動してください" >&2
  fi
  if ! pyyaml_available; then
    echo "  ! PyYAML が未導入です（application profile の bin/quality-gate と step artifact ゲートに必須）" >&2
    pyyaml_guidance
  fi
  echo ""
  echo "==> CLI の導入を終えました。Run './install.sh --check' to verify."
}

check_deps() {
  echo "==> Checking dependencies"
  local all_ok=true cmd version
  for cmd in "${REQUIRED[@]}"; do
    if command -v "$cmd" >/dev/null 2>&1; then
      if version="$("$cmd" --version 2>&1)"; then
        if [ "$cmd" = python3 ] && ! python_version_ok; then
          printf '  ✗ %-10s %s (%s 以上が必要)\n' "$cmd" "$(printf '%s\n' "$version" | head -1)" "$MIN_PYTHON"
          all_ok=false
        else
          printf '  ✓ %-10s %s\n' "$cmd" "$(printf '%s\n' "$version" | head -1)"
        fi
      else
        printf '  ✗ %-10s --version failed\n' "$cmd"
        all_ok=false
      fi
    else
      printf '  ✗ %-10s missing\n' "$cmd"
      all_ok=false
    fi
  done
  # PyYAML は python3 が使える場合だけ確認する（python3 自体の不足は上で報告済み）
  if command -v python3 >/dev/null 2>&1; then
    if pyyaml_available; then
      printf '  ✓ %-10s %s\n' "pyyaml" "$(python3 -c 'import yaml; print(yaml.__version__)' 2>&1 | head -1)"
    else
      printf '  ✗ %-10s missing（application profile の bin/quality-gate と step artifact ゲートに必須）\n' "pyyaml"
      pyyaml_guidance
      all_ok=false
    fi
  fi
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
