#!/usr/bin/env bash
# ============================================================================
# check.sh — 装完自检：只看「能不能跑」，不给分数
#
#   bash check.sh
#
# 逐项打印 有/缺，缺的会点名落在哪个用例上。退出码 0 表示核心项齐全。
# ============================================================================
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEST=${DEST:-/opt/sandboxbenchlab}
PORT=${PORT:-$(python3 -c "import json;print(json.load(open('$DEST/data/settings.json')).get('port','8000'))" 2>/dev/null || echo 8000)}

ok=0; bad=0; miss=()
chk(){
  local name="$1" cmd="$2" where="${3:-}"
  if eval "$cmd" >/dev/null 2>&1; then
    printf '  \033[32m[有]\033[0m %-28s %s\n' "$name" "$(eval "$cmd" 2>/dev/null | head -1 | cut -c1-60)"
    ok=$((ok+1))
  else
    printf '  \033[31m[缺]\033[0m %-28s %s\n' "$name" "$where"
    bad=$((bad+1)); miss+=("$name")
  fi
}
chkf(){
  local name="$1" path="$2" where="${3:-}"
  if [ -e "$path" ]; then
    printf '  \033[32m[有]\033[0m %-28s %s\n' "$name" "$path"
    ok=$((ok+1))
  else
    printf '  \033[31m[缺]\033[0m %-28s %s  %s\n' "$name" "$path" "$where"
    bad=$((bad+1)); miss+=("$name")
  fi
}

echo
echo "== 平台 =="
chkf "platform/server.py" "$DEST/platform/server.py"
chkf "catalog/cases_v3.json" "$DEST/catalog/cases_v3.json"
chk "VERSION" "cat $DEST/VERSION"
H=$(curl -s -m 3 "http://127.0.0.1:$PORT/api/health" 2>/dev/null)
if [ -n "$H" ]; then
  printf '  \033[32m[有]\033[0m %-28s %s\n' "健康检查" "$H"
else
  printf '  \033[31m[缺]\033[0m %-28s %s\n' "健康检查" "systemctl status sandboxbenchlab"
fi

echo
echo "== 系统工具 =="
chk "sysbench"   "sysbench --version"                       "CPU-BASE-01"
chk "fio"        "fio --version"                            "STOR-BLOCK-01"
chk "stress-ng"  "stress-ng --version"                      "稳定性"
chk "hyperfine"  "hyperfine --version"                      "CPU-BUILD-01"
chk "jq"         "jq --version"                             "多处"
chk "numactl"    "numactl --hardware"                       "NUMA 绑定"
chk "gcc"        "gcc --version"                            "CPU-BUILD-01/STOR-ALGO-01/APP-EDA-01/APP-GRAPH-01/HPC-LINPACK-01"
chk "make"       "make --version"                           "CPU-BUILD-01/APP-EDA-01/HPC-LINPACK-01"
chk "git"        "git --version"                            "CPU-BUILD-01"
chk "zstd"       "zstd --version"                           "STOR-ALGO-01"
chk "lz4"        "lz4 --version"                            "STOR-ALGO-01"
chk "verilator"  "verilator --version"                      "APP-EDA-01"
chk "ffmpeg"     "ffmpeg -version"                          "APP-MEDIA-01"
chk "python3"    "python3 -V"
chk "openssl"    "openssl version"                          "STOR-ALGO-01/STOR-CTX-01"
chk "nvme"       "nvme version"                             "SYS-HW-AUDIT-01/STOR-ALGO-01"
chk "ethtool"    "ethtool --version"                        "SYS-HW-AUDIT-01/IO02"
chk "iperf3"     "iperf3 --version"                         "IO02"
chk "pgbench"    "pgbench --version"                        "DB-OLTP-01"
chk "initdb"     "initdb --version"                         "DB-OLTP-01"
chk "redis-server" "redis-server --version"                 "DB-KV-01"
chk "mpirun"     "mpirun --version"                         "HPC-LINPACK-01"
chk "java"       "java -version"                            "DB-MQ-01/CPU-RUNTIME-01"

echo
echo "== 容器运行时 =="
RT=""; command -v podman >/dev/null 2>&1 && RT=podman
[ -z "$RT" ] && command -v docker >/dev/null 2>&1 && RT=docker
if [ -n "$RT" ]; then
  printf '  \033[32m[有]\033[0m %-28s %s\n' "运行时" "$RT"
  ok=$((ok+1))
  for t in localhost/sandboxbenchlab-sbx/base:3 localhost/sandboxbenchlab-sbx/db:1; do
    if "$RT" image inspect "$t" >/dev/null 2>&1; then
      printf '  \033[32m[有]\033[0m %-28s %s\n' "镜像 $t" "$("$RT" images --format '{{.Size}}' "$t" 2>/dev/null | head -1)"
      ok=$((ok+1))
    else
      printf '  \033[31m[缺]\033[0m %-28s %s\n' "镜像 $t" "SBX-RUNTIME-01/DB-OLTP-01 会 BLOCKED"
      bad=$((bad+1)); miss+=("镜像 $t")
    fi
  done
else
  printf '  \033[31m[缺]\033[0m %-28s %s\n' "运行时" "容器类用例全部 BLOCKED"
  bad=$((bad+1)); miss+=("podman/docker")
fi

echo
echo "== Python 包 =="
for m in numpy pandas PIL docx faiss onnxruntime ray; do
  if python3 -c "import $m" >/dev/null 2>&1; then
    printf '  \033[32m[有]\033[0m %-28s %s\n' "$m" "$(python3 -c "import $m;print(getattr($m,'__version__',''))" 2>/dev/null)"
    ok=$((ok+1))
  else
    printf '  \033[31m[缺]\033[0m %-28s %s\n' "$m" "FA01/APP-ORCH-01/APP-MEDIA-01/APP-FIN-01 对应项"
    bad=$((bad+1)); miss+=("pip:$m")
  fi
done

echo
echo "== 实验资产 /opt/sandboxbenchlab =="
chkf "hwcollect.py"  "/opt/sandboxbenchlab/bin/hwcollect.py"        "SYS-HW-AUDIT-01"
chkf "langbench.py"  "/opt/sandboxbenchlab/bin/langbench.py"        "CPU-RUNTIME-01"
chkf "soak.py"       "/opt/sandboxbenchlab/bin/soak.py"             "稳定性"
chkf "ag02sandbox"   "/opt/sandboxbenchlab/bin/sbx-runtime-01_sandbox.py"      "SBX-RUNTIME-01"
chkf "fault.py"      "/opt/sandboxbenchlab/bin/fault.py"            "REL-FAULT-01"
chkf "median_cv.py"  "/opt/sandboxbenchlab/bin/median_cv.py"        "全部汇总"
chkf "STOR-ALGO-01 向量"     "/opt/sandboxbenchlab/data/stor-algo-01/pattern-4m.bin" "STOR-ALGO-01"
chkf "APP-GRAPH-01 图"       "/opt/sandboxbenchlab/data/graph"              "APP-GRAPH-01"
chkf "APP-EDA-01 设计"     "/opt/sandboxbenchlab/cases/app-eda-01/design/fir_a.v" "APP-EDA-01"
chkf "HPC-LINPACK-01 HPL"      "/opt/sandboxbenchlab/bench/hpl-2.3/xhpl"      "HPC-LINPACK-01"
chkf "HPC-LINPACK-01 HPCG"     "/opt/sandboxbenchlab/bench/hpcg-3.1/bin/xhpcg" "HPC-LINPACK-01"
chkf "gapbs"         "/opt/sandboxbenchlab/bench/gapbs/bfs"         "APP-GRAPH-01"
chkf "stream 源码"   "/opt/sandboxbenchlab/bench/stream/stream.c"   "MEM-LATENCY-01"
chkf "weed"          "/usr/local/bin/weed"               "STOR-OBJ-01"
chkf "warp"          "/usr/local/bin/warp"               "STOR-OBJ-01"

echo
echo "== 内核能力 =="
if modprobe sch_netem >/dev/null 2>&1; then
  printf '  \033[32m[有]\033[0m %-28s %s\n' "sch_netem" "ok"; ok=$((ok+1))
else
  printf '  \033[31m[缺]\033[0m %-28s %s\n' "sch_netem" "RE 组丢包注入不可用"
  bad=$((bad+1)); miss+=("sch_netem")
fi
if dmsetup targets 2>/dev/null | grep -q '^error'; then
  printf '  \033[32m[有]\033[0m %-28s %s\n' "dm-error" "ok"; ok=$((ok+1))
else
  printf '  \033[31m[缺]\033[0m %-28s %s\n' "dm-error" "IO 错误注入一项缺数据"
  bad=$((bad+1)); miss+=("dm-error")
fi

echo
echo "  ------------------------------------------------"
printf '  有 %d 项，缺 %d 项\n' "$ok" "$bad"
if [ ${#miss[@]} -gt 0 ]; then
  echo "  缺：${miss[*]}"
  echo
  echo "  这些不影响其他用例，只让对应项显示 BLOCKED。"
  echo "  补法：重新装对应系统包，然后 bash install.sh --skip-deps 再跑一遍。"
fi
echo

[ "$bad" = "0" ] && exit 0 || exit 1
