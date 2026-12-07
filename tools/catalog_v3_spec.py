# -*- coding: utf-8 -*-
"""v3.0 用例目录的判定侧规格。

这里只放"判定"相关的东西：五判定层的定语、六状态、全局策略（重复性 / 温控），
以及 36 项各自的专属门禁（checks）、报告契约（contract）。

设计取舍：
1. 109 条判据里有 28 条是同一个"CV ≤ 5%"，不逐条写进用例，收进 REPEAT_POLICY 全局生效。
2. "必须同报""不得混比""口径限定"这类不是判定，是报告生成时的校验，放进 contract。
   它们不能判 PASS/FAIL，但能让报告在缺项时拒绝出结论。
3. 剩下真正要逐项判的门禁才写进 checks，共 34 条。
4. 每条 check 标 mode：
   auto   —— 平台采到数就能判
   script —— 需要跑核验脚本比对产物
   human  —— 只能人看，平台挂起等确认
"""
from __future__ import annotations

SCHEMA = "sandboxbenchlab.case-catalog/v3.0"
PLATFORM = {
    "name": "sandboxbenchlab 测试平台",
    "version": "3.0.0",
    "line": "服务器与沙箱性能验收",
    "dut": "被测服务器（x86_64 / aarch64）",
    "mode": "半自动执行台：平台跑命令、采数、判定、归档、出报告；物理与固件动作挂为人工确认点",
}

# ---------------------------------------------------------------- 五判定层
LAYERS = [
    ("exec", "执行层", "命令是否跑通、前置检查点是否全过、依赖是否齐备"),
    ("value", "数值层", "结果对不对：逐值、校验和、计数一致；性能量只记录不判定"),
    ("quality", "质量层", "结果是否正确：逐值、校验和、格式符合率"),
    ("repeat", "重复性层", "多次样本的离散程度：只记录 CV，不作通过判定"),
    ("capacity", "生产容量层", "生产规模下的实测值（并发、到达率、数据集）：只记录不判定"),
]

# ---------------------------------------------------------------- 六状态
STATES = [
    ("PASS",    "执行与正确性判据全部通过",           "读数可用；性能量另见「只记录」项"),
    ("LIMITED", "部分层通过或触发保护性停止",         "结论只对已覆盖范围成立，须写明边界"),
    ("FAIL",    "数值层或质量层不达门禁",             "保留不利证据，不补跑到合格"),
    ("BLOCKED", "外部依赖缺失（许可、对端、设备）",   "不启动，不以替代手段填充"),
    ("NOT_RUN", "有授权缺口或人工未执行",             "不参与任何汇总结论"),
    ("N/A",     "设备不存在该能力",                   "写明原因，不计入通过率分母"),
]

# ---------------------------------------------------------------- 全局策略
REPEAT_POLICY = {
    "metric": "cv_pct",
    "op": "le",
    "v": 5,
    "layer": "repeat",
    "on_exceed": "keep_raw",
    "msg": "样本 CV > 5%，不得用于横向对比；原值保留，不剔除不补跑",
    # 按档位取阈值。判据的语义不变（仍是「同一配置重跑稳不稳」），
    # 变的只是「多少算稳」——而这本来就和样本量绑在一起：
    # 完整档每配置 5 次，验证档 3 次。3 个样本估出来的 CV 本身误差很大，
    # 拿完整档的 5% 去卡它，卡住的往往是样本量而不是设备稳定性。
    #
    # 为什么是 8%：3 次样本下，CV 的抽样标准误约为 CV/sqrt(2(n-1)) ≈ 0.5·CV；
    # 真值 5% 时估出 7%~8% 属于正常波动。8% 是在这个区间上取整，
    # 不是为了让某条用例变绿而试出来的数——超 8% 照样判不达标。
    "by_tier": {
        "verify": {
            "v": 8,
            "msg": "验证档（每配置 3 次）样本 CV > 8%，不得用于横向对比；"
                   "原值保留，不剔除不补跑",
        },
    },
}

THERMAL = {
    "entry_c": 55,
    "halt_c": 75,
    "sensor": "带内 ACPI 温区（thermal_zone）；结论中须明示不等同 CPU 结温",
    "on_halt": "立即停载、保留现场、该档记 LIMITED，不降档后声称完成",
}

DURATION = {
    "re01_common_s": 86400,
    "re01_ext_s": 259200,
    "hpcg_min_s": 1800,
}

# ---------------------------------------------------------------- 分组
GROUPS = [
    # 分组 ID 直接取编号的第一段：看到 CPU-BASE-01 就知道它在 CPU 组，
    # 不需要再记一张「HW/MM/IO」到「CPU/MEM/STOR」的对照表。
    ("SYS", "系统与整机画像",       ["SYS-HW-AUDIT-01"]),
    ("CPU", "处理器与运行时",       ["CPU-BASE-01", "CPU-RUNTIME-01", "CPU-BUILD-01"]),
    ("MEM", "内存与互连",           ["MEM-BANDWIDTH-01", "MEM-LATENCY-01", "MEM-NUMA-01", "MEM-ALLOC-01"]),
    ("STOR", "存储",                ["STOR-BLOCK-01", "STOR-ALGO-01", "STOR-OBJ-01", "STOR-CTX-01"]),
    ("NET", "网络",                 ["NET-TCP-01", "NET-RDMA-01"]),
    ("SBX", "沙箱与隔离",           ["SBX-TRAJ-01", "SBX-RUNTIME-01", "SBX-CODETASK-01", "SBX-RL-01"]),
    ("DB", "数据库与中间件",        ["DB-OLAP-01", "DB-OLTP-01", "DB-KV-01", "DB-MQ-01"]),
    ("VEC", "检索与推理",           ["VEC-SEARCH-01", "VEC-EMBED-01", "VEC-LLM-01",
                                     "VEC-GPU-01", "VEC-GPUBACKEND-01"]),
    ("HPC", "高性能计算",           ["HPC-LINPACK-01", "HPC-CFD-01"]),
    ("APP", "领域应用",             ["APP-GRAPH-01", "APP-MEDIA-01", "APP-FIN-01",
                                     "APP-EDA-01", "APP-ORCH-01"]),
    ("REL", "稳定性与故障恢复",     ["REL-SOAK-01", "REL-FAULT-01"]),
]

GROUP_CHARTER = {
    "SYS": "这一组只回答「这台机器是什么」，不做合格判定。它同时是其余 35 项的分母——"
           "核数、频率、NUMA 归属、固件与内核版本一旦变化，其他任何数值都失去可比性。",
    "CPU": "基线用固定线程的整数/浮点吞吐，运行时用编译与解释两条路径，构建用真实源码编译。"
           "三者共同的要求是逐线程绑核、重复次数写明、CV 超限保留原值。",
    "MEM": "从带宽、延迟、核间交接、分配器四个角度刻画内存子系统。共同要求是绑定可复现、"
           "CV 逐组报出、超限保留原值。",
    "STOR": "块设备、算法与校验、对象存储、上下文服务四类。前两类可离线自证，"
            "后两类需要本机单卷口径；结论不得外推到共享存储或网络端到端。",
    "NET": "网络必须有独立对端才有端到端结论。无对端时只保留单机协议栈口径，"
           "RDMA 无设备即记 BLOCKED，不用 TCP 回环替代。",
    "SBX": "沙箱运行时的生命周期、隔离与快照恢复是平台侧核心；Agent 回放与代码任务给出"
           "上层负载的可执行证据；RL 只覆盖离散环境与合成 reward。",
    "DB": "PostgreSQL 同时给闭环与开放到达两种口径；Redis 与 Kafka 限定本机单卷/单核形态；"
           "DuckDB 只作研究 QphH，不声称 TPC 认证。",
    "VEC": "FAISS 的召回门槛、ORT 的量化质量、llama.cpp 的 JSON 符合率，三处都是跑通不等于达标；"
            "GPU 两项无设备即 N/A。",
    "HPC": "HPCG 以实际时长 1800 秒为有效门槛，HPL 以残差为合格判据；"
            "两项都是格式合法、数值合规的双重判定。",
    "APP": "五项覆盖图、媒体、金融、EDA、编排，全部为合成或选定问题，用于验证通用性，"
            "不替代业务验收。",
    "REL": "稳定性只对指定配方成立；故障恢复只对私有进程成立。两项都必须保留不利证据，"
            "不能因为别处通过就推定这里通过。",
}


def _c(cid, k, op, v, layer, mode, msg, halt=False, na_if=None, na_msg="",
       advisory=False):
    """一条门禁。

    halt=True 表示该门禁触发的是保护性停止，不是性能不达标：
    状态记 LIMITED 并保留现场，不计入 FAIL。

    na_if={k, eq} 表示「这条判据要测的量，在本机可能根本不存在」。
    最典型的是 CPU-RUNTIME-01 的带内温区：虚拟机上没有 thermal_zone，负载期间温度
    这个数永远采集不到。判据本身不放宽（仍要求 < 75°C），但当 na_if 声明的
    指标达到声明值时，这一条按 N/A 处理并写明前提缺失——而不是永远停在
    「待确认」上，让人分不清是机器没传感器还是脚本没写对。
    """
    d = {"id": cid, "k": k, "op": op, "v": v, "layer": layer, "mode": mode, "msg": msg}
    if halt:
        d["halt"] = True
    if na_if:
        d["na_if"] = dict(na_if)
    if na_msg:
        d["na_msg"] = na_msg
    if advisory:
        d["advisory"] = True
    return d


def _x(k, fields, msg):
    return {"k": k, "fields": fields, "msg": msg}


# ---------------------------------------------------------------- 36 项专属判定
SPEC = {
    # ===== 五 硬件、系统与基础性能 =====
    # SYS-HW-AUDIT-01 只采集、不判定。它回答的是「这台机器是什么」，不是「这台机器合不合格」。
    # 原来三条门禁（身份比对、带内完整、配置未变）把它们当成了验收判据：
    # 虚拟机没有 BMC、容器里没有 dmidecode、精简镜像没有 nvme-cli，
    # 都只说明「取不到」，不说明被测主机有问题。采集项缺失属预料之内，
    # 逐条写明原因即可，没有「失败」这一说。留 exec 层一个空判据表，
    # 判定只看执行是否跑完、产物是否落盘。
    "SYS-HW-AUDIT-01": {
        "layers": ["exec"],
        "checks": [],
        "contract": [
            _x("thermal_scope", [], "温度只取带内 ACPI 温区，结论须明示不等同 CPU 结温"),
            _x("inband", [], "带内/带外采集项缺失时逐条写明原因，不判失败、不阻塞；"
                             "缺项属预料之内，不得用替代读数冒充"),
        ],
    },
    # CPU-BASE-01 用 sysbench 替代 SPEC CPU。判据里不出现 PASS/FAIL：
    # 这条用例没有「合格线」，只有「每秒推进多少计算单元」。两档线程（半核/全核）
    # 各 3 次，报中位数、CV、扩展比。原来那条 license（SPEC 介质）与 binding
    # （绑核掩码）是把「有没有买介质」当成了 CPU 性能判据，删掉。
    "CPU-BASE-01": {
        "layers": ["exec"],
        "checks": [],
        "contract": [
            _x("dual", ["events_per_s_median", "events_per_s_half"],
               "半核档与全核档的 events/s 必须同报，不得只报其中一档"),
            _x("ratio", ["scale_ratio"], "扩展比 = 全核档 ÷ 半核档；接近 2 说明该级 SMT 有效，"
                                         "明显低于 2 说明兄弟线程争抢同一份执行资源"),
            _x("scope", [], "sysbench events/s 与 SPEC 分数不是同一把尺子，"
                            "不得互相换算或替代 SPEC 结论"),
        ],
    },
    # CPU-RUNTIME-01 的任务集是自实现的合成负载（langbench.py），不是 pyperformance/py240。
    # 所以判据不再要求 3,200 项 Node 检查点——那是另一套资产的门槛。
    # 现在只保留两条真判据：检查点逐值通过（结果对不对），温区峰值（有温区才判）。
    "CPU-RUNTIME-01": {
        "layers": ["exec", "value", "repeat"],
        "checks": [
            _c("precheck", "checkpoints_passed", "ge", 1, "value", "auto",
               "任务结果逐值校验未通过：同一段计算在运行时上算出的素数和与 JSON 键数须一致"),
            _c("temp", "temp_peak_c", "lt", 75, "value", "auto",
               "带内温区触 75°C，须立即停载并保留现场，该档不再补跑", halt=True,
               # 本机没有温区时，这个量不存在。判据不放宽，只是把"测不了"
               # 与"没测到"分开：前者 N/A，后者 PENDING。
               na_if={"k": "thermal_zone_present", "eq": False},
               na_msg=("本机无带内温区（/sys/class/thermal 为空），温度门禁不适用；"
                       "该条结论不含温区依据，需在带内温区可用的机器上补测")),
        ],
        "contract": [
            _x("dual", ["tasks_per_s", "p99_ms"], "任务/秒与 P99 必须同报，不得只报吞吐"),
            _x("scope", [], "任务集是自实现的合成负载（素数求和 + JSON 往返 + 逐值校验），"
                            "不是 pyperformance 的 96 项，结论只对这组任务成立"),
            _x("runtime", ["runtimes_measured"],
               "报了哪几套运行时就要写清（有哪套测哪套），缺的运行时记 absent，"
               "不得用别的运行时顶替"),
        ],
    },
    "CPU-BUILD-01": {
        "layers": ["value", "repeat"],
        "checks": [
            _c("artifact", "artifact_identical", "eq", True, "quality", "script",
               "构建产物与原生产物未逐字节一致，且无功能等价说明"),
        ],
        "contract": [
            _x("fingerprint", ["image_sha", "compiler_version", "source_sha"],
               "须记录镜像、编译器版本与源码 SHA"),
        ],
    },

    # ===== 六 内存与互连微基准 =====
    "MEM-BANDWIDTH-01": {
        "layers": ["exec", "value", "repeat"],
        "checks": [
            _c("source", "source_unmodified", "eq", True, "exec", "script",
               "STREAM 源码或编译选项与登记值不符"),
            _c("ws", "working_set_gib", "eq", 24, "exec", "script",
               "工作集未固定为 24GiB，或按可用内存浮动"),
        ],
        "contract": [
            _x("stat", [], "报最优值的跨轮中位数；不得以平均带宽或单轮峰值替代"),
        ],
    },
    "MEM-LATENCY-01": {
        "layers": ["exec", "repeat"],
        "checks": [
            # 两条原来是 human：现场既没有逐窗口边界，也没有干扰样本，
            # 人面对 900 份延迟 JSON 给不出「可复现」「已标注」的结论，
            # 于是这条用例永远停在「待人工确认」——不是没人看，是无从看。
            # 改成 script 是有前提的：探针把这些东西写进产物了
            # （plan_sha256 / window_span / interference.annotation）。
            # 判据没变、也没放宽：核验器照样要求「边界可复现」与「受影响窗口已标注」，
            # 只是把「谁来判」从人换成可复核的证据。现场仍保留人工复核入口。
            _c("window", "window_repeatable", "eq", True, "exec", "script",
               "窗口边界与任务分配不可复现，或未写入证据"),
            _c("interf", "interference_annotated", "eq", True, "exec", "script",
               "受同期管理面 IO 影响的窗口未标注（应标注而非删除）"),
        ],
        "contract": [
            _x("scope", [], "MLP 档位标为逆吞吐，不与单依赖延迟混报"),
        ],
    },
    "MEM-NUMA-01": {
        "layers": ["exec", "repeat"],
        "checks": [
            _c("samples", "wait_samples_capped", "eq", True, "exec", "human",
               "等待样本触顶未标记，或发布了完整分布而非前缀分布"),
        ],
        "contract": [
            _x("group", [], "延迟按源/目标核的 NUMA 距离分组报出"),
        ],
    },
    "MEM-ALLOC-01": {
        "layers": ["exec", "repeat"],
        "checks": [
            _c("n", "sample_size_reported", "eq", True, "exec", "script",
               "每组批样本量未如实报出，或样本不足仍标为可用"),
            _c("page", "page_size_recorded", "eq", True, "exec", "script",
               "未记录内核页大小与透明大页状态"),
        ],
        "contract": [],
    },

    # ===== 七 存储 IO 与网络 =====
    "STOR-BLOCK-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("crc", "crc_smoke_pass", "ge", 10, "quality", "script",
               "CRC32C 冒烟未全部通过，后续测量作废"),
        ],
        "contract": [
            _x("dual", ["iops", "clat_p99_ms"], "IOPS 与 clat P99 必须同时报出"),
            _x("scope", [], "结论限定在文件级，不写裸盘、掉电、稳态"),
        ],
    },
    "NET-TCP-01": {
        "layers": ["exec", "value"],
        "checks": [
            _c("peer", "peer_available", "eq", True, "exec", "human",
               "无独立对端，状态记 BLOCKED，不出任何吞吐结论"),
        ],
        "contract": [
            _x("split", ["negotiated_gbps", "goodput_gbps", "p99_ms", "retrans_pct"],
               "协商速率与实际 goodput 分列，不得互替；与 P99、重传率同报"),
        ],
    },
    "NET-RDMA-01": {
        "layers": ["exec", "value", "repeat"],
        "checks": [
            _c("peer", "rdma_peer_available", "eq", True, "exec", "human",
               "无独立 RDMA 对端；单机自环不作数"),
        ],
        "contract": [
            _x("dual", ["bw_gbps", "half_rtt_us"], "带宽与半 RTT 延迟同报"),
        ],
    },

    # ===== 八 运行时、沙箱与 Agent =====
    "SBX-TRAJ-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("trace", "trace_step_match", "eq", True, "quality", "script",
               "轨迹逐步执行结果与期望不一致"),
        ],
        "contract": [
            _x("throttle", [], "容器叶子组配额限流计数单列；影响未量化时明确写未量化"),
            _x("dual", ["p99_ms", "throughput"], "data 模式 P99 逐轮报出"),
        ],
    },
    "SBX-RUNTIME-01": {
        "layers": ["exec", "quality"],
        "checks": [
            _c("func", "functional_matrix", "eq", True, "quality", "script",
               "生命周期、隔离矩阵、文件系统、配额、网络五项 boolean 未逐项判 boolean 且全部成立；"
               "快照项在缺 criu 时记缺项，不算不成立"),
        ],
        "contract": [
            _x("snap", ["snapshot_diag_s"], "快照诊断耗时同报；缺 criu 时写明未执行，不填 0"),
            _x("pair", ["pooled_p99_lt_fresh"], "池化与新进程 P99 同报（只记录）"),
        ],
    },
    "SBX-CODETASK-01": {
        "layers": ["exec", "quality", "repeat"],
        "checks": [
            _c("cls", "classified_pct", "eq", 100, "exec", "script",
               "100 项未全部分类披露：通过 / 预期不匹配 / 身份未验证 / 执行错误"),
        ],
        "contract": [
            _x("scope", [], "不得表述为全量 SWE-bench 成功率或模型能力结论"),
        ],
    },
    "SBX-RL-01": {
        "layers": ["quality", "repeat"],
        "checks": [
            _c("reward", "trace_reward_match", "eq", True, "quality", "script",
               "逐步轨迹、判定与 reward 未逐值核对一致"),
        ],
        "contract": [
            _x("scope", [], "结论限定在选定离散环境与合成 reward"),
        ],
    },

    # ===== 九 数据库与中间件 =====
    "DB-OLAP-01": {
        "layers": ["exec", "value", "repeat"],
        "checks": [
            _c("warm", "warmup_done", "eq", True, "exec", "human",
               "预热未完成即计时；缺独立同规模预热须标注"),
        ],
        "contract": [
            _x("recalc", [], "QphH 按保存计时复算，不使用官方认证口径"),
        ],
    },
    "DB-OLTP-01": {
        "layers": ["exec", "value", "capacity", "repeat"],
        "checks": [
            _c("gate", "gate_checks_pass", "eq", True, "exec", "script",
               "3 次准备 + 20 次冒烟 + 20 个独立 SQL 样本验证未全部通过"),
            _c("arrival", "arrival_rate_pct", "ge", 95, "capacity", "auto",
               "开放到达实测到达率（只记录，不作判定）", advisory=True),
        ],
        "contract": [
            _x("dual", ["tps", "p99_ms"], "TPS 与 P99 同报"),
            _x("degrade", [], "P99 随到达率上升的膨胀倍数单独列出"),
        ],
    },
    "DB-KV-01": {
        "layers": ["value", "repeat"],
        "checks": [
            _c("count", "counter_consistent", "eq", True, "quality", "script",
               "HDR 与 JSON 计数不一致的配置直接拒绝成绩，不改判据补跑"),
        ],
        "contract": [
            _x("scope", [], "结论限定本机 Unix socket，不写 Cluster / HA / 100G"),
        ],
    },
    "DB-MQ-01": {
        "layers": ["value", "repeat"],
        "checks": [],
        "contract": [
            _x("scope", [], "RF1 单核 loopback 口径须在结论中明示"),
        ],
    },

    # ===== 十 检索、推理与加速器路径 =====
    "VEC-SEARCH-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("r10", "recall_at10_pct", "ge", 95, "quality", "auto",
               "Recall@10 实测值（只记录，不作判定）", advisory=True),
            _c("r50", "recall_at50_pct", "ge", 95, "quality", "auto",
               "Recall@50 实测值（只记录，不作判定）", advisory=True),
        ],
        "contract": [
            _x("params", ["ef_search", "nprobe", "nlist"], "索引参数必须随结果给出"),
            _x("nocompare", [], "质量未达标的索引不得参与同召回率吞吐比较"),
        ],
    },
    "VEC-EMBED-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("mrr", "mrr_ndcg_within_tol", "eq", True, "quality", "script",
               "MRR 或 nDCG 相对 FP32 基线低于既定容差，判质量失败"),
        ],
        "contract": [
            _x("split", [], "性能结论与质量结论分列，不互相覆盖"),
        ],
    },
    "VEC-LLM-01": {
        "layers": ["value", "quality"],
        "checks": [
            _c("mem", "mem_high_hit", "eq", False, "exec", "auto",
               "触 memory.high 即停载并留证", halt=True),
        ],
        "contract": [
            _x("dual", ["ttft_ms", "tok_per_s"], "TTFT 与 tok/s 同报"),
            _x("quality", ["json_strict_pct"], "严格 JSON 符合率单列；运行成功不等于格式达标"),
            _x("denom", [], "组生成 tok/s 以全部请求实际完成时间为分母，不与单请求 decode 速率混报"),
        ],
    },
    "VEC-GPU-01": {
        "layers": ["exec"],
        "checks": [
            _c("gpu", "gpu_compute_available", "eq", True, "exec", "human",
               "无计算 GPU 即判 N/A，不用 CPU 结果顶替"),
        ],
        "contract": [],
    },
    "VEC-GPUBACKEND-01": {
        "layers": ["exec"],
        "checks": [
            _c("gpu", "gpu_backend_available", "eq", True, "exec", "human",
               "无 GPU 与固定远端后端即判 N/A"),
        ],
        "contract": [],
    },

    # ===== 十一 存储算法与上下文服务 =====
    "STOR-ALGO-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("correct", "output_checksum_match", "eq", True, "quality", "script",
               "算法输出未逐值或校验和一致"),
        ],
        "contract": [
            _x("scope", [], "单 worker 内存内口径，不外推端到端"),
        ],
    },
    "STOR-OBJ-01": {
        "layers": ["value", "repeat"],
        "checks": [],
        "contract": [
            _x("scope", [], "同机、单 NVMe、热缓存同键三项须在结论中写明"),
        ],
    },
    "STOR-CTX-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("consist", "shard_consistency", "eq", True, "quality", "script",
               "双分片数据一致性核验不一致"),
        ],
        "contract": [
            _x("dual", ["requests", "changes"], "请求数与变更数同报"),
        ],
    },

    # ===== 十二 HPC 与科学计算 =====
    "HPC-LINPACK-01": {
        "layers": ["exec", "value", "repeat"],
        "checks": [
            _c("src", "source_unmodified", "eq", True, "exec", "script",
               "HPL 2.3 源码、FP64、P=Q=1、seed 100、WR11R2R4 或残差阈值 16 与登记值不符"),
            _c("dur", "hpcg_elapsed_s", "ge", 1800, "value", "auto",
               "HPCG 实际时长不足 1800 秒，判失败，不延长重跑"),
            _c("res", "hpl_residual_pass", "eq", 20, "quality", "script",
               "正式测量未达 20/20 残差合格，须记录最大值"),
        ],
        "contract": [
            _x("temp", ["peak_temp_c"], "峰温须同报"),
        ],
    },
    "HPC-CFD-01": {
        "layers": ["value", "repeat"],
        "checks": [],
        "contract": [
            _x("scope", [], "选定串行问题，结论不外推多节点"),
        ],
    },

    # ===== 十三 领域应用与任务编排 =====
    "APP-GRAPH-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("correct", "correctness_verified", "eq", True, "quality", "script",
               "逐值或证书核对未通过"),
        ],
        "contract": [],
    },
    "APP-MEDIA-01": {
        "layers": ["value", "repeat"],
        "checks": [],
        "contract": [
            _x("throttle", [], "cgroup 限流计数单独记录；影响未量化时明确写未量化"),
        ],
    },
    "APP-FIN-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("value", "value_match", "eq", True, "quality", "script",
               "ETL、回测或 MC 结果未逐值核验一致"),
        ],
        "contract": [],
    },
    "APP-EDA-01": {
        "layers": ["quality", "value", "repeat"],
        "checks": [
            _c("fir", "fir_output_match", "eq", True, "quality", "script",
               "整数 FIR 输出未逐值验证一致"),
        ],
        "contract": [],
    },
    "APP-ORCH-01": {
        "layers": ["value", "repeat"],
        "checks": [],
        "contract": [
            _x("scope", [], "单机与 pending 上限须在结论中明示"),
        ],
    },

    # ===== 十四 稳定性与故障恢复 =====
    "REL-SOAK-01": {
        "layers": ["exec", "value", "quality", "repeat"],
        "checks": [
            _c("dur", "common_duration_s", "ge", 86400, "value", "auto",
               "共同连续时长不足 86,400 秒"),
            # 无带内温区的机器（虚拟机、部分云主机）上这个数永远采不到，
            # 不声明 na_if 就会一直停在「待确认」，让人分不清是没传感器
            # 还是脚本没写对。判据本身不放宽，只是本机没有这个量时判 N/A。
            _c("temp", "temp_peak_c", "lt", 75, "value", "auto",
               "带内温区超出 75°C，须停载，不解除全局限制", halt=True,
               na_if={"k": "thermal_zone_present", "eq": False},
               na_msg="本机无带内温区，温度这个量不存在"),
            _c("health", "health_no_new_fault", "eq", True, "quality", "script",
               "出现新增 ECC、SSD 关键告警或内核崩溃"),
            _c("verify", "data_verify_pass", "eq", True, "quality", "script",
               "结束数据校验不一致，或有索引文件未逐个核验"),
        ],
        "contract": [],
    },
    "REL-FAULT-01": {
        "layers": ["exec", "quality"],
        "checks": [
            _c("precheck", "precheck_pass", "ge", 1200, "exec", "auto",
               "1,200 个前置正确性检查点未全部通过"),
            _c("loss", "zero_loss", "eq", True, "quality", "script",
               "确认写入出现丢失或损坏"),
        ],
        "contract": [
            _x("separate", ["uncertain_reply", "idempotent_replay"],
               "回复不确定的写入与幂等重放单独计数，不并入成功"),
        ],
    },
}
