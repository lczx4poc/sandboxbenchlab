#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""metrics_v3.py — v3（36 项、10 组）的指标口径与图表分组。

为什么与 v2 的 metrics.py 分开：v2 的 SPECS 是按 50 条沙箱用例手写的，
键名（median / retention_pct / tps_sbx）全部来自沙箱脚本；v3 的键来自
`evidence_contract.CONTRACT`——从产物算出来的量，口径写在契约里。两套键
没有任何一个是同义的（v2 的 median 是「沙箱内延迟中位」，v3 的 median
根本不存在），混在一张表里只会互相冒充。

三层内容，各自有明确来源，都不靠估：
1. DECLARED —— 每例「该报什么」，逐字取自 catalog 的 `metric` 字段（方案原文）。
   自测里与 catalog 逐条比对，防止这里悄悄漂移成另一套说法。
2. ROWS —— 每例「已经能算出什么」，键、单位、方向全部取自 CONTRACT 的声明；
   没有契约的用例留空，报告里显示方案原文口径 + 「本项无数值输出」，
   而不是编一行 median 出来凑数。
3. CHARTS —— 只画「同单位、同语义」的量。量级差太远的（1,800 秒与 86,400 秒）
   先按方案门槛归一成倍数再画，倍数的分母写在 note 里，可回查。

方向 dir：up 越大越好 / down 越小越好 / "" 只陈述事实。
"""
from __future__ import annotations

UP, DOWN, FLAT = "up", "down", ""

COLORS = ("#2f7d5f", "#3b7fb5", "#c4893a", "#8a6bb0", "#b4553f", "#5f7a8a")

# ---------------------------------------------------------------- 1. 口径
# 与方案原文逐字一致。这里不手工维护——手工维护必然漂移（改方案时忘改这张表，
# 或改表时以为是在改方案）。生成目录时由 build_catalog_v3 把 plan36_data 的
# metric 字段写进 catalog/cases_v3.json，这里从那份 catalog 读回来。
#
# 读不到 catalog 时回退到内嵌副本：报告生成不能因为少了一个 JSON 就整份不出。
_FALLBACK = {
    "SYS-HW-AUDIT-01": "身份与拓扑可重现；无配置变更",
    "CPU-BASE-01": "events/s 中位数；SPEC 分数",
    "CPU-RUNTIME-01": "任务/s 中位数、P99、峰温",
    "CPU-BUILD-01": "clean / incremental 构建耗时（按线程档分报，秒）",
    "MEM-BANDWIDTH-01": "Copy / Triad 带宽（MB/s，最优值中位数）、工作集",
    "MEM-LATENCY-01": "访问延迟（ns，含最慢组）、采样窗口数、CV",
    "MEM-NUMA-01": "交接延迟、锁吞吐、等待分布",
    "MEM-ALLOC-01": "分配/释放/触页耗时（ns/次）、各指标 CV、批样本量",
    "STOR-BLOCK-01": "IOPS、带宽、clat P99、吞吐 CV",
    "NET-TCP-01": "goodput、P99、重传",
    "NET-RDMA-01": "带宽、半 RTT",
    "SBX-TRAJ-01": "轨迹执行吞吐、P50/P99（含最差档）、执行正确性、CV",
    "SBX-RUNTIME-01": "逐项 boolean、配对 P99",
    "SBX-CODETASK-01": "任务吞吐（含最慢轮）、单任务/配对耗时、分类计数、CV",
    "SBX-RL-01": "环境步进吞吐（含最慢配置）、轨迹/判定/reward 正确性、CV",
    "DB-OLAP-01": "研究 QphH、CV",
    "DB-OLTP-01": "TPS、P99、到达率",
    "DB-KV-01": "吞吐、CV",
    "DB-MQ-01": "吞吐、CV",
    "VEC-SEARCH-01": "Recall@10、Recall@50、QPS",
    "VEC-EMBED-01": "MRR / nDCG 变化、吞吐 CV",
    "VEC-LLM-01": "组生成 tok/s、TTFT、JSON 符合率",
    "VEC-GPU-01": "—",
    "VEC-GPUBACKEND-01": "—",
    "STOR-ALGO-01": "加解密/校验/纠删各类吞吐、CV、校验实现模式（硬件指令/查表）",
    "STOR-OBJ-01": "吞吐、CV",
    "STOR-CTX-01": "请求量、变更量、CV",
    "HPC-LINPACK-01": "GFLOP/s、残差、CV",
    "HPC-CFD-01": "求解耗时、CV",
    "APP-GRAPH-01": "图内核耗时（含最慢配置）、CV",
    "APP-MEDIA-01": "图片/视频处理耗时（各含最慢配置）、CV、限流计数",
    "APP-FIN-01": "端到端耗时（含最慢配置）、逐值正确性、CV",
    "APP-EDA-01": "冷编译构建耗时、仿真耗时、CV",
    "APP-ORCH-01": "调度吞吐（任务/秒，含最慢分组）、CV",
    "REL-SOAK-01": "连续时长、健康记录、峰温",
    "REL-FAULT-01": "确认写入速率与总量、丢失/损坏数、恢复时长",
}


def _load_declared():
    """从 catalog 读口径原文；读不到就用内嵌副本。"""
    import json
    import os
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "catalog", "cases_v3.json")
    try:
        with open(p, encoding="utf-8") as f:
            cat = json.load(f)
        got = {c["id"]: (c.get("metric") or "") for c in cat.get("cases") or []}
        return got or dict(_FALLBACK)
    except (OSError, ValueError, KeyError):
        return dict(_FALLBACK)


DECLARED = _load_declared()

# ---------------------------------------------------------------- 2. 可取值
# 每一行都是「这一项测出来的那个数」，不是「这一项合不合格」。
#
# 这张表原先只登记了 8 条用例，且大多是门槛量（到达率、召回、时长）。
# 后果很直接：36 项里 28 项在报告里只剩一个 cv_pct，横向对比时能摆出来的
# 只有 2 项。粒度粗不是排版问题——是这家表就没把它们登记进来。
#
# 登记口径：
#   · label 写「量的名字」，不是判据名字（「分配中位耗时」而不是「CV ≤ 5%」）
#   · limit 一律写「参考」，它只是读数旁边的一条参照线，不构成通过判定
#   · how 写「这个数怎么从产物里算出来的」，让读者能回查
#   · 同一条用例的多个维度都要登记：只给一个数就是又回到粗粒度
# 键名对应各汇总脚本 ##METRICS## 里报出来的键；脚本没报的键不登记，
# 免得表里出现一列永远「未取到」的空位。
ROWS = {
    # ---------------------------------------------------------- 硬件与基础
    # SYS-HW-AUDIT-01 只采集不判定，ROWS 刻意留空：它没有「已经能算出什么」的读数，
    # 唯一产出是硬件画像本身（catalog 的 metrics 行直接读画像字段）。
    "CPU-BASE-01": [
        # 原登记为空，于是这例跑通了也一个数都报不出来——而它恰恰是最容易
        # 出数的一条。四个维度都来自 cpu-base-01-summary.json，键名逐字对齐。
        {"k": "events_per_s_median", "label": "全核档 events/s", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "sysbench cpu 各轮 events per second 的中位数（线程数 = nproc）"},
        {"k": "events_per_s_half", "label": "半核档 events/s", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "同上，线程数 = nproc/2；与全核档同报才能看出 SMT 扩展"},
        {"k": "scale_ratio", "label": "两档扩展比", "unit": "×", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "全核档中位 ÷ 半核档中位；接近 2 说明兄弟线程各自有独立执行资源"},
        {"k": "p99_ms", "label": "单次事件 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "全核档各轮 99th percentile 的中位数"},
        {"k": "cv_pct", "label": "两档间变异系数", "unit": "%", "dir": DOWN,
         "kind": "num", "limit": "参考",
         "how": "取半核档与全核档 CV 的较大者；档内只有 3 轮，CV 偏大属预期"},
    ],
    "CPU-RUNTIME-01": [
        {"k": "temp_peak_c", "label": "带内温度峰值", "unit": "°C", "dir": DOWN,
         "kind": "num", "limit": "< 75", "lv": 75, "how": "temp.log 全程最高一次，不取平均"},
        # 原登记写 precheck_pass≥3200，那是 pyperformance 口径的旧键。新口径是
        # langbench 的逐值校验通过数（每任务校验素数和 + JSON 键数），量级完全
        # 不同（完整档 256×3=768，验证档 64×3=192），写死门槛会变成假门槛。
        # 契约里的 checkpoints_passed 是「最小单轮通过数」（任一轮对不上即作废），
        # 汇总脚本报的是「全部轮次合计」——两个口径分开登记，否则同名互盖，
        # 报告上只剩 64 而不见 384，读起来像只通过了 1/6。
        {"k": "checkpoints_passed_min_round", "label": "单轮最少通过检查点", "unit": "项", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "各运行时各轮 checkpoints_passed 的最小值；任一轮对不上，该轮作废"},
        {"k": "checkpoints_passed_total", "label": "检查点通过合计", "unit": "项", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "实测运行时全部轮次的 checkpoints_passed 之和；与上行的最小单轮不是同一口径"},
        {"k": "tasks_per_s", "label": "任务吞吐（最快运行时）", "unit": "任务/秒", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "三套运行时里 tasks_per_s 中位最高的那套；不同运行时不可直接比绝对值"},
        {"k": "p99_ms", "label": "单任务 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "三套运行时 p99 中位里的最大值（含最差运行时）"},
        {"k": "runtimes_measured", "label": "实测运行时数", "unit": "套", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "本轮真正跑出数的运行时套数；缺失的记 absent，不拿空文件充数"},
    ],
    "CPU-BUILD-01": [
        # clean 与 inc 是两种构建，键名带前缀区分——两者合报一个数没有意义，
        # 冷编译与增量编译差一个数量级。
        {"k": "clean_median_elapsed_s", "label": "clean 构建耗时", "unit": "秒", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各线程档 clean 构建耗时的中位再取中位"},
        {"k": "clean_median_elapsed_s_worst_group", "label": "clean 最慢线程档", "unit": "秒", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各线程档里最慢的那一档（通常是单线程）"},
        {"k": "inc_median_elapsed_s", "label": "增量构建耗时", "unit": "秒", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各线程档增量构建耗时的中位再取中位"},
    ],

    # ---------------------------------------------------------- 内存与互连
    "MEM-BANDWIDTH-01": [
        {"k": "Copy", "label": "Copy 带宽", "unit": "MB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "9 次 STREAM 的 Copy 最优值中位数"},
        {"k": "Triad", "label": "Triad 带宽", "unit": "MB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "同上，Triad 一项"},
        {"k": "working_set_gib", "label": "工作集", "unit": "GiB", "dir": FLAT,
         "kind": "num", "limit": "档位声明值", "how": "STREAM 日志的 Total memory required，只能有一个值"},
    ],
    "MEM-LATENCY-01": [
        {"k": "median_latency_ns", "label": "访问延迟中位", "unit": "ns", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "逐组中位延迟再取中位；组按 group×mlp 分"},
        {"k": "median_latency_ns_worst_group", "label": "最慢组延迟", "unit": "ns", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各 (group,mlp) 组中位里的最大值"},
        {"k": "window_count", "label": "采样窗口数", "unit": "个", "dir": UP,
         "kind": "num", "limit": "参考", "how": "plan.json 声明的窗口数与被测产物一致才算覆盖完整"},
    ],
    "MEM-ALLOC-01": [
        {"k": "median_alloc_ns", "label": "分配耗时", "unit": "ns/次", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置 alloc_ns 中位再取中位；batch=1000 摊薄调度噪声"},
        {"k": "median_free_ns", "label": "释放耗时", "unit": "ns/次", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "同上，free_ns"},
        {"k": "median_touch_ns", "label": "首次触页耗时", "unit": "ns/次", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "同上，touch_ns（含首次触页）"},
    ],

    # ---------------------------------------------------------- 存储 IO
    "STOR-BLOCK-01": [
        {"k": "iops", "label": "IOPS", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置各轮 IOPS 的中位数"},
        {"k": "clat_p99_ms", "label": "完成延迟 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置各轮 clat p99 的中位数"},
        {"k": "bw_mib", "label": "带宽", "unit": "MiB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置各轮带宽的中位数"},
    ],

    # ---------------------------------------------------------- 运行时与 Agent
    "SBX-TRAJ-01": [
        {"k": "steps_per_s", "label": "轨迹执行吞吐", "unit": "步/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "逐配置吞吐中位再取中位"},
        {"k": "steps_per_s_min", "label": "最慢配置吞吐", "unit": "步/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置吞吐中位里的最小值"},
        {"k": "p50_ms", "label": "单步延迟 P50", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "逐配置 P50 中位再取中位"},
        {"k": "p99_ms", "label": "单步延迟 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "逐配置 P99 中位再取中位"},
        {"k": "p99_ms_worst", "label": "最差配置 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置 P99 里的最大值——尾部量要看最差档"},
    ],
    "SBX-CODETASK-01": [
        {"k": "task_per_s", "label": "任务吞吐", "unit": "任务/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各轮 task_per_s 中位数"},
        {"k": "task_per_s_min", "label": "最慢轮吞吐", "unit": "任务/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各轮 task_per_s 的最小值"},
        {"k": "pair_median_ms", "label": "配对任务耗时", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "同任务两次执行的配对耗时中位"},
        {"k": "single_median_ms", "label": "单任务耗时", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "单次执行耗时中位，与配对值并列看开销"},
    ],
    "SBX-RL-01": [
        {"k": "median_steps_per_s", "label": "环境步进吞吐", "unit": "步/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置 steps_per_s 中位再取中位"},
        {"k": "median_steps_per_s_worst_group", "label": "最慢配置吞吐", "unit": "步/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置中位里的最小值"},
    ],

    # ---------------------------------------------------------- 数据库
    "DB-OLTP-01": [
        {"k": "tps", "label": "事务吞吐", "unit": "TPS", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置各轮 tps 中位数"},
        {"k": "arrival_rate_pct", "label": "开放到达率", "unit": "%", "dir": UP,
         "kind": "num", "limit": "参考", "how": "处理事务数 ÷（目标速率×时长），最差一档"},
    ],

    # ---------------------------------------------------------- 存储算法
    "STOR-ALGO-01": [
        {"k": "openssl_mb_s", "label": "对称加解密吞吐", "unit": "MB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "openssl 各项的中位数"},
        {"k": "crc32c_mb_s", "label": "CRC32C 校验吞吐", "unit": "MB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "crc32c 各项的中位数"},
        {"k": "crc32c_hw_mode", "label": "校验走硬件指令", "unit": "",
         "dir": UP, "kind": "num", "limit": "参考",
         "how": "1=sse4.2/aarch64-crc 硬件指令，0=查表。"
                "两种实现的吞吐差一个数量级，不标注就会被读成设备差距"},
        {"k": "ec_mb_s", "label": "纠删码重建吞吐", "unit": "MB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "EC 编解码的中位数"},
    ],
    # STOR-OBJ-01 走的是 S3 协议（SeaweedFS 网关）+ warp，读数单位是 MiB/s。
    # 报「段中位」与「最慢段」两个：warp 每个配置内部按 1 秒切段，
    # 只看总平均会把周期性掉速抹平。
    "STOR-OBJ-01": [
        {"k": "throughput_mb_s_median", "label": "S3 吞吐", "unit": "MiB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置实测吞吐的中位数（bytes/时长推算）"},
        {"k": "throughput_mb_s_min", "label": "最慢配置吞吐", "unit": "MiB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置吞吐里的最小值"},
        {"k": "segment_median_mb_s", "label": "段中位吞吐", "unit": "MiB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "每秒分段读数的中位数，反映稳态水平"},
        {"k": "segment_slowest_mb_s", "label": "最慢分段吞吐", "unit": "MiB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置里最慢那一秒，反映抖动下限"},
        {"k": "cv_pct", "label": "吞吐 CV", "unit": "%", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "同配置重复间的波动，只判重复性"},
    ],
    "DB-MQ-01": [
        {"k": "throughput_median", "label": "生产吞吐", "unit": "条/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置 records/sec 的中位数"},
        {"k": "throughput_min", "label": "最慢配置吞吐", "unit": "条/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置 records/sec 里的最小值"},
        {"k": "mb_s_median", "label": "生产带宽", "unit": "MB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置 MB/sec 的中位数"},
        {"k": "lat_avg_ms_median", "label": "平均发送延迟", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置 avg latency 的中位数"},
        {"k": "p99_ms_median", "label": "发送延迟 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置 99th latency 的中位数"},
        {"k": "p99_ms_max", "label": "最差配置 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置 P99 里的最大值"},
        {"k": "cv_pct", "label": "吞吐 CV", "unit": "%", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "同配置重复间的波动"},
    ],

    # ---------------------------------------------------------- 领域应用
    "APP-GRAPH-01": [
        {"k": "median_elapsed_ms", "label": "图内核耗时", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置 elapsed_ms 中位再取中位；-n 32 摊薄计时噪声"},
        {"k": "median_elapsed_ms_worst_group", "label": "最慢内核耗时", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置中位里的最大值"},
    ],
    "APP-MEDIA-01": [
        {"k": "median_image_ms", "label": "图片处理耗时", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各图片配置耗时中位再取中位"},
        {"k": "worst_image_ms", "label": "最慢图片配置", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "4K 缩放这类重活会被平均摊平，单列最差值"},
        {"k": "median_video_s", "label": "视频处理耗时", "unit": "s", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各视频配置耗时中位再取中位"},
        {"k": "worst_video_s", "label": "最慢视频配置", "unit": "s", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各视频配置中位里的最大值"},
    ],
    "APP-FIN-01": [
        {"k": "median_elapsed_ms", "label": "端到端耗时", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置 elapsed_ms 中位再取中位"},
        {"k": "median_elapsed_ms_worst_group", "label": "最慢配置耗时", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置中位里的最大值"},
    ],
    "APP-EDA-01": [
        {"k": "median_elapsed_s", "label": "构建耗时", "unit": "秒", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "9 次冷编译 elapsed_s 的中位数"},
    ],
    "APP-ORCH-01": [
        {"k": "median_throughput", "label": "调度吞吐", "unit": "任务/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各分组 throughput 中位再取中位"},
        {"k": "median_throughput_worst_group", "label": "最慢分组吞吐", "unit": "任务/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各分组中位里的最小值"},
    ],

    # ---------------------------------------------------------- 故障恢复
    "REL-FAULT-01": [
        {"k": "acked_per_s", "label": "确认写入速率", "unit": "条/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "确认写入数 ÷ 各自注入耗时，取中位；这是「扛住了多少」"},
        {"k": "acked_total", "label": "确认写入总量", "unit": "条", "dir": UP,
         "kind": "num", "limit": "参考", "how": "40 组注入的确认写入累加"},
        {"k": "lost_total", "label": "丢失条数", "unit": "条", "dir": DOWN,
         "kind": "num", "limit": "0", "how": "已确认写入后注入故障，比对最终落盘"},
        {"k": "corrupted_total", "label": "损坏条数", "unit": "条", "dir": DOWN,
         "kind": "num", "limit": "0", "how": "逐条校验和核对"},
        {"k": "recovery_s_median", "label": "恢复耗时中位", "unit": "秒", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各次注入从故障到可服务的时间中位"},
        {"k": "recovery_s_max", "label": "恢复耗时最长", "unit": "秒", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各次注入里的最大值"},
    ],
    "SBX-RUNTIME-01": [
        # 原登记写「18 组配对」，验证档只有 2 组、完整档 18 组——写死组数在
        # 两档下都会说谎。这里只登记读数本身，组数交给产物。
        {"k": "snapshot_diag_s", "label": "有界诊断耗时（最差一次）", "unit": "秒", "dir": DOWN,
         "kind": "num", "limit": "参考",
         "how": "runc checkpoint 最差一次；exit=124 按 30 秒计。缺 criu 时该步未执行、"
                "此键不出数（显示「-」），不补 0——0 秒会被读成「快照零开销」"},
        {"k": "boolean_samples", "label": "boolean 样本数", "unit": "个", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "各配置各轮五类 boolean 的样本总数（不含快照）"},
        {"k": "boolean_false", "label": "为假的 boolean 数", "unit": "个", "dir": DOWN,
         "kind": "num", "limit": "参考",
         "how": "五类 boolean 里为假的逐条累计；0 才代表功能矩阵全部成立"},
        {"k": "pooled_p99_lt_fresh", "label": "池化 P99 低于新进程", "unit": "bool", "dir": FLAT,
         "kind": "bool", "limit": "参考",
         "how": "逐组配对比较 pool 与 fresh 的 P99，任一组不成立即不成立；只记录不作判定"},
    ],
    "VEC-SEARCH-01": [
        {"k": "recall_at10_pct", "label": "Recall@10", "unit": "%", "dir": UP,
         "kind": "num", "limit": "参考", "how": "全部配置与轮次取最小值"},
        {"k": "recall_at50_pct", "label": "Recall@50", "unit": "%", "dir": UP,
         "kind": "num", "limit": "参考", "how": "同上，字段 recall_at50"},
        # 方案原文三项之一是 QPS，原登记只有两项召回——跑通了也报不出吞吐。
        {"k": "qps_median", "label": "检索 QPS", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "召回达标（≥95%）配置上的 QPS 中位；不达标的配置标 uncmp、不参与比较"},
        {"k": "qps_min", "label": "最慢配置 QPS", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "同上，取最小的一组"},
        {"k": "lat_p50_ms", "label": "检索延迟中位", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "单次查询延迟的中位数"},
        {"k": "lat_p99_ms", "label": "检索延迟 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "单次查询延迟的 99 分位"},
    ],
    "HPC-LINPACK-01": [
        {"k": "hpcg_elapsed_s", "label": "HPCG 实际时长", "unit": "秒", "dir": UP,
         "kind": "num", "limit": "≥ 1800", "lv": 1800, "how": "反向门槛：跑得短不等于跑得快"},
        # 方案原文要 GFLOP/s、残差、CV 三项，原登记只有 HPCG 时长一项。
        {"k": "gflops_median", "label": "HPL 单核 GFLOP/s", "unit": "GFLOP/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各次 xhpl 的 Gflops 中位数"},
        {"k": "gflops_min", "label": "最差一次 GFLOP/s", "unit": "GFLOP/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "同上，取最小的一次（含两档问题规模）"},
        {"k": "gflops_max", "label": "最好一次 GFLOP/s", "unit": "GFLOP/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "同上，取最大的一次"},
        {"k": "residual_max", "label": "HPL 最大残差", "unit": "-", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各次 ||Ax-b|| 校验值的最大者"},
        {"k": "residual_pass_count", "label": "残差合格次数", "unit": "次", "dir": UP,
         "kind": "num", "limit": "参考", "how": "残差 ≤ 阈值（16）的次数"},
        {"k": "cv_pct", "label": "GFLOP/s 变异系数", "unit": "%", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "同库同规模多轮之间的 CV，取最差一组"},
    ],
    "STOR-CTX-01": [
        # DECLARED 里写了「请求量、变更量、CV」，但 ROWS 一个维度都没有——
        # 跑通了也一个数都报不出来。键名按 median_cv.py 的实际输出
        # （median_<field> 与 _worst_group），不另造一套。
        {"k": "median_req_per_s", "label": "请求量", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "各配置 req_per_s 的中位数再取中位；24 配置 × 2 轮"},
        {"k": "median_req_per_s_worst_group", "label": "最慢配置请求量", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "同上，取最慢的那一档"},
        {"k": "median_change_per_s", "label": "变更量", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置 change_per_s 的中位；与请求量同报"},
        {"k": "median_mib_per_s", "label": "块带宽", "unit": "MiB/s", "dir": UP,
         "kind": "num", "limit": "参考", "how": "各配置 mib_per_s 的中位"},
        {"k": "median_lat_p99_ms", "label": "块访问 P99", "unit": "ms", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "各配置 lat_p99_ms 的中位"},
        {"k": "cv_pct", "label": "请求量变异系数", "unit": "%", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "同配置 2 轮之间的 CV，取最差一组"},
        # 这条在 catalog 里是 mode="script" 判据（不是 auto），所以按登记表
        # 的规矩它属于读数行、limit 写「参考」；判定由 verifiers_v3 的
        # v_ct01_consist 负责，不靠这张表画达成条。
        {"k": "shard_consistency", "label": "双分片一致性", "unit": "bool", "dir": FLAT,
         "kind": "bool", "limit": "参考",
         "how": "逐键读回比对，且非归属分片不得持有（script 判据，见 verifiers）"},
    ],
    "VEC-LLM-01": [
        {"k": "mem_high_hit", "label": "触 memory.high", "unit": "bool", "dir": FLAT,
         "kind": "bool", "limit": "不成立", "how": "cgroup v2 memory.events 的 high 计数 > 0 即触顶"},
    ],
    "REL-SOAK-01": [
        {"k": "common_duration_s", "label": "共同连续时长", "unit": "秒", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "start/end 两个 epoch 之差，不用负载脚本自报值。完整档目标是 86400 秒，"
                "验证档是本档声明的 300 秒——门槛不写在这一行，否则验证档会在表里"
                "挂一条 0.35% 的达成条，看起来像没跑，实际是两档口径不同"},
        # 门槛放在这一行：分母是「本档声明的时长」，两档下 100% 都读作「跑满本档」。
        {"k": "duration_achieve_pct", "label": "本档时长达成率", "unit": "%", "dir": UP,
         "kind": "num", "limit": "= 100", "lv": 100,
         "how": "实际共同连续时长 ÷ 本档声明时长（duration.txt），1.0 即跑满本档"},
        {"k": "temp_peak_c", "label": "带内温度峰值", "unit": "°C", "dir": DOWN,
         "kind": "num", "limit": "< 75", "lv": 75, "how": "health.log 全程最高一次"},
        {"k": "ops_per_s", "label": "混合负载吞吐", "unit": "次/秒", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "四类负载操作总数 ÷ 实际秒数；配比 40/30/20/10 固定，吞吐可比"},
        {"k": "ops_bad", "label": "失败操作数", "unit": "次", "dir": DOWN,
         "kind": "num", "limit": "参考", "how": "负载期间报错的逐类累计，含 worker 异常"},
        {"k": "indexes_checked", "label": "结束核验索引数", "unit": "个", "dir": UP,
         "kind": "num", "limit": "参考",
         "how": "停载后逐表 count + 逐索引抽查的索引个数；0 表示没跑到核验"},
    ],
}

# ---------------------------------------------------------------- 3. 图表
# div 表示这组数先除以方案门槛再画：1.0 = 刚好达标。
CHARTS = (
    {"id": "v3-temp", "title": "带内温度峰值", "unit": "°C", "dir": DOWN,
     "note": "两项都在本机带内温区上取全程最高值，门槛同为 75°C。带内是监测点，"
             "不等于厂商校准的 CPU 结温；同一台机器两处测点位置不同，柱高有差属正常。",
     "series": (("CPU-RUNTIME-01", "temp_peak_c", "语言运行时压测"),
                ("REL-SOAK-01", "temp_peak_c", "24h 混合稳定性"))},

    {"id": "v3-pct", "title": "百分制门槛达成", "unit": "%", "dir": UP,
     "note": "三项门槛都是 95%。到达率对的是「目标速率×时长」，召回对的是查询集标签；"
             "三者口径不同，只共用一根 95% 的线，不做互相换算。",
     "series": (("DB-OLTP-01", "arrival_rate_pct", "PG 开放到达"),
                ("VEC-SEARCH-01", "recall_at10_pct", "Recall@10"),
                ("VEC-SEARCH-01", "recall_at50_pct", "Recall@50"))},

    {"id": "v3-hours", "title": "有效观测时长 ÷ 本档目标", "unit": "×", "dir": UP,
     "note": "HPCG 门槛 1,800 秒、稳定性门槛 86,400 秒，量级差 48 倍，直接画会把前者压成零。"
             "这里按各自目标归一：1.0 就是刚好够，低于 1.0 表示这一项还没跑到位。"
             "REL-SOAK-01 的分母取该来源自己声明的档位时长（验证档 300 秒、完整档 86,400 秒）——"
             "拿 86,400 去除验证档的 300 秒会画出 0.003 的柱子，看着像完全没跑，"
             "其实是两个档位在比；1.0 在任一档都读作「跑满本档时长」。",
     "div": {"HPC-LINPACK-01": 1800.0, "REL-SOAK-01": 86400.0},
     # 分母随来源自报的档位时长走：div_by_metric 命中时优先用它，取不到才回退 div
     "div_by_metric": {"REL-SOAK-01": "declared_tier_duration_s"},
     "series": (("HPC-LINPACK-01", "hpcg_elapsed_s", "HPCG 时长 / 1800s"),
                ("REL-SOAK-01", "common_duration_s", "连续时长 / 本档时长"))},

    {"id": "v3-diag", "title": "沙箱有界诊断耗时", "unit": "秒", "dir": DOWN,
     "note": "快照 checkpoint / restore 的最差一次。超过门槛记 30 秒（不重试到通过），"
             "所以 30 秒这个柱子要按「≥30」读，不是精确值。",
     "series": (("SBX-RUNTIME-01", "snapshot_diag_s", "最差一次诊断"),)},

    # 下面两张是 DB-MQ-01 / STOR-OBJ-01 跑通后补的。之前这两例一个图都没有，
    # 于是对比页第三节明明有 12 个维度，却写着「各来源都没有量化指标」——
    # 文字与事实相反。两例的量都自带单位（条/秒、MiB/s、ms），同图同单位即可。
    {"id": "v3-mq-qps", "title": "Kafka 生产吞吐（各配置中位数）", "unit": "条/秒", "dir": UP,
     "note": "9 个配置（3 组 records × 3 组 record-size）各跑一遍，取 records/sec 的中位数。"
             "这是中位而不是峰值：峰值只代表最容易的那档，中位才代表常见的档。",
     "series": (("DB-MQ-01", "throughput_median", "生产吞吐"),)},

    {"id": "v3-mq-lat", "title": "Kafka 发送延迟", "unit": "ms", "dir": DOWN,
     "note": "平均延迟取各配置中位数；P99 取中位数，最差 P99 取各配置最大值。"
             "三者不是同一根柱的不同画法——平均看不出长尾，P99 中位看不出最差那档，"
             "必须并排看才知道尾部到底有多长。",
     "series": (("DB-MQ-01", "lat_avg_ms_median", "平均延迟"),
                ("DB-MQ-01", "p99_ms_median", "P99（中位）"),
                ("DB-MQ-01", "p99_ms_max", "P99（最差配置）"))},

    {"id": "v3-st-bw", "title": "S3 吞吐（warp，1MiB / 4MiB 对象）", "unit": "MiB/s", "dir": UP,
     "note": "段中位是逐秒读数的中位数（稳态），最慢配置是四个配置里的最小吞吐，"
             "最慢分段是全程最慢的那一秒。三个数同单位但含义不同："
             "段中位高而最慢分段低，说明存在周期性掉速，只报平均值会把它盖掉。",
     "series": (("STOR-OBJ-01", "segment_median_mb_s", "段中位"),
                ("STOR-OBJ-01", "throughput_mb_s_min", "最慢配置"),
                ("STOR-OBJ-01", "segment_slowest_mb_s", "最慢分段"))},
)


# ---------------------------------------------------------------- 查询
def declared_of(cid):
    """该例的量化口径原文；没有登记返回空串（不猜）。"""
    return DECLARED.get((cid or "").upper()) or ""


def rows_of(cid):
    return ROWS.get((cid or "").upper()) or []


def has_data(cid, raw):
    rows = [r for r in rows_of(cid) if _pick(raw, r["k"], r["kind"]) is not None]
    return bool(rows)


def _pick(raw, key, kind):
    v = (raw or {}).get(key)
    if kind == "bool":
        return v if isinstance(v, bool) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v


def rows_for(cid, raw):
    """指标明细行：[{k,label,unit,dir,kind,value,limit,how,missing}]。

    契约里登记了、但这轮没取到的键同样出列（missing=True），原因是「没数是
    结论的一部分」——把它藏起来，读者会以为这项只有这一点内容。
    """
    out = []
    for r in rows_of(cid):
        v = _pick(raw, r["k"], r["kind"])
        row = dict(r)
        row["value"] = v
        row["missing"] = v is None
        out.append(row)
    return out


def primary_of(cid, raw):
    """主表「关键指标」那一格：按 ROWS 顺序取第一个有值的。

    只给一个数时优先给比值/门槛量（能直接看出达标与否），再给绝对值；
    这与 ROWS 的排列顺序一致，不再另设一套优先级。
    """
    for r in rows_of(cid):
        v = _pick(raw, r["k"], r["kind"])
        if v is None:
            continue
        if r["kind"] == "bool":
            return {"key": r["k"], "name": r["label"], "unit": "",
                    "text": "成立" if v else "不成立"}
        return {"key": r["k"], "name": r["label"], "unit": r["unit"], "value": v}
    return None


def coverage(cases):
    """这轮有多少例真拿到了数——报告要用它解释「为什么图只有几张」。

    cases: [{id, metrics}]。返回 (登记数, 取到数, 登记但未取到的编号)。
    """
    declared = got = 0
    missing = []
    for c in cases or []:
        cid = (c.get("id") or c.get("case_id") or "").upper()
        if not rows_of(cid):
            continue
        declared += 1
        if has_data(cid, c.get("metrics") or {}):
            got += 1
        else:
            missing.append(cid)
    return declared, got, missing


def title_of(cid):
    """对比页的明细小标题。

    v3 的用例标题在 catalog 里，metrics_v3 不复制一份（复制就会漂移），
    因此这里返回空串，由调用方用包里的 name 顶上。
    """
    return ""


def detail_rows(cid, raws):
    """多来源的同一用例 → 指标明细行（与 metrics.detail_rows 同形）。

    键取各来源的并集：某一份缺这个键就留 None，那一格在对比表里显示「-」，
    不能按第一份数据剪裁掉别人的列，也不能补 0。
    """
    rows = rows_of(cid)
    if not rows:
        return []
    out = []
    for r in rows:
        vals = []
        for raw in raws:
            vals.append(_pick(raw, r["k"], r["kind"]))
        if all(v is None for v in vals):
            continue
        out.append({"k": r["k"], "label": r["label"], "unit": r["unit"],
                    "dir": r["dir"], "kind": r["kind"], "values": vals})
    return out


def charts_for(packs, labels):
    """多来源 → 图表数据（横轴=来源，图例=指标）。

    某来源缺这条用例就留空：图上画空位，不画 0——「没跑」和「跑了得 0」必须
    长得不一样。div 归一后四舍五入到两位，免得图上出现 0.9999999。
    """
    out = []
    for spec in CHARTS:
        cats = [{"label": labels[i] if i < len(labels) else "来源 %d" % (i + 1),
                 "values": []} for i in range(len(packs))]
        series = []
        has_any = False
        for si, (cid, key, legend) in enumerate(spec["series"]):
            vals_by_cat = []
            div = (spec.get("div") or {}).get(cid)
            div_key = (spec.get("div_by_metric") or {}).get(cid)
            for pack in packs:
                case = next((c for c in (pack.get("cases") or [])
                             if (c.get("id") or c.get("case_id")) == cid), None)
                ms = (case or {}).get("metrics") or {}
                v = ms.get(key) if case else None
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    v = None
                else:
                    has_any = True
                    # 分母优先取来源自报的档位时长：一台机器跑验证档、另一台跑
                    # 完整档时，用固定分母会把「跑满了」和「没跑满」画反。
                    local_div = None
                    if div_key:
                        cand = ms.get(div_key)
                        if isinstance(cand, (int, float)) and not isinstance(cand, bool) and cand > 0:
                            local_div = float(cand)
                    if local_div is None:
                        local_div = div
                    if local_div:
                        v = round(float(v) / float(local_div), 2)
                vals_by_cat.append(v)
            series.append({"label": legend, "case": cid, "key": key,
                           "color": COLORS[si % len(COLORS)]})
            for i, v in enumerate(vals_by_cat):
                cats[i]["values"].append(v)
        if not has_any:
            continue
        out.append({"id": spec["id"], "title": spec["title"], "unit": spec["unit"],
                    "dir": spec["dir"], "note": spec["note"],
                    "series": series, "cats": cats})
    return out
