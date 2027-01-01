#!/usr/bin/env bash
# Cloud Agent 安裝：Python 必須是 3.14，只依 uv.lock 安裝已鎖定套件。
# 不讀取、不要求任何密鑰（含 GCP_SA_KEY）。GCP 認證留給需要時再跑 scripts/init.sh。
set -euo pipefail

[ ! -d '/agent/repos/AI_IT_Go' ] || cd '/agent/repos/AI_IT_Go' || exit $?

UV_VERSION="0.13.10"
PYTHON_VERSION="3.14"

fail() {
  echo "❌ $*" >&2
  exit 1
}

if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf "https://astral.sh/uv/${UV_VERSION}/install.sh" | sh
  export PATH="${HOME}/.local/bin:${PATH}"
fi
command -v uv >/dev/null 2>&1 || fail "找不到 uv，無法安裝鎖定依賴"

uv python install "${PYTHON_VERSION}"
uv venv --allow-existing --python "${PYTHON_VERSION}" --managed-python .venv

if [ ! -x .venv/bin/python ]; then
  fail "找不到 .venv/bin/python"
fi

py_ver="$(.venv/bin/python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if [ "${py_ver}" != "${PYTHON_VERSION}" ]; then
  fail "需要 Python ${PYTHON_VERSION}，目前是 ${py_ver}（$(.venv/bin/python --version 2>&1)）"
fi

uv sync --locked

# 再確認一次，避免 sync 換掉直譯器
py_ver="$(.venv/bin/python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if [ "${py_ver}" != "${PYTHON_VERSION}" ]; then
  fail "uv sync 後 Python 不是 ${PYTHON_VERSION}，目前是 ${py_ver}"
fi

echo "✅ Python ${PYTHON_VERSION} 與 uv.lock 依賴已就緒"
