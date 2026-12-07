#!/usr/bin/env bash
# start.sh — 前台启动控制台（不装 systemd、或在容器/临时环境里跑时用）
#
#   bash start.sh                 # 默认 0.0.0.0:8000
#   bash start.sh --port 8080
#   PORT=8080 bash start.sh
#
# Ctrl-C 退出。要后台常驻请用 install.sh 生成的 systemd 服务。
set -uo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PORT=${PORT:-8000}
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "未知参数：$1"; exit 2 ;;
  esac
done

command -v python3 >/dev/null 2>&1 || { echo "缺少 python3"; exit 1; }
[ -f "$ROOT/platform/server.py" ] || { echo "目录不完整：找不到 platform/server.py"; exit 1; }

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo "sandboxbenchlab 测试平台 → http://${IP:-127.0.0.1}:$PORT   （Ctrl-C 停止）"
exec python3 "$ROOT/platform/server.py" --port "$PORT" ${HOST:+--host "$HOST"}
