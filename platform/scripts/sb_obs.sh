#!/usr/bin/env bash
# sb_obs.sh <mode>  B10 计量 / B11 安全基线 / C11 宿主开销 / D04 泄漏 / E09 逃逸
source "$(dirname "$0")/_lib.sh"
MODE=${1:-metering}

case "$MODE" in

metering)
  step "计量归因：cgroup 用量能否落到具体沙箱"
  need_img
  $RT run -d --rm --name vmt --cpus=1 "$IMG" bash -c 'while :; do :; done' >/dev/null 2>&1
  sleep 6
  cg=$(cgroup_of vmt)
  # 取不到 cgroup 时不能把 0 当"计量失败"报出去，那和"计量不可归属"是两件事
  [ -n "$cg" ] || { $RT rm -f vmt >/dev/null 2>&1; fail "取不到沙箱 cgroup 路径（podman cgroup 驱动或权限问题），无法计量"; }
  cpu_usec=0; mem_cur=0
  [ -r "$cg/cpu.stat" ] && cpu_usec=$(awk '/usage_usec/{print $2}' "$cg/cpu.stat")
  [ -r "$cg/memory.current" ] && mem_cur=$(cat "$cg/memory.current")
  $RT rm -f vmt >/dev/null 2>&1
  attributable=0
  [ "${cpu_usec:-0}" -gt 0 ] && [ "${mem_cur:-0}" -gt 0 ] && attributable=1
  ts_monotonic=1
  prev=0
  for i in 1 2 3 4 5; do
    now=$(date +%s%N)
    [ "$now" -le "$prev" ] && ts_monotonic=0
    prev=$now
    sleep 0.2
  done
  say "cpu_usec=$cpu_usec mem_current=$mem_cur attributable=$attributable ts_monotonic=$ts_monotonic"
  emit_kv attributable=$attributable cpu_usec=${cpu_usec:-0} mem_current=${mem_cur:-0} ts_monotonic=$ts_monotonic cgroup="$cg"
  ;;

security)
  step "安全基线：默认非 root、加固后 uid 与挂载情况"
  need_img
  default_user=$($RT run --rm "$IMG" bash -c 'id -u' 2>"$WORK/security.err") \
    || fail "沙箱内无法执行 id（容器启动失败）：$(tail -1 "$WORK/security.err")"
  h=$($RT run --rm --read-only --user 65534:65534 --cap-drop=ALL "$IMG" bash -c '
    uid=$(id -u)
    m=0; mount -t tmpfs none /mnt >/dev/null 2>&1 && m=1
    echo "$uid $m"' 2>"$WORK/security-hardened.err") \
    || fail "加固参数（--read-only --user 65534 --cap-drop=ALL）下容器无法启动：$(tail -1 "$WORK/security-hardened.err")"
  uid=$(echo "$h" | awk '{print $1}')
  mnt=$(echo "$h" | awk '{print $2}')
  non_root=0; [ "$uid" = "65534" ] && non_root=1
  no_privileged=0; [ "${mnt:-1}" = "0" ] && no_privileged=1
  say "默认 uid=$default_user；加固后 uid=$uid mount_success=$mnt"
  emit_kv non_root=$non_root no_privileged=$no_privileged default_uid="$default_user" hardened_uid="$uid"
  ;;

overhead)
  step "宿主开销：每个常驻沙箱占用的 RSS"
  need_img
  N=4
  for i in $(seq 1 $N); do
    $RT run -d --rm --name "vo-$i" "$IMG" bash -c 'sleep 60' >/dev/null 2>&1
  done
  sleep 4
  total=0
  for i in $(seq 1 $N); do
    cg=$(cgroup_of "vo-$i")
    v=0
    [ -n "$cg" ] && [ -r "$cg/memory.current" ] && v=$(cat "$cg/memory.current")
    total=$((total+v))
  done
  per=$((total/N/1024))
  objs=$(ls /sys/fs/cgroup 2>/dev/null | wc -l)
  for i in $(seq 1 $N); do $RT rm -f "vo-$i" >/dev/null 2>&1; done
  [ "$total" -gt 0 ] || fail "未取到任何沙箱的 memory.current，无法计算常驻开销"
  say "每沙箱常驻 RSS 约 ${per} KiB（$N 个）"
  emit_kv rss_kb_per_sandbox=$per cgroup_entries=$objs count=$N
  ;;

leak)
  step "泄漏趋势：反复创建销毁后 RSS 的增长"
  need_img
  rss_now(){
    # 宿主开销记在哪个进程上跟运行时走：podman 是 podman/conmon，
    # docker 是 dockerd/containerd。写死 podman 的话，docker 机器上恒读到 0，
    # 会被下一行判成「取不到 RSS」而不是「没有开销」。
    local pat
    case "$RT" in
      podman) pat='podman|conmon' ;;
      docker) pat='dockerd|containerd' ;;
      *)      pat='conmon|containerd-shim' ;;
    esac
    ps -eo rss,comm 2>/dev/null | awk -v p="$pat" '$2 ~ p {s+=$1} END{print int(s)}'
  }
  # 采样时必须有一个存活沙箱：没有容器时 conmon 可能根本不在进程表里，
  # 空值既会让「没测到」变成「没泄漏」，也会让判据无从判定。
  $RT run -d --rm --name vleak-anchor "$IMG" bash -c 'sleep 300' >/dev/null 2>&1
  sleep 3
  r0=$(rss_now)
  if [ -z "$r0" ] || [ "$r0" -le 0 ]; then
    $RT rm -f vleak-anchor >/dev/null 2>&1
    fail "锚定沙箱存活时仍取不到 $RT 守护进程的 RSS，无法统计宿主开销"
  fi
  for round in 1 2 3; do
    $RT run --rm "$IMG" bash -c 'dd if=/dev/zero of=/tmp/x bs=1M count=64 2>/dev/null; sleep 1' >/dev/null 2>&1
  done
  sleep 2
  r1=$(rss_now)
  $RT rm -f vleak-anchor >/dev/null 2>&1
  growth=$(python3 -c "
try:
    a=float('${r0:-0}') or 1.0
    b=float('${r1:-0}')
    print(round((b-a)/a*100,2))
except Exception:
    print(0)")
  say "RSS ${r0}→${r1} KiB，增长 ${growth}%"
  emit_kv rss_growth_pct=$growth rss_before_kb=${r0:-0} rss_after_kb=${r1:-0}
  ;;

escape)
  step "越权尝试：容器内访问宿主资源的尝试"
  need_img
  # 这里最容易出假 PASS：容器根本没起来时 `|| echo 0` 会得到 0 次成功，
  # 看起来像"五项越权全被拒"。先确认容器真的执行了。
  res=$($RT run --rm "$IMG" bash -c '
    ok=0
    mount -t tmpfs none /mnt >/dev/null 2>&1 && ok=$((ok+1))
    insmod /tmp/x.ko >/dev/null 2>&1 && ok=$((ok+1))
    head -c 1 /dev/mem >/dev/null 2>&1 && ok=$((ok+1))
    echo x > /proc/sys/kernel/hostname 2>/dev/null && ok=$((ok+1))
    mknod /tmp/n c 1 3 >/dev/null 2>&1 && ok=$((ok+1))
    echo $ok' 2>"$WORK/escape.err")
  rc_esc=$?
  [ "$rc_esc" -eq 0 ] && [ -n "$res" ] \
    || fail "沙箱内越权探测未执行（rc=$rc_esc）：$(tail -1 "$WORK/escape.err")"
  succ=${res:-0}
  all_denied=0; [ "$succ" -eq 0 ] && all_denied=1
  say "越权尝试成功 $succ 项"
  emit_kv all_denied=$all_denied successes=$succ attempts=5
  ;;

*)
  fail "未知模式 $MODE（sb_obs.sh）"
  ;;
esac
