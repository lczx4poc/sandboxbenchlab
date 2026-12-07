#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""evidence_contract.py — 每个自动判据要求的证据形态。

为什么需要这份契约：36 项里有 12 条门禁是 auto（能从数字直接判），但这些数字
来自各类产物——有的格式由公开工具固定（fio/iperf3 的 JSON），有的是测试侧自研
探针写出来的（sbx-runtime-01、faiss_query、fault），后者**格式原本没有定义**。

没有定义就会出现两种情况，两种都不能接受：
  - 解析器凭猜写，抓不到就说「无数据」，看起来像设备不行；
  - 抓到了相似字段但语义不同，判出一个假的通过。

所以这里把「哪个文件、什么形态、单位是什么、缺了怎么算」逐条写死，
解析器（parsers_v3）照着读，探针照这个往外写。契约与判据键一一对应，
tools/check_contract_v3.py 会校验没有遗漏。

kind 的取值都对应 parsers_v3 里一个具体的读取函数，不认识的 kind 直接报错，
不会再出现「悄悄返回空字典」这种沉默失败。
"""

# ================================================================ script 契约
# 23 条门禁不是「比一个数」，而是「核对一件事」。这里声明每件事的证据在哪、
# 按什么规则判。verifiers_v3 里必须有一一对应的实现，check_contract_v3 校验。
#
# rule 的写法约定：
#   全部通过   —— 每一份产物都要合格，任一份不合格即整条不合格
#   逐组一致   —— 分组比较，任一组不一致即不合格
#   登记比对   —— 与 baseline 里的开测登记值比对
#   覆盖完整   —— 不仅要合格，数量还得够（不足即待核，不算通过）
SCRIPT_CONTRACT = {
    ("CPU-BUILD-01", "artifact"): {
        "files": "artifacts.sha256",
        "rule": "逐组一致：产物 SHA256 全同即过；不同则须有功能等价说明，否则不合格",
    },
    ("MEM-BANDWIDTH-01", "source"): {
        "files": "stream-src.sha256、stream-cflags.txt",
        "rule": "登记比对：源码 SHA256 与 baseline 一致，登记了编译选项还要比选项",
    },
    ("MEM-BANDWIDTH-01", "ws"): {
        "files": "stream-L*-r*.log",
        "rule": "全部一致：各份日志的 Total memory required 只能有一个值，且等于档位声明的值"
                "（完整档 24GiB、验证档 2GiB；判据的 v 随档位改，不许写死）",
    },
    ("MEM-LATENCY-01", "window"): {
        "files": "plan.json、mlp*-g*-r*.json",
        "rule": "覆盖完整：plan 给出 plan_sha256 + 逐窗口 start_off_s（步长一致）；"
                "全部样本引用同一个 plan_sha256，缺失即待核",
    },
    ("MEM-LATENCY-01", "interf"): {
        "files": "mlp*-g*-r*.json、iostat.log、pidstat.log",
        "rule": "全部标注：每份样本带 interference.annotation；no_source 判不合格"
                "（无采样源不等于无干扰），annotated 的窗口保留不删除",
    },
    ("MEM-ALLOC-01", "page"): {
        "files": "pagesize.txt",
        "rule": "覆盖完整：页大小、THP 状态、HugePages 三项都要有；登记了 THP 还要不比变",
    },
    ("MEM-ALLOC-01", "n"): {
        "files": "alloc-c*-r*.json",
        "rule": "全部报出：每份产物顶层 batch 与 records[].batch 一致且 >0；"
                "同一配置各次 batch 必须相同（批样本量中途改过就等于换了条件）；"
                "样本数不足（同一配置 <2 次）的配置标为不可用、不计入结论",
    },
    ("STOR-BLOCK-01", "crc"): {
        "files": "smoke-*.json",
        "rule": "全部通过：10 份齐全，每份 error=0、verify_errors=0、有实际读写字节",
    },
    ("SBX-TRAJ-01", "trace"): {
        "files": "cfg*-r*.json",
        "rule": "全部一致：每份 steps_matched=steps_total，且 mismatches 为空",
    },
    ("SBX-RUNTIME-01", "func"): {
        "files": "cfg*-r*.json、snapshot.txt",
        "rule": "覆盖完整：生命周期、隔离矩阵、文件系统、配额、网络五类都要有样本且全为真；"
                "快照只在 criu 可用时要求（snapshot.txt 里 exit=127 表示缺 criu 未执行，"
                "记缺项，不算不成立）",
    },
    ("SBX-CODETASK-01", "cls"): {
        "files": "classify.json",
        "rule": "覆盖完整：四类计数齐全且之和等于 100",
    },
    ("SBX-RL-01", "reward"): {
        "files": "qualify.json",
        "rule": "全部一致：160 组轨迹与 reward 逐值一致，mismatches 为空",
    },
    ("DB-OLTP-01", "gate"): {
        "files": "prep.txt、smoke.txt、samples.txt",
        "rule": "全部通过：3 次准备 + 20 次冒烟 + 20 条 SQL 样本，失败数均为 0",
    },
    ("DB-KV-01", "count"): {
        "files": "count-check.csv 或 c*-r*.json + 对应 hdr 文本",
        "rule": "逐组一致：HDR 样本数与 JSON Count 相等，不一致的配置拒绝成绩",
    },
    ("VEC-EMBED-01", "mrr"): {
        "files": "quality.csv",
        "rule": "登记比对：MRR / nDCG 相对 FP32 的跌幅不超过 baseline 的容差",
    },
    ("STOR-ALGO-01", "correct"): {
        "files": "gate.json",
        "rule": "全部通过：25 项算法输出与参考值一致",
    },
    ("STOR-CTX-01", "consist"): {
        "files": "consistency.json",
        "rule": "全部一致：核验键数 > 0 且没有不一致键",
    },
    ("HPC-LINPACK-01", "src"): {
        "files": "hpl-src.sha256",
        "rule": "登记比对：源码哈希一致；登记了 Make 必选项还要逐项出现",
    },
    ("HPC-LINPACK-01", "res"): {
        "files": "hpl-*.out",
        "rule": "覆盖完整：每组 20 份且全部 PASSED；有 FAILED 即不合格，不足 20 份待核",
    },
    ("APP-GRAPH-01", "correct"): {
        "files": "qual-status.txt、cert-*.json、qual-*.txt",
        "rule": "逐组一致：优先比参考哈希，其次看证书；只有运行状态不足以判正确",
    },
    ("APP-FIN-01", "value"): {
        "files": "qual-*.json",
        "rule": "覆盖完整：60 组 verified 全为真；缺字段即待核",
    },
    ("APP-EDA-01", "fir"): {
        "files": "qual-out-g*-*.txt",
        "rule": "覆盖完整：60 份且都带比对标记，出现 MISMATCH 即不合格",
    },
    ("REL-SOAK-01", "health"): {
        "files": "health.log、dmesg-tail.log、smart-after.txt",
        "rule": "全部通过：ECC 首末差为 0、无内核崩溃关键字、无 SSD 关键告警",
    },
    ("REL-SOAK-01", "verify"): {
        "files": "verify.json",
        "rule": "全部通过：数据校验一致且索引核验数 > 0、失败数为 0",
    },
    ("REL-FAULT-01", "loss"): {
        "files": "cfg*-r*.json",
        "rule": "全部通过：40 组，lost 与 corrupted 全为 0",
    },
}


CONTRACT = {
    # ---------------------------------------------------------------- CPU-RUNTIME-01
    # 任务集是自实现的 langbench.py（同语义合成负载），不再有 node-32 那套
    # 3,200 项检查点。判据改成「逐值校验通过」：每个任务都要算出同一个素数
    # 和、转出同样多的 JSON 键。产物是多份 <runtime>-t<r>.json，聚合口径写在
    # 步骤 6 里（每份的 checkpoints_passed 累加），这里取最小通过数即「有没有
    # 任何一份不通过」。
    "CPU-RUNTIME-01": {
        "temp_peak_c": {
            "file": "temp.log",
            "kind": "thermal_pairs",
            "unit": "°C",
            "note": "每行「<epoch> <毫摄氏度>」，末尾可能有「STOP 75C at ...」行。"
                    "取值取全程最高一次，不取平均——平均会把触顶那一刻抹掉。",
        },
        "checkpoints_passed": {
            "file": "*-t*.json",
            "kind": "checkpoints",
            "unit": "项",
            "note": "每份 JSON 需给出 checkpoints_total / checkpoints_passed。"
                    "取最小通过数：任意一份有任务结果对不上，该份就不通过。",
        },
    },
    # ---------------------------------------------------------------- SBX-RUNTIME-01
    "SBX-RUNTIME-01": {
        "snapshot_diag_s": {
            "file": "snapshot.txt",
            "kind": "snapshot_elapsed",
            "unit": "秒",
            "note": "每行「checkpoint|restore i=N exit=R elapsed_ms=M」。诊断时长取最差一次；"
                    "exit=124 表示 30 秒内未完成，按 30 秒计（不按 0 计，也不重试到通过）。",
        },
        "pooled_p99_lt_fresh": {
            "file": "pair-pool-*.json、pair-fresh-*.json",
            "kind": "paired_p99",
            "unit": "bool",
            "note": "同一 pair 的池化 P99 中位须低于新进程 P99 中位，18 组逐组比较；"
                    "任一组不低于即不成立。",
        },
    },
    # ---------------------------------------------------------------- DB-OLTP-01
    "DB-OLTP-01": {
        "arrival_rate_pct": {
            "file": "sf1000-open*-r*.log",
            "kind": "pgbench_arrival",
            "unit": "%",
            "note": "从 pgbench 开放到达日志取「实际处理事务数 ÷ 目标速率×时长」。"
                    "目标 50/80/95% 三档分别算，取最差一档。",
        },
    },
    # ---------------------------------------------------------------- VEC-SEARCH-01
    "VEC-SEARCH-01": {
        "recall_at10_pct": {
            "file": "q*-r*.json",
            "kind": "recall_json",
            "unit": "%",
            "note": "每次查询配置的 recall_at10（百分比）。取全部配置与轮次里的最小值。",
        },
        "recall_at50_pct": {
            "file": "q*-r*.json",
            "kind": "recall_json",
            "unit": "%",
            "note": "同上，字段 recall_at50。",
        },
        # recall_summary 的 ##METRICS## 里带了 QPS 与延迟；方案原文要 QPS，
        # 原契约只有两项召回。
        "qps_median": {
            "file": "vec-search-01-*.log",
            "kind": "summary_metrics",
            "field": "qps_median",
            "unit": "次/秒",
            "note": "recall_summary 的 ##METRICS##：只在召回达标的配置上汇总，"
                    "不达标的标 uncmp、不参与吞吐比较。",
        },
        "qps_min": {
            "file": "vec-search-01-*.log",
            "kind": "summary_metrics",
            "field": "qps_min",
            "unit": "次/秒",
            "note": "同上，取最小的一组。",
        },
        "lat_p50_ms": {
            "file": "q*-r*.json",
            "kind": "summary_metrics",
            "field": "lat_p50_ms",
            "unit": "ms",
            "note": "单次查询延迟的中位。",
        },
        "lat_p99_ms": {
            "file": "q*-r*.json",
            "kind": "summary_metrics",
            "field": "lat_p99_ms",
            "unit": "ms",
            "note": "单次查询延迟的 99 分位。",
        },
    },
    # ---------------------------------------------------------------- HPC-LINPACK-01
    "HPC-LINPACK-01": {
        "hpcg_elapsed_s": {
            "file": "hpcg-*.out",
            "kind": "hpcg_time",
            "unit": "秒",
            "note": "从 xhpcg 输出取 Total Time。这一项是反向判据：≥1800 秒才算有效观测，"
                    "跑得短不等于跑得快。",
        },
        # hpl_summary 的 ##METRICS## 给了 GFLOP/s、残差与 CV；方案原文三项都要。
        "gflops_median": {
            "file": "hpc-linpack-01-*.log",
            "kind": "summary_metrics",
            "field": "gflops_median",
            "unit": "GFLOP/s",
            "note": "各次 xhpl 的 Gflops 中位数。HPL 2.3 未改源，FP64。",
        },
        "gflops_min": {
            "file": "hpc-linpack-01-*.log",
            "kind": "summary_metrics", "field": "gflops_min",
            "unit": "GFLOP/s", "note": "同上，取最小的一次。",
        },
        "gflops_max": {
            "file": "hpc-linpack-01-*.log",
            "kind": "summary_metrics", "field": "gflops_max",
            "unit": "GFLOP/s", "note": "同上，取最大的一次。",
        },
        "residual_max": {
            "file": "hpc-linpack-01-*.log",
            "kind": "summary_metrics", "field": "residual_max",
            "unit": "-", "note": "各次 ||Ax-b|| 校验值的最大者，判据阈值 16。",
        },
        "residual_pass_count": {
            "file": "hpc-linpack-01-*.log",
            "kind": "summary_metrics", "field": "residual_pass_count",
            "unit": "次", "note": "残差 ≤ 阈值的次数。",
        },
        "cv_pct": {
            "file": "hpc-linpack-01-*.log",
            "kind": "summary_metrics", "field": "cv_pct",
            "unit": "%", "note": "同库同规模多轮之间的 CV，取最差一组。",
        },
    },
    # ---------------------------------------------------------------- STOR-CTX-01
    "STOR-CTX-01": {
        "shard_consistency": {
            "file": "consistency.json",
            "kind": "summary_bool",
            "field": "consistent",
            "unit": "bool",
            "note": "ct_verify 逐键读回比对：归属分片读回一致，且非归属分片不得持有。",
        },
        "median_req_per_s": {
            "file": "stor-ctx-01-*.log",
            "kind": "summary_metrics", "field": "median_req_per_s",
            "unit": "次/秒", "note": "median_cv 按 config 分组的中位数（24 配置）。",
        },
        "median_req_per_s_worst_group": {
            "file": "stor-ctx-01-*.log",
            "kind": "summary_metrics", "field": "median_req_per_s_worst_group",
            "unit": "次/秒", "note": "同上，最慢的那一档。",
        },
        "median_change_per_s": {
            "file": "stor-ctx-01-*.log",
            "kind": "summary_metrics", "field": "median_change_per_s",
            "unit": "次/秒", "note": "变更量与请求量同报，不能只报一个。",
        },
        "median_mib_per_s": {
            "file": "stor-ctx-01-*.log",
            "kind": "summary_metrics", "field": "median_mib_per_s",
            "unit": "MiB/s", "note": "块带宽中位。",
        },
        "median_lat_p99_ms": {
            "file": "stor-ctx-01-*.log",
            "kind": "summary_metrics", "field": "median_lat_p99_ms",
            "unit": "ms", "note": "块访问 P99 中位。",
        },
        "cv_pct": {
            "file": "stor-ctx-01-*.log",
            "kind": "summary_metrics", "field": "cv_pct",
            "unit": "%", "note": "同配置 2 轮之间的 CV，取最差一组。",
        },
    },
    # ---------------------------------------------------------------- VEC-LLM-01
    "VEC-LLM-01": {
        "mem_high_hit": {
            "file": "memory-events.txt",
            "kind": "cgroup_high",
            "unit": "bool",
            "note": "cgroup v2 memory.events 的 high 计数，>0 即视为触顶。"
                    "触 memory.high 属保护性停止，记 LIMITED 不记 FAIL。",
        },
    },
    # ---------------------------------------------------------------- REL-SOAK-01
    "REL-SOAK-01": {
        "common_duration_s": {
            "file": "start.epoch、end.epoch",
            "kind": "epoch_delta",
            "unit": "秒",
            "note": "两个文件各一行 epoch 秒。共同连续时长以两者之差为准，"
                    "不用负载脚本自报的 duration 替代。",
        },
        "temp_peak_c": {
            "file": "health.log",
            "kind": "thermal_kv",
            "unit": "°C",
            "note": "每行「<epoch> temp=<毫摄氏度> ecc=<计数>」，取全程最高温。",
        },
    },
    # ---------------------------------------------------------------- REL-FAULT-01
    "REL-FAULT-01": {
        "precheck_pass": {
            "file": "gate.json",
            "kind": "checkpoints",
            "unit": "项",
            "note": "1,200 个前置正确性检查点须全部通过；字段 checkpoints_total / "
                    "checkpoints_passed。",
        },
    },
}


def keys_for(case_id):
    return sorted((CONTRACT.get(case_id) or {}).keys())


def script_spec(case_id, check_id):
    return SCRIPT_CONTRACT.get((case_id, check_id))


def spec(case_id, key):
    return (CONTRACT.get(case_id) or {}).get(key)


def kinds():
    """契约里用到的全部 kind，供 parsers_v3 自检是否都实现了。"""
    out = set()
    for cid, m in CONTRACT.items():
        for k, v in m.items():
            out.add(v["kind"])
    return sorted(out)
