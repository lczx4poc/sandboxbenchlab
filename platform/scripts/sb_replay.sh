#!/usr/bin/env bash
# sb_replay.sh <mode> [arg]  C09 密度保持率 / D01 混部 / E06 写入确认
source "$(dirname "$0")/_lib.sh"
MODE=${1:-density}
ARG=${2:-}

peak_temp(){
  local p=""
  for f in /sys/class/thermal/thermal_zone*/temp; do
    [ -r "$f" ] || continue
    v=$(($(cat "$f" 2>/dev/null || echo 0)/1000))
    if [ -z "$p" ] || [ "$v" -gt "$p" ]; then p=$v; fi
  done
  echo "${p:-}"
}

case "$MODE" in

density)
  step "密度档位：不同并发下实际吞吐与保持率"
  need_img
  list=${ARG:-1,8,16}
  base=0
  for n in ${list//,/ }; do
    for i in $(seq 1 "$n"); do
      $RT run -d --rm --name "vdn-$i" "$IMG" bash -c 'sleep 60' >/dev/null 2>&1
    done
    sleep 3
    out=$($RT run --rm -v "$REPLAY:/replay.py:ro,z" --cpus=2 "$IMG" python3 /replay.py --workers 4 --seconds 10 2>"$WORK/replay-density.err" | tail -1)
    tps=$(echo "$out" | awk '{print $2}')
    case "$tps" in ''|*[!0-9.]*)
      for i in $(seq 1 "$n"); do $RT rm -f "vdn-$i" >/dev/null 2>&1; done
      fail "密度 ${n} 下回放器未产出吞吐（原始输出：${out:-空}）：$(tail -1 "$WORK/replay-density.err")"
      ;;
    esac
    if [ "$n" = "1" ]; then base=$tps; fi
    keep=$(python3 -c "
try:
    b=float('${base:-0}') or 1.0
    print(round(float('${tps:-0}')/b*100,2))
except Exception:
    print(0)")
    say "密度 $n：${tps} 任务/s，保持率 ${keep}%"
    eval "keep_${n}_pct=$keep"
    eval "tps_${n}=$tps"
    for i in $(seq 1 "$n"); do $RT rm -f "vdn-$i" >/dev/null 2>&1; done
    sleep 2
  done
  kvs=""
  prev=""
  mono=1
  sane=1
  maxk=0
  mono_note=""
  for n in ${list//,/ }; do
    eval "kp=\${keep_${n}_pct:-0}"
    eval "tp=\${tps_${n}:-0}"
    kvs="$kvs keep_${n}_pct=$kp tps_${n}=$tp"
    # 合理性：保持率必须在 0–105% 之间。超过 105% 不是"密度越高越快"，
    # 而是基线取值或对照边界有问题（基线偏低 / 该档测到了别的机器状态）。
    over=$(python3 -c "print(1 if float('$kp') > 105 or float('$kp') < 0 else 0)" 2>/dev/null || echo 0)
    if [ "$over" = "1" ]; then
      sane=0
      mono_note="${mono_note}${n}档保持率${kp}%超出0-105%;"
    fi
    gt=$(python3 -c "print(1 if float('$kp') > float('$maxk') else 0)" 2>/dev/null || echo 0)
    if [ "$gt" = "1" ]; then maxk=$kp; fi
    # 单调性：密度升高时保持率不应显著回升。回升超过 5 个百分点不是"性能变好"，
    # 而是该档测量有噪声（通常是容器数少、单轮抖动大）。记下来给判据层用。
    if [ -n "$prev" ]; then
      up=$(python3 -c "print(1 if float('$kp') - float('$prev') > 5 else 0)" 2>/dev/null || echo 0)
      if [ "$up" = "1" ]; then
        mono=0
        mono_note="${mono_note}${n}档较前档回升;"
      fi
    fi
    prev=$kp
  done
  [ -n "$mono_note" ] && say "保持率异常：$mono_note"
  emit_kv $kvs keep_mono_ok=$mono keep_sane_ok=$sane keep_max_pct=$maxk
  ;;

mixed)
  step "混合负载：计算与 IO 叠加时的吞吐与排队"
  need_img
  D=${ARG:-300}
  # SOAK_BASE_S：此前会话已累计的时长（平台在新建 Run 时注入）
  # SOAK_REQUIRED_S：本次判据要求的时长，原样回传给判定层
  BASE=${SOAK_BASE_S:-0}
  REQ=${SOAK_REQUIRED_S:-0}
  CK="$WORK/checkpoint.json"
  names="vm-a vm-b vm-c vm-d"
  for n in $names; do $RT rm -f "$n" >/dev/null 2>&1; done

  # 40/30/20/10 配比：纯计算 / 回放 3 并发 / sqlite 闭环 / 压缩
  # vm-c 的结果写回宿主目录，不靠 podman logs——容器带 --rm，退出即销毁，日志一起没
  start_fail=0
  rm -f "$WORK/confirm.out"
  $RT run -d --rm --name vm-a "$IMG" bash -c "while :; do :; done" >/dev/null 2>&1 || start_fail=$((start_fail+1))
  $RT run -d --rm --name vm-b -v "$REPLAY:/replay.py:ro,z" "$IMG" python3 /replay.py --workers 3 --seconds $D >/dev/null 2>&1 || start_fail=$((start_fail+1))
  $RT run -d --rm --name vm-c -v "$PLATFORM_DIR/tools/confirm.py:/c.py:ro,z" -v "$WORK:/out:z" "$IMG" \
    bash -c "python3 /c.py /tmp/c.db $((D*20)) > /out/confirm.out 2>&1" >/dev/null 2>&1 || start_fail=$((start_fail+1))
  $RT run -d --rm --name vm-d "$IMG" bash -c "end=\$((\$(date +%s)+$D)); while [ \$(date +%s) -lt \$end ]; do dd if=/dev/zero bs=1M count=64 2>/dev/null | gzip -1 >/dev/null 2>&1; done" >/dev/null 2>&1 || start_fail=$((start_fail+1))

  if [ "$start_fail" -gt 0 ]; then
    for n in $names; do $RT rm -f "$n" >/dev/null 2>&1; done
    fail "混部启动失败 ${start_fail}/4 个负载容器" fatal="混部启动失败 ${start_fail}/4"
  fi

  # 只有「该跑满却提前没了」才算错误。vm-c 是批处理，写完就退出属正常，不监控。
  monitor="vm-a vm-b vm-d"
  : > "$WORK/early.txt"
  t0=$(date +%s)
  peak=""
  while :; do
    el=$(( $(date +%s) - t0 ))
    [ "$el" -ge "$D" ] && break
    for n in $monitor; do
      st=$($RT inspect -f '{{.State.Status}}' "$n" 2>/dev/null || echo missing)
      if [ "$st" != "running" ] && ! grep -qx "$n" "$WORK/early.txt" 2>/dev/null; then
        echo "$n" >> "$WORK/early.txt"
        say "负载 $n 提前退出（状态 $st，已运行 ${el}s）"
      fi
    done
    t=$(peak_temp)
    if [ -n "$t" ] && { [ -z "$peak" ] || [ "$t" -gt "$peak" ]; }; then peak=$t; fi
    # 断点只累计时长，不续跑 Run：中断后新建 Run 会从这里接着算总时长
    printf '{"elapsed_s": %d, "peak_temp_c": %s, "updated": "%s"}\n' \
      "$((BASE + el))" "${peak:-0}" "$(date -Is)" > "$CK" 2>/dev/null || true
    sleep 15
  done
  secs=$(( $(date +%s) - t0 ))
  t=$(peak_temp)
  if [ -n "$t" ] && { [ -z "$peak" ] || [ "$t" -gt "$peak" ]; }; then peak=$t; fi

  early=$(cat "$WORK/early.txt" 2>/dev/null | wc -l | tr -d ' ')
  alive=0
  for n in $names; do
    st=$($RT inspect -f '{{.State.Status}}' "$n" 2>/dev/null || echo missing)
    [ "$st" = "running" ] && alive=$((alive+1))
  done

  # 闭环正确性取 vm-c 的真实结果；取不到就留空，不拿 100 冒充
  rec_ok=0; rec_exp=0
  cl=$(grep '##METRICS##' "$WORK/confirm.out" 2>/dev/null | tail -1 || true)
  if [ -n "$cl" ]; then
    vals=$(printf '%s' "$cl" | sed 's/^##METRICS##//' | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    print(int(d.get("confirmed") or 0), int(d.get("expected") or 0))
except Exception:
    print(0, 0)' 2>/dev/null || echo "0 0")
    set -- $vals
    rec_ok=$1; rec_exp=$2
  fi

  for n in $names; do $RT rm -f "$n" >/dev/null 2>&1; done
  mem=$(awk '/MemAvailable/{print int($2/1048576)}' /proc/meminfo)
  total_el=$((BASE + secs))
  cpct=""
  if [ "$rec_exp" -gt 0 ]; then
    cpct=$(python3 -c "print(round($rec_ok*100.0/$rec_exp,2))")
  fi

  printf '{"elapsed_s": %d, "peak_temp_c": %s, "done": true, "updated": "%s"}\n' \
    "$total_el" "${peak:-0}" "$(date -Is)" > "$CK" 2>/dev/null || true
  say "本次 ${secs}s（累计 ${total_el}s / 要求 ${REQ:-未声明}s），存活 $alive/4，提前退出 $early，闭环 ${rec_ok}/${rec_exp}，峰值温区 ${peak:-NA}°C"
  emit_kv duration_s="$secs" elapsed_s="$total_el" required_s="$REQ" \
          records_ok="$rec_ok" records_expected="$rec_exp" \
          errors="$((start_fail+early))" alive="$alive" early_exit="$early" \
          mem_avail_mib="$mem" peak_temp_c="${peak:-0}" workloads=4 \
          ${cpct:+correct_pct=$cpct}
  ;;

confirm)
  step "稳定性确认：长时回放的存活与闭环情况"
  need_img
  N=${ARG:-2000}
  $RT volume create vdb >/dev/null 2>&1 || true
  out=$($RT run --rm -v vdb:/data -v "$PLATFORM_DIR/tools/confirm.py:/c.py:ro,z" "$IMG" python3 /c.py /data/c.db "$N" 2>&1 | grep '##METRICS##' | tail -1)
  $RT volume rm -f vdb >/dev/null 2>&1 || true
  if [ -z "$out" ]; then
    fail "写入确认脚本未产出结果（容器内 python3 /c.py 无 ##METRICS## 行）" lost=-1
  fi
  payload=$(printf '%s' "$out" | sed 's/^##METRICS##//')
  emit "$payload"
  ;;

*)
  fail "未知模式 $MODE（sb_replay.sh）"
  ;;
esac
