#!/usr/bin/env bash
# sb_db.sh — 数据库类用例（PostgreSQL / Redis）
#
# 设计要点：
#   1. 只回答「同一个库，跑在沙箱里比裸机慢多少」，不冒充整机容量。
#      绝对 TPS 随机器而变，损耗比才是可迁移的数字。
#   2. 宿主与沙箱用同一版本二进制、同一份数据规模、同一组参数，
#      两个实例各自独立端口，互不干扰。
#   3. 幂等：initdb / pgbench -i 只在缺失时执行，重复跑不会重建数据。
#   4. 沙箱不做 CPU 配额压缩（给满宿主核数），否则保持率里会混进
#      「配额不够」而不是「容器化开销」——这一点在用例说明里写死。
#
# 用法：
#   sb_db.sh pg-host    <seconds> <clients> <scale>   裸机实例
#   sb_db.sh pg-sbx     <seconds> <clients> <scale>   沙箱实例
#   sb_db.sh pg-openloop <seconds> <clients> <scale>  三档开放到达
#   sb_db.sh redis-host  <seconds> <clients>
#   sb_db.sh redis-sbx   <seconds> <clients>
#   sb_db.sh status

set -uo pipefail
source "$(dirname "$0")/_lib.sh"

MODE=${1:-status}
A2=${2:-}; A3=${3:-}; A4=${4:-}

# pgbench / psql 的库名取 $PGDATABASE，缺省是系统用户名（root）。
# 裸机实例里只有 initdb 建的 postgres 库，不指定就会
# FATAL: database "root" does not exist —— 与沙箱能力无关，纯口径问题。
export PGDATABASE=${PGDATABASE:-postgres}

DB_IMG=${DB_IMAGE:-localhost/sandboxbenchlab-sbx/db:1}
HOST_PORT=${PG_HOST_PORT:-5501}
SBX_PORT=${PG_SBX_PORT:-5502}
SBX_NAME=${PG_SBX_NAME:-sandboxbenchlab-pg-sbx}
HOST_DATA=${PG_HOST_DATA:-/srv/pgdata-host}
SBX_DATA=${PG_SBX_DATA:-/srv/pgdata-sbx}
SBX_CPUS=${PG_SBX_CPUS:-$(nproc)}
SBX_MEM=${PG_SBX_MEM:-8g}
SHARED_BUF=${PG_SHARED_BUFFERS:-2GB}
HOST_UNIT=${PG_HOST_UNIT:-sandboxbenchlab-pg-host}
PG_UID=26

RH_PORT=${REDIS_HOST_PORT:-6380}
RS_PORT=${REDIS_SBX_PORT:-6381}
RSBX_NAME=${REDIS_SBX_NAME:-sandboxbenchlab-redis-sbx}

T=10; C=16; S=10
# ro = 只读（select-only），rw = 读写（TPC-B，每事务 fsync WAL）
# 只读口径稳定、可重复，反映 CPU/内存/容器开销；读写受存储 fsync 支配，
# 波动大，单列参考。原报告也是分开报的（只读 333,611 / 读写 47,450 TPS）。
QB_MODE=${PG_MODE:-ro}
case "$QB_MODE" in
  ro) QUERY_BENCH="-S" ;;
  rw) QUERY_BENCH="" ;;
  *)  QUERY_BENCH="-S" ;;
esac

# ---------------------------------------------------------------- 工具
hba_ok(){ grep -q '^host all all all trust' "$1/pg_hba.conf" 2>/dev/null; }
add_hba(){ hba_ok "$1" || echo 'host all all all trust' >> "$1/pg_hba.conf"; }

wait_pg(){
  local port=$1 i
  for i in $(seq 1 60); do
    pg_isready -h 127.0.0.1 -p "$port" -q 2>/dev/null && return 0
    sleep 1
  done
  return 1
}

# ---------------------------------------------------------------- 宿主实例
ensure_host(){
  need_tool initdb; need_tool pg_ctl; need_tool pgbench
  id postgres >/dev/null 2>&1 || fail "宿主无 postgres 用户（未安装 postgresql-server）"
  mkdir -p "$HOST_DATA" || fail "无法创建 $HOST_DATA"
  chown postgres:postgres "$HOST_DATA" 2>/dev/null \
    || fail "无法将 $HOST_DATA 归属 postgres（SElinux 或只读挂载？）"

  if [ ! -f "$HOST_DATA/PG_VERSION" ]; then
    say "初始化裸机实例 $HOST_DATA"
    su postgres -c "$(command -v initdb) -D $HOST_DATA -U postgres --auth=trust --no-locale" \
      >"$WORK/initdb-host.log" 2>&1 \
      || fail "裸机 initdb 失败：$(tail -2 "$WORK/initdb-host.log" | tr '\n' ' ')"
  fi
  add_hba "$HOST_DATA"

  if ! pg_isready -h 127.0.0.1 -p "$HOST_PORT" -q 2>/dev/null; then
    start_pg_host
  fi
  wait_pg "$HOST_PORT" \
    || fail "裸机 PG 未就绪（:${HOST_PORT}）：$(tail -3 "$HOST_DATA/server.log" 2>/dev/null | tr '\n' ' ')"
}

# 裸机侧必须和沙箱有等价的资源边界，否则测的不是「容器化开销」，
# 而是「session scope 与容器 cgroup 的差别」——实测这一项能把结论方向
# 反过来（同为只读 SF10：session scope 277.9k，容器 306.4k，保持率 110%）。
# 放进等价 cgroup 后是 282.9k vs 274.7k，97.1%，这才说得通。
start_pg_host(){
  local quota=$(( SBX_CPUS * 100 )) mem_sd
  mem_sd=$(printf '%s' "$SBX_MEM" | tr 'a-z' 'A-Z')
  if command -v systemd-run >/dev/null 2>&1 && [ -d /run/systemd/system ] \
     && id postgres >/dev/null 2>&1; then
    systemctl stop "$HOST_UNIT.service" >/dev/null 2>&1 || true
    systemctl reset-failed "$HOST_UNIT.service" >/dev/null 2>&1 || true
    say "启动裸机 PG :$HOST_PORT（systemd scope，${SBX_CPUS} 核 / ${SBX_MEM}）"
    systemd-run --unit="$HOST_UNIT" --uid=postgres \
      -p "MemoryMax=$mem_sd" -p "CPUQuota=${quota}%" -- \
      "$(command -v postgres)" -D "$HOST_DATA" -p "$HOST_PORT" \
      -c listen_addresses=127.0.0.1 -c shared_buffers="$SHARED_BUF" \
      -c max_connections=200 -c autovacuum=off \
      -c unix_socket_directories="$HOST_DATA" \
      >"$WORK/pgstart-host.log" 2>&1 \
      || fail "systemd-run 启动裸机 PG 失败：$(tail -2 "$WORK/pgstart-host.log" | tr '\n' ' ')"
    echo "cgroup=systemd:$HOST_UNIT" >"$WORK/host-cgroup.txt"
    return 0
  fi
  say "启动裸机 PG :$HOST_PORT（pg_ctl，无 systemd 时无 cgroup 等价）"
  # unix_socket_directories 必须显式指定：发行版默认落在 /var/run/postgresql，
  # 而 Ubuntu 上该目录对 postgres 用户不可写，postgres 会以
  # "could not create lock file ... Permission denied" 直接退出。
  # 指到数据目录本身（属主就是 postgres）在 RHEL / Debian 上都成立。
  su postgres -c "$(command -v pg_ctl) -D $HOST_DATA -o '-p $HOST_PORT -c listen_addresses=127.0.0.1 -c shared_buffers=$SHARED_BUF -c max_connections=200 -c autovacuum=off -c unix_socket_directories=$HOST_DATA' -l $HOST_DATA/server.log -w -t 60 start" \
    >"$WORK/pgstart-host.log" 2>&1
  echo "cgroup=none" >"$WORK/host-cgroup.txt"
}

# ---------------------------------------------------------------- 沙箱实例
ensure_sbx(){
  need_rt
  img_exists "$DB_IMG" \
    || fail "缺少数据库镜像 $DB_IMG（部署脚本 install.sh 会自动构建；也可用 DB_IMAGE 指定）" img_missing=1

  mkdir -p "$SBX_DATA" && chown "$PG_UID:$PG_UID" "$SBX_DATA" 2>/dev/null || true

  if [ ! -f "$SBX_DATA/PG_VERSION" ]; then
    say "初始化沙箱实例 $SBX_DATA"
    $RT run --rm -v "$SBX_DATA":/var/lib/pgsql/data:z --user "$PG_UID:$PG_UID" "$DB_IMG" \
      initdb -D /var/lib/pgsql/data -U postgres --auth=trust --no-locale \
      >"$WORK/initdb-sbx.log" 2>&1 \
      || fail "沙箱 initdb 失败：$(tail -2 "$WORK/initdb-sbx.log" | tr '\n' ' ')"
  fi
  add_hba "$SBX_DATA"
  chown "$PG_UID:$PG_UID" "$SBX_DATA/pg_hba.conf" 2>/dev/null || true

  if ! pg_isready -h 127.0.0.1 -p "$SBX_PORT" -q 2>/dev/null; then
    # 容器已存在时优先 restart，避免停过一次就重建（数据在 volume 里，但重建慢）
    if $RT container exists "$SBX_NAME" >/dev/null 2>&1; then
      $RT start "$SBX_NAME" >/dev/null 2>&1 || $RT rm -f "$SBX_NAME" >/dev/null 2>&1
    fi
    if ! $RT container exists "$SBX_NAME" >/dev/null 2>&1; then
      say "启动沙箱 PG :$SBX_PORT（${SBX_CPUS} 核 / $SBX_MEM）"
      $RT run -d --name "$SBX_NAME" --memory "$SBX_MEM" --cpus "$SBX_CPUS" \
        -v "$SBX_DATA":/var/lib/pgsql/data:z --user "$PG_UID:$PG_UID" \
        -p 127.0.0.1:"$SBX_PORT":5432 "$DB_IMG" \
        postgres -D /var/lib/pgsql/data -p 5432 -c shared_buffers="$SHARED_BUF" \
        -c max_connections=200 -c autovacuum=off -c "listen_addresses=*" \
        -c unix_socket_directories=/var/lib/pgsql/data \
        >"$WORK/pgstart-sbx.log" 2>&1 \
        || fail "沙箱容器启动失败：$(tail -3 "$WORK/pgstart-sbx.log" | tr '\n' ' ')"
    fi
  fi
  wait_pg "$SBX_PORT" \
    || fail "沙箱 PG 未就绪（:${SBX_PORT}）：$($RT logs "$SBX_NAME" 2>&1 | tail -3 | tr '\n' ' ')"
}

stop_pg_host(){
  systemctl stop "$HOST_UNIT.service" >/dev/null 2>&1 || true
  systemctl reset-failed "$HOST_UNIT.service" >/dev/null 2>&1 || true
  if pg_isready -h 127.0.0.1 -p "$HOST_PORT" -q 2>/dev/null; then
    su postgres -c "$(command -v pg_ctl) -D $HOST_DATA -m fast -w -t 30 stop" >/dev/null 2>&1 || true
  fi
  local i
  for i in $(seq 1 30); do
    pg_isready -h 127.0.0.1 -p "$HOST_PORT" -q 2>/dev/null || return 0
    sleep 0.5
  done
}

stop_pg_sbx(){ [ -n "$RT" ] || return 0; $RT stop -t 20 "$SBX_NAME" >/dev/null 2>&1 || true; }

# G11 门禁要求「无遗留沙箱」，而 podman ps -aq 会把 exited 的也算进去，
# 所以只 stop 不够，必须删容器。数据在宿主目录里，重建容器只要两三秒。
cleanup_sbx(){
  [ -n "$RT" ] || return 0
  $RT rm -f "$SBX_NAME" "$RSBX_NAME" >/dev/null 2>&1 || true
}

# ---------------------------------------------------------------- 数据
# 幂等：标记文件按 scale 命名。scale 变了才重建，避免每轮 pgbench -i。
prep_data(){
  local port=$1 scale=$2 dir=$3 owner=$4
  local mark="$dir/.sandboxbenchlab-scale-${scale}"
  [ -f "$mark" ] && { say "数据已就绪 SF${scale}（:${port}），跳过初始化"; return 0; }
  say "准备 SF${scale} 数据（:${port}），首次约 10 秒到 2 分钟"
  pgbench -h 127.0.0.1 -p "$port" -U postgres -i -s "$scale" \
    >"$WORK/pgbench-init-$port.log" 2>&1 \
    || fail "pgbench -i -s $scale 失败（:${port}）：$(tail -2 "$WORK/pgbench-init-$port.log" | tr '\n' ' ')"
  rm -f "$dir"/.sandboxbenchlab-scale-* 2>/dev/null || true
  touch "$mark" 2>/dev/null && chown "$owner" "$mark" 2>/dev/null || true
}

parse_tps(){ awk '/^tps = /{v=$3} END{if(v)print v}' "$1"; }
parse_lat(){ awk -F'= ' '/latency average/{print $2; exit}' "$1" | awk '{print $1}'; }

# measure <port> <label> → 写 $WORK/pgb-<label>.out，回填 TPS/LAT
TPS=""; LAT=""
measure(){
  local port=$1 label=$2 jobs=$(( C / 2 ))
  [ "$jobs" -lt 1 ] && jobs=1
  pgbench -h 127.0.0.1 -p "$port" -U postgres $QUERY_BENCH -c "$C" -j "$jobs" -T "$T" \
    >"$WORK/pgb-$label.out" 2>"$WORK/pgb-$label.err"
  TPS=$(parse_tps "$WORK/pgb-$label.out")
  LAT=$(parse_lat "$WORK/pgb-$label.out")
  [ -n "$TPS" ] || fail "pgbench 无 TPS 输出（$label，:${port}）：$(tail -2 "$WORK/pgb-$label.err" | tr '\n' ' ')"
}

# ---------------------------------------------------------------- Redis
ensure_redis_host(){
  need_tool redis-server; need_tool redis-benchmark; need_tool redis-cli
  if ! redis-cli -h 127.0.0.1 -p "$RH_PORT" ping 2>/dev/null | grep -q PONG; then
    say "启动裸机 Redis :$RH_PORT"
    redis-server --port "$RH_PORT" --save '' --appendonly no --daemonize yes \
      --dir /tmp --maxmemory 4gb --maxmemory-policy noeviction \
      >"$WORK/redis-host.log" 2>&1 || fail "裸机 Redis 启动失败：$(tail -2 "$WORK/redis-host.log" | tr '\n' ' ')"
    local i
    for i in $(seq 1 20); do
      redis-cli -h 127.0.0.1 -p "$RH_PORT" ping 2>/dev/null | grep -q PONG && return 0
      sleep 0.5
    done
    fail "裸机 Redis 未就绪（:${RH_PORT}）"
  fi
}

ensure_redis_sbx(){
  need_rt
  img_exists "$DB_IMG" \
    || fail "缺少数据库镜像 $DB_IMG（部署脚本 install.sh 会自动构建）" img_missing=1
  if ! redis-cli -h 127.0.0.1 -p "$RS_PORT" ping 2>/dev/null | grep -q PONG; then
    $RT rm -f "$RSBX_NAME" >/dev/null 2>&1 || true
    say "启动沙箱 Redis :$RS_PORT"
    $RT run -d --name "$RSBX_NAME" --cpus "$SBX_CPUS" --memory "$SBX_MEM" \
      -p 127.0.0.1:"$RS_PORT":6379 "$DB_IMG" \
      redis-server --port 6379 --save '' --appendonly no --maxmemory 4gb \
      --bind 0.0.0.0 --protected-mode no \
      >"$WORK/redis-sbx.log" 2>&1 \
      || fail "沙箱 Redis 容器启动失败：$(tail -3 "$WORK/redis-sbx.log" | tr '\n' ' ')"
    local i
    for i in $(seq 1 40); do
      redis-cli -h 127.0.0.1 -p "$RS_PORT" ping 2>/dev/null | grep -q PONG && return 0
      sleep 0.5
    done
    fail "沙箱 Redis 未就绪（:${RS_PORT}）：$($RT logs "$RSBX_NAME" 2>&1 | tail -2 | tr '\n' ' ')"
  fi
}

# redis-benchmark 单 GET 口径：只测读，不混写，避免 SET 的 AOF/RDB 干扰
RPS=""
bench_redis(){
  local port=$1 label=$2 n=200000
  local out="$WORK/rb-$label.out"
  redis-benchmark -h 127.0.0.1 -p "$port" -c "$C" -n "$n" -t get -q >"$out" 2>&1
  RPS=$(sed -n 's/.*: \([0-9.]*\) requests per second.*/\1/p' "$out" | head -1)
  [ -n "$RPS" ] || fail "redis-benchmark 无吞吐输出（$label，:${port}）：$(tail -2 "$out" | tr '\n' ' ')"
}

# ---------------------------------------------------------------- 统计
median_of(){ printf '%s\n' $1 | sort -n | awk '{a[NR]=$1} END{if(NR==0)exit; print (NR%2)?a[(NR+1)/2]:(a[NR/2]+a[NR/2+1])/2}'; }
cv_of(){ printf '%s\n' $1 | awk '{s+=$1; ss+=$1*$1; n++} END{if(n>1){m=s/n; v=ss/n-m*m; if(v<0)v=0; printf "%.2f", sqrt(v)/m*100} else print "0"}'; }

# run_seg <port> <label> <n> — 预热 1 轮后连跑 n 轮，结果追加到 seg-<label>.txt
run_seg(){
  local port=$1 label=$2 n=$3 jobs=$(( C / 2 )) i v
  [ "$jobs" -lt 1 ] && jobs=1
  pgbench -h 127.0.0.1 -p "$port" -U postgres $QUERY_BENCH -c "$C" -j "$jobs" -T "$T" >/dev/null 2>&1
  for i in $(seq 1 "$n"); do
    pgbench -h 127.0.0.1 -p "$port" -U postgres $QUERY_BENCH -c "$C" -j "$jobs" -T "$T" \
      >"$WORK/pgb-$label-$i.out" 2>&1
    v=$(parse_tps "$WORK/pgb-$label-$i.out")
    [ -n "$v" ] || fail "${label} 第 ${i} 轮无 TPS：$(tail -2 "$WORK/pgb-$label-$i.out" | tr '\n' ' ')"
    printf '%s\n' "$v" >>"$WORK/seg-$label.txt"
    say "  ${label} 第 ${i} 轮 ${v} tps"
  done
}

# ---------------------------------------------------------------- 主流程
case "$MODE" in

# 沙箱 vs 裸机：ABBA 交叉，同一时刻只有一边在跑。
# 为什么不能「裸机跑完再跑沙箱」：先跑的一边拿冷缓存、后跑的热缓存，
# 单向顺序实测给出 105.57% 的保持率——沙箱"更快"其实是顺序偏差。
# ABBA 让时间漂移对两边对称：H1 S1 S2 H2，host 与 sbx 的时间中心相同。
pg-compare)
  T=${A2:-5}; C=${A3:-16}; S=${A4:-10}; R=${A5:-3}
  trap cleanup_sbx EXIT
  rm -f "$WORK"/seg-*.txt

  stop_pg_sbx; stop_pg_host

  say "① 裸机 A（沙箱已停）"
  ensure_host
  prep_data "$HOST_PORT" "$S" "$HOST_DATA" postgres:postgres
  run_seg "$HOST_PORT" hostA "$R"
  stop_pg_host

  say "② 沙箱 A（裸机已停）"
  ensure_sbx
  prep_data "$SBX_PORT" "$S" "$SBX_DATA" "$PG_UID:$PG_UID"
  run_seg "$SBX_PORT" sbxA "$R"

  say "③ 沙箱 B（同条件续跑，与裸机 A/B 对称）"
  run_seg "$SBX_PORT" sbxB "$R"
  stop_pg_sbx

  say "④ 裸机 B（沙箱已停）"
  ensure_host
  run_seg "$HOST_PORT" hostB "$R"
  stop_pg_host

  HV=$(cat "$WORK"/seg-hostA.txt "$WORK"/seg-hostB.txt 2>/dev/null)
  SV=$(cat "$WORK"/seg-sbxA.txt "$WORK"/seg-sbxB.txt 2>/dev/null)
  [ -n "$HV" ] && [ -n "$SV" ] || fail "交叉测量未产出完整样本"

  HM=$(median_of "$HV"); SM=$(median_of "$SV")
  HC=$(cv_of "$HV"); SC=$(cv_of "$SV")
  RET=$(awk -v a="$SM" -v b="$HM" 'BEGIN{if(b>0)printf "%.2f", a/b*100; else print 0}')
  HLAT=$(parse_lat "$WORK/pgb-hostB-$R.out"); SLAT=$(parse_lat "$WORK/pgb-sbxB-$R.out")

  say "裸机中位 ${HM} tps（CV ${HC}%）· 沙箱中位 ${SM} tps（CV ${SC}%）· 保持率 ${RET}%"
  echo "VAL $SM"
  emit_kv tps_host="$HM" tps_sbx="$SM" retention_pct="$RET" \
          cv_host_pct="$HC" cv_sbx_pct="$SC" \
          lat_host_ms="$HLAT" lat_sbx_ms="$SLAT" query="$QB_MODE" \
          seg_rounds="$R" segments=4 seconds="$T" clients="$C" scale="$S" \
          sbx_cpus="$SBX_CPUS" sbx_mem="$SBX_MEM"
  ;;

pg-host)
  T=${A2:-10}; C=${A3:-16}; S=${A4:-10}
  ensure_host
  prep_data "$HOST_PORT" "$S" "$HOST_DATA" postgres:postgres
  measure "$HOST_PORT" host
  say "裸机 PG SF${S} ${C} 客户端 ${T}s：${TPS} tps，平均延迟 ${LAT} ms"
  echo "VAL $TPS"
  emit_kv tps="$TPS" latency_avg_ms="$LAT" scale="$S" clients="$C" seconds="$T" port="$HOST_PORT"
  ;;

pg-sbx)
  T=${A2:-10}; C=${A3:-16}; S=${A4:-10}
  ensure_sbx
  prep_data "$SBX_PORT" "$S" "$SBX_DATA" "$PG_UID:$PG_UID"
  measure "$SBX_PORT" sbx
  say "沙箱 PG SF${S} ${C} 客户端 ${T}s：${TPS} tps，平均延迟 ${LAT} ms"
  echo "VAL $TPS"
  emit_kv tps="$TPS" latency_avg_ms="$LAT" scale="$S" clients="$C" seconds="$T" \
          port="$SBX_PORT" cpus="$SBX_CPUS" mem="$SBX_MEM"
  ;;

pg-openloop)
  # 开放到达：先取闭环 tps 作 100%，再按 50/80/95% 定速注入。
  # 闭环会把压力吃掉，只有开环才能看出排队退化。
  T=${A2:-10}; C=${A3:-16}; S=${A4:-10}
  trap cleanup_sbx EXIT
  stop_pg_host
  ensure_sbx
  prep_data "$SBX_PORT" "$S" "$SBX_DATA" "$PG_UID:$PG_UID"
  say "预热 1 轮（丢弃）"
  pgbench -h 127.0.0.1 -p "$SBX_PORT" -U postgres $QUERY_BENCH -c "$C" -j "$(( C / 2 > 0 ? C / 2 : 1 ))" -T "$T" >/dev/null 2>&1
  measure "$SBX_PORT" closed
  CLOSED=$TPS
  say "闭环基准：${CLOSED} tps（${C} 客户端 ${T}s）"

  for pct in 50 80 95; do
    rate=$(awk -v t="$CLOSED" -v p="$pct" 'BEGIN{printf "%d", t*p/100}')
    out="$WORK/pgb-open${pct}.out"
    pgbench -h 127.0.0.1 -p "$SBX_PORT" -U postgres $QUERY_BENCH -c "$C" -j "$(( C / 2 > 0 ? C / 2 : 1 ))" \
      --rate="$rate" -T "$T" >"$out" 2>"$WORK/pgb-open${pct}.err"
    tps=$(parse_tps "$out"); lat=$(parse_lat "$out")
    [ -n "$tps" ] || fail "开放到达 ${pct}% 无 TPS 输出：$(tail -2 "$WORK/pgb-open${pct}.err" | tr '\n' ' ')"
    eval "RATE_$pct=$rate"; eval "TPS_$pct=$tps"; eval "LAT_$pct=$lat"
    say "目标率 ${pct}%（${rate} tps）：实测 ${tps} tps，平均延迟 ${lat} ms"
  done

  # 达成率与延迟膨胀：只看 TPS 会得出反结论，原报告 50%→95% 时
  # TPS 涨了 90%，P99 却从 1.2ms 涨到 180ms。
  a95=$(awk -v a="$TPS_95" -v r="$RATE_95" 'BEGIN{if(r>0)printf "%.2f", a/r*100; else print 0}')
  boom=$(awk -v a="$LAT_50" -v b="$LAT_95" 'BEGIN{if(a>0)printf "%.2f", b/a; else print 0}')
  say "95% 目标达成率 ${a95}%，延迟较 50% 膨胀 ${boom}×"

  echo "VAL $TPS_95"
  emit_kv closed_tps="$CLOSED" \
          rate_50="$RATE_50" tps_50="$TPS_50" lat_50="$LAT_50" \
          rate_80="$RATE_80" tps_80="$TPS_80" lat_80="$LAT_80" \
          rate_95="$RATE_95" tps_95="$TPS_95" lat_95="$LAT_95" \
          achieve_95_pct="$a95" latency_boom="$boom" \
          scale="$S" clients="$C" seconds="$T"
  ;;

redis-compare)
  T=${A2:-5}; C=${A3:-50}; R=${A4:-5}
  trap cleanup_sbx EXIT
  $RT stop -t 10 "$RSBX_NAME" >/dev/null 2>&1 || true

  say "① 裸机 Redis（沙箱已停）"
  ensure_redis_host
  HV=""
  for i in $(seq 1 "$R"); do
    bench_redis "$RH_PORT" "host-$i"
    HV="$HV $RPS"; say "  第 $i 轮 ${RPS} req/s"
  done
  redis-cli -h 127.0.0.1 -p "$RH_PORT" shutdown nosave >/dev/null 2>&1 || true

  say "② 沙箱 Redis（裸机已停）"
  ensure_redis_sbx
  SV=""
  for i in $(seq 1 "$R"); do
    bench_redis "$RS_PORT" "sbx-$i"
    SV="$SV $RPS"; say "  第 $i 轮 ${RPS} req/s"
  done

  HM=$(median_of "$HV"); SM=$(median_of "$SV")
  HC=$(cv_of "$HV"); SC=$(cv_of "$SV")
  RET=$(awk -v a="$SM" -v b="$HM" 'BEGIN{if(b>0)printf "%.2f", a/b*100; else print 0}')
  say "裸机中位 ${HM} req/s（CV ${HC}%）· 沙箱中位 ${SM} req/s（CV ${SC}%）· 保持率 ${RET}%"
  echo "VAL $SM"
  emit_kv rps_host="$HM" rps_sbx="$SM" retention_pct="$RET" \
          cv_host_pct="$HC" cv_sbx_pct="$SC" \
          rounds="$R" clients="$C" sbx_cpus="$SBX_CPUS" sbx_mem="$SBX_MEM"
  ;;

redis-host)
  T=${A2:-10}; C=${A3:-50}
  ensure_redis_host
  bench_redis "$RH_PORT" host
  say "裸机 Redis ${C} 连接：${RPS} req/s"
  echo "VAL $RPS"
  emit_kv rps="$RPS" clients="$C" port="$RH_PORT"
  ;;

redis-sbx)
  T=${A2:-10}; C=${A3:-50}
  ensure_redis_sbx
  bench_redis "$RS_PORT" sbx
  say "沙箱 Redis ${C} 连接：${RPS} req/s"
  echo "VAL $RPS"
  emit_kv rps="$RPS" clients="$C" port="$RS_PORT" cpus="$SBX_CPUS" mem="$SBX_MEM"
  ;;

status)
  say "裸机 PG :${HOST_PORT} $(pg_isready -h 127.0.0.1 -p $HOST_PORT 2>&1)"
  say "沙箱 PG :${SBX_PORT} $(pg_isready -h 127.0.0.1 -p $SBX_PORT 2>&1)"
  say "裸机 Redis :${RH_PORT} $(redis-cli -h 127.0.0.1 -p $RH_PORT ping 2>&1)"
  say "沙箱 Redis :${RS_PORT} $(redis-cli -h 127.0.0.1 -p $RS_PORT ping 2>&1)"
  [ -n "$RT" ] && $RT ps --filter "name=sandboxbenchlab-" --format "{{.Names}} {{.Status}}" 2>/dev/null
  emit_kv mode=status
  ;;

*)
  fail "未知模式 $MODE（可选 pg-compare / pg-openloop / redis-compare / pg-host / pg-sbx / redis-host / redis-sbx / status）"
  ;;
esac
