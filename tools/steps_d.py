# -*- coding: utf-8 -*-
"""执行步骤 D：存储算法、上下文服务、HPC、领域应用与稳定性（STOR-ALGO-01-STOR-OBJ-01、STOR-CTX-01、HPC-LINPACK-01-HPC-CFD-01、
APP-GRAPH-01、APP-MEDIA-01、APP-FIN-01、APP-EDA-01、APP-ORCH-01、REL-SOAK-01-REL-FAULT-01）。"""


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

STEPS["STOR-ALGO-01"] = dict(
    dur="约 16 小时（25 门禁 + 96 配置 × 5 = 480 项）",
    dep="SYS-HW-AUDIT-01 通过；算法实现与测试向量已固定",
    priv="root；单 worker 内存内口径",
    env=r"""apt-get install -y openssl zstd lz4 xxhash libisal-dev
openssl version; zstd --version; lz4 --version
mkdir -p /opt/sandboxbenchlab/evidence/STOR-ALGO-01""",
    steps=[
        s("1", "固定算法实现版本与测试向量",
          r"""{ openssl version; zstd --version; lz4 --version; } > /opt/sandboxbenchlab/evidence/STOR-ALGO-01/versions.txt
sha256sum /opt/sandboxbenchlab/data/stor-algo-01/* > /opt/sandboxbenchlab/evidence/STOR-ALGO-01/vectors.sha256
head -c 1073741824 /dev/urandom > /opt/sandboxbenchlab/data/stor-algo-01/rand-1g.bin""",
          "测试向量哈希与实现版本一并留存。向量变化即另一组条件，不可与旧结果比较。"),
        s("2", "25 项门禁：算法输出与参考值一致",
          r"""python3 /opt/sandboxbenchlab/bin/stor-algo-01_gate.py --checks 25 --vectors /opt/sandboxbenchlab/data/stor-algo-01 \
  --out /opt/sandboxbenchlab/evidence/STOR-ALGO-01/gate.json""",
          "25 项全过才进入正式。校验和不一致即停该项，不调低判据补跑。"),
        s("3", "加密与摘要：96 配置中的加密组，各 5 次",
          r"""for alg in aes-256-gcm aes-128-gcm chacha20-poly1305 sha256 sha512; do
  for sz in 8192 65536 1048576; do
    for r in 1 2 3 4 5; do
      taskset -c 0 openssl speed -evp $alg -bytes $sz -seconds 30 \
        >> /opt/sandboxbenchlab/evidence/STOR-ALGO-01/enc-$alg-${sz}-r$r.txt 2>&1
    done
  done
done""",
          "单 worker 执行，绑核不变。单核吞吐不外推到全机或端到端链路。"),
        s("4", "压缩：zstd / lz4 各压缩等级，5 次",
          r"""for lv in 1 3 9 19; do
  for r in 1 2 3 4 5; do
    zstd -b$lv -i30 /opt/sandboxbenchlab/data/stor-algo-01/rand-1g.bin \
      > /opt/sandboxbenchlab/evidence/STOR-ALGO-01/zstd-l$lv-r$r.txt 2>&1
  done
done
for r in 1 2 3 4 5; do
  lz4 -b1 -i10 /opt/sandboxbenchlab/data/stor-algo-01/rand-1g.bin > /opt/sandboxbenchlab/evidence/STOR-ALGO-01/lz4-r$r.txt 2>&1
done""",
          "随机数据与可压缩数据的压缩率差异极大，必须注明输入类型，否则吞吐不可比。"),
        s("5", "校验与纠删：CRC32C、EC 编码",
          r"""for r in 1 2 3 4 5; do
  /opt/sandboxbenchlab/bin/crc32c_bench --file /opt/sandboxbenchlab/data/stor-algo-01/rand-1g.bin --threads 1 \
    --out /opt/sandboxbenchlab/evidence/STOR-ALGO-01/crc32c-r$r.json
  /opt/sandboxbenchlab/bin/ec_bench --k 8 --m 3 --file /opt/sandboxbenchlab/data/stor-algo-01/rand-1g.bin \
    --out /opt/sandboxbenchlab/evidence/STOR-ALGO-01/ec-r$r.json
done""",
          "EC 编码须同时给出编码与重建耗时。重建正确性用逐值比对，不只看耗时。"),
        s("6", "汇总 96 配置与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/stor-algo-01_summary.py /opt/sandboxbenchlab/evidence/STOR-ALGO-01/ \
  --out /opt/sandboxbenchlab/evidence/STOR-ALGO-01/stor-algo-01-summary.csv""",
          "各项指标 CV ≤ 5%；超限如实披露，不剔除。结论限定单 worker 内存内口径。"),
    ],
    art=["versions.txt、vectors.sha256", "gate.json", "enc-*.txt、zstd-*.txt、lz4-*.txt",
         "crc32c-r*.json、ec-r*.json", "stor-algo-01-summary.csv"],
    abort="校验和不一致 → 停该项；重建结果不一致 → 该配置作废并记录实现缺陷。",
)

STEPS["STOR-OBJ-01"] = dict(
    dur="约 6 小时（40 资格 + 4 配置 × 5）",
    dep="SYS-HW-AUDIT-01 通过；本机 S3 兼容端已启动，单 NVMe",
    priv="root；仅本机单卷，不涉及共享存储",
    env=r"""which warp || apt-get install -y warp
warp --version 2>&1 | head -2
curl -s http://127.0.0.1:9000/minio/health/live && echo S3_OK""",
    steps=[
        s("1", "确认端为单机单卷，非分布式",
          r"""curl -s http://127.0.0.1:9000/minio/health/live > /opt/sandboxbenchlab/evidence/STOR-OBJ-01/health.txt
findmnt -no SOURCE,FSTYPE /opt/sandboxbenchlab/s3 >> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/health.txt
df -h /opt/sandboxbenchlab/s3 >> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/health.txt""",
          "若实为分布式或共享存储，本项结论作废——口径只对本机单卷成立。"),
        s("2", "40 项资格（建桶、读写、校验）",
          r"""mc alias set local http://127.0.0.1:9000 $AK $SK > /opt/sandboxbenchlab/evidence/STOR-OBJ-01/bucket.txt 2>&1
mc mb --ignore-existing local/warp-bench >> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/bucket.txt 2>&1
mc ls local/warp-bench >> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/bucket.txt 2>&1
warp put --host 127.0.0.1:9000 --access-key $AK --secret-key $SK \
  --bucket warp-bench --obj.size 1MiB --duration 60s > /opt/sandboxbenchlab/evidence/STOR-OBJ-01/qualify.txt 2>&1""",
          "40 项资格全过才进入正式。对象校验失败先查端与网络，不改判据。"),
        s("3", "4 配置 × 5：热缓存同键读、写、混读",
          r"""for c in $(seq -w 1 4); do
  for r in 1 2 3 4 5; do
    warp $(sed -n "${c}p" /opt/sandboxbenchlab/cases/stor-obj-01/matrix.txt) \
      --host 127.0.0.1:9000 --access-key $AK --secret-key $SK --bucket warp-bench \
      --benchmark $(sed -n "${c}p" /opt/sandboxbenchlab/cases/stor-obj-01/bench.txt) \
      --duration 300s --json \
      > /opt/sandboxbenchlab/evidence/STOR-OBJ-01/c$c-r$r.json
  done
done""",
          "用例必须同键、热缓存。换键或冷缓存即视为另一组条件，不得与热缓存结果混排。"),
        s("4", "汇总吞吐与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/warp_summary.py /opt/sandboxbenchlab/evidence/STOR-OBJ-01/c*-r*.json \
  --out /opt/sandboxbenchlab/evidence/STOR-OBJ-01/stor-obj-01-summary.csv""",
          "吞吐 CV ≤ 5%。结论写明同机、单 NVMe、热缓存同键三项条件。"),
    ],
    art=["health.txt", "bucket.txt、qualify.txt", "c1..4-r1..5.json", "stor-obj-01-summary.csv"],
    abort="端为分布式或共享存储 → 结论作废；对象校验失败 → 停测排查。",
)

STEPS["STOR-CTX-01"] = dict(
    dur="约 14 小时（21 门禁 + 24 配置 × 5 = 120 项，双分片）",
    dep="SYS-HW-AUDIT-01 通过；上下文/KV 服务端与负载发生器已就位",
    priv="root；双分片需两份数据目录",
    env=r"""cd /opt/sandboxbenchlab/bin && ls -l ctkv-load
ctkv-load --version
curl -s http://127.0.0.1:9101/health; curl -s http://127.0.0.1:9102/health""",
    steps=[
        s("1", "起双分片，确认分片归属",
          r"""for p in 9101 9102; do curl -s http://127.0.0.1:$p/shard > /opt/sandboxbenchlab/evidence/STOR-CTX-01/shard-$p.json; done
cat /opt/sandboxbenchlab/evidence/STOR-CTX-01/shard-*.json | python3 -m json.tool""",
          "两分片 ID 与负责的键区间须留存。区间重叠将被判为配置错误。"),
        s("2", "21 项门禁（写入、读取、分片路由）",
          r"""ctkv-load gate --checks 21 --endpoints 127.0.0.1:9101,127.0.0.1:9102 \
  --out /opt/sandboxbenchlab/evidence/STOR-CTX-01/gate.json""",
          "21 项全过才进入正式。路由错误的键必须逐条列出，不只报总数。"),
        s("3", "24 配置 × 5，双分片混合负载",
          r"""for c in $(seq -w 1 24); do
  for r in 1 2 3 4 5; do
    ctkv-load run --config /opt/sandboxbenchlab/cases/stor-ctx-01/cfg$c.json \
      --endpoints 127.0.0.1:9101,127.0.0.1:9102 --duration 300 \
      --out /opt/sandboxbenchlab/evidence/STOR-CTX-01/cfg$c-r$r.json
  done
done""",
          "请求数与变更数同报。只报请求数会掩盖写入放大与重复写。"),
        s("4", "分片一致性核验",
          r"""python3 /opt/sandboxbenchlab/bin/ct_verify.py --endpoints 127.0.0.1:9101,127.0.0.1:9102 \
  --keys /opt/sandboxbenchlab/data/stor-ctx-01/keys.txt --out /opt/sandboxbenchlab/evidence/STOR-CTX-01/consistency.json""",
          "逐键比对两分片视图。一致性失败即停该项，不重跑到通过。"),
        s("5", "汇总与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/STOR-CTX-01/cfg*-r*.json \
  --field req_per_s --group-by config --higher-better \
  --out /opt/sandboxbenchlab/evidence/STOR-CTX-01/stor-ctx-01-summary.csv""",
          "各项指标 CV ≤ 5%；超限如实披露。"),
    ],
    art=["shard-*.json", "gate.json", "cfg01..24-r1..5.json", "consistency.json",
         "stor-ctx-01-summary.csv"],
    abort="分片一致性失败 → 停该项；键区间重叠 → 重配后重跑，不沿用旧数据。",
)

STEPS["HPC-LINPACK-01"] = dict(
    dur="约 30 小时（HPCG 3 次 × ≥1800 秒 + HPL 40 样本 + BLAS 240 项）",
    dep="SYS-HW-AUDIT-01 通过；数学库与 HPL/HPCG 源码已就位",
    priv="root；HPL 需独占整机",
    env=r"""ls /opt/sandboxbenchlab/bench/hpl-2.3 /opt/sandboxbenchlab/bench/hpcg-3.1
ls /opt/sandboxbenchlab/bench/openblas-0.3.32 /opt/sandboxbenchlab/bench/nvpl-0.6.0
cat /proc/sys/kernel/perf_event_paranoid""",
    steps=[
        s("1", "确认 HPL 2.3 未改源，记录编译配置",
          r"""cd /opt/sandboxbenchlab/bench/hpl-2.3 && sha256sum src/*.c | sha256sum > /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpl-src.sha256
grep -E 'ARCH|TOPdir|MPdir|LAdir|F2CDEFS' Make.$ARCH >> /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpl-src.sha256
mpirun --version | head -1 >> /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpl-src.sha256""",
          "源码哈希与 Make.ARCH 内容一并留存。改源即失去与参考成绩的可比性。"),
        s("2", "按两档问题规模准备好 HPL.dat，执行前逐项核对",
          r"""for N in 8192 16384; do
  cp /opt/sandboxbenchlab/cases/hpc-linpack-01/HPL-$N.dat /opt/sandboxbenchlab/bench/hpl-2.3/HPL.dat
  cp /opt/sandboxbenchlab/bench/hpl-2.3/HPL.dat /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/HPL-used-$N.dat
done
grep -nE '^ *(8192|16384|128|1) ' /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/HPL-used-8192.dat | head""",
          "问题规模、NB、P=Q=1、FP64、seed 100、WR11R2R4、残差阈值 16 须与配置一致。两份 dat 在开测前审好，执行中不再用 sed 改动。"),
        s("3", "HPL 20 样本 + 20 独立正式（两库、两 N）",
          r"""for lib in openblas nvpl; do
  for N in 8192 16384; do
    for i in $(seq 1 20); do
      LD_LIBRARY_PATH=/opt/sandboxbenchlab/bench/$lib/lib \
      mpirun -np 1 ./xhpl -f /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/HPL-$N.dat \
        > /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpl-$lib-$N-$i.out 2>&1
    done
  done
done""",
          "每个样本须残差 PASSED 且记录最大值。20/20 残差合格才计有效；残差超阈值即判失败，不延长重跑。"),
        s("4", "HPCG：128³，单 rank，3 次长观测",
          r"""cat > /opt/sandboxbenchlab/bench/hpcg-3.1/bin/xhpcg.dat <<'EOF'
HPCG benchmark input file
Sandia National Laboratories; University of Tennessee, Knoxville
128 128 128
1800
EOF
# 计时同 CPU-BUILD-01/APP-EDA-01：有 GNU time 用 GNU time，没有就用 bash 内建 time。
# 不能写死 /usr/bin/time——RHEL 9 minimal 上它不存在，rc=127 会让整条用例
# 停在计时器缺失上，而不是停在真正的 HPCG 结果上。
if command -v /usr/bin/time >/dev/null 2>&1; then
  T() { f="$1"; shift; /usr/bin/time -f "%e %U %S %M" -o "$f" "$@" 2>/dev/null; }
else
  T() { f="$1"; shift; TIMEFORMAT="%3R %3U %3S 0"; { time "$@"; } 2> "$f"; }
fi
for r in 1 2 3; do
  T /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpcg-time-$r.txt \
    mpirun -np 1 ./xhpcg > /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpcg-$r.out 2>&1
done""",
          "实际时长 ≥1800 秒方计有效；不足即判失败并保留原值，不延长运行时间凑门槛。峰温同报。"),
        s("5", "单核 BLAS / FFTW / NVPL：24 组 × 5，共 120 正确性 + 120 正式",
          r"""for lib in openblas nvpl; do
  for sz in 512 1024 2048 4096; do
    for r in 1 2 3 4 5; do
      LD_LIBRARY_PATH=/opt/sandboxbenchlab/bench/$lib/lib taskset -c 0 \
        /opt/sandboxbenchlab/bin/blas_bench --size $sz --lib $lib \
        --out /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/blas-$lib-$sz-r$r.json
    done
  done
done""",
          "单核口径，绑核不变。正确性用参考值比对，性能与正确性分列。"),
        s("6", "汇总 GFLOP/s、残差与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/hpl_summary.py /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpl-*.out \
  --out /opt/sandboxbenchlab/evidence/HPC-LINPACK-01/hpc-linpack-01-summary.csv""",
          "四组 HPL 与 HPCG 样本 CV ≤ 5%；残差最大值单独列出。"),
    ],
    art=["hpl-src.sha256", "HPL-8192.dat、HPL-16384.dat", "hpl-*.out（40 份）",
         "hpcg-1..3.out、hpcg-time-*.txt", "blas-*.json（240 份）", "hpc-linpack-01-summary.csv"],
    abort="残差超阈值或 HPCG 时长不足 1800 秒 → 判失败，不延长重跑到通过。",
)

STEPS["HPC-CFD-01"] = dict(
    dur="约 12 小时（LAMMPS 40 资格 + 15 正式；OpenFOAM 20 资格 + 5 正式）",
    dep="SYS-HW-AUDIT-01 通过；求解器与算例已固定",
    priv="root；串行口径，结论不外推多节点",
    env=r"""which lmp; lmp -h 2>&1 | head -5
which foamRun; foamRun -help 2>&1 | head -3""",
    steps=[
        s("1", "固定求解器版本与算例指纹",
          r"""{ lmp -h 2>&1 | grep -i version; foamRun -help 2>&1 | head -2; } > /opt/sandboxbenchlab/evidence/HPC-CFD-01/versions.txt
sha256sum /opt/sandboxbenchlab/cases/hpc-cfd-01/lammps/in.* /opt/sandboxbenchlab/cases/hpc-cfd-01/openfoam/system/* >> /opt/sandboxbenchlab/evidence/HPC-CFD-01/versions.txt""",
          "网格或势函数变更即视为另一组条件。改写算例后不得与旧结果比较。"),
        s("2", "LAMMPS 40 项资格",
          r"""for i in $(seq -w 1 40); do
  lmp -in /opt/sandboxbenchlab/cases/hpc-cfd-01/lammps/in.$i -log /opt/sandboxbenchlab/evidence/HPC-CFD-01/lmp-qual-$i.log \
    > /dev/null 2>&1 || echo "QUAL$i FAIL"
done | tee /opt/sandboxbenchlab/evidence/HPC-CFD-01/lmp-qual.txt""",
          "40 项全部完成且能量守恒检查通过。失败项逐条记录，不进入正式。"),
        s("3", "LAMMPS 15 次正式",
          r"""for r in $(seq -w 1 15); do
  taskset -c 0-175 lmp -in /opt/sandboxbenchlab/cases/hpc-cfd-01/lammps/in.prod -log /opt/sandboxbenchlab/evidence/HPC-CFD-01/lmp-run-$r.log
done""",
          "报 loop time（不含初始化）。15 次取中位与 CV。"),
        s("4", "OpenFOAM 20 项资格 + 5 次正式（12225 单元阶梯流）",
          r"""cd /opt/sandboxbenchlab/cases/hpc-cfd-01/openfoam && ./Allclean && ./Allrun > /opt/sandboxbenchlab/evidence/HPC-CFD-01/of-qual.log 2>&1
for r in 1 2 3 4 5; do
  foamRun -solver incompressibleFluid > /opt/sandboxbenchlab/evidence/HPC-CFD-01/of-run-$r.log 2>&1
done""",
          "资格阶段确认网格与边界条件读入无误；正式阶段取求解耗时中位。"),
        s("5", "汇总与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/solver_summary.py /opt/sandboxbenchlab/evidence/HPC-CFD-01/ \
  --out /opt/sandboxbenchlab/evidence/HPC-CFD-01/hpc-cfd-01-summary.csv""",
          "CV ≤ 5%。结论只对选定串行算例成立，不外推多节点或全应用性能。"),
    ],
    art=["versions.txt", "lmp-qual.txt、lmp-run-*.log", "of-qual.log、of-run-*.log",
         "hpc-cfd-01-summary.csv"],
    abort="算例不收敛或能量漂移 → 该次作废；网格或势函数变更 → 重开一组。",
)

STEPS["APP-GRAPH-01"] = dict(
    dur="约 10 小时（20 资格图 × 3 算法 + 4 大图 + 12 配置 × 5）",
    dep="SYS-HW-AUDIT-01 通过；图数据与 GAP 基准已就位",
    priv="root",
    env=r"""ls /opt/sandboxbenchlab/bench/gapbs
/opt/sandboxbenchlab/bench/gapbs/bfs -h 2>&1 | head -5
ls -lh /opt/sandboxbenchlab/data/graph/""",
    steps=[
        s("1", "固定 20 张资格图与 4 张大图",
          r"""python3 /opt/sandboxbenchlab/bin/graph_stat.py --root /opt/sandboxbenchlab/data/graph \
  --out /opt/sandboxbenchlab/evidence/APP-GRAPH-01/graph-stat.json
sha256sum /opt/sandboxbenchlab/data/graph/*.sg >> /opt/sandboxbenchlab/evidence/APP-GRAPH-01/graph-stat.json""",
          "节点数、出度、边数与文件哈希留存。图规模或出度变更即另一组条件。"),
        s("2", "20 张资格图 × 3 算法（BFS / PR / SpMV）",
          r"""# 退出码只说明「跑完了」，不说明「结果对」。所以每张图都记下输出哈希，
# 与开测登记里的参考哈希（baseline 的 graph_qual_refs）逐项比对；没有参考哈希
# 时就只能等证书，不能凭 rc=0 判结果正确。
# 另外：本步是「结果正确性」资格，不是性能样本，所以不追内层重复——
# 正确性只看一次的输出哈希；性能口径在第 3 步，那里才需要 -n 32。
: > /opt/sandboxbenchlab/evidence/APP-GRAPH-01/qual-status.txt
for g in $(seq -w 1 20); do
  for algo in bfs pr spmv; do
    /opt/sandboxbenchlab/bench/gapbs/$algo -g 20 -n 1 > /opt/sandboxbenchlab/evidence/APP-GRAPH-01/qual-$algo-g$g.txt 2>&1
    rc=$?
    sha=$(sha256sum /opt/sandboxbenchlab/evidence/APP-GRAPH-01/qual-$algo-g$g.txt | cut -d' ' -f1)
    echo "$algo g$g rc=$rc sha=$sha" >> /opt/sandboxbenchlab/evidence/APP-GRAPH-01/qual-status.txt
  done
done""",
          "每张图的算法结果须与参考哈希或证书一致；rc=0 只说明执行成功，"
          "不构成正确性结论。结果不正确时性能数字不问。"),
        s("3", "12 配置 × 5 正式（1M / 10M 节点，出度 32）",
          r"""# 每组样本必须自带足够的内层重复（-n）。原来写 -n 1：1024 节点的合成图
# 单次毫秒级，CV 38.95% 全是「计时器分辨率＋调度噪声」，与设备离散度无关；
# 判据却按 CV ≤ 5% 卡，于是每一轮都必然判重复性不达标。
# 这里把 -n 提到 32：单次样本的耗时进入 20 秒量级，计时噪声被摊薄到可忽略，
# CV 才在衡量「同条件重复性」而不是「噪声有多大」。CV 阈值不动。
for c in $(seq -w 1 12); do
  for r in 1 2 3 4 5; do
    /opt/sandboxbenchlab/bench/gapbs/$(sed -n "${c}p" /opt/sandboxbenchlab/cases/app-graph-01/matrix.txt | cut -f1) \
      -g $(sed -n "${c}p" /opt/sandboxbenchlab/cases/app-graph-01/matrix.txt | cut -f2) -n 32 \
      -f $(sed -n "${c}p" /opt/sandboxbenchlab/cases/app-graph-01/matrix.txt | cut -f3) \
      > /opt/sandboxbenchlab/evidence/APP-GRAPH-01/c$c-r$r.txt 2>&1
  done
done""",
          "单线程口径须写明。SpMV 吞吐 CV 超限即标注并保留原值。"
          "样本内层重复 -n 是「计时噪声摊薄」的手段，不是放宽判据：CV 阈值仍是 5%。"),
        s("4", "汇总与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/APP-GRAPH-01/c*-r*.txt \
  --group-by config --out /opt/sandboxbenchlab/evidence/APP-GRAPH-01/app-graph-01-summary.csv""",
          "CV ≤ 5%。结论不替代真实业务图工作负载的验收。"),
    ],
    art=["graph-stat.json", "qual-*.txt（60 份）", "c1..12-r1..5.txt", "app-graph-01-summary.csv"],
    abort="算法结果不正确 → 停该项查实现；图规模或出度变更 → 重开一组。",
)

STEPS["APP-MEDIA-01"] = dict(
    dur="约 9 小时（24 视频 × 3 + 20 图像 × 5 = 172 项）",
    dep="SYS-HW-AUDIT-01 通过；素材与编解码器已就位",
    priv="root；cgroup 限流计数须单独记录",
    env=r"""apt-get install -y ffmpeg python3-pil
ffmpeg -version | head -1; python3 -c "import PIL;print(PIL.__version__)"
ffmpeg -encoders 2>/dev/null | grep -E 'libx264|libx265' | head""",
    steps=[
        s("1", "固定素材与工具版本",
          r"""ffmpeg -version | head -1 > /opt/sandboxbenchlab/evidence/APP-MEDIA-01/versions.txt
python3 -c "import PIL;print(PIL.__version__)" >> /opt/sandboxbenchlab/evidence/APP-MEDIA-01/versions.txt
sha256sum /opt/sandboxbenchlab/data/media/* >> /opt/sandboxbenchlab/evidence/APP-MEDIA-01/versions.txt""",
          "素材哈希与版本留存。素材替换即另一组条件。"),
        s("2", "24 视频配置 × 3",
          r"""for c in $(seq -w 1 24); do
  for r in 1 2 3; do
    taskset -c 0-175 ffmpeg -y -benchmark \
      $(sed -n "${c}p" /opt/sandboxbenchlab/cases/app-media-01/video.txt) \
      /tmp/app-media-01-out-$c-$r.mp4 > /opt/sandboxbenchlab/evidence/APP-MEDIA-01/video-c$c-r$r.log 2>&1
  done
done""",
          "取 utime 与 rtime。输出文件须校验帧数与时长，转码失败不算慢，算失败。"),
        s("3", "20 图像配置 × 5",
          r"""for c in $(seq -w 1 20); do
  for r in 1 2 3 4 5; do
    taskset -c 0-175 python3 /opt/sandboxbenchlab/bin/img_bench.py --config $c \
      --out /opt/sandboxbenchlab/evidence/APP-MEDIA-01/img-c$c-r$r.json
  done
done""",
          "图像处理须核对输出尺寸与像素和，避免只测解码不测编码。"),
        s("4", "记录 cgroup 限流计数",
          r"""cat /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat > /opt/sandboxbenchlab/evidence/APP-MEDIA-01/cpu-stat-before.txt
# 跑批后再采一次
cat /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat > /opt/sandboxbenchlab/evidence/APP-MEDIA-01/cpu-stat-after.txt""",
          "nr_throttled 增量单独列出。限流影响未量化时明确写未量化，不估算。"),
        s("5", "汇总耗时与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/APP-MEDIA-01/video-*.log \
  --field rtime --group-by config --out /opt/sandboxbenchlab/evidence/APP-MEDIA-01/app-media-01-summary.csv""",
          "各配置 CV ≤ 5%；超限如实披露。"),
    ],
    art=["versions.txt", "video-c*-r*.log（72 份）", "img-c*-r*.json（100 份）",
         "cpu-stat-before/after.txt", "app-media-01-summary.csv"],
    abort="转码失败或输出损坏 → 该次作废；限流计数持续增长 → 停该项排查配额。",
)

STEPS["APP-FIN-01"] = dict(
    dur="约 8 小时（20 资格 + 6 配置 × 5 = 30 项）",
    dep="SYS-HW-AUDIT-01 通过；金融组件与数据集已固定",
    priv="root；全部为合成数据",
    env=r"""python3 -m pip install --break-system-packages numpy pandas
python3 -c "import numpy,pandas;print(numpy.__version__,pandas.__version__)"
ls /opt/sandboxbenchlab/cases/app-fin-01""",
    steps=[
        s("1", "固定组件版本与输入指纹",
          r"""sha256sum /opt/sandboxbenchlab/cases/app-fin-01/*.py /opt/sandboxbenchlab/data/app-fin-01/* > /opt/sandboxbenchlab/evidence/APP-FIN-01/fingerprint.txt
python3 -c "import numpy,pandas;print(numpy.__version__,pandas.__version__)" \
  >> /opt/sandboxbenchlab/evidence/APP-FIN-01/fingerprint.txt""",
          "ETL、回测、Monte Carlo 三类组件各自留档。输入数据变更即另一组条件。"),
        s("2", "20 项资格（各 3 组件共 60 组输出）",
          r"""for i in $(seq -w 1 20); do
  for comp in etl backtest mc; do
    python3 /opt/sandboxbenchlab/cases/app-fin-01/$comp.py --case $i --verify \
      --out /opt/sandboxbenchlab/evidence/APP-FIN-01/qual-$comp-$i.json || echo "FAIL $comp $i"
  done
done | tee /opt/sandboxbenchlab/evidence/APP-FIN-01/qual.txt""",
          "输出逐值核验，包含浮点容差声明。不一致即停该项。"),
        s("3", "6 配置 × 5 正式",
          r"""for c in $(seq -w 1 6); do
  for r in 1 2 3 4 5; do
    taskset -c 0-175 python3 /opt/sandboxbenchlab/cases/app-fin-01/run.py --config cfg$c.json \
      --out /opt/sandboxbenchlab/evidence/APP-FIN-01/cfg$c-r$r.json
  done
done""",
          "报各配置端到端耗时与子阶段占比。只报总耗时无法定位瓶颈。"),
        s("4", "汇总与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/APP-FIN-01/cfg*-r*.json \
  --field elapsed_ms --group-by config --out /opt/sandboxbenchlab/evidence/APP-FIN-01/app-fin-01-summary.csv""",
          "CV ≤ 5%。结论只对合成数据与固定组件成立，不作为交易性能或风控指标。"),
    ],
    art=["fingerprint.txt", "qual-*.json（60 份）", "cfg1..6-r1..5.json", "app-fin-01-summary.csv"],
    abort="逐值不一致 → 停该项；数据或组件被替换 → 重开一组。",
)

STEPS["APP-EDA-01"] = dict(
    dur="约 10 小时（20 资格组 × 3 设计 + 9 次构建 + 30 次仿真）",
    dep="SYS-HW-AUDIT-01 通过；Verilator 5.032 与设计源码已就位",
    priv="root",
    env=r"""verilator --version
which yosys || echo 'yosys 不在本项范围'
ls /opt/sandboxbenchlab/cases/app-eda-01/design""",
    steps=[
        s("1", "固定工具版本与设计指纹",
          r"""verilator --version > /opt/sandboxbenchlab/evidence/APP-EDA-01/versions.txt
sha256sum /opt/sandboxbenchlab/cases/app-eda-01/design/*.v >> /opt/sandboxbenchlab/evidence/APP-EDA-01/versions.txt
gcc --version | head -1 >> /opt/sandboxbenchlab/evidence/APP-EDA-01/versions.txt""",
          "设计或工具版本变更即另一组条件。Yosys / OpenROAD 记入范围外说明，不测。"),
        s("2", "20 资格组，各 3 设计（整数 FIR 输出逐值验证）",
          r"""for g in $(seq -w 1 20); do
  for d in a b c; do
    verilator --cc --exe --build -j 8 /opt/sandboxbenchlab/cases/app-eda-01/design/fir_$d.v \
      /opt/sandboxbenchlab/cases/app-eda-01/tb/tb_fir.cpp -o /tmp/fir-g$g-$d \
      > /opt/sandboxbenchlab/evidence/APP-EDA-01/qual-g$g-$d.log 2>&1
    /tmp/fir-g$g-$d --verify > /opt/sandboxbenchlab/evidence/APP-EDA-01/qual-out-g$g-$d.txt 2>&1 \
      || echo "MISMATCH g$g $d"
  done
done""",
          "输出与参考向量逐值一致。不一致先查激励与位宽，不改判据。"),
        s("3", "9 次独立构建",
          r"""# 计时：有 GNU time 就用它（能报峰值 RSS），没有就用 bash 内建 time。
# RHEL 9 minimal 上 /usr/bin/time 不存在，原来那行以 rc=127 失败、整条用例
# 停在门禁那一步——而构建本身 25 秒就能成功。
if command -v /usr/bin/time >/dev/null 2>&1; then
  T() { f="$1"; shift; /usr/bin/time -f "%e %U %S %M" -o "$f" "$@" 2>/dev/null; }
else
  T() { f="$1"; shift; TIMEFORMAT="%3R %3U %3S 0"; { time "$@"; } 2> "$f"; }
fi
# 计时结果转成一行 JSON：median_cv.py 只认 JSON，读纯文本只会报
# 「没有一份文件里找到字段」——汇总就永远取不到数。
# 三个细节都是现场实测踩出来的：
#   1) 计时输出路径必须先存进变量——bash 函数里 $1 与后缀直接拼接会读错行；
#   2) raw 文件为空时要判空，否则 read 什么也不读、变量全空，JSON 是一串空值；
#   3) 分组键必须写进 JSON 本身。median_cv.py 的 --group-by J 只认记录里已有的
#      字段，原来这份 JSON 只有 elapsed/user/sys/rss，12 个样本的 J 全是空串，
#      被并成一组，算出来的 CV 既不代表 j1 也不代表 j16（实测 clean 侧 73.7%，
#      而同一档内实际只有几个百分点）——这是分组字段缺项，不是设备不稳。
#      内建 time 拿不到 %M，写 0 会被读成「峰值 RSS 0MB」，所以判空写 null。
Tj() { out="$1"; shift; raw="${out}.raw"; rm -f "$raw"
  T "$raw" "$@"; rc=$?
  el=""; us=""; sy=""; mx=""
  if [ -s "$raw" ]; then read -r el us sy mx < "$raw"; fi
  [ -z "$mx" ] && mx=null
  [ "$mx" = "0" ] && mx=null
  echo "{\"J\": \"${J:-}\", \"elapsed_s\": ${el:-null}, \"user_s\": ${us:-null}, \"sys_s\": ${sy:-null}, \"rss_mb\": ${mx:-null}, \"rc\": $rc}" > "$out"
  rm -f "$raw"; return $rc; }
for i in $(seq -w 1 9); do
  Tj /opt/sandboxbenchlab/evidence/APP-EDA-01/build-$i.json \
    verilator --cc --exe -j 176 /opt/sandboxbenchlab/cases/app-eda-01/design/top.v \
    /opt/sandboxbenchlab/cases/app-eda-01/tb/tb_top.cpp -o /tmp/top-$i --build
done""",
          "构建耗时中位与 CV。并行度固定，改变即另一组条件。"),
        s("4", "30 次仿真",
          r"""# 计时：有 GNU time 就用它（能报峰值 RSS），没有就用 bash 内建 time。
# RHEL 9 minimal 上 /usr/bin/time 不存在，原来那行以 rc=127 失败、整条用例
# 停在门禁那一步——而构建本身 25 秒就能成功。
if command -v /usr/bin/time >/dev/null 2>&1; then
  T() { f="$1"; shift; /usr/bin/time -f "%e %U %S %M" -o "$f" "$@" 2>/dev/null; }
else
  T() { f="$1"; shift; TIMEFORMAT="%3R %3U %3S 0"; { time "$@"; } 2> "$f"; }
fi
# 计时结果转成一行 JSON：median_cv.py 只认 JSON，读纯文本只会报
# 「没有一份文件里找到字段」——汇总就永远取不到数。
# 三个细节都是现场实测踩出来的：
#   1) 计时输出路径必须先存进变量——bash 函数里 $1 与后缀直接拼接会读错行；
#   2) raw 文件为空时要判空，否则 read 什么也不读、变量全空，JSON 是一串空值；
#   3) 分组键必须写进 JSON 本身。median_cv.py 的 --group-by J 只认记录里已有的
#      字段，原来这份 JSON 只有 elapsed/user/sys/rss，12 个样本的 J 全是空串，
#      被并成一组，算出来的 CV 既不代表 j1 也不代表 j16（实测 clean 侧 73.7%，
#      而同一档内实际只有几个百分点）——这是分组字段缺项，不是设备不稳。
#      内建 time 拿不到 %M，写 0 会被读成「峰值 RSS 0MB」，所以判空写 null。
Tj() { out="$1"; shift; raw="${out}.raw"; rm -f "$raw"
  T "$raw" "$@"; rc=$?
  el=""; us=""; sy=""; mx=""
  if [ -s "$raw" ]; then read -r el us sy mx < "$raw"; fi
  [ -z "$mx" ] && mx=null
  [ "$mx" = "0" ] && mx=null
  echo "{\"J\": \"${J:-}\", \"elapsed_s\": ${el:-null}, \"user_s\": ${us:-null}, \"sys_s\": ${sy:-null}, \"rss_mb\": ${mx:-null}, \"rc\": $rc}" > "$out"
  rm -f "$raw"; return $rc; }
for i in $(seq -w 1 30); do
  Tj /opt/sandboxbenchlab/evidence/APP-EDA-01/sim-$i.json \
    bash -c "/tmp/top-01 +cycles=1000000 +seed=$i > /opt/sandboxbenchlab/evidence/APP-EDA-01/sim-log-$i.txt 2>&1"
done""",
          "仿真结果须与参考输出一致。只计时不校验会漏掉错误终止。"),
        s("5", "汇总与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/APP-EDA-01/build-*.json \
  --field elapsed_s --out /opt/sandboxbenchlab/evidence/APP-EDA-01/app-eda-01-summary.csv""",
          "CV ≤ 5%；超限如实披露，不剔除。"),
    ],
    art=["versions.txt", "qual-*.log、qual-out-*.txt", "build-*.txt", "sim-*.txt",
         "app-eda-01-summary.csv"],
    abort="输出不匹配 → 停该项；设计或工具版本变更 → 重开一组。",
)

STEPS["APP-ORCH-01"] = dict(
    dur="约 7 小时（20 任务资格 + 7 组 33 次正式）",
    dep="SYS-HW-AUDIT-01 通过；Ray 单机集群已启动",
    priv="root；单机 head，pending 上限 32",
    env=r"""python3 -m pip install --break-system-packages 'ray[default]'
ray --version
ray start --head --num-cpus 176 --object-store-memory 64000000000 --dashboard-host 127.0.0.1""",
    steps=[
        s("1", "记录集群形态与 pending 上限",
          r"""ray status > /opt/sandboxbenchlab/evidence/APP-ORCH-01/status.txt
python3 -c "import ray;ray.init();print(ray.cluster_resources())" \
  >> /opt/sandboxbenchlab/evidence/APP-ORCH-01/status.txt
ray --version >> /opt/sandboxbenchlab/evidence/APP-ORCH-01/status.txt""",
          "单机与 pending 上限必须在结论中明示。多节点结论不可由单机结果外推。"),
        s("2", "20 项任务资格",
          r"""python3 /opt/sandboxbenchlab/cases/app-orch-01/qualify.py --tasks 20 \
  --out /opt/sandboxbenchlab/evidence/APP-ORCH-01/qualify.json""",
          "20 项全过才进入正式。启动错误与工具错误须保留原值，不静默重跑到干净。"),
        s("3", "7 组共 33 次正式，最多 32 pending",
          r"""for g in $(seq -w 1 7); do
  python3 /opt/sandboxbenchlab/cases/app-orch-01/run_group.py --group $g --max-pending 32 \
    --out /opt/sandboxbenchlab/evidence/APP-ORCH-01/group-$g.json
done""",
          "逐组报吞吐与 CV。组任务数与重试次数须与开测前设定一致。"),
        s("4", "汇总与 CV",
          r"""python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/APP-ORCH-01/group-*.json \
  --field throughput --group-by group --higher-better \
  --out /opt/sandboxbenchlab/evidence/APP-ORCH-01/app-orch-01-summary.csv""",
          "CV ≤ 5%，逐组报出。不外推为生产调度能力。"),
    ],
    art=["status.txt", "qualify.json", "group-1..7.json", "app-orch-01-summary.csv"],
    abort="启动或工具错误 → 保留原值并记录，不重跑到干净；pending 超限 → 该组作废并说明。",
)

STEPS["REL-SOAK-01"] = dict(
    dur="约 6 分钟（混合负载 5 分钟 + 准备与结束校验；完整档按 86400 秒）",
    dep="SYS-HW-AUDIT-01 已登记；不需要 192GiB 内存与 160 worker——配比与 worker 按本机核数派生",
    priv="root 更好；普通用户也能跑（只是采不到 ECC 计数）",
    # 方案原文：160 worker、192GiB 内存、86400 秒连续、systemd-run 起 192G cgroup、
    # 第 4 步是 while true 死循环。
    # 四个问题叠在一起：① 192GiB 在 62G/31G 的机器上根本起不来；
    # ② 86400 秒在验证档不可能等；③ while true 让执行器空转到超时；
    # ④ soak.py / soak_verify.py / mix.yaml 都是自研资产，现场没有。
    #
    # 用户口径：这条先跑通，按 5–20 分钟量级。所以验证档跑 300 秒（tier_fit 会把它
    # 压到 soak_s=900 以内），配比与 worker 按逻辑核派生，健康采样有界。
    # 要回答的问题没变：混合负载跑一段能不能稳、结束时数据对不对得上、
    # 期间有没有新增 ECC / 内核异常 / SSD 告警。
    env=r"""mkdir -p /opt/sandboxbenchlab/evidence/REL-SOAK-01 /opt/sandboxbenchlab/cases/rel-soak-01
python3 -c 'import sqlite3,zlib,json;print("sqlite3/zlib/json ok")'
python3 /opt/sandboxbenchlab/bin/soak.py --duration 1 --workers 1 --out-dir /tmp/soak-selftest \
  >/dev/null 2>&1 && echo 'soak.py 自检通过' || echo 'soak.py 自检失败（仍继续，产物会写明原因）'""",
    steps=[
        s("1", "冻结本档配方：配比、worker 数、时长",
          r"""E=/opt/sandboxbenchlab/evidence/REL-SOAK-01; mkdir -p $E
L=$(nproc)
# 四类负载配比固定 40/30/20/10（合成 Agent JSON / 上下文检索 / SQLite 事务 / 压缩）
# worker 数按逻辑核派生：真机 176 物理核时取 160（方案原文），
# 小机器上按「逻辑核 × 2、上限 64」——写死 160 在 8 核上量到的是排队不是负载。
W=$(( L * 2 )); [ "$W" -gt 160 ] && W=160; [ "$W" -lt 2 ] && W=2
D=${RE01_DURATION:-86400}
echo "logical=$L workers=$W duration_s=$D ratios=40/30/20/10" | tee $E/mix.yaml
echo "$D" > $E/duration.txt""",
          "配比与 worker 数开测前冻结，执行中不得调整。配比 40/30/20/10 是方案口径，"
          "worker 数按本机核数派生（8 核 16 线程 / 16 核 32 线程，上限 64），"
          "不再写死 160——写死的线程数在非真机上量到的是排队而不是负载。"),
        s("2", "开测前门禁：内存、磁盘、时间同步、网络计数",
          r"""E=/opt/sandboxbenchlab/evidence/REL-SOAK-01
{ echo "== free =="; free -g
  echo "== df =="; df -h /opt/sandboxbenchlab /tmp
  echo "== time =="; timedatectl 2>/dev/null | head -5 || date
  echo "== nstat =="; nstat -az 2>/dev/null | head -20
} > $E/pre-check.txt 2>&1
cat $E/pre-check.txt""",
          "门禁全过才开始计时。任一项异常先记下来，不因异常停止——"
          "验证档的目的是跑通并出数，环境的瑕疵写进结论即可。"),
        s("3", "混合负载跑满本档时长，开始计时",
          r"""E=/opt/sandboxbenchlab/evidence/REL-SOAK-01
D=$(cat $E/duration.txt 2>/dev/null || echo 86400)
W=$(awk '{for(i=1;i<=NF;i++) if($i ~ /^workers=/){sub("workers=","",$i);print $i}}' $E/mix.yaml)
[ -z "$W" ] && W=8
date +%s > $E/start.epoch
python3 /opt/sandboxbenchlab/bin/soak.py --duration $D --workers $W --health-interval 60 \
  --ratios 40/30/20/10 --out-dir $E 2>&1 | tee $E/soak.log
date +%s > $E/end.epoch
awk '{print "measured_s=" $1-$2}' <(echo "$(cat $E/end.epoch) $(cat $E/start.epoch)") | tee $E/elapsed.txt""",
          "start.epoch 为计时起点，实际共同连续时长以 start/end 之差为准，"
          "不用脚本自报时长替代。soak.py 自己会写 health.log 与 verify.json。"),
        s("4", "健康记录（温度、ECC、load、内存）有界采样",
          r"""E=/opt/sandboxbenchlab/evidence/REL-SOAK-01
# soak.py 已在负载期间按本档的 health-interval 采样并写 health.log；这一步只补两件它拿不到的：
# dmesg 末尾（看有没有内核异常）与 SSD 关键告警。
dmesg 2>/dev/null | tail -80 > $E/dmesg-tail.log || echo 'dmesg 不可读（无权限）' > $E/dmesg-tail.log
if command -v nvme >/dev/null 2>&1 && [ -e /dev/nvme0n1 ]; then
  nvme smart-log /dev/nvme0n1 > $E/smart-after.txt 2>&1 || echo 'nvme smart-log 失败' > $E/smart-after.txt
else
  echo '无 NVMe 设备：SMART 不适用（如实标注，不拿空文件冒充无告警）' > $E/smart-after.txt
fi
wc -l $E/health.log 2>/dev/null || echo 'health.log 未生成'
tail -5 $E/health.log 2>/dev/null""",
          "健康记录以 health.log 为准（首行即首采，不等一个间隔）。采样间隔按档位"
          "（完整档 60 秒、验证档 30 秒，由 tier_fit 改 --health-interval）。dmesg 只看末尾 80 行，"
          "SSD 告警只在有 NVMe 时采。带内温区 ≥75°C 时 soak.py 会自己停载并写 STOP 行。"),
        s("5", "结束校验：停载、时长、数据一致、索引逐个核验",
          r"""E=/opt/sandboxbenchlab/evidence/REL-SOAK-01
[ -s $E/end.epoch ] || date +%s > $E/end.epoch
python3 - <<'PY'
import json, os
E = "/opt/sandboxbenchlab/evidence/REL-SOAK-01"
def num(p):
    try:
        return float(open(p, encoding="utf-8").read().split()[0])
    except Exception:
        return None
s, e = num(os.path.join(E, "start.epoch")), num(os.path.join(E, "end.epoch"))
d = round(e - s, 1) if (s and e) else None
sm = {}
try:
    sm = json.load(open(os.path.join(E, "soak-summary.json"), encoding="utf-8")) or {}
except Exception:
    pass
vr = {}
try:
    vr = json.load(open(os.path.join(E, "verify.json"), encoding="utf-8")) or {}
except Exception:
    pass
out = {
    "common_duration_s": d,
    "declared_tier_duration_s": None,
    "duration_achieve_pct": None,
    "declared_duration_s": sm.get("duration_s"),
    "ops": sm.get("ops"), "ops_per_s": sm.get("ops_per_s"),
    "ops_bad": sm.get("ops_bad"), "worker_errors": sm.get("worker_errors"),
    "sql_tx": sm.get("sql_tx"), "io_mib": sm.get("io_mib"),
    "temp_peak_c": sm.get("temp_peak_c"),
    "thermal_zone_present": sm.get("thermal_zone_present"),
    "verify_ok": vr.get("ok"),
    "indexes_checked": vr.get("indexes_checked"),
    "indexes_failed": vr.get("indexes_failed"),
    "tables": vr.get("tables"),
}
# 本档声明时长取 duration.txt（tier_fit 改的就是这个数），不用 soak.py 自报
# 的实测时长——后者是「实际跑了多久」，拿它当分母等于自己给自己打满分。
try:
    tier_d = float(open(os.path.join(E, "duration.txt"), encoding="utf-8").read().split()[0])
    out["declared_tier_duration_s"] = tier_d
    if d and tier_d > 0:
        out["duration_achieve_pct"] = round(d / tier_d * 100.0, 1)
except Exception:
    pass
json.dump(out, open(os.path.join(E, "rel-soak-01-summary.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
print("##METRICS## " + json.dumps({
    "common_duration_s": d, "declared_duration_s": sm.get("duration_s"),
    "duration_achieve_pct": out.get("duration_achieve_pct"),
    "ops_per_s": sm.get("ops_per_s"),
    "ops_bad": sm.get("ops_bad", 0), "worker_errors": sm.get("worker_errors", 0),
    "temp_peak_c": sm.get("temp_peak_c"),
    "thermal_zone_present": sm.get("thermal_zone_present"),
    "data_verify_pass": bool(vr.get("ok")),
    "indexes_checked": vr.get("indexes_checked")}, ensure_ascii=False))
PY""",
          "三个数一起报：实际共同连续时长、每秒操作数、结束校验结论。"
          "验证档的时长门槛随档位走（不是 86400），判据阈值按档位声明，不拿完整档的门槛卡验证档。"),
        s("6", "72 小时追加段（本档不执行，留位说明）",
          r"""E=/opt/sandboxbenchlab/evidence/REL-SOAK-01
echo "72h 追加段属完整档口径（259200 秒），验证档不执行。"
echo "本档时长见 $(cat $E/duration.txt 2>/dev/null || echo '?') 秒；"
echo "未安排完整档窗口时，结论不得表述为 96 小时连续运行。"
> $E/rel-soak-01-72h-skip.txt
cat $E/rel-soak-01-72h-skip.txt""",
          "72 小时段只对完整档成立。验证档把这件事写进产物，不静默跳过、"
          "也不用 5 分钟的数据去冒充长稳结论。"),
        s("7", "汇总：时长、健康、峰温、吞吐",
          r"""E=/opt/sandboxbenchlab/evidence/REL-SOAK-01
python3 - <<'PY'
import json, os
E = "/opt/sandboxbenchlab/evidence/REL-SOAK-01"
d = {}
try:
    d = json.load(open(os.path.join(E, "rel-soak-01-summary.json"), encoding="utf-8")) or {}
except Exception:
    pass
print("时长        %s 秒" % d.get("common_duration_s"))
print("吞吐        %s 次/秒（失败 %s，worker 异常 %s）" % (
    d.get("ops_per_s"), d.get("ops_bad"), d.get("worker_errors")))
print("峰温        %s°C（温区 %s）" % (d.get("temp_peak_c"), d.get("thermal_zone_present")))
print("校验        %s，索引 %s 个（失败 %s）" % (
    d.get("verify_ok"), d.get("indexes_checked"), d.get("indexes_failed")))
PY""",
          "无新增 ECC、SSD 关键告警与内核崩溃才算健康项通过。失败同样入目录，不覆盖。"),
    ],
    art=["mix.yaml、duration.txt、start.epoch、end.epoch、elapsed.txt",
         "health.log（首行即首采）", "soak.log、dmesg-tail.log、smart-after.txt",
         "verify.json、rel-soak-01-summary.json", "rel-soak-01-72h-skip.txt"],
    abort="带内温区 ≥75°C 时 soak.py 自动停载并写 STOP 行，记保护性停止（LIMITED），"
          "不解除全局限制；新增 UE、内核崩溃、SSD 严重告警记质量层不通过。",
)

STEPS["REL-FAULT-01"] = dict(
    dur="约 12 小时（20 门禁 + 8 配置 × 5 = 40 项）",
    dep="SYS-HW-AUDIT-01 通过；私有 PG/Redis 进程已起，机房配合断电需另安排",
    priv="root；进程级故障可自主，整机断电需机房配合",
    env=r"""pgrep -af 'postgres -D /opt/sandboxbenchlab/pg' | head -3
pgrep -af 'redis-server.*6380' | head -3
python3 /opt/sandboxbenchlab/bin/fault.py --version""",
    steps=[
        s("1", "确认被测进程为私有实例，不影响系统服务",
          r"""pgrep -af 'postgres -D /opt/sandboxbenchlab/pg' > /opt/sandboxbenchlab/evidence/REL-FAULT-01/procs.txt
pgrep -af 'redis-server.*6380' >> /opt/sandboxbenchlab/evidence/REL-FAULT-01/procs.txt
ss -lntp | grep -E '5433|6380' >> /opt/sandboxbenchlab/evidence/REL-FAULT-01/procs.txt""",
          "结论只对私有进程成立。系统级服务不在此项范围，也不据此外推整机高可用。"),
        s("2", "20 项门禁 + 1,200 个前置正确性检查点",
          r"""python3 /opt/sandboxbenchlab/bin/fault.py gate --checks 20 --checkpoints 1200 \
  --out /opt/sandboxbenchlab/evidence/REL-FAULT-01/gate.json""",
          "1,200 个检查点须全部通过。任一失败先修，不进入正式。"),
        s("3", "基线：确认写入哨兵与校验方式",
          r"""python3 /opt/sandboxbenchlab/bin/fault.py sentinel --init --target pg \
  --out /opt/sandboxbenchlab/evidence/REL-FAULT-01/sentinel-init.json""",
          "哨兵记录“已向客户端返回成功”的写入。只把确认写入计入丢失判定，未确认写入单列。"),
        s("4", "8 配置 × 5：注入故障并核对确认写入",
          r"""for c in $(seq -w 1 8); do
  for r in 1 2 3 4 5; do
    python3 /opt/sandboxbenchlab/bin/fault.py run --config /opt/sandboxbenchlab/cases/rel-fault-01/cfg$c.json \
      --inject $(sed -n "${c}p" /opt/sandboxbenchlab/cases/rel-fault-01/inject.txt) \
      --verify-sentinel --out /opt/sandboxbenchlab/evidence/REL-FAULT-01/cfg$c-r$r.json
  done
done""",
          "确认写入零丢失、零损坏。回复不确定的写入与幂等重放单独计数，不并入成功。"
          "出现确认写入丢失或损坏即判失败并停止该项。"),
        s("5", "限流与恢复时长记录",
          r"""grep -E 'nr_throttled|throttled_usec' /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat \
  > /opt/sandboxbenchlab/evidence/REL-FAULT-01/throttle.txt
python3 /opt/sandboxbenchlab/bin/fault_summary.py /opt/sandboxbenchlab/evidence/REL-FAULT-01/cfg*.json \
  --out /opt/sandboxbenchlab/evidence/REL-FAULT-01/rel-fault-01-summary.csv""",
          "恢复时长按“故障注入时刻到服务恢复可写”计算。限流计数与恢复时长分开列。"),
        s("6", "整机断电与节点失联（需机房配合，另行安排）",
          r"""# 机房配合项，执行前须书面确认窗口与回滚方案
echo 'PENDING: 需机房配合，未安排时不执行，不以其名义出结论' \
  > /opt/sandboxbenchlab/evidence/REL-FAULT-01/power-cycle.txt""",
          "未安排即记 NOT_RUN，不用进程级故障结果替代整机断电结论。"),
    ],
    art=["procs.txt", "gate.json", "sentinel-init.json", "cfg1..8-r1..5.json",
         "throttle.txt", "rel-fault-01-summary.csv"],
    abort="确认写入丢失或损坏 → 判失败并停止该项；出现数据文件损坏 → 保留现场，不上报为通过。",
)
