#!/usr/bin/env bash
# install-deps.sh — 安装 sandboxbenchlab 的外部工具依赖
#
# 平台自身只需要 python3（标准库）。这里装的是「被测量对象」用到的命令行工具：
# sysbench / fio / iperf3 / numactl / jq 等。缺哪一项，对应用例会记 DEGRADED 并在
# 报告里写明「缺什么、结论不含哪部分依据」，不会静默出一个假结论。
#
# 用法：
#   sudo ./install-deps.sh              # 装常用集合（推荐先跑这个）
#   sudo ./install-deps.sh full         # 再加上容器运行时、eBPF、CRIU 等重项
#   sudo ./install-deps.sh minimal      # 只装 sysbench/fio/jq 这类轻量项
#
# 支持 Debian/Ubuntu（apt）与 RHEL 系（dnf/yum）。其它发行版请按 PROBE 表自行装。

set -u

LEVEL="${1:-common}"
SUDO=""
[ "$(id -u)" -ne 0 ] && SUDO="sudo"

# ---------------------------------------------------------------- 包管理器
PM=""
if command -v apt-get >/dev/null 2>&1; then PM=apt
elif command -v dnf >/dev/null 2>&1; then PM=dnf
elif command -v yum >/dev/null 2>&1; then PM=yum
else
  echo "未识别到 apt/dnf/yum。请按下面的清单手工安装：" >&2
  echo "  sysbench fio iperf3 hyperfine jq numactl zstd lz4 make gcc git" >&2
  exit 1
fi

pkg_install() {
  case "$PM" in
    apt) $SUDO apt-get update -qq && $SUDO apt-get install -y --no-install-recommends "$@" ;;
    dnf) $SUDO dnf install -y "$@" ;;
    yum) $SUDO yum install -y "$@" ;;
  esac
}

# ---------------------------------------------------------------- 依赖分层
# 只装「装完一定能跑」的项；容器运行时、bpftrace、criu 这类会拉大量内核侧
# 依赖、且在受限环境里常失败，单独放到 full。
BASE=(curl ca-certificates python3 python3-pip git make gcc jq)

COMMON=(
  sysbench fio iperf3 hyperfine numactl
  zstd lz4
  util-linux                # taskset / lsblk / lscpu 等
  pciutils usbutils
  dmidecode
  iproute2 iputils-ping ethtool
  hdparm
  cpio                      # CRIU / 小工具常依赖
)

FULL=(
  podman
  bpftrace
  criu
  smartmontools
  lm-sensors
  linux-tools-common        # turbostat / perf（发行版差异大，失败不阻塞）
)

# RHEL 系包名不同的几项
[ "$PM" = "apt" ] || COMMON=(sysbench fio iperf3 numactl zstd lz4 util-linux pciutils dmidecode iproute iputils ethtool hdparm cpio jq)
[ "$PM" = "apt" ] || FULL=(podman bpftrace criu smartmontools lm_sensors)

echo "==> 包管理器：$PM    安装层级：$LEVEL"
pkg_install "${BASE[@]}" || echo "!! 基础包装载有失败，继续尝试其余"

case "$LEVEL" in
  minimal)
    pkg_install sysbench fio jq || true
    ;;
  common|"")
    pkg_install "${COMMON[@]}" || echo "!! 常用集有失败项，逐项失败不影响平台启动"
    ;;
  full)
    pkg_install "${COMMON[@]}" || true
    pkg_install "${FULL[@]}" || echo "!! 重项有失败（容器运行时/eBPF/CRIU 常见），不影响其它用例"
    ;;
  *)
    echo "未知层级：$LEVEL（可选 minimal / common / full）" >&2
    exit 2
    ;;
esac

# ---------------------------------------------------------------- Python 依赖
if [ -f "$(dirname "$0")/requirements.txt" ]; then
  echo "==> 安装 Python 可选依赖（图表/Word/SSH）"
  python3 -m pip install -r "$(dirname "$0")/requirements.txt" \
    || echo "!! pip 安装失败：平台仍可启动，截图与 Word 版会降级"
fi

# ---------------------------------------------------------------- 自检
echo
echo "==> 自检（缺项会在用例报告里记为缺口，不阻塞平台）"
for t in sysbench fio iperf3 hyperfine jq numactl zstd lz4 make gcc git taskset; do
  printf '  %-12s ' "$t"
  command -v "$t" >/dev/null 2>&1 && echo "OK" || echo "MISSING"
done

echo
echo "完成。下一步：python3 web/serve.py   或   ./install.sh"
