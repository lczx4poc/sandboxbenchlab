#!/usr/bin/env bash
# sb_ident.sh <mode>  A 组：指纹 / 热与资源 / 镜像工具链 / 干扰源
source "$(dirname "$0")/_lib.sh"
MODE=${1:-fingerprint}

case "$MODE" in

fingerprint)
  step "采集设备指纹：machine-id / boot-id / OS / 内核 / CPU / 内存 / 磁盘 / 网卡 / DMI"
  fields=0
  mid=$(cat /etc/machine-id 2>/dev/null || true);    [ -n "$mid" ] && fields=$((fields+1))
  bid=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null || true); [ -n "$bid" ] && fields=$((fields+1))
  os=$( ( . /etc/os-release 2>/dev/null; echo "$PRETTY_NAME" ) )
  [ -n "$os" ] && fields=$((fields+1))
  kern=$(uname -r);           [ -n "$kern" ] && fields=$((fields+1))
  cpu=$(lscpu 2>/dev/null | awk -F: '/Model name/{gsub(/^ +/,"",$2);print $2;exit}'); [ -n "$cpu" ] && fields=$((fields+1))
  cores=$(nproc);             [ -n "$cores" ] && fields=$((fields+1))
  sockets=$(lscpu 2>/dev/null | awk -F: '/Socket\(s\)/{print $2+0}'); [ -n "$sockets" ] && fields=$((fields+1))
  numa=$(ls -d /sys/devices/system/node/node* 2>/dev/null | wc -l); [ "$numa" -gt 0 ] && fields=$((fields+1))
  mem=$(awk '/MemTotal/{print int($2/1048576)}' /proc/meminfo); [ -n "$mem" ] && fields=$((fields+1))
  disk=$(df -Pk / | awk 'NR==2{print int($4/1048576)}'); [ -n "$disk" ] && fields=$((fields+1))
  nic=$(ip -br link 2>/dev/null | wc -l); [ "$nic" -gt 0 ] && fields=$((fields+1))
  dmi=$(cat /sys/class/dmi/id/product_name 2>/dev/null || echo ""); [ -n "$dmi" ] && fields=$((fields+1))
  lscpu > "$WORK/lscpu.txt" 2>/dev/null || true
  ip -br addr > "$WORK/ip.txt" 2>/dev/null || true
  df -hT > "$WORK/df.txt" 2>/dev/null || true
  say "   OS      $os"
  say "   内核    $kern"
  say "   CPU     $cpu"
  say "           物理插槽 $sockets · 逻辑核 $cores · NUMA $numa"
  say "   内存    ${mem} GiB   根分区可用 ${disk} GiB   网卡 $nic 个"
  say "   DMI     $dmi"
  say "指纹字段 $fields/13"
  emit_kv fields=$fields machine_id="$mid" boot_id="$bid" os="$os" kernel="$kern" \
          cpu="$cpu" cores=$cores sockets=$sockets numa=$numa mem_gib=$mem root_gib=$disk nics=$nic dmi="$dmi"
  ;;

thermal)
  step "读带内温区与内存/磁盘余量（取 5 秒峰值）"
  zones=$(ls /sys/class/thermal/thermal_zone*/temp 2>/dev/null | wc -l)
  peak=""
  if [ "$zones" -gt 0 ]; then
    for i in 1 2 3 4 5; do
      for f in /sys/class/thermal/thermal_zone*/temp; do
        [ -r "$f" ] || continue
        v=$(cat "$f" 2>/dev/null || echo 0)
        v=$((v/1000))
        if [ -z "$peak" ] || [ "$v" -gt "$peak" ]; then peak=$v; fi
      done
      sleep 1
    done
    say "带内温区峰值 ${peak}°C（$zones 个温区）"
  else
    say "无 thermal_zone，本机无法读取带内温度"
  fi
  memt=$(awk '/MemTotal/{print $2}' /proc/meminfo)
  mema=$(awk '/MemAvailable/{print $2}' /proc/meminfo)
  swapt=$(awk '/SwapTotal/{print $2}' /proc/meminfo)
  rootg=$(df -Pk / | awk 'NR==2{print int($4/1048576)}')
  best=$(df -Pk | awk 'NR>1 && $1 ~ /^\// {print int($4/1048576)}' | sort -n | tail -1)
  mempct=$((mema*100/memt))
  say "   可用内存 ${mempct}%  · 根分区 ${rootg} GiB  · 最大卷 ${best} GiB  · swap ${swapt} KB"
  if [ -n "$peak" ]; then
    emit_kv temp_max_c=$peak zones=$zones mem_avail_pct=$mempct root_avail_gib=$rootg \
            best_vol_gib=$best swap_kb=$swapt mem_total_mib=$((memt/1024))
  else
    emit_kv zones=0 mem_avail_pct=$mempct root_avail_gib=$rootg best_vol_gib=$best \
            swap_kb=$swapt mem_total_mib=$((memt/1024))
  fi
  ;;

image)
  need_rt
  step "校验基础镜像与本地工具链（python3 / gcc 需能编译并执行）"
  image_ok=0
  if [ -n "$IMG" ]; then
    if img_exists "$IMG"; then
      image_ok=1
      $RT image inspect --format '{{.Id}} {{.Digest}}' "$IMG" > "$WORK/image.txt" 2>/dev/null || true
      say "镜像就位：$IMG"
    else
      say "镜像不存在：$IMG"
    fi
  fi
  toolchain_ok=1
  for t in python3 gcc; do command -v "$t" >/dev/null 2>&1 || toolchain_ok=0; done
  echo "int main(){return 0;}" > "$WORK/h.c"
  gcc -o "$WORK/h" "$WORK/h.c" 2>/dev/null && "$WORK/h" || toolchain_ok=0
  arch=$(uname -m)
  say "架构 $arch；工具链自检 $toolchain_ok"
  emit_kv image_ok=$image_ok toolchain_ok=$toolchain_ok arch="$arch" image="$IMG"
  ;;

interference)
  step "列出可能干扰测量的来源：定时器 / CPU 占用 Top / irqbalance"
  systemctl list-timers --no-pager 2>/dev/null | head -12 > "$WORK/timers.txt" || true
  ps -eo pid,psr,pcpu,comm --sort=-pcpu 2>/dev/null | head -12 > "$WORK/topproc.txt" || true
  irq=$(systemctl is-active irqbalance 2>/dev/null || echo unknown)
  n=$(wc -l < "$WORK/topproc.txt")
  say "   Top 进程："
  head -5 "$WORK/topproc.txt" 2>/dev/null | while IFS= read -r l; do say "     $l"; done
  say "干扰源清单：timers/top 进程各 $(wc -l < "$WORK/timers.txt") / $n 行，irqbalance=$irq"
  emit_kv listing_ok=1 timers=$(wc -l < "$WORK/timers.txt") procs=$n irqbalance="$irq"
  ;;

*)
  fail "未知模式 $MODE（sb_ident.sh）"
  ;;
esac
