#!/usr/bin/env bash
# ============================================================================
# sandboxbenchlab 测试平台 · 一键部署
#
#   sudo bash install.sh                    # 装到当前解压目录（原地部署）
#   sudo bash install.sh --dest /opt/sandboxbenchlab
#   sudo bash install.sh --port 8080        # 换端口
#   sudo bash install.sh --no-packages      # 离线机器，跳过装包
#   sudo bash install.sh --skip-db          # 不装 PostgreSQL/Redis（DB 组 BLOCKED）
#   sudo bash install.sh --profile verify   # 装验证档实验资产到 /opt/sandboxbenchlab（虚拟机/演示机）
#   sudo bash install.sh --unit sandboxbenchlab-2 --port 8081   # 同机多套
#
# 做的事：装系统依赖 → 建沙箱基础镜像（含数据库镜像）→ 安置目录 → 注册并
#         启动 systemd 服务 → 健康检查 → 打印访问地址。
# 可反复执行：已装的跳过，已有的镜像跳过，用户配置（data/settings.json）保留。
# ============================================================================
set -uo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEST=""
PASSTHRU=()

while [ $# -gt 0 ]; do
  case "$1" in
    --dest) DEST="$2"; shift 2 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) PASSTHRU+=("$1"); shift ;;
  esac
done

log(){ printf '\033[32m[deploy]\033[0m %s\n' "$*"; }
die(){ printf '\033[31m[error]\033[0m %s\n' "$*"; exit 1; }

[ "$(id -u)" = "0" ] || die "需要 root 运行：sudo bash install.sh"
[ -f "$SRC/platform/server.py" ] || die "包不完整：$SRC/platform/server.py 不存在"

if [ -n "$DEST" ] && [ "$(cd "$DEST" 2>/dev/null && pwd)" != "$SRC" ]; then
  log "安装到 $DEST（保留已有的 data/ 与 evidence/）"
  mkdir -p "$DEST"
  # 只覆盖代码目录，运行数据原地保留
  for d in platform web catalog tools deploy docs; do
    [ -e "$SRC/$d" ] || continue
    rm -rf "$DEST/$d.new"
    cp -a "$SRC/$d" "$DEST/$d.new" || die "复制 $d 失败"
    rm -rf "$DEST/$d"
    mv "$DEST/$d.new" "$DEST/$d"
  done
  for f in README.md VERSION install.sh start.sh; do
    [ -f "$SRC/$f" ] && cp -a "$SRC/$f" "$DEST/$f"
  done
  find "$DEST" -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null
  log "代码已就位：$DEST"
  exec bash "$DEST/deploy/install.sh" --appdir "$DEST" "${PASSTHRU[@]+"${PASSTHRU[@]}"}"
else
  exec bash "$SRC/deploy/install.sh" --appdir "$SRC" "${PASSTHRU[@]+"${PASSTHRU[@]}"}"
fi
