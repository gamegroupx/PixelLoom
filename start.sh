#!/usr/bin/env bash
# 启动 PixelLoom（本地服务 + 预览页 + 本地素材库 + /mcp）
set -u
cd "$(dirname "$0")" || exit 1

PY=""
for cand in "${PIXELLOOM_PYTHON:-}" "$PWD/.venv/bin/python" "$(command -v python3)" "$(command -v python)"; do
  [ -n "$cand" ] || continue
  [ -x "$cand" ] || continue
  if "$cand" -c "import fastapi, uvicorn, numpy, PIL" >/dev/null 2>&1; then
    PY="$cand"
    break
  fi
done

if [ -z "$PY" ]; then
  echo "没找到装好依赖的 Python 环境。"
  echo "请先在这个目录运行：  python3 install.py"
  exit 1
fi

exec "$PY" -m pixelloom serve --open "$@"
