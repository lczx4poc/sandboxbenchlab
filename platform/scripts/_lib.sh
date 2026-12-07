#!/usr/bin/env bash
# _lib.sh — 所有用例脚本的公共前置
# 约定：结果以 ##METRICS##{json} 打到 stdout 最后一行

RT=${RT:-$(command -v podman >/dev/null 2>&1 && echo podman || (command -v docker >/dev/null 2>&1 && echo docker || echo ""))}
IMG=${IMAGE:-}
WORK=${CASE_DIR:-$(pwd)}
PLATFORM_DIR=${PLATFORM_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
REPLAY=${REPLAY:-$PLATFORM_DIR/tools/replay.py}

say(){ printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }

emit(){ printf '\n##METRICS##%s\n' "$1"; }

# emit_kv k=v k=v ...  → 自动识别数字
emit_kv(){
python3 - "$@" <<'PY'
import json, sys
d = {}
for a in sys.argv[1:]:
    k, _, v = a.partition('=')
    try:
        f = float(v)
        d[k] = int(f) if f.is_integer() else f
    except ValueError:
        d[k] = v
print('##METRICS##' + json.dumps(d))
PY
}

# fail "原因" [其他 k=v ...]
# 统一失败出口：原因同时写 stderr 与 metrics。
# 只写 metrics 的话，证据目录里的 stderr 是空文件，现场只剩「指标缺失」这类
# 兜底说法，看起来和「缺工具」一模一样。
fail(){
  local msg=$1; shift
  printf '[FAIL] %s\n' "$msg" >&2
  emit_kv error="$msg" "$@"
  exit 0
}

# 宿主机依赖
need_tool(){
  command -v "$1" >/dev/null 2>&1 || fail "缺少工具 $1（宿主机未安装或不在 PATH）"
}

# 镜像内依赖：区分「镜像里没有这个工具」和「工具在但不支持该特性」
need_img_tool(){
  $RT run --rm "$IMG" sh -c "command -v $1" >/dev/null 2>&1 \
    || fail "基础镜像缺少 $1（$2）"
}

need_rt(){
  [ -n "$RT" ] || fail "无容器运行时（podman/docker 均不可用）" failed=1
}
need_img(){
  need_rt
  [ -n "$IMG" ] || fail "无可用基础镜像，请先在设置中指定" failed=1
}

# 镜像是否存在。必须用 inspect：`image exists` 是 podman 专有子命令，
# docker 上恒失败，会把「镜像在」误判成「镜像不在」。
img_exists(){
  [ -n "$RT" ] || return 1
  $RT image inspect "$1" >/dev/null 2>&1
}

cgroup_of(){
  local id path leaf
  id=$($RT inspect -f '{{.Id}}' "$1" 2>/dev/null | cut -c1-12)
  path=$($RT inspect -f '{{.State.CgroupPath}}' "$1" 2>/dev/null)
  # podman 报的是 scope 路径，但配额记在 scope 下的 container 叶子 cgroup 上：
  # 读父级 scope 的 cpu.stat 永远看不到 nr_throttled 增长。
  if [ -n "$path" ] && [ -d "/sys/fs/cgroup$path" ]; then
    leaf="/sys/fs/cgroup$path/container"
    if [ -d "$leaf" ]; then echo "$leaf"; else echo "/sys/fs/cgroup$path"; fi
    return
  fi
  for p in /sys/fs/cgroup/machine.slice/*"$id"*.scope/container \
           /sys/fs/cgroup/system.slice/*"$id"*.scope/container \
           /sys/fs/cgroup/*"$id"*/container \
           /sys/fs/cgroup/machine.slice/*"$id"* /sys/fs/cgroup/system.slice/*"$id"* /sys/fs/cgroup/*"$id"*; do
    [ -d "$p" ] && { echo "$p"; return; }
  done
  echo ""
}

rm_all(){
  for c in "$@"; do $RT rm -f "$c" >/dev/null 2>&1 || true; done
}

# 步骤提示。测试记录的截图就是这些行：谁在什么时刻做了哪一步。
# 注意别让输出行以 VAL 开头——bench 驱动会把它们当成本轮样本。
step(){ say "== $* =="; }

# 把工具输出里的关键行带回终端。原样回显，不做任何加工：
# 截图要能看出这一行是 sysbench 自己打的，不是我们编的。
echo_key(){
  local rx=$1 src=$2 n=${3:-6}
  printf '%s\n' "$src" | grep -E "$rx" | head -n "$n" \
    | while IFS= read -r l; do say "   $l"; done
}
