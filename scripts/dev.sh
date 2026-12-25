#!/bin/bash
# 开发模式：改代码后刷新 http://localhost:8000 即可看到更新，不用重启。
#   后端：uvicorn --reload，backend/ 下 .py 变化自动重载
#   前端：vite build --watch，frontend/src 变化自动重新构建到 frontend/dist（由后端托管）
cd "$(dirname "$0")/.." || exit 1
PY=${PYTHON:-/opt/miniconda3/bin/python}
(cd frontend && npx --no-install vite build --watch --logLevel warn) &
trap 'kill 0' EXIT INT TERM
$PY -m uvicorn backend.api.main:app --port 8000 --reload --reload-dir backend
