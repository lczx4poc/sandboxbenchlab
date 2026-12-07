#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""metrics.py — 性能用例的量化指标口径，以及对比图表的分组定义。

为什么单独一个文件：以前对比只从每个用例的 metrics.json 里挑「一个」数当代表，
挑不到就显示「-」。结果就是 C04 内存带宽、C09 密度保持率、G01/G03 的裸机与沙箱
两侧、G02 的吞吐阶梯全都没了，50 条用例看下来只有 8 行有数字，读起来像「没什么
性能数据」。其实数据一直在，只是没被取出来。

这里把「每条用例有哪些量、怎么叫、单位是什么、大了好还是小了好」写死一次：
  * runpack 导附件包时按它展开指标；
  * compare 算差异时按它排顺序、定方向；
  * chart 画图时按它分系列。
三处共用同一份，才不会出现「报告里叫内存带宽、图里叫 MiB/s、表里叫 miB_per_sec」。

方向 dir：
  up   越大越好（吞吐、密度、保持率）
  down 越小越好（延迟、开销、增长）
  ""   只陈述事实，不判好坏（工作集、条目数）

图表的分组原则：一张图里的柱必须同单位、同语义。宁可多画几张，也不把 ms 和
tasks/s 塞进同一根坐标轴——那画出来的不是对比，是错觉。
"""
from __future__ import annotations

UP, DOWN, FLAT = "up", "down", ""

# 图表配色：浅底、打印友好，第一色用报告主色
COLORS = ("#2f7d5f", "#3b7fb5", "#c4893a", "#8a6bb0", "#b4553f", "#5f7a8a")

# 不参与「指标明细」的键：这些是测量参数与过程元数据，不是结果。
# 判据是「换个命令行参数它就变」——clients=16 说明压测怎么配的，不是被测系统跑得多好。
NOISE = frozenset((
    "metric", "unit", "value", "cv", "cv_pct", "cv_host_pct", "cv_sbx_pct",
    "n", "samples", "rounds", "baseline_cv", "keep_1_pct", "keep_mono_ok",
    "keep_sane_ok", "requested", "method", "kernel_detail", "query", "detail",
    "image", "arch", "cpu", "os", "kernel", "reason",
    "clients", "scale", "seconds", "seg_rounds", "segments", "workers",
    "threads", "sbx_cpus", "sbx_mem", "working_set_mib",
    # 样本分布与聚合量：中位数/P95 已经代表过了，rep 的 min/max/mean 摆一列只会
    # 把表撑长——真正要看的是「中位与尾部差多少」，那由 P95/P99 行回答。
    "min", "max", "mean", "p50", "p99", "p95", "baseline_median", "retention",
    "alive", "early_exit", "elapsed_s",
    # 压测施加的到达率与长测的期望值：属于「怎么压的」，不是「压出多少」
    "rate_50", "rate_80", "rate_95", "records_expected", "workloads",
    "mem_avail_mib", "peak_temp_c",
))

# 每条用例要展示的指标，顺序即阅读顺序（先比值，后绝对值）
SPECS = {
    "SB-B07": {"title": "池化与冷启动配对", "rows": [
        ("median", "池化配对延迟（中位）", "ms", DOWN),
        ("p95", "P95 配对延迟", "ms", DOWN),
        # 这里的 retention 是「池化 p99 ÷ 冷启动 p99」，比值越小越好；
        # 和 C03/G01/G03 的「保持率越高越好」方向相反，不能照抄。
        ("retention_pct", "池化/冷启延迟比（越小越好）", "%", DOWN),
    ]},
    "SB-B08": {"title": "密度与超售", "rows": [
        ("max_density", "最大并发密度", "个", UP),
    ]},
    "SB-C01": {"title": "冷启动延迟", "rows": [
        ("median", "冷启动（中位）", "ms", DOWN),
        ("p95", "P95 冷启动", "ms", DOWN),
        ("cv_pct", "轮间波动", "%", DOWN),
    ]},
    "SB-C02": {"title": "池获取 / 热启动", "rows": [
        ("median", "池获取（中位）", "ms", DOWN),
        ("p95", "P95 池获取", "ms", DOWN),
        ("cv_pct", "轮间波动", "%", DOWN),
    ]},
    "SB-C03": {"title": "CPU 损耗", "rows": [
        ("median", "沙箱内算力", "events/s", UP),
        ("baseline_median", "裸机基线", "events/s", UP),
        ("retention_pct", "保持率", "%", UP),
        ("cv_pct", "轮间波动", "%", DOWN),
    ]},
    "SB-C04": {"title": "内存带宽损耗", "rows": [
        ("miB_per_sec", "STREAM Triad 带宽", "MiB/s", UP),
        ("working_set_mib", "工作集", "MiB", FLAT),
        ("threads", "线程数", "个", FLAT),
    ]},
    "SB-C05": {"title": "存储 IO 损耗", "rows": [
        ("median", "随机 IOPS", "IOPS", UP),
        ("p95", "P95 IOPS", "IOPS", UP),
        ("cv_pct", "轮间波动", "%", DOWN),
    ]},
    "SB-C07": {"title": "并发吞吐曲线", "rows": [
        ("median", "任务吞吐（中位）", "tasks/s", UP),
        ("p95", "P95 任务吞吐", "tasks/s", UP),
        ("cv_pct", "轮间波动", "%", DOWN),
    ]},
    "SB-C09": {"title": "密度-性能保持率", "rows": [
        ("tps_1", "1 档吞吐", "tasks/s", UP),
        ("tps_2", "2 档吞吐", "tasks/s", UP),
        ("tps_4", "4 档吞吐", "tasks/s", UP),
        ("keep_2_pct", "2 档保持率", "%", UP),
        ("keep_4_pct", "4 档保持率", "%", UP),
        ("keep_max_pct", "最高保持率", "%", UP),
    ]},
    "SB-C10": {"title": "尾延迟稳定性", "rows": [
        ("median", "长尾延迟（中位）", "ms", DOWN),
        ("p99", "P99 长尾延迟", "ms", DOWN),
        ("cv_pct", "轮间波动", "%", DOWN),
    ]},
    "SB-C11": {"title": "宿主开销", "rows": [
        ("rss_kb_per_sandbox", "每沙箱宿主内存", "KB", DOWN),
        ("cgroup_entries", "cgroup 条目", "条", FLAT),
        ("count", "沙箱数", "个", FLAT),
    ]},
    "SB-D01": {"title": "混合稳定性长测", "rows": [
        ("correct_pct", "结果正确率", "%", UP),
        ("records_ok", "写入条数", "条", FLAT),
        ("errors", "错误数", "条", DOWN),
        ("duration_s", "实测时长", "s", FLAT),
        ("required_s", "要求时长", "s", FLAT),
    ]},
    "SB-D04": {"title": "资源泄漏", "rows": [
        ("rss_growth_pct", "RSS 增长", "%", DOWN),
        ("rss_before_kb", "起始 RSS", "KB", FLAT),
        ("rss_after_kb", "结束 RSS", "KB", FLAT),
    ]},
    "SB-D05": {"title": "池化长时漂移", "rows": [
        ("median", "漂移（中位）", "ms", DOWN),
        ("p95", "P95 漂移", "ms", DOWN),
        ("cv_pct", "轮间波动", "%", DOWN),
    ]},
    "SB-G01": {"title": "PostgreSQL 事务吞吐", "rows": [
        ("tps_sbx", "沙箱内 tps", "tps", UP),
        ("tps_host", "裸机直跑 tps", "tps", UP),
        ("retention_pct", "保持率", "%", UP),
        ("lat_sbx_ms", "沙箱查询延迟", "ms", DOWN),
        ("lat_host_ms", "裸机查询延迟", "ms", DOWN),
        ("cv_sbx_pct", "沙箱轮间波动", "%", DOWN),
    ]},
    "SB-G02": {"title": "开放到达与排队退化", "rows": [
        ("tps_50", "50% 到达率吞吐", "tps", UP),
        ("tps_80", "80% 到达率吞吐", "tps", UP),
        ("tps_95", "95% 到达率吞吐", "tps", UP),
        ("closed_tps", "闭环基线吞吐", "tps", UP),
        ("lat_50", "50% 时 p95 延迟", "ms", DOWN),
        ("lat_80", "80% 时 p95 延迟", "ms", DOWN),
        ("lat_95", "95% 时 p95 延迟", "ms", DOWN),
        ("achieve_95_pct", "95% 吞吐达成率", "%", UP),
        ("latency_boom", "过载延迟爆炸倍数", "倍", DOWN),
    ]},
    "SB-G03": {"title": "Redis 吞吐保持率", "rows": [
        ("rps_sbx", "沙箱内 req/s", "req/s", UP),
        ("rps_host", "裸机 req/s", "req/s", UP),
        ("retention_pct", "保持率", "%", UP),
        ("cv_sbx_pct", "沙箱轮间波动", "%", DOWN),
    ]},
}

# 图表定义：series 里每项是（用例编号, 指标键, 图例），横轴永远是「来源」
CHARTS = (
    {"id": "c03", "title": "算力吞吐：沙箱内 vs 裸机基线", "unit": "events/s",
     "dir": UP,
     "note": "同一负载分别在沙箱内与裸机上跑。两根柱的差距就是虚拟化层的 CPU 开销，"
             "差距越小越好；绝对值随核数与主频变化，跨机对比只看比例。",
     "series": (("SB-C03", "median", "沙箱内"),
                ("SB-C03", "baseline_median", "裸机基线"))},

    {"id": "c07", "title": "并发任务吞吐", "unit": "tasks/s", "dir": UP,
     "note": "工作负载回放的任务吞吐中位数。这条最直接反映机器算力，跨机对比时"
             "先看核数再看单核效率。",
     "series": (("SB-C07", "median", "沙箱内"),)},

    {"id": "g01", "title": "PostgreSQL 事务吞吐", "unit": "tps", "dir": UP,
     "note": "数据库事务吞吐，裸机直跑作为上界。沙箱内能到裸机的九成以上属于正常，"
             "明显低于九成要查 IO 与调度。",
     "series": (("SB-G01", "tps_sbx", "沙箱内"),
                ("SB-G01", "tps_host", "裸机直跑"))},

    {"id": "g03", "title": "Redis 吞吐", "unit": "req/s", "dir": UP,
     "note": "Redis 请求吞吐，同样是裸机对照。Redis 偏单线程、看单核效率，"
             "核数多不一定更快。",
     "series": (("SB-G03", "rps_sbx", "沙箱内"),
                ("SB-G03", "rps_host", "裸机直跑"))},

    {"id": "g02", "title": "开放到达下的吞吐阶梯", "unit": "tps", "dir": UP,
     "note": "按 50% / 80% / 95% 到达率逐级加压。95% 那一级如果掉下来，说明排队已经开始，"
             "要配合延迟表一起看。",
     "series": (("SB-G02", "tps_50", "50% 到达"),
                ("SB-G02", "tps_80", "80% 到达"),
                ("SB-G02", "tps_95", "95% 到达"))},

    {"id": "lat", "title": "启动与请求延迟", "unit": "ms", "dir": DOWN,
     "note": "三类延迟同图对照：冷启动、池获取、长尾请求。它们都发生在同一套沙箱栈上，"
             "量级差多少一眼能看出，柱越矮越好。",
     "series": (("SB-C01", "median", "冷启动"),
                ("SB-C02", "median", "池获取"),
                ("SB-C10", "median", "长尾请求"))},

    {"id": "c04", "title": "内存带宽", "unit": "MiB/s", "dir": UP,
     "note": "STREAM Triad 在工作集超出 LLC 时的持续带宽。核数与内存通道共同决定上限，"
             "跨机对比先对齐核数。",
     "series": (("SB-C04", "miB_per_sec", "STREAM Triad"),)},

    {"id": "c05", "title": "存储随机 IOPS", "unit": "IOPS", "dir": UP,
     "note": "随机读写 IOPS，反映存储栈的调度与页缓存效率。绝对值受介质影响极大，"
             "同一台机器不同轮次才有可比性。",
     "series": (("SB-C05", "median", "随机 IOPS"),)},

    {"id": "c11", "title": "宿主内存开销", "unit": "KB/沙箱", "dir": DOWN,
     "note": "每多一个沙箱，宿主侧多占多少常驻内存。这个数乘以目标密度，就是宿主"
             "为沙箱管理预留的内存。",
     "series": (("SB-C11", "rss_kb_per_sandbox", "每沙箱宿主内存"),)},

    {"id": "c09", "title": "密度档吞吐保持率", "unit": "%", "dir": UP,
     "note": "并发 2 个、4 个沙箱时的吞吐相对单沙箱的百分比。100% 表示加密度不掉性能，"
             "低于 95% 要查争抢，高于 105% 说明基线偏低、数据本身不可信。",
     "series": (("SB-C09", "keep_2_pct", "2 档保持率"),
                ("SB-C09", "keep_4_pct", "4 档保持率"))},

    {"id": "retention", "title": "沙箱相对裸机的保持率", "unit": "%", "dir": UP,
     "note": "三条最关键的保持率放在一起：CPU 算力、PostgreSQL、Redis。"
             "同一台机器上它们应当互相接近，某一项明显掉队就是那条链路的瓶颈。",
     "series": (("SB-C03", "retention_pct", "CPU 算力"),
                ("SB-G01", "retention_pct", "PostgreSQL"),
                ("SB-G03", "retention_pct", "Redis"))},
)


def spec_of(cid):
    return SPECS.get(cid) or {}


def title_of(cid):
    return (SPECS.get(cid) or {}).get("title") or ""


def metrics_of(case):
    """取一条用例的全部量化指标。

    新版附件包直接带 metrics 字典；旧包（schema v1）只有单个 metric，
    就退回成「一个键」——能比多少算多少，不假装有数据。
    """
    raw = case.get("metrics")
    if isinstance(raw, dict) and raw:
        return raw
    m = case.get("metric") or {}
    if isinstance(m.get("value"), (int, float)):
        return {(m.get("name") or "value"): m["value"]}
    return {}


def rows_for(cid, raw):
    """指标明细表的行：[{k,label,unit,dir,value}]。

    先按 SPECS 的固定顺序出（口径统一、跨轮次对得上），再把 SPECS 没覆盖到的
    数值字段补在后面——新脚本多写一个字段，表里就多一行，不用改代码。

    只有 SPECS 里登记过的用例才走这条路。A01 的核数、B06 的快照数确实也是
    数字，但那是「测了什么」不是「测得多好」，摊进性能明细只会把真正的
    CPU/IO 指标淹掉。
    """
    if cid not in SPECS:
        return []
    raw = raw or {}
    out = []
    used = set()
    for key, label, unit, d in (SPECS.get(cid) or {}).get("rows", ()):
        used.add(key)
        v = raw.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        out.append({"k": key, "label": label, "unit": unit, "dir": d, "value": v})
    for key in sorted(raw):
        if key in used or key in NOISE:
            continue
        v = raw[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        out.append({"k": key, "label": key, "unit": "", "dir": FLAT, "value": v})
    return out


def primary_of(cid, raw):
    """判定矩阵里显示的那一个数：取 SPECS 第一条有值的行。

    以前是 runpack 随机挑一个（value → median → retention_pct），
    于是 G01 那格显示成「96.04」却没有指标名——读者只能猜。
    """
    raw = raw or {}
    for key, label, unit, _d in (SPECS.get(cid) or {}).get("rows", ()):
        v = raw.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return {"name": label, "key": key, "unit": unit, "value": v}
    return None


def detail_rows(cid, raws):
    """多来源的同一用例 → 指标明细行。

    键取各来源的并集：老版本脚本少写一个字段、新版本多写一个，表里都要如实
    反映，不能按第一份数据剪裁掉别人的列。
    """
    union = {}
    for raw in raws:
        for k, v in (raw or {}).items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            union.setdefault(k, 0.0)
    out = []
    for r in rows_for(cid, union):
        vals = []
        for raw in raws:
            v = (raw or {}).get(r["k"])
            vals.append(v if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
        out.append({"k": r["k"], "label": r["label"], "unit": r["unit"],
                    "dir": r["dir"], "values": vals})
    return out


def charts_for(packs, labels):
    """把若干来源的指标摊成图表数据。
    横轴是来源，图例是指标。某个来源缺这条用例（没跑/被跳过）就留空，
    图上画成虚线空位——「缺」和「0」必须长得不一样。
    """
    out = []
    for spec in CHARTS:
        series = []
        cats = []
        has_any = False
        for idx, pack in enumerate(packs):
            cases = {c["id"]: c for c in (pack.get("cases") or [])}
            cats.append({"label": labels[idx] if idx < len(labels) else "来源 %d" % (idx + 1),
                         "values": []})
        for si, (cid, key, legend) in enumerate(spec["series"]):
            vals_by_cat = []
            for idx, pack in enumerate(packs):
                case = next((c for c in (pack.get("cases") or []) if c["id"] == cid), None)
                v = metrics_of(case or {}).get(key) if case else None
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    v = None
                else:
                    has_any = True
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
