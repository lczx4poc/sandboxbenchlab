# -*- coding: utf-8 -*-
"""fit_v3.py — v3 用例的「档位口径」与「能力门槛」，开发侧数据源。

由 build_catalog_v3.py 合并进 catalog：
    REQUIRES[cid] -> case["requires"]     判 BLOCKED 用（probe.readiness）
    FIT[cid]      -> case["tier_fit"]     验证档/完整档的执行口径

为什么单独一个文件、而不是写进 steps_*.py：
    步骤文件讲「怎么执行」，这里讲「换台机器跑多大」。两者改动频率不同——
    加一条用例不改档位，调一次验证档口径也不该去翻 200 步命令。

口径沿用 v2.0 验证档的既有数值，不新造一套：
    soak 86400→900 秒、大对象 64→4GiB、重复 5→3 轮、fio QD 256→32、
    确认条数 300→60。用例换了，尺子不换，两代结果才谈得上可比。

写 FIT 的规矩：
    1. subs 用命令里的字面串，必须能在 run.items 里原样找到；找不到会记
       「替换未命中」——那是命令改了、声明过期的信号，不是可以忽略的警告。
    2. 只缩规模与覆盖数量，不碰性能阈值（保持率、p99 上限、CV ≤ 5%）。
    3. 每一条都要写 note，它会出现在页面「档位适配」列和报告里。
"""
from __future__ import annotations

# ---------------------------------------------------------------- 能力门槛
# 键取自 probe.CAP_LABEL。缺任何一项即判 BLOCKED，不启动。
# 验证档能退让的（比如没有 NVMe 就不做 SMART 比对）不写进 requires，
# 而是在 FIT 里用 subs 换成留证说明——「设备没有」和「这步不做」是两件事。
#
# 逐条按「这条用例真正卡在哪」写，不写泛泛的 sysbench/python3：
# 每条 requires 都要能在页面说明列直接回答「本机缺什么、补什么能跑」。
REQUIRES = {
    # 硬件采集：只采集、不判定。dmidecode / ipmitool / nvme-cli 都是「有就多采一项」，
    # 缺了记缺项，不是「这台机器不能采」。原来写 ["nvme","bmc"]，于是所有没有
    # BMC 授权的机器、所有虚拟机都被判 BLOCKED——而这条用例本来就不可能失败。
    "SYS-HW-AUDIT-01": [],
    # CPU 基准：sysbench 是主体。原来还要 SPEC 介质（已在 SHELVE 里），
    # 现在改成 sysbench 两档（半核/全核，按逻辑核派生）。只要求 sysbench 本体。
    "CPU-BASE-01": ["sysbench"],
    # 语言运行时：任务集是自实现的（langbench.py），不再依赖 py240 / java-node。
    # 也不再要求三套运行时同时齐备——有哪套测哪套，缺的记 absent。
    "CPU-RUNTIME-01": [],
    # 编译构建：13 个任务全在宿主编译；还要能 git clone 到上游源码
    # （验证机不一定能联网装包，缺 git 或拉不到上游源码时该项即不可跑）
    "CPU-BUILD-01": ["host_gcc", "git", "net_src"],
    # STREAM 要自己编译并按 NUMA 绑定；源码与二进制都是这条用例的输入
    "MEM-BANDWIDTH-01": ["host_gcc", "numactl", "asset_stream_src", "asset_stream_bin"],
    # 探针本体缺了，第一步 `mem-lat gen` 就是 command not found
    "MEM-LATENCY-01": ["host_gcc", "asset_memlat"],
    # 核间交接与锁任务必须能按节点绑定；单 NUMA 节点机器上这项不成立
    "MEM-NUMA-01": ["numactl", "numa"],
    # 分配器采样器缺了，36 组分配采样根本跑不起来
    "MEM-ALLOC-01": ["host_gcc", "asset_allocbench"],
    "STOR-BLOCK-01": ["fio", "asset_io01"],
    # 网络两项：单机自环不作数（catalog 判据原文）
    "NET-TCP-01": ["iperf3", "net_peer"],
    "NET-RDMA-01": ["rdma"],
    # 沙箱运行时：只要 runc 在就够。Kata / Firecracker 需要 /dev/kvm，
    # 但本项选的是 runc，不选它们——「未选用的工具缺了」不该阻塞。
    # criu 只影响快照一项：缺了就记缺项，其余五项照常判。
    "SBX-RUNTIME-01": ["container"],
    # 回放器与固定轨迹集是 SBX-TRAJ-01 的输入本身，缺了就不是「跑不好」而是没东西跑
    "SBX-TRAJ-01": ["asset_replay"],
    "SBX-CODETASK-01": ["container", "asset_codebench"],
    # RL 环境与验证器
    "SBX-RL-01": ["asset_rlbench"],
    # DuckDB 本体要装（SF100 数据集另算，见文档）
    "DB-OLAP-01": ["duckdb"],
    # 样本 SQL 与 rw.sql 是 DB-OLTP-01 的判据本体：缺了连门禁都算不出来
    "DB-OLTP-01": ["pg", "db_image", "asset_db02"],
    # memtier 是官方压测器，拿 redis-benchmark 顶替会换掉口径
    "DB-KV-01": ["redis", "memtier"],
    "DB-MQ-01": ["java", "kafka"],
    # pgvector 侧要 PG，FAISS 侧要 faiss 模块
    "VEC-SEARCH-01": ["faiss", "pg"],
    "VEC-EMBED-01": ["onnx"],
    "VEC-LLM-01": ["host_gcc"],
    "VEC-GPU-01": ["gpu"],
    "VEC-GPUBACKEND-01": ["gpu", "net_peer"],
    # 存储算法：不经 gcc 也要 zstd/lz4 本体——压缩基准就是这两个工具本身
    "STOR-ALGO-01": ["host_gcc", "zstd", "lz4", "asset_st01"],
    "STOR-OBJ-01": ["s3"],
    "STOR-CTX-01": ["ctx_service"],
    "HPC-LINPACK-01": ["mpi", "host_gcc"],
    "HPC-CFD-01": ["lammps", "openfoam"],
    "APP-GRAPH-01": ["host_gcc", "asset_gapbs", "asset_gr01"],
    # 素材与配置清单是 APP-MEDIA-01 的输入本身：只有 ffmpeg 没有素材，第 1 步
    # `sha256sum /opt/sandboxbenchlab/data/media/*` 就是空匹配
    "APP-MEDIA-01": ["ffmpeg", "asset_md01"],
    # 金融组件目录是 APP-FIN-01 的输入；缺了每条命令都是 No such file
    "APP-FIN-01": ["asset_fn01"],
    "APP-EDA-01": ["verilator", "host_gcc", "asset_ed01"],
    "APP-ORCH-01": ["ray"],
    # 混合稳定性：验证档把时长压到分钟级、worker 按逻辑核派生、cgroup 不限 192GiB。
    # 原来写 ["bigmem","stress_ng"]：192GiB 与 stress-ng 都是完整档口径，
    # 62G/31G 的机器上这条用例永远 BLOCKED。验证档不需要它们——
    # soak.py 自己造混合负载，跑几分钟要的不是大内存而是能稳定采样。
    "REL-SOAK-01": [],
    "REL-FAULT-01": ["netem", "dm_error", "pg", "asset_fault"],
}

# ---------------------------------------------------------------- 搁置
# 「缺个包」用 requires；这几条是缺了补不上的东西：商业介质、需要下载数 GB 模型、
# 或者补上了也不是同一件事。搁置不是失败，是明确写「本机不做」，
# 免得每次都有人问「这条为什么不跑」。
SHELVE = {
    # CPU-BASE-01 已从搁置改为「sysbench 替代 SPEC」跑通，不再搁置。
    # 保留 VEC-LLM-01：需要数 GB GGUF 模型，补上也已不是同一件事。
    "VEC-LLM-01": "需自建 llama.cpp 并准备数 GB GGUF 模型；本机 31GiB 内存只够极小模型，"
            "测出来的 token/s 不具代表性",
}


# ---------------------------------------------------------------- 档位口径
FIT = {
    # ---------------------------------------------------------------- CPU-BASE-01
    # 两档线程 × 3 次 × 20 秒。验证档不再缩次数（CV 要 ≥2 个点才画得出），
    # 缩的是单次测量时长与编译规模：20 秒已经足够让 events/s 进稳态。
    # 原文档「SPEC 四子项 3 天 + sysbench 两档 1 小时」，现在整条 4 分钟。
    "CPU-BASE-01": {
        "verify": {
            "note": "SPEC 介质缺失 → 用 sysbench 替代（不产生 SPEC 分数）；"
                    "线程档 176/352 → 按逻辑核派生「半核/全核」；"
                    "单次 300→20 秒、重复 5→3 次；判据不判 PASS/FAIL，只报 events/s、CV、扩展比",
            "subs": [
                # 不装包：验证档用现场已有的 sysbench。装不上是镜像不可达，
                # 不是被测机没有 CPU 性能——那不该把这条用例判掉。
                ("apt-get install -y sysbench numactl util-linux",
                 "for p in sysbench python3; do command -v $p >/dev/null || "
                 "echo \"缺 $p（验证档不装包，缺了会在这条用例里暴露）\"; done"),
                # 单次 300 → 20 秒；重复 5 → 3 次。两档各一处，替换串要够独特，
                # 避免把「--threads=$H」也一起误伤（那一行两档只差变量名）。
                ("--threads=$H --time=300", "--threads=$H --time=20"),
                ("--threads=$L --time=300", "--threads=$L --time=20"),
                ("for i in 1 2 3 4 5; do\n  sysbench cpu --cpu-max-prime=20000 --threads=$H",
                 "for i in 1 2 3; do\n  sysbench cpu --cpu-max-prime=20000 --threads=$H"),
                ("for i in 1 2 3 4 5; do\n  sysbench cpu --cpu-max-prime=20000 --threads=$L",
                 "for i in 1 2 3; do\n  sysbench cpu --cpu-max-prime=20000 --threads=$L"),
            ],
        },
        # 完整档没有 tier_fit 声明：真机上该按方案原文跑 SPEC 四子项
        # （介质到位时），sysbench 两档按 176/352 原值。
    },

    # ---------------------------------------------------------------- CPU-RUNTIME-01
    # 三运行时 × 3 轮 × 64 任务（每轮约 1 秒）。验证档不再缩任务数与轮次：
    # 64 任务已经能算出稳定的 P50/P99，3 轮才能算 CV；再缩就是拿噪声当结论。
    # 缩的只有两处：温区采样从「负载期间 5 秒一次」改成「有界 90 次 × 2 秒」，
    # 缺运行时从「阻塞」改成「记 absent」。
    "CPU-RUNTIME-01": {
        "verify": {
            "note": "任务集改用自实现的 langbench.py（同语义合成负载）替代 "
                    "pyperformance 96 项 / py240 240 项 / javanode 97+46 项；"
                    "三运行时 × 64 任务 × 3 轮不缩；缺运行时记 absent，不判失败；"
                    "温区采样有界（90 次 × 2 秒），不再用 while true 空转",
            "subs": [
                # env 已经改成只 mkdir + 探测运行时，不再有 apt-get / pip install，
                # 所以原来那两条「装包改成查有没有」的替换已作废——留着它们会
                # 被记成「替换未命中」，看起来像声明过期了。
                # 任务 256 → 64、轮次 5 → 3。三处（python/java/node）各一条，
                # 但三行的 --tasks/--rounds 完全一样，用 --runtime 前缀区分。
                ("--runtime python --tasks 256 --rounds 5", "--runtime python --tasks 64 --rounds 3"),
                ("--runtime java --tasks 256 --rounds 5", "--runtime java --tasks 64 --rounds 3"),
                ("--runtime node --tasks 256 --rounds 5", "--runtime node --tasks 64 --rounds 3"),
                ("--timeout 900", "--timeout 300"),
            ],
        },
    },

    # ---------------------------------------------------------------- SBX-RUNTIME-01
    # 门禁 6 项 + 4 配置 × 3 轮 + 2 组配对，单轮容器起停 0.1~0.5 秒，全程约 3 分钟。
    # 原来 54 配置 × 5 + 18 组配对 + 20 项门禁 ≈ 20 小时，验证档按「够出六类 boolean
    # 各若干样本」的量取：4 × 3 = 12 个样本，每类都有 12 个读数，足够看出一项为假。
    "SBX-RUNTIME-01": {
        "verify": {
            "note": "门禁 20→6 项；正式 54 配置 × 5 → 4 配置 × 3 轮；配对 18→2 组；"
                    "快照分支缺 criu 时记缺项（不判失败）；容器运行时固定 runc，不要求 /dev/kvm",
            "subs": [
                # env 已改成只 mkdir + 探测 runc，没有 apt-get install 了，
                # 那条「装包改成查有没有」的替换作废。
                # 门禁 20 → 6（六类各取一个配置即可看出哪一类不成立）
                ("gate --checks 20", "gate --checks 6"),
                # 正式矩阵 54 配置 × 5 → 4 配置 × 3；配对 18 组 → 2 组
                ("for c in $(seq -w 1 54); do\n  for r in 1 2 3 4 5; do",
                 "for c in $(seq -w 1 4); do\n  for r in 1 2 3; do"),
                ("for p in $(seq -w 1 18); do", "for p in $(seq -w 1 2); do"),
                ("--rounds 5", "--rounds 3"),
            ],
        },
    },

    # ---------------------------------------------------------------- REL-SOAK-01
    # 86400 → 300 秒（soak_s 的上限是 900，这里再主动压到 5 分钟：验证档只回答
    # 「跑得通、出得来数、结束时数据对得上」，不回答「24 小时不掉链子」）。
    # worker 160 → 按逻辑核 ×2、上限 64；cgroup 192GiB → 不限（不再 systemd-run）。
    # 时长门槛随档位：86400 → 300（判据阈值在 checks 里同步改，不拿完整档门槛卡验证档）。
    "REL-SOAK-01": {
        "verify": {
            "note": "时长 86,400→300 秒；worker 160→按逻辑核×2（上限 64）；"
                    "去掉 systemd-run 的 192GiB cgroup；健康采样 60→30 秒且有界；"
                    "健康/校验判据不缩（ECC、内核异常、逐表 count、逐索引核验照旧）；"
                    "时长门槛随档位降到 300 秒",
            "subs": [
                # 时长：86400 → 300 秒。命令里是一处 `--duration $D`，D 来自 mix.yaml，
                # 所以替换的是 D 的默认值那一行——替换字面串必须能原样找到。
                ("D=${RE01_DURATION:-86400}", "D=${RE01_DURATION:-300}"),
                # 健康采样 60 → 30 秒（5 分钟窗口里 60 秒只有 5 个点）
                ("--health-interval 60", "--health-interval 30"),
                # 原来这里还有一条 systemd-run 192GiB 的替换。步骤已经去掉那段
                # （改成直接起 soak.py，不再套 cgroup scope），所以这条声明作废。
                # 留一句说明而不是留一条永不命中的替换——未命中的替换会被
                # 记进「替换未命中」，反而像是有个声明过期了。
            ],
            # 时长判据随档位：验证档不要求 86400 秒。键用 k（common_duration_s）
            # 不是 id（dur）——tier_fit 按 k 匹配。
            "checks": {"common_duration_s": 300},
        },
    },

    # ---------------------------------------------------------------- CPU-BUILD-01
    # 4 档线程 × 3 次 × clean/增量 = 24 次全量编译。验证档把线程档换成
    # 1/4/8/16（验证机 8-16 核），重复次数不缩——判据要 CV ≤ 5%，2 点算不出 CV。
    "CPU-BUILD-01": {
        "verify": {
            "note": "线程档 1/4/8/16（按验证机核数）；clean 与增量各 3 次不缩",
            "subs": [
                # 验证档不装包，改成只检查工具在不在
                ("apt-get install -y build-essential git time",
                 'for p in gcc make git; do command -v $p >/dev/null || echo "缺 $p（验证档不装包）"; done'),
                ("for J in 1 88 176 352; do",
                 "cd /opt/sandboxbenchlab/bench/zstd-1.5.7\nfor J in 1 4 8 16; do"),
                # clean / inc 两条汇总命令字段名都是 elapsed_s，同一次执行里
                # 第二条会把第一条的 median_elapsed_s 盖掉，报告只剩一个数、
                # 还看不出它是哪种构建。给两者各加前缀，键就不重合了。
                ("python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/CPU-BUILD-01/clean-j*.json \\\n"
                 "  --field elapsed_s --group-by J --out",
                 "python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/CPU-BUILD-01/clean-j*.json \\\n"
                 "  --field elapsed_s --group-by J --prefix clean_ --out"),
                ("python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/CPU-BUILD-01/inc-j*.json \\\n"
                 "  --field elapsed_s --group-by J --out",
                 "python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/CPU-BUILD-01/inc-j*.json \\\n"
                 "  --field elapsed_s --group-by J --prefix inc_ --out"),
            ],
        },
    },

    # ---------------------------------------------------------------- MEM-BANDWIDTH-01
    # 24GiB 工作集在 31GiB 虚拟机上会把系统压进 swap，测出来的不是内存带宽。
    # 2GiB 工作集仍远大于 LLC，带宽口径可比，只是绝对值不能当 24GiB 的结论。
    "MEM-BANDWIDTH-01": {
        "verify": {
            "note": "工作集 24GiB → 2GiB（ARRAY_SIZE 89478485）；布局 20 → 3 种、"
                    "每布局 5 → 3 次；armv8 编译选项换 -march=native；"
                    "STREAM 源码用包内离线副本（虚拟机常连不上 virginia.edu）",
            "subs": [
                ("apt-get install -y build-essential numactl wget",
                 'for p in gcc make numactl; do command -v $p >/dev/null || echo "缺 $p（验证档不装包）"; done'),
                ("wget -q https://www.cs.virginia.edu/stream/FTP/Code/stream.c",
                 "cp -f /opt/sandboxbenchlab/bench/stream/stream.c stream.c"),
                ("-march=armv8-a+simd", "-march=native"),
                ("-DSTREAM_ARRAY_SIZE=1073741824", "-DSTREAM_ARRAY_SIZE=89478485"),
                # 执行器每步都是独立 shell、cwd 在证据目录，./stream.v510 找不到
                ("./stream.v510", "/opt/sandboxbenchlab/bench/stream/stream.v510"),
                ("seq -w 1 20", "seq -w 1 3"),
                ("for r in 1 2 3 4 5", "for r in 1 2 3"),
            ],
            # 判据数量随工作集同步：24GiB 的期望值在 2GiB 档位下必然不过。
            # 键用 k（working_set_gib）不是 id（ws）——tier_fit 按 k 匹配。
            "checks": {"working_set_gib": 2},
        },
    },

    # ---------------------------------------------------------------- MEM-LATENCY-01
    # 98 任务 / 900 窗口 / 180 组 × 5 次 ≈ 900 组分钟级窗口，虚拟机上要跑一整天。
    "MEM-LATENCY-01": {
        "verify": {
            "note": "任务 98→12、窗口 900→30（每窗 5 秒）；180 组→6 组、每组 5→3 次；"
                    "缺 iostat/pidstat 时留证而不判失败",
            "subs": [
                ("--tasks 98 --windows 900 --window-sec 60",
                 "--tasks 12 --windows 30 --window-sec 5"),
                # /opt/sandboxbenchlab/bin 不在 PATH 里，裸命令名必然 command not found
                ("mem-lat ", "/opt/sandboxbenchlab/bin/mem-lat "),
                # 单次采样太短，CV 里量到的是调度抖动不是设备：200000 步在
                # 16MiB 工作集上只要 68ms，一次抢占就能把该组三次重跑的
                # 极差拉到 9.56%（阈值 8%），而同一台机器同一配置的其余 11 组
                # 都在 2% 以内。判据不动，把一次采样拉长到 ~0.7 秒。
                ("/opt/sandboxbenchlab/bin/mem-lat run ",
                 "/opt/sandboxbenchlab/bin/mem-lat run --steps 2000000 "),
                ("seq -w 1 180", "seq -w 1 6"),
                ("for r in 1 2 3 4 5", "for r in 1 2 3"),
                # 采样间隔跟窗口秒数走：完整档 900 窗口 × 60s，验证档 30 窗口 × 5s。
                # 采样间隔仍是 60s 的话，30 个 5 秒窗口里只落 2~3 行，
                # 标注的粒度与窗口对不上，interference 的窗口序号会全挤在末尾。
                ("INTERF_SEC:-60}", "INTERF_SEC:-5}"),
            ],
        },
    },

    # ---------------------------------------------------------------- MEM-ALLOC-01
    # 36 配置 × 5 次 = 180 次分配采样，每次 batch 1000；验证档缩配置与轮次，
    # 但**不缩 batch**——batch 是内层重复量，缩了就把计时噪声算进 CV。
    # alloc_ns = alloc_s*1e9/batch：一次调度抢占 T 摊到每次分配上是 T/batch，
    # batch 200 时的抖动是 batch 1000 的 5 倍。APP-GRAPH-01 的 -n 1 是同一个错，
    # v3.7.0 已改成 -n 32，MEM-ALLOC-01 这里却把 batch 降到 200，方向反了。
    # 实测 18 次 batch=1000 只用 3 秒，恢复上来不拖慢验证档。CV 阈值不动。
    "MEM-ALLOC-01": {
        "verify": {
            "note": "36 配置→6 配置；每配置 5 次不缩（CV 是判据本体，3 个样本估出的 "
                    "CV 本身就抖，缩了这一档就判不准）；batch 保持 1000；"
                    "无 perf 时把 TLB 计数换成留证说明，不删该步",
            "subs": [
                # 整段先替换：这段里含 --batch 1000，放到后面会被单点替换打断
                ("perf stat -e page-faults,dTLB-load-misses,iTLB-load-misses,minor-faults,major-faults \\\n"
                 "  -o /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/perf-c01.txt -- allocbench run --config 01 --batch 1000",
                 "if command -v perf >/dev/null 2>&1; then "
                 "perf stat -e page-faults,minor-faults -o /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/perf-c01.txt "
                 "-- allocbench run --config 01 --batch 1000; "
                 "else echo '无 perf：本档不采 TLB/缺页计数，页大小与 THP 另见 pagesize.txt' "
                 "> /opt/sandboxbenchlab/evidence/MEM-ALLOC-01/perf-c01.txt; fi"),
                ("apt-get install -y numactl linux-tools-generic",
                 'for p in numactl taskset; do command -v $p >/dev/null || echo "缺 $p（验证档不装包）"; done'),
                ("seq -w 1 36", "seq -w 1 6"),
                ("allocbench ", "/opt/sandboxbenchlab/bin/allocbench "),
                # 重复次数不缩：6 配置 × 5 次在本档只要 2~3 秒，
                # 省这点时间换来的是「CV 到底反映设备还是反映样本量」说不清。
            ],
        },
    },

    # ---------------------------------------------------------------- STOR-ALGO-01
    # 1GiB 测试向量 × 每次 30 秒的 openssl speed，在虚拟机上要跑一小时。
    "STOR-ALGO-01": {
        "verify": {
            "note": "测试向量 1GiB→128MiB；openssl 每项 30→3 秒、zstd -i30→-i3、"
                    "lz4 -i10→-i1；重复 5→3 次；门禁仍 25 项（判据按 25 项卡）",
            "subs": [
                ("apt-get install -y openssl zstd lz4 xxhash libisal-dev",
                 'for p in openssl zstd lz4; do command -v $p >/dev/null || echo "缺 $p（验证档不装包）"; done'),
                ("head -c 1073741824", "head -c 134217728"),
                ("rand-1g.bin", "rand-128m.bin"),
                ("-seconds 30", "-seconds 3"),
                ("-i30", "-i3"),
                ("-i10", "-i1"),
                ("for r in 1 2 3 4 5", "for r in 1 2 3"),
            ],
        },
    },

    # ---------------------------------------------------------------- APP-GRAPH-01
    # 资格图 2^20 节点、配置矩阵 12 条 × 5 次，Python 版内核在虚拟机上跑不完。
    "APP-GRAPH-01": {
        "verify": {
            "note": "资格图 20→4 张、规模 2^20→2^12；配置矩阵 12→4 条；"
                    "重复 5 次与内层 -n 32 都不缩（CV 是判据本体，样本少了它就不准）；"
                    "内核改绝对路径（执行器工作目录不是 bench/gapbs）",
            "subs": [
                ("seq -w 1 20", "seq -w 1 4"),
                ("-g 20 -n 1", "-g 12 -n 1"),
                ("seq -w 1 12", "seq -w 1 4"),
            ],
        },
    },

    # ---------------------------------------------------------------- DB-OLTP-01
    # SF1000 建库在虚拟机上以小时计，开放到达 256 客户端 × 300 秒 × 9 组更跑不动。
    "DB-OLTP-01": {
        "verify": {
            "note": "SF 100→3、1000→10；正式测量 300→20 秒；开环客户端 256→32；"
                    "启动改本机 initdb + postgres 用户（不用 systemd-run 的 96GiB cgroup）；"
                    "RATE_MAX 现场实测同一负载（SF1000 读写无限速），不用只读闭环基准代填",
            "subs": [
                # 整段替换要放在最前：下面的单点替换会改动这段里的路径与参数
                ("systemd-run --scope -p MemoryHigh=64G -p MemoryMax=96G --unit=pg-sandboxbenchlab \\\n"
                 "  numactl --cpunodebind=0 --physcpubind=4-9 \\\n"
                 "  /usr/lib/postgresql/18/bin/postgres -D /opt/sandboxbenchlab/pg/data -p 5433 \\\n"
                 "  > /opt/sandboxbenchlab/evidence/DB-OLTP-01/postgres.log 2>&1 &",
                 "mkdir -p /opt/sandboxbenchlab/pg/data; chown -R postgres:postgres /opt/sandboxbenchlab/pg\n"
                 "test -s /opt/sandboxbenchlab/pg/data/PG_VERSION || "
                 "su -s /bin/sh postgres -c \"initdb -D /opt/sandboxbenchlab/pg/data -U postgres --auth=trust\" "
                 "> /opt/sandboxbenchlab/evidence/DB-OLTP-01/initdb.log 2>&1\n"
                 "su -s /bin/sh postgres -c \"postgres -D /opt/sandboxbenchlab/pg/data -p 5433 -k /tmp\" \\\n"
                 "  > /opt/sandboxbenchlab/evidence/DB-OLTP-01/postgres.log 2>&1 &"),
                ("/usr/lib/postgresql/18/bin/postgres", "postgres"),
                ("apt-get install -y postgresql-client numactl systemd",
                 'for p in pgbench psql initdb postgres numactl; do command -v $p >/dev/null '
                 '|| echo "缺 $p（验证档不装包）"; done'),
                # 先 1000 再 100：不然 -s 100 会把 -s 1000 改成一个四不像
                ("-s 1000", "-s 10"),
                ("-s 100", "-s 3"),
                ("-T 300", "-T 20"),
                ("-T 10", "-T 2"),
                ("-c 256 -j 16", "-c 32 -j 8"),
                ("taskset -c 10,11", "taskset -c 0,1"),
                # initdb 之后只有 postgres 角色，OS 用户 root 直连会被拒
                ("-h /tmp -p 5433", "-h /tmp -p 5433 -U postgres"),
                # 基准来源不再需要替换：正本与验证档都改成「现场实测同一负载」，
                # 上面那条 -c/-T 替换对饱和基准与开环测量同时生效，尺子与被测量同缩。
                # （旧版这里替换的「从只读闭环日志代填 RATE_MAX」正是 95% 档只到
                #  37.5% 的根因，已从步骤里删掉，替换声明随之作废。）
            ],
        },
    },

    # 10 项 CRC32C 冒烟 + 128GiB 预写 + 24 配置 × 5 + 131 项
    "STOR-BLOCK-01": {
        "verify": {
            "note": "冒烟 3 项 × 128MiB；预写 1GiB；4K 读写、配置矩阵 6 条；"
                    "单次 20 秒；每配置 5 次不缩（CV 是判据本体，3 个样本估出的 CV 本身抖）；"
                    "io_uring 换 libaio（部分虚拟机内核未开）",
            "subs": [
                # 验证档用单独一份 6 条清单：24 条的前 6 条全是 4K 随机读，
                # 只跑那 6 条等于没有写场景，结论覆盖不到一半的判据。
                ("/opt/sandboxbenchlab/cases/stor-block-01/matrix.txt",
                 "/opt/sandboxbenchlab/cases/stor-block-01/matrix.verify.txt"),
                # 冒烟：10 项 → 3 项
                ("seq -w 1 10", "seq -w 1 3"),
                # 冒烟单文件：2GiB → 128MiB（冒烟只验读写链路，不测带宽）
                ("--size=2G", "--size=128M"),
                # 预写：128GiB → 1GiB。测试卷就 1GiB，后续所有配置都在这 1GiB 上跑，
                # 再大就不是"缩小规模"，是这台虚拟机放不下。
                ("--size=128G", "--size=1G"),
                # 重复次数不缩：判据是 CV，5 个样本比 3 个稳得多。
                # 本档 6 条配置 × 5 次 × 20 秒 ≈ 10 分钟，这个代价换来的是
                # 「超限是设备抖还是样本太少」说得清。
                # 单次测量窗口：300 → 20 秒。虚拟机上 4K 随机写入几十 MB/s，
                # 20 秒已经能取到稳定窗口；60 秒会让 24 → 6 条配置仍要跑十几分钟。
                ("--runtime=300", "--runtime=20"),
                # 配置矩阵条数：24 → 6
                ("seq -w 1 24", "seq -w 1 6"),
                # 虚拟机上 io_uring 常被禁；libaio 是同语义的保守替代
                ("--ioengine=io_uring", "--ioengine=libaio"),
                # 虚拟机没有 NVMe：SMART 前后比对换成留证说明，不去调不存在的设备
                ("nvme smart-log /dev/nvme0n1 > /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-before.txt",
                 "echo '无 NVMe 设备：SMART 不适用（验证档）' "
                 "> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-before.txt"),
                ("nvme smart-log /dev/nvme0n1 > /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-after.txt",
                 "echo '无 NVMe 设备：SMART 不适用（验证档）' "
                 "> /opt/sandboxbenchlab/evidence/STOR-BLOCK-01/smart-after.txt"),
            ],
            # 覆盖数量随规模同步缩：跑 3 项冒烟，门禁就不能还等 10 项
            "checks": {"crc_smoke_pass": 3},
        },
        # 完整档不声明 = 按原值跑：真机上就该 10 项、128GiB、24 配置 × 5
    },

    # ---------------------------------------------------------------- APP-MEDIA-01
    # 24 段视频 × 3 + 20 张图像 × 5 = 172 项。验证档缩到 4 + 4，
    # 重复次数不缩——判据本体就是「同一配置重跑的 CV」，2 个点算不出 CV。
    "APP-MEDIA-01": {
        "verify": {
            "note": "视频 24→4 配置、图像 20→4 配置；重复 3/5 次不缩；"
                    "绑核 0-175→0-7；汇总改 app-media-01_summary.py（ffmpeg 的 bench 行不是 JSON）",
            "subs": [
                ("seq -w 1 24", "seq -w 1 4"),
                ("seq -w 1 20", "seq -w 1 4"),
                # 重复次数不缩：CV 是判据本体。视频侧本来就是 3 次，图像侧 5 次
                # 在 4 条配置下只有 20 次轻量调用，省这点时间换来的是
                # 「超限是设备抖还是样本太少」说不清。
                ("taskset -c 0-175", "taskset -c 0-7"),
                # 验证机上没有 sandboxbenchlab.slice：原命令直接 cat 不存在的文件，
                # 整步 rc≠0，会被判成执行失败。改成「有就采、没有就如实写没采」。
                ("cat /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat "
                 "> /opt/sandboxbenchlab/evidence/APP-MEDIA-01/cpu-stat-before.txt\n"
                 "# 跑批后再采一次\n"
                 "cat /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat "
                 "> /opt/sandboxbenchlab/evidence/APP-MEDIA-01/cpu-stat-after.txt",
                 "S=/sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat\n"
                 "if [ -f $S ]; then\n"
                 "  cat $S > /opt/sandboxbenchlab/evidence/APP-MEDIA-01/cpu-stat-before.txt\n"
                 "else\n"
                 "  echo '无 sandboxbenchlab.slice：本轮 cgroup 限流计数未采（如实标注，不补 0）' "
                 "> /opt/sandboxbenchlab/evidence/APP-MEDIA-01/cpu-stat-before.txt\n"
                 "fi"),
                # 汇总：ffmpeg -benchmark 打在日志里的是 `bench: ... rtime=12.9s`，
                # 纯文本；median_cv 只认 JSON，原命令一次都取不到数（返回 3）。
                ("python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/APP-MEDIA-01/video-*.log \\\n"
                 "  --field rtime --group-by config --out "
                 "/opt/sandboxbenchlab/evidence/APP-MEDIA-01/app-media-01-summary.csv",
                 "python3 /opt/sandboxbenchlab/bin/app-media-01_summary.py --dir /opt/sandboxbenchlab/evidence/APP-MEDIA-01 \\\n"
                 "  --out /opt/sandboxbenchlab/evidence/APP-MEDIA-01/app-media-01-summary.csv"),
            ],
        },
    },

    # ---------------------------------------------------------------- APP-ORCH-01
    # 7 组 33 次正式 + 20 项资格。验证档缩到 2 组、4 项资格，
    # 但「每组多次」不缩——判据是同一组重跑的吞吐 CV。
    "APP-ORCH-01": {
        "verify": {
            "note": "资格 20→4 项；正式 7→2 组；max-pending 32 与每组 3 次不缩；"
                    "单机没有集群，ray status 不可用时不中断（该项只测单机调度）",
            "subs": [
                # 环境准备：完整档要在真机上装 ray 并起 head（176 核、64GiB 对象存储）。
                # 验证档不装包、不起 head：
                #   - `--num-cpus 176` / `--object-store-memory 64G` 在 8~16 核、
                #     31GiB 的机器上本就不成立；
                #   - head 的 GCS 默认占 6379，常被本机 redis 占着，
                #     冲突时 ray.init 直接抛 RuntimeError，看起来像 Ray 坏了。
                # 各脚本自己 ray.init(gcs_server_port=0) 起本地集群，端口随机。
                ("python3 -m pip install --break-system-packages 'ray[default]'\n"
                 "ray --version\n"
                 "ray start --head --num-cpus 176 --object-store-memory 64000000000 "
                 "--dashboard-host 127.0.0.1",
                 "python3 -c \"import ray;print('ray',ray.__version__)\"\n"
                 "ray --version 2>/dev/null || true\n"
                 "# 验证档不起 head 集群：由用例脚本 ray.init 自起（GCS 端口随机）"),
                # 单机上 `ray status` 要连 GCS，没起集群时返回非零，
                # 原命令会让整个第 1 步 rc≠0。改成「不可用就如实写一句」。
                ("ray status > /opt/sandboxbenchlab/evidence/APP-ORCH-01/status.txt",
                 "ray status > /opt/sandboxbenchlab/evidence/APP-ORCH-01/status.txt 2>&1 || "
                 "echo '单机无集群：ray status 不可用（本项只测单机调度）' "
                 "> /opt/sandboxbenchlab/evidence/APP-ORCH-01/status.txt"),
                ("--tasks 20", "--tasks 4"),
                ("seq -w 1 7", "seq -w 1 2"),
                # 每组的吞吐要算 CV，就必须有 ≥2 个样本。原文每个组只跑一次
                # （7 组共 33 次是按组内的多配置摊的），汇总按 group 分组后
                # 每组只剩 1 个点，CV 永远算不出来，重复性层只能挂「待确认」。
                # 这里给每组补到 3 次，配置与 max-pending 都不动。
                ("python3 /opt/sandboxbenchlab/cases/app-orch-01/run_group.py --group $g --max-pending 32 \\\n"
                 "    --out /opt/sandboxbenchlab/evidence/APP-ORCH-01/group-$g.json",
                 "for r in 1 2 3; do\n"
                 "    python3 /opt/sandboxbenchlab/cases/app-orch-01/run_group.py --group $g --max-pending 32 \\\n"
                 "      --out /opt/sandboxbenchlab/evidence/APP-ORCH-01/group-$g-r$r.json\n"
                 "  done"),
            ],
        },
    },

    # ---------------------------------------------------------------- APP-FIN-01
    # 20 项资格 × 3 组件 + 6 配置 × 5 正式。验证档缩到 4 项资格、2 配置，
    # 重复 3 次——判据是同一配置重跑的耗时 CV，2 个点算不出 CV。
    "APP-FIN-01": {
        "verify": {
            "note": "资格 20 项与正式配置 6 组都不缩（质量层要 60 组逐值输出）；"
                    "重复 5→3 次；首步先建合成数据（否则 sha256sum 空匹配）；"
                    "cfg 改绝对路径（执行器工作目录是证据目录）",
            "subs": [
                # 首步：数据要先生成，不然 `sha256sum /opt/sandboxbenchlab/data/app-fin-01/*`
                # 空匹配返回非零；numpy/pandas 只是版本指纹，缺了不该中断。
                ('sha256sum /opt/sandboxbenchlab/cases/app-fin-01/*.py /opt/sandboxbenchlab/data/app-fin-01/* '
                 '> /opt/sandboxbenchlab/evidence/APP-FIN-01/fingerprint.txt\n'
                 'python3 -c "import numpy,pandas;print(numpy.__version__,'
                 'pandas.__version__)" \\\n'
                 '  >> /opt/sandboxbenchlab/evidence/APP-FIN-01/fingerprint.txt',
                 "python3 -c \"import sys;sys.path.insert(0,'/opt/sandboxbenchlab/cases/app-fin-01');"
                 "import app_fin_01_lib;app_fin_01_lib.ensure_data()\"\n"
                 "sha256sum /opt/sandboxbenchlab/cases/app-fin-01/*.py /opt/sandboxbenchlab/data/app-fin-01/* "
                 "> /opt/sandboxbenchlab/evidence/APP-FIN-01/fingerprint.txt\n"
                 "python3 -c \"import numpy,pandas;print(numpy.__version__,"
                 "pandas.__version__)\" "
                 ">> /opt/sandboxbenchlab/evidence/APP-FIN-01/fingerprint.txt 2>/dev/null || "
                 "echo '未装 numpy/pandas：三个组件按标准库实现，结论不受其影响' "
                 ">> /opt/sandboxbenchlab/evidence/APP-FIN-01/fingerprint.txt"),
                # 资格组数与正式配置都不缩：质量层核验器要求 60 组逐值输出
                # （20 项 × 3 组件），缩到 12 份它会直接判「样本不足」，
                # 那就把用例测成未确认了。这三处属于「测什么」，不动。
                ("for r in 1 2 3 4 5", "for r in 1 2 3"),
                ("taskset -c 0-175", "taskset -c 0-7"),
                # 相对路径：执行器的工作目录是证据目录，cfg$c.json 在那里不存在
                ("--config cfg$c.json", "--config /opt/sandboxbenchlab/cases/app-fin-01/cfg$c.json"),
            ],
        },
    },
    "SBX-RL-01": {
        "verify": {
            "note": "资格 20 项不缩（逐值核对是门禁，缩了就不叫资格）；"
                    "正式配置 8→4；重复 5 次不缩；"
                    "指纹步改指 envs/（环境模块本体在 envs/，没有 env/ 这个目录）",
            "subs": [
                # 用例原文按 env/*.py 记指纹，而 rlbench 加载的是 envs/。
                # 两处指向同一个目录更省事，但指纹就记不到「实际加载的那份」，
                # 所以直接把指纹步改到 envs/，不另造一份副本。
                ("sha256sum /opt/sandboxbenchlab/cases/sbx-rl-01/verifier.py /opt/sandboxbenchlab/cases/sbx-rl-01/env/*.py",
                 "sha256sum /opt/sandboxbenchlab/cases/sbx-rl-01/verifier.py /opt/sandboxbenchlab/cases/sbx-rl-01/envs/*.py"),
                ("seq -w 1 8", "seq -w 1 4"),
                # 裸命令名不在 PATH 上：/opt/sandboxbenchlab/bin 只有环境步 cd 进去过，
                # 后面每一步的工作目录都是证据目录。第 2/3 步因此 rc=127。
                ("rlbench ", "/opt/sandboxbenchlab/bin/rlbench "),
                # 指纹步最后一行读 gymnasium 版本。验证档的环境是纯整数确定性
                # 环境（不依赖 gymnasium），没装这一行就 rc=1，整步判失败，
                # 后面的资格与吞吐全不跑——一行可选的版本信息不该有这种权力。
                ('python3 -c "import gymnasium;print(gymnasium.__version__)" '
                 ">> /opt/sandboxbenchlab/evidence/SBX-RL-01/fingerprint.txt 2>/dev/null",
                 'python3 -c "import gymnasium;print(gymnasium.__version__)" '
                 ">> /opt/sandboxbenchlab/evidence/SBX-RL-01/fingerprint.txt 2>/dev/null "
                 '|| echo "gymnasium 未安装（验证档为纯整数确定性环境，不依赖它）" '
                 ">> /opt/sandboxbenchlab/evidence/SBX-RL-01/fingerprint.txt"),
                # 用例写的 env/*.py 本意是 envs/，上面的指纹替更换掉之后，
                # 这里只剩正式命令里可能出现的裸名。
            ],
        },
    },
    "APP-EDA-01": {
        "verify": {
            # 这条在验证档只改一处「怎么编」，不改「测什么」：
            # 20 组 × 3 设计的逐值核验是质量层本体，缩了核验器会直接判
            # 「仅 N 份核验输出，方案要求 60 组」——那等于把用例测成未确认。
            "note": "20 组 × 3 设计不缩（逐值核验是质量层本体，缩到 60 份以下"
                    "核验器会判样本不足）；9 次构建与 30 次仿真不缩；"
                    "只把 -j 176 改成 -j 8（8/16 核上开 176 个编译线程只会互相抢）",
            "subs": [
                ("-j 176", "-j 8"),
                # 第 3 步 9 次构建的产物是 /tmp/top-$i，而 seq -w 1 9 的宽度是 1，
                # 生成的是 top-1…top-9；第 4 步却按 seq -w 1 30 的宽度取 /tmp/top-01，
                # 直接 rc=127（文件不存在）→ 保护性停止。把第 3 步的序列补成两位。
                ("for i in $(seq -w 1 9); do", "for i in $(seq -w 01 09); do"),
                # 9 次构建共用同一个 obj_dir：第 1 次冷编译，后 8 次全是增量，
                # 耗时差一个数量级（实测 CV 65.6%）。这里测的是「构建耗时」，
                # 不是「增量构建耗时」，所以每次先清掉 obj_dir 再编。
                ("Tj /opt/sandboxbenchlab/evidence/APP-EDA-01/build-$i.json \\\n    verilator",
                 "rm -rf obj_dir; Tj /opt/sandboxbenchlab/evidence/APP-EDA-01/build-$i.json \\\n    verilator"),
                # 必须显式指定顶层模块：三份设计的模块名都叫 fir，但文件名是
                # fir_a/fir_b/fir_c。Verilator 会拿文件名去当顶层，生成的类名
                # 就是 Vfir_a，而 tb 里 include 的是 Vfir.h → 编译期 fatal error
                # 「Vfir.h: No such file」。

                # 只对第 2 步（按 fir_$d.v 逐份编）加，第 3 步编的是 top.v，
                # 顶层就该是 top，加了反而错。
                ("verilator --cc --exe --build -j 8 /opt/sandboxbenchlab/cases/app-eda-01/design/fir_",
                 "verilator --top-module fir --cc --exe --build -j 8 "
                 "/opt/sandboxbenchlab/cases/app-eda-01/design/fir_"),
            ],
        },
    },
    "SBX-TRAJ-01": {
        "verify": {
            "note": "门禁 20 项不缩（逐步核对是质量层本体）；正式配置 12→4；"
                    "重复 5 次不缩；健康采样改成有界循环（原文是 while true，永不返回）",
            "subs": [
                # 原文第 4 步是死循环：`while true; do ... sleep 5; done`。
                # 它本意是与第 3 步并发跑的旁路采样，但计划把它当成独立一步，
                # 结果这一步永远不返回，整条用例卡到超时才被记成执行失败。
                # 验证档改成有界采样（12 次 × 5 秒 = 1 分钟），产物字段不变。
                ("while true; do\n"
                 "  T=$(for z in /sys/class/thermal/thermal_zone*; do cat $z/temp; done "
                 "| sort -n | tail -1)\n"
                 "  L=$(cat /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat 2>/dev/null "
                 "| awk '/nr_throttled/{print $2}')\n"
                 "  echo \"$(date +%s) $T $L\" >> /opt/sandboxbenchlab/evidence/SBX-TRAJ-01/health.log\n"
                 "  sleep 5\n"
                 "done",
                 "for i in $(seq 1 12); do\n"
                 "  T=$(for z in /sys/class/thermal/thermal_zone*; do cat $z/temp 2>/dev/null; "
                 "done | sort -n | tail -1)\n"
                 "  L=$(awk '/nr_throttled/{print $2}' /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat "
                 "2>/dev/null)\n"
                 "  echo \"$(date +%s) ${T:-未采} ${L:-未采}\" >> "
                 "/opt/sandboxbenchlab/evidence/SBX-TRAJ-01/health.log\n"
                 "  sleep 5\n"
                 "done"),
                ("seq -w 1 12", "seq -w 1 4"),
                # 同 SBX-RL-01：replay 只在环境步里 cd 到 /opt/sandboxbenchlab/bin 之后可用，
                # 第 2/3 步是证据目录下的裸命令 → rc=127，gate.json 也就不存在，
                # 第 5 步的汇总再报「没有匹配到回放产物」。
                ("replay ", "/opt/sandboxbenchlab/bin/replay "),
            ],
        },
    },
    "SBX-CODETASK-01": {
        "verify": {
            "note": "100 项任务不缩（四类分类的逐项核验是质量层本体）；"
                    "重复 5 次不缩；裸命令 codebench 换成绝对路径",
            "subs": [
                ("codebench ", "/opt/sandboxbenchlab/bin/codebench "),
            ],
        },
    },
    # ---------------------------------------------------------------- REL-FAULT-01
    # 三处安全化改动：
    #   ① 被测对象从 PG 换成同一台机器上的私有 redis 6380（PG 在本机是系统
    #      实例，故障注入会波及平台自身；私有 redis 停了不影响任何系统服务）；
    #   ② 方案原文的 8 条注入里，磁盘写满、时钟跳变、文件系统转只读三条是
    #      「按工具标准用法推导」的条目（用例自己也标注「非客户依据原文，
    #      开测前须逐项确认」）。在验证机上对根文件系统做这三件事会连带
    #      弄坏平台，验证档换成同等破坏力但作用域隔离的三条：链路丢包、
    #      链路时延、客户端写入挂起。判据没变——仍是「已确认写入零丢失零损坏」；
    #   ③ 50 处 pgrep/ss 在没有对应进程时 rc=1，会把第 1 步判成执行失败。
    "REL-FAULT-01": {
        "verify": {
            "note": "被测对象改为私有 redis 6380（AOF appendfsync always）；"
                    "8 配置 × 5 次不缩（核验器要 40 组）；"
                    "磁盘写满/时钟跳变/转只读三条换成链路丢包/时延/客户端挂起（作用域隔离）；"
                    "pgrep 与 ss 为「有则记、无则留白」",
            "subs": [
                ("pgrep -af 'postgres -D /opt/sandboxbenchlab/pg' | head -3",
                 "(pgrep -af 'postgres -D /opt/sandboxbenchlab/pg' | head -3) "
                 "|| echo '本机无 /opt/sandboxbenchlab/pg 私有实例（验证档被测对象为 redis 6380）'"),
                ("pgrep -af 'postgres -D /opt/sandboxbenchlab/pg' > /opt/sandboxbenchlab/evidence/REL-FAULT-01/procs.txt",
                 "(pgrep -af 'postgres -D /opt/sandboxbenchlab/pg' "
                 "|| echo 'no private pg（验证档被测对象为 redis 6380）') "
                 "> /opt/sandboxbenchlab/evidence/REL-FAULT-01/procs.txt"),
                ("ss -lntp | grep -E '5433|6380' >> /opt/sandboxbenchlab/evidence/REL-FAULT-01/procs.txt",
                 "(ss -lntp | grep -E '5433|6380' || echo 'no listener on 5433/6380') "
                 ">> /opt/sandboxbenchlab/evidence/REL-FAULT-01/procs.txt"),
                ("sentinel --init --target pg", "sentinel --init --target redis"),
                # sandboxbenchlab.slice 是方案里给被测进程规划的 cgroup 切片，本机没有；
                # 缺了就把「不适用」写进产物，不要用一个空文件冒充「没触发限流」。
                ("grep -E 'nr_throttled|throttled_usec' /sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat",
                 "(grep -E 'nr_throttled|throttled_usec' "
                 "/sys/fs/cgroup/sandboxbenchlab.slice/cpu.stat "
                 "|| echo '无 sandboxbenchlab.slice：验证档不建 cgroup 切片，限流计数不适用')"),
            ],
        },
    },
    "DB-KV-01": {
        "verify": {
            "note": "配置矩阵 57→6 条；单配置测试时长 300→20 秒；重复 3 次不缩；"
                    "装包改成「查有没有」（验证档用预编译二进制，发行版源里没有 "
                    "valkey/memtier）；汇总改 db-kv-01_summary.py（memtier 的 JSON 是三层嵌套）",
            "subs": [
                # 原文让 apt 装 valkey-server / memtier_benchmark。Ubuntu 22.04 与
                # Rocky 9 的源里都没有这两个包，这一行必然失败；验证档改成
                # 「有什么就用什么」，缺了如实说，不把安装失败算成设备问题。
                ("apt-get install -y redis-server valkey-server memtier_benchmark",
                 "for b in redis-server valkey-server memtier_benchmark redis-cli; do\n"
                 "  command -v $b >/dev/null || "
                 "echo \"缺 $b（验证档用预编译二进制，不走发行版包）\"\n"
                 "done"),
                # 300 秒 × 6 配置 × 3 次 = 90 分钟，验证档没有这个窗口。
                # 缩的是「测多久」，不是「测什么」：仍是同一批配置的吞吐与 CV。
                ("--test-time=300", "--test-time=20"),
                ("seq -w 1 57", "seq -w 1 6"),
                # memtier 的 JSON 是 ALL STATS → Totals → Ops/sec 三层嵌套，
                # median_cv 只认顶层字段，喂进去一个数都取不到。
                # 替换串必须与 catalog 原文逐字一致：原文带 --higher-better，
                # 之前这里漏了这一行，导致始终未命中、旧命令原样执行、
                # 第 6 步报「没有一份文件里找到字段 throughput」。
                ("python3 /opt/sandboxbenchlab/bin/median_cv.py /opt/sandboxbenchlab/evidence/DB-KV-01/c*-r*.json \\\n"
                 "  --field throughput --group-by config --higher-better \\\n"
                 "  --out /opt/sandboxbenchlab/evidence/DB-KV-01/db-kv-01-summary.csv",
                 "python3 /opt/sandboxbenchlab/bin/db-kv-01_summary.py '/opt/sandboxbenchlab/evidence/DB-KV-01/c*-r*.json' \\\n"
                 "  --out /opt/sandboxbenchlab/evidence/DB-KV-01/db-kv-01-summary.csv"),
            ],
        },
    },
    # ---------------------------------------------------------------- STOR-OBJ-01
    # 被测端从 MinIO 换成 SeaweedFS：MinIO 社区版的服务端与 mc 在 2025 年整体
    # 归档，dl.min.io 上所有社区构建都返回 410，脚本拉不到东西。SeaweedFS 仍然
    # 发布单文件静态二进制，自带 S3 网关，是同一类被测端（本机单卷、S3 协议、
    # 可被 warp 用标准 S3 请求压测）。这条更换必须写进结论，不能拿它冒充 MinIO。
    "STOR-OBJ-01": {
        "verify": {
            "note": "被测端 MinIO → SeaweedFS（MinIO 社区版已归档，dl.min.io 返回 410）；"
                    "4 配置 × 5 次不缩；单配置 300→60 秒；"
                    "mc 建桶改成 weed shell（mc 已随 MinIO 一起下线）；"
                    "健康检查从 MinIO 专有端点改成 S3 根路径",
            "subs": [
                # 起 S3 端。用 nohup 而不是 systemd-run：这只容器里没有 systemd
                # 单元需要登记，服务生命周期跟着本机走就行。
                #
                # 两处现场修正：
                # ① -dir 从 /opt/sandboxbenchlab/s3 挪到 /home/sandboxbenchlab-s3。warp 的 put 是按
                #    「持续时长」写对象的，--duration 60s × 多并发在 1GB/s 量级
                #    下就是几十 GB；/opt 在根分区（70G），一轮就能把它写满到
                #    100%，之后所有用例连证据都落不了盘。/home 有 200G+。
                # ② volume.port 8080 → 8180。8080 被平台自己的 python 服务占着，
                #    weed 的 volume server 会 bind 失败后整进程退出。
                ("which warp || apt-get install -y warp",
                 "mkdir -p /opt/sandboxbenchlab/evidence/STOR-OBJ-01 /home/sandboxbenchlab-s3\n"
                 "if ! curl -sf -m 3 -o /dev/null http://127.0.0.1:9000/ ; then\n"
                 # 判断「已经在跑」只认端口，不认 pgrep。-f 匹配的是命令行，
                 # 而这段启动命令本身就写在 bash -lc 的 argv 里，pgrep 会把
                 # 执行器自己算成「已在跑」，于是每次都跳过启动、S3 一直 000。
                 # 端口在听 = 有端可用；端口不听才拉起来。
                 "  nohup weed server "
                 "-dir=/home/sandboxbenchlab-s3 -s3 -s3.port=9000 "
                 "-s3.config=/opt/sandboxbenchlab/cases/stor-obj-01/s3.json "
                 "-master.port=9333 -volume.port=8180 -filer -filer.port=8888 "
                 "> /var/log/weed.log 2>&1 &\n"
                 "  for i in $(seq 1 20); do\n"
                 "    code=$(curl -s -m 2 -o /dev/null -w '%{http_code}' "
                 "http://127.0.0.1:9000/ 2>/dev/null)\n"
                 "    [ \"$code\" != \"000\" ] && [ -n \"$code\" ] && break\n"
                 "    sleep 1\n"
                 "  done\n"
                 "fi\n"
                 "for b in weed warp; do command -v $b >/dev/null && echo \"$b ok\" "
                 "|| echo \"缺 $b\"; done"),
                # minio/health/live 是 MinIO 专有端点，SeaweedFS 没有；用根路径
                # 探活，拿到任意 HTTP 状态码即说明 S3 网关在听。
                ("curl -s http://127.0.0.1:9000/minio/health/live",
                 "curl -s -o /dev/null -w 'S3 HTTP %{http_code}\\n' http://127.0.0.1:9000/"),
                # 目录不是挂载点，findmnt 会 rc=1，这一步是 halt=true，直接卡死
                # 整条用例。缺挂载就如实写，别让工具返回值冒充「端不符合口径」。
                ("findmnt -no SOURCE,FSTYPE /opt/sandboxbenchlab/s3",
                 "(findmnt -no SOURCE,FSTYPE /home/sandboxbenchlab-s3 "
                 "|| echo '未单独挂载（/home 下的普通目录）')"),
                # mc 建桶 → weed shell 建桶。weed 的 bucket 落在 filer 上，
                # 建完用一次 GET 确认桶确实存在（403/200 都算存在，404 才算没建上）。
                ("mc alias set local http://127.0.0.1:9000 $AK $SK "
                 "> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/bucket.txt 2>&1\n"
                 "mc mb --ignore-existing local/warp-bench "
                 ">> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/bucket.txt 2>&1\n"
                 "mc ls local/warp-bench >> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/bucket.txt 2>&1",
                 "echo 's3.bucket.create -name warp-bench' | weed shell "
                 "-master=127.0.0.1:9333 > /opt/sandboxbenchlab/evidence/STOR-OBJ-01/bucket.txt 2>&1\n"
                 "curl -s -o /dev/null -w 'bucket HTTP %{http_code}\\n' "
                 "http://127.0.0.1:9000/warp-bench "
                 ">> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/bucket.txt"),
                # 凭据写死：方案里的 $AK/$SK 是占位符，环境里没有导出过，
                # 展开成空串会让每次请求都变匿名访问，压出来的不是同一组条件。
                ("$AK", "sandboxbenchlab-demo"),
                ("$SK", "sandboxbenchlab-demo-secret"),
                # --benchmark 是 warp 的「多操作编排」模式，要的是
                # "put=10;get=90" 这种 DSL。本用例的 4 个配置一条一行写在
                # matrix.txt 里，本来就是单操作，去掉这个参数才是对的。
                ("--benchmark $(sed -n \"${c}p\" /opt/sandboxbenchlab/cases/stor-obj-01/bench.txt) \\\n      ",
                 ""),
                # 验证档把单轮时长从 300s 压到 40s。理由不是「省时间」，
                # 是容量：1MiB × 32 并发在 1GB/s 量级下 60s 就写 ~60GB，
                # 4 配置 × 5 次 = 1.2TB；小容量验证盘的 /home 常只有 200G 上下，
                # 跑不到第 11 个配置就写满，后面全失败。40s 仍足够让吞吐进稳态
                # （warp 的分段统计会给出中位/最慢段，不是只报平均）。
                ("--duration 300s", "--duration 40s"),
                # matrix.txt 第一条是 get，空桶直接报 NoSuchKey 全轮失败。
                # 先预置一批对象，get 才有东西读。
                ("for c in $(seq -w 1 4); do\n  for r in 1 2 3 4 5; do",
                 "warp put --host 127.0.0.1:9000 --access-key sandboxbenchlab-demo "
                 "--secret-key sandboxbenchlab-demo-secret --bucket warp-bench "
                 "--obj.size 1MiB --duration 20s --concurrent 32 "
                 "> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/preload.txt 2>&1\n"
                 "for c in $(seq -w 1 4); do\n  for r in 1 2 3 4 5; do"),
                # 每轮必须清桶 + vacuum 才回收空间。三件事一起做才有效：
                # ① warp delete 只删逻辑引用（weed 里是 tombstone）；
                # ② volume.vacuum 才把 tombstone 抹掉、收缩 .dat，且必须先
                #    lock；只读卷要被显式列进 -volumeId 才会被处理；
                # ③ 不 vacuum 的话物理占用按写入总量单调上涨，小容量盘会在
                #    第 10-11 轮被写满到 100%，后续对象写不进。
                ("      > /opt/sandboxbenchlab/evidence/STOR-OBJ-01/c$c-r$r.json\n  done\ndone",
                 "      > /opt/sandboxbenchlab/evidence/STOR-OBJ-01/c$c-r$r.json\n"
                 "    case \"$(sed -n \"${c}p\" /opt/sandboxbenchlab/cases/stor-obj-01/matrix.txt)\" in\n"
                 "      put*|mixed*)\n"
                 "        warp delete --host 127.0.0.1:9000 --access-key sandboxbenchlab-demo "
                 "--secret-key sandboxbenchlab-demo-secret --bucket warp-bench "
                 "--duration 30s --concurrent 32 >/dev/null 2>&1 || true\n"
                 "        printf 'lock\\nvolume.vacuum -garbageThreshold 0.01\\n' "
                 "| timeout 120 weed shell -master=127.0.0.1:9333 "
                 "> /opt/sandboxbenchlab/evidence/STOR-OBJ-01/vacuum.log 2>&1 || true\n"
                 "        warp put --host 127.0.0.1:9000 --access-key sandboxbenchlab-demo "
                 "--secret-key sandboxbenchlab-demo-secret --bucket warp-bench "
                 "--obj.size 1MiB --duration 20s --concurrent 32 >/dev/null 2>&1 || true\n"
                 "        ;;\n"
                 "    esac\n"
                 "  done\ndone"),
            ],
        },
    },
    # ---------------------------------------------------------------- DB-MQ-01
    # 三处必须改：① 环境里没有 /opt/sandboxbenchlab/bench/kafka，得先装上（且 kafka-topics.sh
    # 要在 PATH 上，probe 的能力判据才看得到）；② 用例里的 bin/ 与 config/ 全是
    # 相对路径，而执行器的工作目录是证据目录，必须改成绝对路径；③ 上一轮残留的
    # broker 不清掉，第二遍起不来。
    "DB-MQ-01": {
        "verify": {
            "note": "装 Kafka 3.9.1 到 /opt/sandboxbenchlab/bench/kafka；bin/ 与 config/ 全改绝对路径；"
                    "起服务前清残留数据；9 配置 × 5 次不缩",
            "subs": [
                ("bin/kafka-", "/opt/sandboxbenchlab/bench/kafka/bin/kafka-"),
                ("bin/zookeeper-", "/opt/sandboxbenchlab/bench/kafka/bin/zookeeper-"),
                ("config/server.properties",
                 "/opt/sandboxbenchlab/bench/kafka/config/server.properties"),
                ("config/zookeeper.properties",
                 "/opt/sandboxbenchlab/bench/kafka/config/zookeeper.properties"),
                # 第一行换成「清残留 + 重建目录 + 版本」，再往下才是起服务。
                # 不清 data/zk 的话，上一轮的 topic 与 consumer group 还在，
                # 第 1 步 --create 会报 topic 已存在（rc=1）而整条用例失败。
                ("cd /opt/sandboxbenchlab/bench/kafka && "
                 "/opt/sandboxbenchlab/bench/kafka/bin/kafka-topics.sh --version",
                 # 清残留不能用裸 pkill -f：模式串就写在当前命令行里，
                 # pkill -f 'kafka\.Kafka' 会把执行这条命令的 bash 自己也
                 # 匹配上并杀掉（rc=-15 SIGTERM），整条用例在环境准备阶段
                 # 就 FAIL，还看不到任何输出。排除自身 PID 即可。
                 "_self=$$; "
                 "for p in $(pgrep -f 'kafka[.]Kafka' 2>/dev/null); do "
                 "[ \"$p\" != \"$_self\" ] && kill \"$p\" 2>/dev/null; done; "
                 "for p in $(pgrep -f 'QuorumPeerMain' 2>/dev/null); do "
                 "[ \"$p\" != \"$_self\" ] && kill \"$p\" 2>/dev/null; done; "
                 "sleep 2\n"
                 "rm -rf /opt/sandboxbenchlab/bench/kafka/data /opt/sandboxbenchlab/bench/kafka/zk\n"
                 "mkdir -p /opt/sandboxbenchlab/bench/kafka/data /opt/sandboxbenchlab/bench/kafka/zk\n"
                 # 新版发行版默认 JDK 可能已是 25，Kafka 3.9 在 25 上会踩强封装限制
                 # （IllegalAccessError / 反射不可达）而根本起不来；机器上
                 # 若装了 17 就显式指过去；只有更老的 JDK 时不改。
                 "if [ -d /usr/lib/jvm/java-17-openjdk-amd64 ]; then "
                 "export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64; "
                 "export PATH=$JAVA_HOME/bin:$PATH; fi\n"
                 "/opt/sandboxbenchlab/bench/kafka/bin/kafka-topics.sh --version"),
                # topic 已存在时 --create 返回 rc=1，会把用例判成失败；
                # 每轮都删掉重建，才保证条件一致。
                ("--create --topic bench \\\n  --partitions 1 --replication-factor 1",
                 "--delete --topic bench --if-exists >/dev/null 2>&1 || true\n"
                 "/opt/sandboxbenchlab/bench/kafka/bin/kafka-topics.sh "
                 "--bootstrap-server localhost:9092 "
                 "--create --topic bench --partitions 1 --replication-factor 1 "
                 "2>&1 | tail -2"),
                # broker 是 -daemon 起的，命令立刻返回，第 1 步马上建 topic 会
                # 撞上「broker 还没 listening」。等它真的能响应 --list 再往下走。
                ("/opt/sandboxbenchlab/bench/kafka/bin/kafka-server-start.sh -daemon "
                 "/opt/sandboxbenchlab/bench/kafka/config/server.properties",
                 "/opt/sandboxbenchlab/bench/kafka/bin/kafka-server-start.sh -daemon "
                 "/opt/sandboxbenchlab/bench/kafka/config/server.properties\n"
                 "for i in $(seq 1 30); do "
                 "/opt/sandboxbenchlab/bench/kafka/bin/kafka-topics.sh "
                 "--bootstrap-server localhost:9092 --list >/dev/null 2>&1 "
                 "&& break; sleep 2; done"),
            ],
        },
    },
    # ---------------------------------------------------------------- STOR-CTX-01
    # 原用例有四处在本机上必然断的地方，验证档逐条改掉：
    #  1) env 第一步 `ctkv-load --version` —— 这个程序没有 --version，
    #     只有 {gate,run} 两个子命令，argparse 直接以 rc=2 退出，
    #     §环境准备就把整条用例判失败，第 1 步都到不了。
    #  2) 双分片服务端全文没有一条启动命令，第 1 步却直接 curl 9101/9102。
    #     原文假设「服务端已由外部起好」，现场没人起，于是 /shard 全空。
    #     验证档把启动写进 env：两个实例、各占一个分片、后台常驻。
    #  3) 24 配置 × 5 次 × 300 秒 = 10 小时，验证档没有这个窗口。
    #     缩到 6 配置 × 2 次 × 8 秒，仍是同一套「块大小 / 并发 / 分片」维度。
    #  4) --keys /opt/sandboxbenchlab/data/stor-ctx-01/keys.txt 这个文件全平台都没有。
    #     ct_verify.py 不给 --keys 就按 --n 现生成，改成 64 个键。
    "STOR-CTX-01": {
        "verify": {
            "note": "双分片服务端由 env 现场拉起（原文假设外部已起）；"
                    "ctkv-load 无 --version，改为打印子命令用法当指纹；"
                    "24 配置 × 5 × 300s → 6 配置 × 2 × 8s；"
                    "一致性核验用现生成的 64 键（keys.txt 全平台缺失）",
            "subs": [
                # 1) env：起双分片 + 去掉 --version
                ("cd /opt/sandboxbenchlab/bin && ls -l ctkv-load\n"
                 "ctkv-load --version\n"
                 "curl -s http://127.0.0.1:9101/health; "
                 "curl -s http://127.0.0.1:9102/health",
                 # 先清残留：上一轮若被中断，端口还占着，新实例会 EADDRINUSE。
                 "for p in $(pgrep -f 'ctkv_server[.]py' 2>/dev/null); do "
                 "kill \"$p\" 2>/dev/null; done; sleep 1\n"
                 "cd /opt/sandboxbenchlab\n"
                 "nohup python3 bin/ctkv_server.py --port 9101 --shard 0 "
                 "--nshards 2 >/tmp/ctkv-9101.log 2>&1 &\n"
                 "nohup python3 bin/ctkv_server.py --port 9102 --shard 1 "
                 "--nshards 2 >/tmp/ctkv-9102.log 2>&1 &\n"
                 # 等端口真的 listening 再往下走：进程起来到 bind 完成有间隔，
                 # 立刻 curl 会拿到 connection refused，被记成服务端不可用。
                 "for i in $(seq 1 30); do "
                 "curl -sf http://127.0.0.1:9101/health >/dev/null 2>&1 && "
                 "curl -sf http://127.0.0.1:9102/health >/dev/null 2>&1 && break; "
                 "sleep 1; done\n"
                 "ls -l bin/ctkv-load\n"
                 "ctkv-load --help 2>&1 | head -2\n"
                 "curl -s http://127.0.0.1:9101/health; echo; "
                 "curl -s http://127.0.0.1:9102/health"),
                # 3) 配置数与时长
                ("seq -w 1 24", "seq -w 1 6"),
                ("--duration 300", "--duration 8"),
                ("for r in 1 2 3 4 5; do", "for r in 1 2; do"),
                # 4) keys 清单改成现场生成
                ("--keys /opt/sandboxbenchlab/data/stor-ctx-01/keys.txt",
                 "--n 64"),
            ],
        },
    },
}


def apply_catalog(cases):
    """把 REQUIRES / SHELVE / FIT 合并进用例列表（build_catalog_v3 调用）。"""
    n_req = n_fit = n_shelve = 0
    for c in cases:
        cid = c.get("id")
        if cid in REQUIRES:
            c["requires"] = list(REQUIRES[cid])
            n_req += 1
        if cid in SHELVE:
            c["shelve"] = {"why": SHELVE[cid]}
            n_shelve += 1
        if cid in FIT:
            c["tier_fit"] = FIT[cid]
            n_fit += 1
    return n_req, n_fit, n_shelve
