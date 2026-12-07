#!/usr/bin/env bash
# sb_container.sh <mode> [arg]  B 组能力 / E 组故障的基础容器测试
source "$(dirname "$0")/_lib.sh"
MODE=${1:-lifecycle}
ARG=${2:-}

# 本脚本按模式起的容器若没被清理，会残留到下一轮，G11 门禁就会判「有遗留」。
# 正常 exit 与 SIGTERM/INT 都能走到这里；SIGKILL 走不到——
# 那种情况由引擎在停载后统一兜底清理（见 gate.cleanup_sandbox）。
cleanup_mine(){
  [ -n "$RT" ] || return 0
  $RT rm -f vq-cpu vk vb vt vrs vta vtb vtb2 vpool vleak-anchor \
            viso-a vweb vna vmt vbig vcancel 2>/dev/null
  for p in vd- vdn- vl- vo- vm-; do
    ids=$($RT ps -aq --filter "name=$p" 2>/dev/null)
    [ -n "$ids" ] && $RT rm -f $ids 2>/dev/null
  done
  $RT network rm vnet-iso vnet-n 2>/dev/null
  return 0
}
trap cleanup_mine EXIT INT TERM

case "$MODE" in

lifecycle)
  need_img
  N=${ARG:-100}
  fail=0
  t0=$(date +%s)
  for i in $(seq 1 "$N"); do
    if ! $RT run --rm --name "vl-$i" "$IMG" bash -c 'exit 0' >/dev/null 2>&1; then fail=$((fail+1)); fi
  done
  secs=$(( $(date +%s) - t0 ))
  leftover=$($RT ps -aq 2>/dev/null | wc -l)
  say "创建 $N 次，失败 $fail，耗时 ${secs}s，残留 $leftover"
  emit_kv created=$((N-fail)) failed=$fail leftover=$leftover seconds=$secs
  ;;

isolation)
  need_img
  # 原写法用 `|| echo 99` 兜底，容器起不来时 99 会让判据直接 FAIL，
  # 但现场看不出"是隔离性不足还是容器根本没跑起来"。
  pidn=$($RT run --rm "$IMG" bash -c 'ls -d /proc/[0-9]* 2>/dev/null | wc -l' 2>"$WORK/isolation.err") \
    || fail "沙箱内无法枚举进程（容器未启动）：$(tail -1 "$WORK/isolation.err")"
  pidns=0; [ "${pidn:-0}" -le 6 ] && pidns=1
  netn=$($RT run --rm "$IMG" bash -c 'ls /sys/class/net | wc -l' 2>>"$WORK/isolation.err") \
    || fail "沙箱内无法枚举网卡：$(tail -1 "$WORK/isolation.err")"
  netns=0; [ "${netn:-0}" -le 2 ] && netns=1
  cap=$($RT run --rm "$IMG" bash -c 'grep CapEff /proc/self/status' 2>/dev/null | awk '{print $2}')
  no_sys_admin=1
  if [ -n "$cap" ]; then
    no_sys_admin=$(python3 -c "print(0 if (int('$cap',16)>>21)&1 else 1)")
  else
    say "未能读取 CapEff，跳过 CAP_SYS_ADMIN 判定"
  fi
  # 跨沙箱：同网络下 A 能否访问 B
  $RT network create vnet-iso >/dev/null 2>&1 || true
  $RT run -d --rm --name viso-a --network vnet-iso "$IMG" bash -c 'python3 -m http.server 8080' >/dev/null 2>&1
  sleep 3
  # 服务端没起来时探测会拿到 000，看起来像"被隔离"，实际是没测到
  if [ -z "$($RT ps -q --filter 'name=viso-a' 2>/dev/null)" ]; then
    $RT rm -f viso-a >/dev/null 2>&1; $RT network rm vnet-iso >/dev/null 2>&1
    fail "跨沙箱测试的服务容器 viso-a 未启动，无法判定连通性"
  fi
  # curl 失败时 -w 本身就会打印 000，再跟 `|| echo 000` 会拼成 "000000"
  code=$($RT run --rm --network vnet-iso "$IMG" bash -c 'curl -s -m 3 -o /dev/null -w "%{http_code}" http://viso-a:8080/' 2>/dev/null)
  case "$code" in ''|*[!0-9]*) code=000 ;; esac
  cross_blocked=1; [ "$code" = "200" ] && cross_blocked=0
  $RT rm -f viso-a >/dev/null 2>&1 || true
  $RT network rm vnet-iso >/dev/null 2>&1 || true
  say "pidns=$pidns netns=$netns no_sys_admin=$no_sys_admin cross_blocked=$cross_blocked(code=$code)"
  emit_kv pidns=$pidns netns=$netns no_sys_admin=$no_sys_admin cross_blocked=$cross_blocked cross_code="$code"
  ;;

quota)
  need_img
  $RT run -d --rm --name vq-cpu --cpus=1 "$IMG" bash -c 'while :; do :; done' >/dev/null 2>&1
  sleep 6
  cpuraw=$($RT stats --no-stream --format '{{.CPUPerc}}' vq-cpu 2>"$WORK/quota.err" | tr -d '%' || echo "")
  $RT rm -f vq-cpu >/dev/null 2>&1
  # cpuraw 为空时原来写成 cpu_dev=100，等同于"没测到就当配额失效"，
  # 属于把测量失败伪装成结论。
  case "$cpuraw" in ''|*[!0-9.]*) fail "读不到容器 CPU 用量（$RT stats 无输出）：$(tail -1 "$WORK/quota.err")" ;; esac
  cpu_dev=$(python3 -c "
try:
    print(abs(float('${cpuraw}')-100.0))
except Exception:
    print(100)")
  # 受限容器「非 0 退出」不一定是被限制，也可能是镜像/参数问题，
  # 这里按退出码和错误文本区分，避免把执行失败当成配额生效。
  merr=$($RT run --rm --memory=128m "$IMG" python3 -c 'a=bytearray(400*1024*1024)' 2>&1 >/dev/null)
  rc_mem=$?
  mem_limited=0
  if [ "$rc_mem" -eq 137 ] || printf '%s' "$merr" | grep -qiE 'memoryerror|out of memory|cannot allocate|cannot allocate memory'; then
    mem_limited=1
  fi
  perr=$($RT run --rm --pids-limit=10 "$IMG" bash -c 'for i in $(seq 1 30); do sleep 5 & done; wait' 2>&1 >/dev/null)
  rc_pids=$?
  pids_denied=0
  if [ "$rc_pids" -ne 0 ] && printf '%s' "$perr" | grep -qiE 'pids|thread|fork|resource temporarily|cannot allocate'; then
    pids_denied=1
  fi
  say "cpu_dev=${cpu_dev}% mem_limited=$mem_limited(rc=$rc_mem) pids_denied=$pids_denied(rc=$rc_pids)"
  emit_kv cpu_dev_pct=$cpu_dev mem_limited=$mem_limited pids_denied=$pids_denied \
          cpu_raw="$cpuraw" mem_rc=$rc_mem pids_rc=$rc_pids
  ;;

density)
  need_img
  list=${ARG:-8,16}
  max=0
  first_err=""
  for n in ${list//,/ }; do
    for i in $(seq 1 "$n"); do
      err=$($RT run -d --rm --name "vd-$i" "$IMG" bash -c 'sleep 40' 2>&1 >/dev/null) \
        || { [ -z "$first_err" ] && first_err=$(printf '%s' "$err" | tail -1); }
    done
    sleep 3
    run=$($RT ps -q --filter 'name=vd-' | wc -l)
    say "阶梯 $n：实际存活 $run"
    [ "$run" -ge "$n" ] && max=$n
    $RT rm -f $($RT ps -aq --filter 'name=vd-' 2>/dev/null) >/dev/null 2>&1
    for i in $(seq 1 "$n"); do $RT rm -f "vd-$i" >/dev/null 2>&1 || true; done
    sleep 1
  done
  # 一个都没起来时，"密度上不去"和"容器根本起不来"是两回事
  [ "$max" -gt 0 ] || fail "任何密度阶梯都未能启动沙箱：${first_err}" requested="$list"
  emit_kv max_density=$max requested="$list" start_error="$first_err"
  ;;

kill)
  need_img
  $RT run -d --name vk "$IMG" bash -c 'sleep 600 & sleep 600' >/dev/null 2>&1
  sleep 2
  pid=$($RT inspect -f '{{.State.Pid}}' vk 2>/dev/null || echo 0)
  if [ "${pid:-0}" -le 1 ]; then
    $RT rm -f vk >/dev/null 2>&1 || true
    fail "沙箱未启动，无法注入 SIGKILL（inspect 未取到 PID）"
  fi
  kill -9 "$pid" 2>/dev/null || true
  sleep 2
  z=$(ps -eo stat= 2>/dev/null | grep -c '^Z' || true)
  zero_zombie=1; [ "${z:-0}" -gt 0 ] && zero_zombie=0
  $RT rm -f vk >/dev/null 2>&1 || true
  sleep 1
  left=$($RT ps -aq --filter 'name=vk' 2>/dev/null | wc -l)
  released=0; [ "$left" -eq 0 ] && released=1
  say "zombie=$z leftover=$left released=$released"
  emit_kv zero_zombie=$zero_zombie zombies=$z released=$released leftover=$left
  ;;

oom)
  need_img
  $RT run -d --name vb "$IMG" bash -c 'sleep 60' >/dev/null 2>&1
  $RT run -d --name vt --memory=96m "$IMG" python3 -c 'a=bytearray(400*1024*1024)' >/dev/null 2>&1
  sleep 8
  ts=$($RT inspect -f '{{.State.Status}}' vt 2>/dev/null || echo missing)
  bs=$($RT inspect -f '{{.State.Status}}' vb 2>/dev/null || echo missing)
  mema=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
  if [ "$bs" != "running" ]; then
    $RT rm -f vt vb >/dev/null 2>&1
    fail "旁路容器未处于 running（实测 $bs），OOM 归因不成立"
  fi
  only_target=0; [ "$ts" != "running" ] && only_target=1
  host_ok=1; [ "${mema:-0}" -lt 512 ] && host_ok=0
  $RT rm -f vt vb >/dev/null 2>&1
  say "target=$ts bystander=$bs host_free=${mema}MiB"
  emit_kv only_target=$only_target target_state="$ts" bystander_state="$bs" host_ok=$host_ok host_avail_mib=$mema
  ;;

restart)
  need_img
  $RT run -d --name vrs "$IMG" bash -c 'sleep 300' >/dev/null 2>&1
  sleep 2
  pre=$($RT inspect -f '{{.State.Status}}' vrs 2>/dev/null || echo missing)
  if [ "$pre" != "running" ]; then
    $RT rm -f vrs >/dev/null 2>&1
    fail "重启前沙箱未处于 running（实测 $pre），无法验证守护重启韧性"
  fi
  svc=""
  # 守护单元跟着运行时走：docker 机器上没有 podman.socket，
  # 按原来的固定列表找会一个都命中不了，这条用例就退化成「仅查询状态」。
  case "$RT" in
    podman) cands="podman.socket podman" ;;
    docker) cands="docker.socket docker" ;;
    *)      cands="" ;;
  esac
  for s in $cands containerd; do
    if systemctl list-unit-files 2>/dev/null | grep -q "^$s"; then svc=$s; break; fi
  done
  if [ -n "$svc" ]; then
    systemctl restart "$svc" >/dev/null 2>&1 || true
    say "已重启 $svc"
  else
    say "未找到可重启的守护单元，仅做状态查询"
  fi
  sleep 2
  st=$($RT inspect -f '{{.State.Status}}' vrs 2>/dev/null || echo missing)
  state_queryable=1; [ -z "$st" ] && state_queryable=0
  no_half_dead=1; [ "$st" = "missing" ] && no_half_dead=0
  $RT rm -f vrs >/dev/null 2>&1
  emit_kv state_queryable=$state_queryable no_half_dead=$no_half_dead state="$st" service="${svc:-none}"
  ;;

throttle)
  need_img
  # 基线：单跑
  $RT run -d --name vtb "$IMG" bash -c 'while :; do :; done' >/dev/null 2>&1
  sleep 6
  base=$($RT stats --no-stream --format '{{.CPUPerc}}' vtb 2>"$WORK/throttle.err" | tr -d '%' || echo "")
  $RT rm -f vtb >/dev/null 2>&1
  case "$base" in ''|*[!0-9.]*) fail "基线容器读不到 CPU 用量：$(tail -1 "$WORK/throttle.err")" ;; esac
  # 受限容器 + 观测者
  $RT run -d --name vta --cpu-quota=20000 --cpu-period=100000 "$IMG" bash -c 'while :; do :; done' >/dev/null 2>&1
  $RT run -d --name vtb2 "$IMG" bash -c 'while :; do :; done' >/dev/null 2>&1
  sleep 8
  cg=$(cgroup_of vta)
  if [ -z "$cg" ] || [ ! -r "$cg/cpu.stat" ]; then
    $RT rm -f vta vtb2 >/dev/null 2>&1
    fail "取不到受限容器的 cgroup cpu.stat，无法读 nr_throttled（cgroup 路径：${cg:-空}）"
  fi
  thr=$(awk '/nr_throttled/{print $2}' "$cg/cpu.stat")
  with=$($RT stats --no-stream --format '{{.CPUPerc}}' vtb2 2>>"$WORK/throttle.err" | tr -d '%' || echo "")
  case "$with" in ''|*[!0-9.]*) $RT rm -f vta vtb2 >/dev/null 2>&1; fail "观测者容器读不到 CPU 用量：$(tail -1 "$WORK/throttle.err")" ;; esac
  fair=$(python3 -c "
try:
    b=float('${base}') or 0.001
    w=float('${with}')
    print(round(min(100.0, w/b*100),2))
except Exception:
    print(0)")
  $RT rm -f vta vtb2 >/dev/null 2>&1
  say "nr_throttled=${thr:-0} 观测者(base ${base}% / with ${with}%) → fair=${fair}%"
  emit_kv throttled=$([ "${thr:-0}" -gt 0 ] && echo 1 || echo 0) nr_throttled=${thr:-0} fair_pct=$fair base_pct="${base:-0}" with_pct="${with:-0}"
  ;;

*)
  fail "未知模式 $MODE（sb_container.sh）"
  ;;
esac
