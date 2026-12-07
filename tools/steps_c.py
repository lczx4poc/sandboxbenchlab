# -*- coding: utf-8 -*-
"""执行步骤 C：数据库与中间件、检索推理与加速器（DB-OLAP-01-DB-OLTP-01、DB-KV-01、DB-MQ-01、VEC-SEARCH-01、VEC-EMBED-01-VEC-LLM-01、VEC-GPU-01-VEC-GPUBACKEND-01）。"""


def s(no, act, cmd, chk, human=None, halt=None):
    """一个执行步骤。

    human / halt 默认 None，表示由 build_catalog_v3 按文案关键词猜。猜会猜错：
    CPU-RUNTIME-01 第 6 步的判读写着「触限立即停载并保留现场」，其中「现场」命中了人工
    关键词，于是这条本可自动执行的温度采样被判成人工步骤，停在页面上等人点
    确认——而它真正的自动判据（temp_peak_c < 75）一直在等一份没人写出来的
    temp.log。显式给了就以显式为准，关键词只在没写时兜底。
    """
    d = {"no": no, "act": act, "cmd": cmd, "chk": chk}
    if human is not None:
        d["human"] = human
    if halt is not None:
        d["halt"] = halt
    return d


STEPS = {}

STEPS["DB-OLAP-01"] = dict(
    dur="约 9 小时（SF10 30 项 + SF100 八核 11 项，两版本各 3 次）",
    dep="SYS-HW-AUDIT-01 通过；TPC-H 数据与查询已生成",
    priv="root；DuckDB 单进程，占用内存需 cgroup 限高",
    env=r"""cd /opt/sandboxbenchlab/bench && ls -l duckdb-1.5.6 duckdb-1.6.0
duckdb-1.5.6/duckdb --version; duckdb-1.6.0/duckdb --version
ls /opt/sandboxbenchlab/data/tpch/sf10 /opt/sandboxbenchlab/data/tpch/sf100 | head""",
    steps=[
        s("1", "固定两版本与数据集指纹",
          r"""{ /opt/sandboxbenchlab/bench/duckdb-1.5.6/duckdb --version; /opt/sandboxbenchlab/bench/duckdb-1.6.0/duckdb --version; } \
  > /opt/sandboxbenchlab/evidence/DB-OLAP-01/versions.txt
du -sh /opt/sandboxbenchlab/data/tpch/sf10 /opt/sandboxbenchlab/data/tpch/sf100 >> /opt/sandboxbenchlab/evidence/DB-OLAP-01/versions.txt
sha256sum /opt/sandboxbenchlab/cases/db-olap-01/q*.sql | head -3 >> /opt/sandboxbenchlab/evidence/DB-OLAP-01/versions.txt""",
          "两版本各自独立成组，不合并。数据集规模与查询文本哈希须留存。"),
        s("2", "预热：跑满缓冲，不让计时从冷态开始",
          r"""for v in 1.5.6 1.6.0; do
  /opt/sandboxbenchlab/bench/duckdb-$v/duckdb -c "PRAGMA threads=8;" \
    -c "SELECT count(*) FROM read_parquet('/opt/sandboxbenchlab/data/tpch/sf10/lineitem/*.parquet');" \
    > /opt/sandboxbenchlab/evidence/DB-OLAP-01/warm-$v.txt
done""",
          "预热完成后再计时。缺同规模预热时须在结果中标注“未预热”，不得直接计时。"),
        s("3", "SF10 30 项查询，3 次",
          r"""for v in 1.5.6 1.6.0; do
  for r in 1 2 3; do
    for q in $(seq -w 1 30); do
      /opt/sandboxbenchlab/bench/duckdb-$v/duckdb -c ".timer on" -c "PRAGMA threads=176;" \
        -c ".read /opt/sandboxbenchlab/cases/db-olap-01/q$q.sql" \
        >> /opt/sandboxbenchlab/evidence/DB-OLAP-01/sf10-$v-r$r.log 2>&1
    done
  done
done""",
          "每查询单独取 run time。不同版本、不同线程数的结果分开列。"),
        s("4", "SF100 八核 11 项，3 次",
          r"""for v in 1.5.6 1.6.0; do
  for r in 1 2 3; do
    for q in $(cat /opt/sandboxbenchlab/cases/db-olap-01/sf100-queries.txt); do
      taskset -c 0-7 /opt/sandboxbenchlab/bench/duckdb-$v/duckdb -c ".timer on" \
        -c "PRAGMA threads=8;" -c ".read /opt/sandboxbenchlab/cases/db-olap-01/$q.sql" \
        >> /opt/sandboxbenchlab/evidence/DB-OLAP-01/sf100-$v-r$r.log 2>&1
    done
  done
done""",
          "八核档必须绑到 8 个物理核。绑核掩码记录在案，与 176 线程档不可混比。"),
        s("5", "按保存计时复算研究口径 QphH",
          r"""python3 /opt/sandboxbenchlab/bin/qphh.py --log /opt/sandboxbenchlab/evidence/DB-OLAP-01/sf10-*.log \
  --scale 10 --out /opt/sandboxbenchlab/evidence/DB-OLAP-01/qphh-sf10.csv""",
          "只用保存的计时复算，不套用官方认证口径，不称 TPC 认证成绩。"),
        s("6", "统计 CV 并披露超限比例",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/DB-OLAP-01/sf*.log \
  --group-by version,scale --out /opt/sandboxbenchlab/evidence/DB-OLAP-01/db-olap-01-summary.csv""",
          "CV ≤ 5% 方可横向比较；超限组数如实披露，不剔除、不择优报告。"),
    ],
    art=["versions.txt", "warm-*.txt", "sf10-*-r*.log、sf100-*-r*.log",
         "qphh-sf10.csv", "db-olap-01-summary.csv"],
    abort="预热未完成 → 重跑；同一查询结果行数与其他版本不一致 → 停该项查数据与 SQL。",
)

STEPS["DB-OLTP-01"] = dict(
    dur="约 30 小时（3 准备 + 20 冒烟 + 20 样本 + 19 配置 × 3）",
    dep="SYS-HW-AUDIT-01 通过；PG 二进制与 SF100/SF1000 数据已就位",
    priv="root；服务端与客户端绑核分离",
    env=r"""apt-get install -y postgresql-client numactl systemd
/usr/lib/postgresql/18/bin/postgres --version
ls /opt/sandboxbenchlab/data/pg/sf100 /opt/sandboxbenchlab/data/pg/sf1000 2>/dev/null | head""",
    steps=[
        s("1", "按 NUMA0 绑核启动服务端，客户端分离到 CPU10-11",
          r"""systemd-run --scope -p MemoryHigh=64G -p MemoryMax=96G --unit=pg-sandboxbenchlab \
  numactl --cpunodebind=0 --physcpubind=4-9 \
  /usr/lib/postgresql/18/bin/postgres -D /opt/sandboxbenchlab/pg/data -p 5433 \
  > /opt/sandboxbenchlab/evidence/DB-OLTP-01/postgres.log 2>&1 &
sleep 5; pg_isready -h /tmp -p 5433""",
          "服务端 4-9、客户端 10-11 的绑定写入证据。内存触 High 即停载，不得靠调整 cgroup 继续。"),
        s("2", "3 次准备 + 20 次冒烟（门禁）",
          r"""# 准备与冒烟的结果必须落盘再判：只看 stdout 的话，这步一旦被别的输出
# 淹掉或平台按行截断，门禁就变成「看起来跑过、实际上无从核验」。
: > /opt/sandboxbenchlab/evidence/DB-OLTP-01/prep.txt
pf=0
for i in 1 2 3; do
  if dropdb -h /tmp -p 5433 --if-exists bench \
     && createdb -h /tmp -p 5433 bench \
     && pgbench -i -q -s 100 -h /tmp -p 5433 bench; then
    echo "prep$i OK" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/prep.txt
  else
    echo "prep$i FAIL" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/prep.txt; pf=$((pf+1))
  fi
done
echo "prep_total=3 prep_fail=$pf" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/prep.txt
# 期望值不能只靠手写：这里在「刚 prep 完、还没被写过」的空库上实跑一遍 20 条样本，
# 把实跑结果落成 samples-ref/，与随包的 expected/ 逐条比。
#   一致  → 期望值与本机 PG 版本相符，样本判据成立
#   不一致 → 是「期望值与本机版本不同口径」，属于结构性问题，要改 expected，
#            和「库被写脏」是两回事（那个由第 3 步的 pristine_probe 分辨）
mkdir -p /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples-ref
ref_bad=0
for q in /opt/sandboxbenchlab/cases/db-oltp-01/samples/*.sql; do
  b=$(basename $q)
  psql -h /tmp -p 5433 -d bench -At -f $q > /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples-ref/$b.out
  if ! diff -q /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples-ref/$b.out \
       /opt/sandboxbenchlab/cases/db-oltp-01/expected/$b.out > /dev/null; then
    echo "EXPECTED DRIFT $b：实跑 $(head -2 /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples-ref/$b.out | tr '\n' ' ') / 期望 $(head -2 /opt/sandboxbenchlab/cases/db-oltp-01/expected/$b.out | tr '\n' ' ')" \
      >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/expected-check.txt
    ref_bad=$((ref_bad+1))
  fi
done
echo "expected_check_total=20 expected_drift=$ref_bad" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/expected-check.txt
# 冒烟必须跑在自己的库上。pgbench 默认是读写事务（UPDATE abalance / INSERT history），
# 20 次冒烟跑在 bench 上会把库写脏；第 3 步的样本期望值是按「刚 prep 完的空库」写的，
# 同一个库上先冒烟再验样本，就得到「期望 0、实际 257841」这类假失败——
# 那不是样本错了，是被测得脏了。冒烟验的是引擎能跑，与数据形状无关，分库不影响。
dropdb -h /tmp -p 5433 --if-exists bench_smoke
createdb -h /tmp -p 5433 bench_smoke
pgbench -i -q -s 100 -h /tmp -p 5433 bench_smoke
: > /opt/sandboxbenchlab/evidence/DB-OLTP-01/smoke.txt
sf=0
for i in $(seq 1 20); do
  if ! taskset -c 10,11 pgbench -n -c 4 -j 2 -T 10 -h /tmp -p 5433 bench_smoke > /dev/null; then
    echo "smoke$i FAIL" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/smoke.txt; sf=$((sf+1))
  fi
done
echo "smoke_total=20 smoke_fail=$sf" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/smoke.txt
# SF1000 只建一次（建库耗时以小时计，重复三次没有观测价值）；
# 没有这个库，第 5 步的开放到达会打到不存在的库上，直接报错而不是测出低吞吐。
dropdb -h /tmp -p 5433 --if-exists bench1000
createdb -h /tmp -p 5433 bench1000
pgbench -i -q -s 1000 -h /tmp -p 5433 bench1000
psql -h /tmp -p 5433 -d bench1000 -At -c "select count(*) from pgbench_accounts" \
  | tee /opt/sandboxbenchlab/evidence/DB-OLTP-01/sf1000-rows.txt""",
          "3 次准备须全部成功，20 次冒烟零失败。冒烟在独立的 bench_smoke 上跑，"
          "不得写脏 bench——样本判据的前提就是 bench 处于刚 prep 完的状态。"),
        s("3", "20 个独立 SQL 样本逐条验证",
          r"""# 不写成 for ... | tee：管道会把循环放进子 shell，循环里累加的计数
# 出了管道就没了，汇总行只能写 0，等于自己造一个「零失败」。
#
# 这一条判据的前提是「bench 刚 prep 完、没有任何写入」。前提不成立时，
# 比对结果没有意义（会得到「期望 0 实际 257841」这种假失败），
# 所以先自证前提，再比对；前提不成立就如实报 PRECONDITION，不去调判据。
dirty=$(psql -h /tmp -p 5433 -U postgres -d bench -At -c "select \
  (select count(*) from pgbench_history) \
+ (select count(*) from pgbench_accounts where abalance<>0) \
+ (select count(*) from pgbench_tellers where tbalance<>0) \
+ (select count(*) from pgbench_branches where bbalance<>0)")
qn=0; qbad=0
: > /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples.txt
: > /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples-detail.txt
echo "pristine_probe=$dirty" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples.txt
if [ "$dirty" != "0" ]; then
  echo "PRECONDITION DIRTY: bench 已被写过，样本期望值按空库写，本次比对不作数" \
    >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples.txt
fi
for q in /opt/sandboxbenchlab/cases/db-oltp-01/samples/*.sql; do
  qn=$((qn+1)); b=$(basename $q)
  psql -h /tmp -p 5433 -U postgres -d bench -At -f $q > /tmp/out-$b.txt
  if ! diff -q /tmp/out-$b.txt /opt/sandboxbenchlab/cases/db-oltp-01/expected/$b.out > /dev/null; then
    echo "SAMPLE MISMATCH $b" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples.txt
    echo "--- $b 实测：$(head -3 /tmp/out-$b.txt | tr '\n' ' ') 期望：$(head -3 /opt/sandboxbenchlab/cases/db-oltp-01/expected/$b.out | tr '\n' ' ')" \
      >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples-detail.txt
    qbad=$((qbad+1))
  fi
done
echo "samples_total=$qn samples_mismatch=$qbad" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/samples.txt""",
          "20 条全部一致才进入正式。不一致先看 pristine_probe：库被写过就先修环境"
          "（谁写的、哪一步写的），不许调低判据或换样本。"),
        s("4", "闭环 32 客户端，SF100 只读 / 读写，各 3 次",
          r"""for r in 1 2 3; do
  taskset -c 10,11 pgbench -c 32 -j 8 -T 300 --progress=30 -h /tmp -p 5433 \
    -M prepared bench > /opt/sandboxbenchlab/evidence/DB-OLTP-01/sf100-ro-r$r.log 2>&1
  taskset -c 10,11 pgbench -c 32 -j 8 -T 300 --progress=30 -h /tmp -p 5433 \
    -M prepared -f /opt/sandboxbenchlab/cases/db-oltp-01/rw.sql bench > /opt/sandboxbenchlab/evidence/DB-OLTP-01/sf100-rw-r$r.log 2>&1
done""",
          "TPS 与 P99 同报。闭环口径只说明“固定 32 客户端下的处理能力”，不说明容量上限。"),
        s("5", "SF1000 开放到达：目标 50% / 80% / 95%，各 3 次",
          r"""# 100% 基准必须是「同一负载、同一规模、同样客户端，唯一差别是不限速」实测出来的。
# 原来读的是 sf100-ro-r1.log——那是 SF100 只读闭环的饱和吞吐（≈6064），
# 而被测的是 SF1000 读写开放到达（饱和≈3000）。两把不同的尺子相除，
# 只能得到「到达率 37.5%」这种看起来接不住的假结论，与设备能力无关。
# 基准与被测量必须是同一个负载；所以这里现场实测，并把来源落证据，谁都能重算。
SAT_LOG=/opt/sandboxbenchlab/evidence/DB-OLTP-01/sf1000-saturate.log
taskset -c 10,11 pgbench -c 256 -j 16 -T 300 -h /tmp -p 5433 \
  -d bench1000 -M prepared -f /opt/sandboxbenchlab/cases/db-oltp-01/rw.sql > $SAT_LOG 2>&1
RATE_MAX=$(python3 /opt/sandboxbenchlab/bin/pg_summary.py --rate-max-from $SAT_LOG \
  --write /opt/sandboxbenchlab/logs/rate-max.txt 2>/dev/null)
if [ -z "$RATE_MAX" ]; then
  echo "RATE_MAX 未能从 $SAT_LOG 实测到 tps：不猜值、不留空（空值会展开成 --rate=0，即不限速）" >&2
  exit 2
fi
echo "RATE_MAX=$RATE_MAX basis=sf1000-rw-unlimited clients=256 duration=300" \
  | tee /opt/sandboxbenchlab/evidence/DB-OLTP-01/rate-basis.txt

for pct in 50 80 95; do
  for r in 1 2 3; do
    RATE=$((RATE_MAX*pct/100))
    echo "pct=$pct target_rate=$RATE run=$r" >> /opt/sandboxbenchlab/evidence/DB-OLTP-01/rate-targets.txt
    taskset -c 10,11 pgbench -c 256 -j 16 -T 300 --rate=$RATE \
      -h /tmp -p 5433 -d bench1000 -M prepared -f /opt/sandboxbenchlab/cases/db-oltp-01/rw.sql \
      > /opt/sandboxbenchlab/evidence/DB-OLTP-01/sf1000-open$pct-r$r.log 2>&1
  done
done""",
          "须报实际到达率（actual rate）而非目标值。95% 目标未达成即判“接不住”，不写成“接近达标”。"
          "基准与被测必须是同一负载（SF1000 读写）；换负载当基准等于换尺子。"),
        s("6", "汇总 TPS、P99 与退化倍数",
          r"""python3 /opt/sandboxbenchlab/bin/pg_summary.py /opt/sandboxbenchlab/evidence/DB-OLTP-01/*.log \
  --out /opt/sandboxbenchlab/evidence/DB-OLTP-01/db-oltp-01-summary.csv""",
          "P99 随到达率上升的膨胀倍数单独成列。19 配置 × 3 = 57 项，缺项须写明原因。"),
        s("7", "停服并核对内存与日志",
          r"""grep -iE 'out of memory|ERROR|PANIC' /opt/sandboxbenchlab/evidence/DB-OLTP-01/postgres.log | tail -20
systemctl stop pg-sandboxbenchlab.scope 2>/dev/null; pgrep -f 'postgres -D' || echo STOPPED""",
          "出现 OOM、PANIC 即该配置作废并记录；不得静默重启后继续。"),
    ],
    art=["postgres.log", "samples.txt", "sf100-ro/rw-r*.log、sf1000-open*-r*.log",
         "db-oltp-01-summary.csv"],
    abort="SQL 样本不一致 → 停测；内存触 High → 停载并留证；确认写入异常 → 整项失败。",
)

STEPS["DB-KV-01"] = dict(
    dur="约 12 小时（20 门禁 + 57 配置 × 3）",
    dep="SYS-HW-AUDIT-01 通过；Redis 与 Valkey 版本固定",
    priv="root；单实例、Unix socket",
    env=r"""apt-get install -y redis-server valkey-server memtier_benchmark
redis-server --version; valkey-server --version; memtier_benchmark --version""",
    steps=[
        s("1", "起两个实例，各自 Unix socket",
          r"""redis-server --port 0 --unixsocket /tmp/redis.sock --unixsocketperm 700 \
  --save '' --appendonly no --daemonize yes
valkey-server --port 0 --unixsocket /tmp/valkey.sock --unixsocketperm 700 \
  --save '' --appendonly no --daemonize yes
redis-cli -s /tmp/redis.sock ping; redis-cli -s /tmp/valkey.sock ping""",
          "两实例均返回 PONG。关闭持久化，避免落盘干扰。结论限定本机 Unix socket，不写 Cluster/HA。"),
        s("2", "记录版本与配置指纹",
          r"""redis-cli -s /tmp/redis.sock info server > /opt/sandboxbenchlab/evidence/DB-KV-01/redis-info.txt
redis-cli -s /tmp/valkey.sock info server > /opt/sandboxbenchlab/evidence/DB-KV-01/valkey-info.txt
redis-cli -s /tmp/redis.sock config get maxmemory >> /opt/sandboxbenchlab/evidence/DB-KV-01/redis-info.txt""",
          "maxmemory 与淘汰策略须记录且全批次不变。"),
        s("3", "20 项门禁（连通、pipeline、HDR 输出可用）",
          r"""memtier_benchmark -S /tmp/redis.sock -t 4 -c 25 -n 1000 --pipeline=16 \
  --hide-histogram > /opt/sandboxbenchlab/evidence/DB-KV-01/gate.txt 2>&1 && echo GATE_OK""",
          "门禁通过方可进入正式。HDR 与 JSON 两路计数须能同时产出，缺一路后续无法核对。"),
        s("4", "57 配置 × 3，00 与 JSON 双路输出",
          r"""for c in $(seq -w 1 57); do
  for r in 1 2 3; do
    memtier_benchmark -S /tmp/redis.sock \
      --test-time=300 $(sed -n "${c}p" /opt/sandboxbenchlab/cases/db-kv-01/matrix.txt) \
      --print-percentiles 50,99,99.9 --hdr-file-prefix=/opt/sandboxbenchlab/evidence/DB-KV-01/hdr-c$c-r$r \
      --json-out-file=/opt/sandboxbenchlab/evidence/DB-KV-01/c$c-r$r.json \
      > /opt/sandboxbenchlab/evidence/DB-KV-01/c$c-r$r.txt 2>&1
  done
done""",
          "HDR 与 JSON 计数不一致的配置直接拒绝成绩，不改判据补跑。pipeline 16 等配置须逐条核对两路计数后再决定是否计入。"),
        s("5", "双路计数核对",
          r"""python3 /opt/sandboxbenchlab/bin/kv_count_check.py /opt/sandboxbenchlab/evidence/DB-KV-01/ \
  --out /opt/sandboxbenchlab/evidence/DB-KV-01/count-check.csv""",
          "逐配置比对 ops 总数与 HDR 样本数，不一致者标记 REJECT 并从通过计数中剔除。"),
        s("6", "汇总吞吐与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/DB-KV-01/c*-r*.json \
  --field throughput --group-by config --higher-better \
  --out /opt/sandboxbenchlab/evidence/DB-KV-01/db-kv-01-summary.csv""",
          "各配置吞吐 CV ≤ 5%；超限保留原值。"),
    ],
    art=["redis-info.txt、valkey-info.txt", "gate.txt", "c*-r*.json 与 hdr-c*-r*",
         "count-check.csv", "db-kv-01-summary.csv"],
    abort="计数不一致 → 拒绝该配置成绩；实例 OOM 或淘汰触发 → 该配置作废并记录。",
)

STEPS["DB-MQ-01"] = dict(
    dur="约 8 小时（20 资格 + 9 配置 × 5）",
    dep="SYS-HW-AUDIT-01 通过；JDK 与 Kafka 已就位",
    priv="root；单核、RF1、loopback",
    env=r"""cd /opt/sandboxbenchlab/bench/kafka && bin/kafka-topics.sh --version
java -version 2>&1 | head -1
bin/zookeeper-server-start.sh -daemon config/zookeeper.properties
bin/kafka-server-start.sh -daemon config/server.properties""",
    steps=[
        s("1", "固定 broker 配置：单核、RF1、loopback",
          r"""grep -E 'num.network.threads|num.io.threads|default.replication.factor|listeners' \
  config/server.properties > /opt/sandboxbenchlab/evidence/DB-MQ-01/broker.txt
bin/kafka-topics.sh --bootstrap-server localhost:9092 --create --topic bench \
  --partitions 1 --replication-factor 1""",
          "副本数或网络模式变更即视为另一组条件。RF1 单核 loopback 口径必须在结论中明示。"),
        s("2", "20 项资格（生产/消费连通、计数一致）",
          r"""bin/kafka-producer-perf-test.sh --topic bench --num-records 20000 --record-size 1024 \
  --throughput -1 --producer-props bootstrap.servers=localhost:9092 acks=1 \
  > /opt/sandboxbenchlab/evidence/DB-MQ-01/qualify-producer.txt 2>&1
bin/kafka-consumer-perf-test.sh --bootstrap-server localhost:9092 --topic bench \
  --messages 20000 > /opt/sandboxbenchlab/evidence/DB-MQ-01/qualify-consumer.txt 2>&1""",
          "生产条数与消费条数一致才通过。不一致先查分区与超时设置。"),
        s("3", "9 配置 × 5，吞吐测量",
          r"""for c in $(seq -w 1 9); do
  for r in 1 2 3 4 5; do
    bin/kafka-producer-perf-test.sh --topic bench \
      --num-records $(sed -n "${c}p" /opt/sandboxbenchlab/cases/db-mq-01/matrix.txt | cut -f1) \
      --record-size $(sed -n "${c}p" /opt/sandboxbenchlab/cases/db-mq-01/matrix.txt | cut -f2) \
      --throughput -1 --producer-props bootstrap.servers=localhost:9092 acks=1 \
      > /opt/sandboxbenchlab/evidence/DB-MQ-01/c$c-r$r.txt 2>&1
  done
done""",
          "记录 MB/s 与 P99 延迟。throughput -1 表示不人为限速，与固定速率档分开列。"),
        s("4", "候选工具对照（Redpanda 或 Open Messaging）",
          r"""rpk version > /opt/sandboxbenchlab/evidence/DB-MQ-01/redpanda-version.txt 2>/dev/null || echo NOT_INSTALLED
rpk topic produce bench --brokers localhost:9092 < /dev/null 2>&1 | head -5""",
          "候选未安装即记 NOT_RUN，不以其名义补数，也不与 Kafka 结果混排。"),
        s("5", "汇总吞吐与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/mq_summary.py /opt/sandboxbenchlab/evidence/DB-MQ-01/c*-r*.txt \
  --out /opt/sandboxbenchlab/evidence/DB-MQ-01/db-mq-01-summary.csv""",
          "吞吐 CV ≤ 5%；超限配置保留原值。结论不外推到多 broker、多副本场景。"),
    ],
    art=["broker.txt", "qualify-producer.txt、qualify-consumer.txt", "c*-r*.txt",
         "db-mq-01-summary.csv"],
    abort="生产与消费计数不一致 → 该配置作废；副本数或网络模式被改动 → 重开一组条件。",
)

STEPS["VEC-SEARCH-01"] = dict(
    dur="约 20 小时（24 构建 + 160 查询 + 32 查询配置 × 5）",
    dep="SYS-HW-AUDIT-01 通过；向量数据集与留出集已生成",
    priv="root；pgvector 需独立数据库实例",
    env=r"""python3 -m pip install --break-system-packages faiss-cpu numpy
python3 -c "import faiss;print(faiss.__version__)"
psql -h /tmp -p 5433 -c 'CREATE EXTENSION IF NOT EXISTS vector;'""",
    steps=[
        s("1", "固定四个数据集与留出集",
          r"""for d in 1m-768 1m-1536 10m-768 10m-1536; do
  python3 /opt/sandboxbenchlab/bin/vec_stat.py --root /opt/sandboxbenchlab/data/vec/$d \
    --out /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/stat-$d.json
done""",
          "四个数据集的向量数、维度与留出查询数须留存。留出集不得参与构建。"),
        s("2", "20 项冒烟（读写、距离一致性）",
          r"""python3 /opt/sandboxbenchlab/bin/faiss_smoke.py --checks 20 \
  --out /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/smoke.json""",
          "20 项全过才进入正式。距离度量（L2 / IP）不一致会使召回率全错，必须先确认。"),
        s("3", "24 次索引构建（HNSW / IVF 各参数组合）",
          r"""for cfg in $(ls /opt/sandboxbenchlab/cases/vec-search-01/index/*.json); do
  for r in 1 2 3; do
    python3 /opt/sandboxbenchlab/bin/faiss_build.py --config $cfg --data /opt/sandboxbenchlab/data/vec \
      --out /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/build-$(basename $cfg .json)-r$r.json
  done
done""",
          "构建 3 次取中位耗时。efSearch / nprobe / nlist 必须随结果给出，不得只报 QPS。"),
        s("4", "160 次查询（32 查询配置 × 5）",
          r"""for q in $(seq -w 1 32); do
  for r in 1 2 3 4 5; do
    python3 /opt/sandboxbenchlab/bin/faiss_query.py --query-config /opt/sandboxbenchlab/cases/vec-search-01/query/q$q.json \
      --index /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/index.idx \
      --out /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/q$q-r$r.json
  done
done""",
          "每配置报 Recall@10、Recall@50 与 QPS。两项召回均 ≥ 95% 才算达标。"),
        s("5", "pgvector 对照（同一数据集与查询）",
          r"""psql -h /tmp -p 5433 -d vec -c "CREATE INDEX ON items USING hnsw (emb vector_l2_ops) WITH (m=16, ef_construction=64);"
psql -h /tmp -p 5433 -d vec -c "SET hnsw.ef_search=16384; \timing on" \
  -f /opt/sandboxbenchlab/cases/vec-search-01/pgvector/q01.sql > /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/pgv-q01.txt""",
          "pgvector 与 FAISS 分开成表，不合并排名。参数（m、ef_construction、ef_search）随结果给出。"),
        s("6", "汇总质量与性能，标注不可比项",
          r"""python3 /opt/sandboxbenchlab/bin/recall_summary.py /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/q*-r*.json \
  --out /opt/sandboxbenchlab/evidence/VEC-SEARCH-01/vec-search-01-summary.csv""",
          "召回未达 95% 的索引只发布质量结论，其 QPS 标注为不可比，不参与同召回率比较。"),
    ],
    art=["stat-*.json（四数据集）", "smoke.json", "build-*.json（24 构建）",
         "q01..32-r1..5.json", "pgv-*.txt", "vec-search-01-summary.csv"],
    abort="距离度量不一致或留出集被污染 → 全部召回结果作废重跑；召回<95% → 性能数字标不可比。",
)

STEPS["VEC-EMBED-01"] = dict(
    dur="约 10 小时（20 数值资格 + 24 配置 × 5）",
    dep="SYS-HW-AUDIT-01 通过；模型与量化工具链固定",
    priv="root",
    env=r"""python3 -m pip install --break-system-packages onnxruntime numpy
python3 -c "import onnxruntime as ort;print(ort.__version__)"
ls /opt/sandboxbenchlab/models/embed /opt/sandboxbenchlab/models/rerank""",
    steps=[
        s("1", "固定模型与量化产物指纹",
          r"""sha256sum /opt/sandboxbenchlab/models/embed/*.onnx /opt/sandboxbenchlab/models/rerank/*.onnx \
  > /opt/sandboxbenchlab/evidence/VEC-EMBED-01/models.sha256
python3 -c "import onnxruntime as ort;print(ort.get_available_providers())" \
  >> /opt/sandboxbenchlab/evidence/VEC-EMBED-01/models.sha256""",
          "FP32 基线必须与原模型逐字节一致。量化产物单独留档，改一次即为另一组条件。"),
        s("2", "20 项数值资格：FP32 与量化输出逐值比对",
          r"""python3 /opt/sandboxbenchlab/bin/ort_qualify.py --items 20 --atol 1e-3 \
  --fp32 /opt/sandboxbenchlab/models/embed/model.onnx --quant /opt/sandboxbenchlab/models/embed/model-int8.onnx \
  --out /opt/sandboxbenchlab/evidence/VEC-EMBED-01/qualify.json""",
          "超出容差的项逐条记录。资格不通过不进入正式测量。"),
        s("3", "24 配置 × 5：固定形状 128 与 512",
          r"""for c in $(seq -w 1 24); do
  for r in 1 2 3 4 5; do
    taskset -c 0-175 python3 /opt/sandboxbenchlab/bin/ort_bench.py \
      --config /opt/sandboxbenchlab/cases/vec-embed-01/cfg$c.json --threads 176 \
      --out /opt/sandboxbenchlab/evidence/VEC-EMBED-01/cfg$c-r$r.json
  done
done""",
          "形状 128 与 512 两档分开列。线程数与绑核写入记录。"),
        s("4", "质量评估：MRR 与 nDCG 相对 FP32 基线",
          r"""python3 /opt/sandboxbenchlab/bin/rank_eval.py --qrels /opt/sandboxbenchlab/data/rank/qrels.tsv \
  --fp32 /opt/sandboxbenchlab/evidence/VEC-EMBED-01/fp32-run.json \
  --quant /opt/sandboxbenchlab/evidence/VEC-EMBED-01/int8-run.json \
  --out /opt/sandboxbenchlab/evidence/VEC-EMBED-01/quality.csv""",
          "MRR 与 nDCG 相对 FP32 不低于既定开测前设定的容差；低于容差即质量失败。"
          "性能与质量分列，不互相覆盖。"),
        s("5", "汇总吞吐与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/VEC-EMBED-01/cfg*-r*.json \
  --field qps --group-by config --higher-better \
  --out /opt/sandboxbenchlab/evidence/VEC-EMBED-01/vec-embed-01-summary.csv""",
          "吞吐 CV ≤ 5%。质量失败的配置，其性能数字标注为不可用于选型。"),
    ],
    art=["models.sha256", "qualify.json", "cfg01..24-r1..5.json", "quality.csv",
         "vec-embed-01-summary.csv"],
    abort="数值资格不通过 → 不进入正式；质量低于容差 → 性能结论标注不可用于选型。",
)

STEPS["VEC-LLM-01"] = dict(
    dur="约 12 小时（34 次正式：2 模型 × 5 + 5 配置 × 3 + 3 组并发 × 3）",
    dep="SYS-HW-AUDIT-01 通过；GGUF 模型已就位",
    priv="root；需 cgroup 限高内存",
    env=r"""cd /opt/sandboxbenchlab/bench/llama.cpp && ls -l build/bin/llama-bench
build/bin/llama-bench --version 2>&1 | head -2
ls -lh /opt/sandboxbenchlab/models/gguf/""",
    steps=[
        s("1", "固定模型与运行时指纹",
          r"""sha256sum /opt/sandboxbenchlab/models/gguf/*.gguf > /opt/sandboxbenchlab/evidence/VEC-LLM-01/models.sha256
cd /opt/sandboxbenchlab/bench/llama.cpp && git rev-parse HEAD > /opt/sandboxbenchlab/evidence/VEC-LLM-01/runtime.txt
nproc >> /opt/sandboxbenchlab/evidence/VEC-LLM-01/runtime.txt""",
          "模型哈希与运行时 commit 必须留存。换模型或换量化等级即另一组条件。"),
        s("2", "32B：4 并发 / 1024 context，5 次",
          r"""for r in 1 2 3 4 5; do
  systemd-run --scope -p MemoryHigh=192G -p MemoryMax=200G \
  taskset -c 0-351 /opt/sandboxbenchlab/bench/llama.cpp/build/bin/llama-server \
    -m /opt/sandboxbenchlab/models/gguf/32b-q4.gguf -t 352 -c 1024 -np 4 --port 8081 \
    > /opt/sandboxbenchlab/evidence/VEC-LLM-01/32b-4c-r$r.log 2>&1 &
  sleep 60
  python3 /opt/sandboxbenchlab/bin/llm_load.py --url http://127.0.0.1:8081 --concurrency 4 \
    --prompts /opt/sandboxbenchlab/cases/vec-llm-01/prompts-1024.jsonl --json \
    --out /opt/sandboxbenchlab/evidence/VEC-LLM-01/32b-4c-r$r.json
  pkill -f llama-server; sleep 30
done""",
          "组生成 tok/s 以全部请求实际完成时间为分母，不与单请求 decode 速率混报。TTFT 与 tok/s 同报。"),
        s("3", "32B：16 并发 / 1024 context，3 次",
          r"""for r in 1 2 3; do
  systemd-run --scope -p MemoryHigh=192G -p MemoryMax=200G \
  taskset -c 0-351 /opt/sandboxbenchlab/bench/llama.cpp/build/bin/llama-server \
    -m /opt/sandboxbenchlab/models/gguf/32b-q4.gguf -t 352 -c 1024 -np 16 --port 8082 \
    > /opt/sandboxbenchlab/evidence/VEC-LLM-01/32b-16c-r$r.log 2>&1 &
  sleep 60
  python3 /opt/sandboxbenchlab/bin/llm_load.py --url http://127.0.0.1:8082 --concurrency 16 \
    --prompts /opt/sandboxbenchlab/cases/vec-llm-01/prompts-1024.jsonl --json \
    --out /opt/sandboxbenchlab/evidence/VEC-LLM-01/32b-16c-r$r.json
  pkill -f llama-server; sleep 30
done""",
          "首组配方 5 次、追加配方 3 次，不同次数不拼接，也不许用 3 次替代 5 次组。"),
        s("4", "7B：16 并发 / 16896 context，3 次",
          r"""for r in 1 2 3; do
  taskset -c 0-351 /opt/sandboxbenchlab/bench/llama.cpp/build/bin/llama-server \
    -m /opt/sandboxbenchlab/models/gguf/7b-q4.gguf -t 352 -c 16896 -np 16 --port 8083 \
    > /opt/sandboxbenchlab/evidence/VEC-LLM-01/7b-16c-r$r.log 2>&1 &
  sleep 60
  python3 /opt/sandboxbenchlab/bin/llm_load.py --url http://127.0.0.1:8083 --concurrency 16 \
    --prompts /opt/sandboxbenchlab/cases/vec-llm-01/prompts-16896.jsonl --json \
    --out /opt/sandboxbenchlab/evidence/VEC-LLM-01/7b-16c-r$r.json
  pkill -f llama-server; sleep 30
done""",
          "大 context 是热风险档，独立时段运行，前后留降温间隔。"),
        s("5", "严格 JSON 固定验证：7B 与 32B 各 20 次",
          r"""for m in 7b 32b; do
  for i in $(seq -w 1 20); do
    python3 /opt/sandboxbenchlab/bin/json_strict.py --model /opt/sandboxbenchlab/models/gguf/$m-q4.gguf \
      --prompt /opt/sandboxbenchlab/cases/vec-llm-01/json-prompt.txt \
      --out /opt/sandboxbenchlab/evidence/VEC-LLM-01/json-$m-$i.json
  done
done""",
          "符合率 = 严格可解析条数 ÷ 20，单列。运行成功不等于格式达标，不用“基本可用”替代。"),
        s("6", "运行期内存守门",
          r"""grep -E 'memory.events' -A3 /sys/fs/cgroup/sandboxbenchlab.slice/memory.events 2>/dev/null
awk '/memory.current/{print}' /sys/fs/cgroup/sandboxbenchlab.slice/memory.current 2>/dev/null""",
          "触 memory.high 即停载并留证；确认无 OOM / max / swap 事件后方可继续下一档。"),
        s("7", "汇总 tok/s、TTFT 与符合率",
          r"""python3 /opt/sandboxbenchlab/bin/llm_summary.py /opt/sandboxbenchlab/evidence/VEC-LLM-01/*.json \
  --out /opt/sandboxbenchlab/evidence/VEC-LLM-01/vec-llm-01-summary.csv""",
          "三档配方分开列，不平均、不拼接。"),
    ],
    art=["models.sha256、runtime.txt", "32b-4c-r*.json、32b-16c-r*.json、7b-16c-r*.json",
         "json-*-*.json（40 份）", "vec-llm-01-summary.csv"],
    abort="memory.high 触发 → 停载留证；出现 OOM/swap → 该档作废，不调大内存重跑到通过。",
)

STEPS["VEC-GPU-01"] = dict(
    dur="条件项：无 GPU 时 10 分钟内完成适用性判定",
    dep="设备上存在受支持的 NVIDIA 计算 GPU",
    priv="root",
    env=r"""which nvidia-smi || echo NO_NVIDIA_SMI
lspci -nn | grep -i nvidia || echo NO_NVIDIA_PCI
ls /dev/nvidia* 2>/dev/null || echo NO_DEV_NODE""",
    steps=[
        s("1", "判定适用性",
          r"""lspci -nn | grep -i 'nvidia' > /opt/sandboxbenchlab/evidence/VEC-GPU-01/pci.txt
nvidia-smi -L 2>/dev/null > /opt/sandboxbenchlab/evidence/VEC-GPU-01/gpus.txt || echo NONE > /opt/sandboxbenchlab/evidence/VEC-GPU-01/gpus.txt""",
          "无计算 GPU 即整项 N/A，不用 CPU 结果顶替，也不把 iGPU 或 BMC 显示芯片算作计算卡。"),
        s("2", "（有卡时）固定驱动与链路信息",
          r"""nvidia-smi --query-gpu=name,driver_version,memory.total,pcie.link.gen.current,pcie.link.width.current \
  --format=csv > /opt/sandboxbenchlab/evidence/VEC-GPU-01/gpu-info.csv""",
          "驱动与 PCIe 代宽一并记录，链路降速会直接改变带宽结论。"),
        s("3", "（有卡时）带宽测量，每配置 5 次（方案设定）",
          r"""for r in 1 2 3 4 5; do
  nvbandwidth -t device_to_host -b 512 --csv \
    > /opt/sandboxbenchlab/evidence/VEC-GPU-01/d2h-r$r.csv
  nvbandwidth -t host_to_device -b 512 --csv \
    > /opt/sandboxbenchlab/evidence/VEC-GPU-01/h2d-r$r.csv
done""",
          "每配置 5 次取中位。只测本机实际链路，不外推到其他拓扑。"),
        s("4", "（有卡时）CPU 预处理路径对照",
          r"""python3 /opt/sandboxbenchlab/bin/preprocess_bench.py --device cpu --threads 176 \
  --out /opt/sandboxbenchlab/evidence/VEC-GPU-01/preprocess-cpu.json
python3 /opt/sandboxbenchlab/bin/preprocess_bench.py --device gpu \
  --out /opt/sandboxbenchlab/evidence/VEC-GPU-01/preprocess-gpu.json""",
          "CPU 与 GPU 预处理分开列，给出配对耗时比值，不合并成单一加速比。"),
    ],
    art=["pci.txt、gpus.txt", "（有卡时）gpu-info.csv、d2h-r*.csv、h2d-r*.csv",
         "preprocess-cpu.json、preprocess-gpu.json"],
    abort="无计算 GPU → N/A 并结束；有卡但驱动不可用 → BLOCKED，不用 llvmpipe/软件渲染代替。",
)

STEPS["VEC-GPUBACKEND-01"] = dict(
    dur="条件项：无 GPU 或无固定远端后端时 10 分钟内完成判定",
    dep="存在 GPU 与可固定的推理后端",
    priv="root",
    env=r"""nvidia-smi -L 2>/dev/null || echo NO_GPU
curl -s -o /dev/null -w '%{http_code}\n' http://$BACKEND_HOST/health || echo NO_BACKEND""",
    steps=[
        s("1", "判定适用性：GPU 与后端二者缺一即 N/A",
          r"""nvidia-smi -L > /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/gpu.txt 2>&1 || echo NONE > /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/gpu.txt
curl -s http://$BACKEND_HOST/health > /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/backend.txt 2>&1 || echo NO_BACKEND >> /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/backend.txt""",
          "无 GPU 或无固定后端即 N/A。不以后端“大概可用”为由临时接线测试。"),
        s("2", "（具备条件时）固定后端版本与网络路径",
          r"""curl -s http://$BACKEND_HOST/version > /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/version.txt
ping -c 20 $BACKEND_HOST > /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/rtt.txt
ethtool $NIC | grep -E 'Speed|Link detected' >> /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/rtt.txt""",
          "后端版本、网络 RTT 与链路速率须一并记录，host 路径结论只在同一拓扑下成立。"),
        s("3", "（具备条件时）host 路径每配置 5 次（方案设定）",
          r"""for c in $(seq -w 1 8); do
  for r in 1 2 3 4 5; do
    python3 /opt/sandboxbenchlab/bin/host_path.py --config /opt/sandboxbenchlab/cases/vec-gpubackend-01/cfg$c.json \
      --backend $BACKEND_HOST --out /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/c$c-r$r.json
  done
done""",
          "报端到端耗时与 PCIe 传输占比。后端行为不可复现时改判 BLOCKED，不硬凑数据。"),
        s("4", "汇总",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/c*-r*.json \
  --field e2e_ms --group-by config --out /opt/sandboxbenchlab/evidence/VEC-GPUBACKEND-01/vec-gpubackend-01-summary.csv""",
          "各配置 CV ≤ 5%；超限保留原值。"),
    ],
    art=["gpu.txt、backend.txt", "（有卡时）version.txt、rtt.txt、c*-r*.json",
         "vec-gpubackend-01-summary.csv"],
    abort="条件不齐 → N/A 并结束；后端不可固定 → BLOCKED，不以其他后端替代。",
)
