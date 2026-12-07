#!/usr/bin/env bash
# sb_bench.sh <mode> [args]  计时/基准类：输出 VAL <数字> 供 bench 驱动聚合
source "$(dirname "$0")/_lib.sh"
MODE=${1:-cold}

now_ms(){ date +%s%3N; }

case "$MODE" in

cold|tail)
  need_img
  N=${2:-40}
  step "冷启动 $N 次：每次 $RT run --rm 起一个空沙箱，计时到进程退出"
  bad=0; first_err=""
  for i in $(seq 1 "$N"); do
    t0=$(now_ms)
    if ! err=$($RT run --rm "$IMG" bash -c 'exit 0' 2>&1 >/dev/null); then
      bad=$((bad+1)); [ -z "$first_err" ] && first_err=$(printf '%s' "$err" | tail -1)
    fi
    t1=$(now_ms)
    echo "VAL $(( t1 - t0 ))"
  done
  # 启动耗时只有在沙箱真的起来了才有意义：全部失败时不能拿"很快"当通过
  [ "$bad" -lt "$N" ] || fail "全部 $N 次沙箱启动失败：${first_err}" failed=$bad
  # 注意不要写成 `[ ... ] && say ...`：条件为假时该语句返回 1，
  # 会成为脚本的退出码，被引擎当成"本轮无有效样本"。
  if [ "$bad" -gt 0 ]; then say "其中 $bad 次启动失败：${first_err}"; fi
  say "   完成 $N 次，成功 $((N-bad)) 次"
  ;;

pool)
  need_img
  N=${2:-40}
  step "热池 $N 次：先建常驻沙箱 vpool，反复 start 计时（不含创建）"
  $RT rm -f vpool >/dev/null 2>&1 || true
  if ! perr=$($RT create --name vpool "$IMG" bash -c 'exit 0' 2>&1 >/dev/null); then
    fail "热池沙箱创建失败：$(printf '%s' "$perr" | tail -1)"
  fi
  for i in $(seq 1 "$N"); do
    t0=$(now_ms)
    $RT start -a vpool >/dev/null 2>&1
    t1=$(now_ms)
    echo "VAL $(( t1 - t0 ))"
  done
  $RT rm -f vpool >/dev/null 2>&1 || true
  ;;

cpu-host)
  need_tool sysbench
  T=${2:-$(nproc)}
  step "sysbench cpu 裸机直跑：线程 $T，max-prime=20000，时长 5s"
  # 完整输出先落盘再提取：只留一行 VAL，事后就无法核对 sysbench 的
  # 线程公平性、总事件数这些能判断"这轮是否真的跑满"的信息。
  raw=$(sysbench cpu --cpu-max-prime=20000 --threads="$T" --time=5 run 2>"$WORK/cpu-host.err")
  printf '%s\n' "$raw" > "$WORK/cpu-host.out"
  echo_key 'events per second|total number of events|95th percentile|Threads fairness' "$raw" 5
  out=$(printf '%s\n' "$raw" | awk '/events per second/{print "VAL " $4}')
  [ -n "$out" ] || fail "sysbench cpu 未产出 events/s：$(tail -1 "$WORK/cpu-host.err")"
  echo "$out"
  ;;

cpu-sandbox)
  need_img
  need_img_tool sysbench "宿主机对照 cpu-host 也用 sysbench，镜像需保持一致"
  T=${2:-$(nproc)}
  step "sysbench cpu 沙箱内跑：--cpus=$T，线程 $T，max-prime=20000，时长 5s"
  raw=$($RT run --rm --cpus="$T" "$IMG" sysbench cpu --cpu-max-prime=20000 \
        --threads="$T" --time=5 run 2>"$WORK/cpu-sandbox.err")
  printf '%s\n' "$raw" > "$WORK/cpu-sandbox.out"
  echo_key 'events per second|total number of events|95th percentile|Threads fairness' "$raw" 5
  out=$(printf '%s\n' "$raw" | awk '/events per second/{print "VAL " $4}')
  [ -n "$out" ] || fail "沙箱内 sysbench 未产出 events/s：$(tail -1 "$WORK/cpu-sandbox.err")"
  echo "$out"
  ;;

fio)
  need_img
  DIR=${2:-/var/tmp/sandboxbenchlab-fio}
  RW=${3:-randread}
  SIZE=${4:-256}
  RUNTIME=${5:-5}
  mkdir -p "$DIR" 2>/dev/null || DIR=/var/tmp/sandboxbenchlab-fio
  mkdir -p "$DIR" 2>/dev/null || true
  need_tool fio
  OUT="$PWD/fio.json"
  run_fio(){
    fio --name=t --filename="$DIR/fio.dat" --size="${SIZE}M" --bs=4k --iodepth=32 \
        --ioengine="$1" --direct=1 --rw="$RW" --runtime="$RUNTIME" --time_based \
        --output-format=json --output="$OUT" >/dev/null 2>&1
    python3 -c "import json;print(json.load(open('$OUT'))['jobs'][0]['error'])" 2>/dev/null || echo 1
  }
  engine=io_uring
  err=$(run_fio io_uring)
  if [ "$err" != "0" ]; then
    engine=libaio
    err=$(run_fio libaio)
  fi
  if [ "$err" != "0" ]; then
    fail "fio 执行失败（engine=$engine errno=$err；io_uring 不可用时已回退 libaio）" \
         fio_engine="$engine" fio_errno="$err"
  fi
  step "fio $RW 4k iodepth=32 direct=1，文件 ${SIZE}M，运行 ${RUNTIME}s，engine=$engine"
  say "$(python3 - "$OUT" <<'PY2'
import json, sys
try:
    j = json.load(open(sys.argv[1]))["jobs"][0]
    k = "read" if j["read"]["iops"] > 0 else "write"
    r = j[k]
    p99 = r.get("clat_ns", {}).get("percentile", {}).get("99.000000", 0) / 1e6
    print("   %s iops=%.1f  bw=%.1f MiB/s  p99=%.2f ms" % (k, r["iops"], r["bw"] / 1024.0, p99))
except Exception:
    print("   (fio 输出里没有聚合字段)")
PY2
)"
  ENGINE_USED="$engine" python3 - "$OUT" <<'PY'
import json, os, sys
d = json.load(open(sys.argv[1]))
j = d["jobs"][0]
key = "read" if j["read"]["iops"] > 0 else "write"
print("VAL %s" % j[key]["iops"])
print("engine=%s iops=%.1f" % (os.environ.get("ENGINE_USED", ""), j[key]["iops"]))
PY
  ;;

membw)
  # 内存带宽必须让工作集远超 LLC，否则测到的是缓存命中率。
  # 旧实现用 sysbench memory --oper=read 反复读同一块 8G 缓冲，预取 + L3
  # 会把数字抬到 383 GiB/s（16 核 VM 物理上不可能）。改为 STREAM 口径 triad。
  T=${2:-$(nproc)}
  step "内存带宽：STREAM triad 口径（工作集须远超 LLC，不能用缓存命中冒充带宽）"
  src="$PLATFORM_DIR/tools/membw_triad.c"
  bin="$WORK/membw_triad"
  elems=${MEMBW_ELEMS:-64000000}
  method=""; vals=""; detail=""
  if [ -r "$src" ] && command -v gcc >/dev/null 2>&1; then
    if gcc -O3 -fopenmp -o "$bin" "$src" 2>"$WORK/gcc.err"; then
      method="triad"
      for i in 1 2 3 4 5; do
        out=$("$bin" "$elems" 1 "$T" 2>>"$WORK/triad.$i.err")
        printf '%s\n' "$out" > "$WORK/triad.$i.out"
        v=$(printf '%s\n' "$out" | awk '/^VAL /{print $2; exit}')
        case "$v" in ''|*[!0-9.]*) : ;; *) vals="$vals $v" ;; esac
        [ "$i" = "1" ] && detail=$(printf '%s\n' "$out" \
          | grep -E '^(copy|scale|add|triad) ' | tr -s ' ' | tr '\n' ';')
      done
      say "triad 工作集 $(python3 -c "print(round($elems*24/1048576,1))") MiB，线程 $T"
    else
      say "triad 编译失败，降级 sysbench：$(tail -1 "$WORK/gcc.err")"
      method=""
    fi
  fi
  if [ -z "$vals" ]; then
    # 降级路径：sysbench memory 测的是缓存命中，只能横向自比，不能当带宽用。
    method="sysbench-cache"
    need_tool sysbench
    for i in 1 2 3 4 5; do
      line=$(sysbench memory --threads="$T" --memory-block-size=1M --memory-total-size=8G \
             --memory-oper=read run 2>"$WORK/membw.$i.err" | awk '/transferred/{print; exit}')
      printf '%s\n' "$line" > "$WORK/membw.$i.out"
      v=$(printf '%s' "$line" | awk -F'[()]' '/transferred/{split($2,a," ");print a[1]}')
      case "$v" in ''|*[!0-9.]*) : ;; *) vals="$vals $v" ;; esac
    done
  fi
  [ -n "$vals" ] || fail "内存带宽未产出数值（method=${method:-none}）" samples=0
  python3 - "$vals" "$method" "$T" "$elems" "$detail" <<'PY'
import json, statistics, sys
vals = [float(x) for x in (sys.argv[1] or "").split()]
method, threads, elems, detail = sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
m = statistics.median(vals)
cv = (statistics.stdev(vals) / m * 100.0) if len(vals) > 1 and m else 0.0
ws = round(float(elems) * 24 / 1048576, 1) if method == "triad" else None
print("##METRICS##" + json.dumps({
    "miB_per_sec": round(m, 1), "cv": round(cv, 3), "samples": len(vals),
    "method": method, "threads": int(threads) if threads.isdigit() else threads,
    "working_set_mib": ws, "kernel_detail": detail,
}, ensure_ascii=False))
PY
  ;;

replay)
  C=${2:-16}
  S=${3:-20}
  step "并发回放：$C 个并发，持续 ${S}s（模拟多租户并发压力）"
  # 完整输出落盘，只把最后一行（汇总）当 VAL；回放器的逐窗口数据要能回看
  raw=$(python3 "$REPLAY" --workers "$C" --seconds "$S" 2>"$WORK/replay.err")
  printf '%s\n' "$raw" > "$WORK/replay.out"
  echo_key '.' "$(printf '%s\n' "$raw" | tail -n 4)" 4
  out=$(printf '%s\n' "$raw" | tail -1)
  [ -n "$out" ] || fail "回放器无输出：$(tail -1 "$WORK/replay.err")"
  echo "$out"
  ;;

*)
  fail "未知模式 $MODE（sb_bench.sh）"
  ;;
esac
