#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""median_cv.py — 按分组算中位数与变异系数（CV），输出 CSV 并自报指标。

用法：
    median_cv.py <json ...> --field latency_ns [--group-by group,mlp] [--out x.csv]

为什么不是一行 awk：
    判定层的重复性要求是「CV ≤ 5%，超限保留原值、不补跑到合格」。CV 怎么算
    （总体标准差还是样本标准差）、按哪一列分组，必须写死在一个地方，
    否则同一条用例两次跑出两个 CV，报告就自相矛盾。

只依赖标准库。取不到数的分组写空，不写 0——「没测出来」和「延迟为 0」不是一回事。
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import sys


def _load(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.load(f)
    except (OSError, ValueError):
        pass
    # 有些基准（gapbs 这类）把结构化结果打在第一行，后面跟人类可读输出，
    # 整份文件不是合法 JSON。逐行找 JSON 对象，找不到才算读不了。
    rows = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if s.startswith("{") and s.endswith("}"):
                    try:
                        obj = json.loads(s)
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        rows.append(obj)
    except OSError:
        return None
    return rows or None


def _rows(obj):
    """一份文件里可能是一条记录，也可能是记录数组。统一成扁平记录列表。"""
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        for key in ("samples", "records", "items", "tasks"):
            if isinstance(obj.get(key), list):
                return [x for x in obj[key] if isinstance(x, dict)]
        return [obj]
    return []


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def main(argv):
    files, field, groups, out = [], None, [], None
    prefix = ""
    higher_better = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--field" and i + 1 < len(argv):
            field = argv[i + 1]; i += 2; continue
        if a == "--group-by" and i + 1 < len(argv):
            groups = [x.strip() for x in argv[i + 1].split(",") if x.strip()]; i += 2; continue
        if a == "--out" and i + 1 < len(argv):
            out = argv[i + 1]; i += 2; continue
        if a == "--prefix" and i + 1 < len(argv):
            # 同一用例里两次调用报同名键（CPU-BUILD-01 的 clean/inc 都是 elapsed_s），
            # 后一次会把前一次盖掉，报告里只剩一个数、看不出是哪种构建。
            prefix = argv[i + 1]; i += 2; continue
        if a == "--higher-better":
            # 最差组的方向取决于指标本身：耗时/延迟越低越好，最差组取 max；
            # 吞吐/带宽越高越好，最差组取 min。原实现一律 max，于是
            # APP-ORCH-01 的「最慢分组」1140 > 中位 1088、SBX-RL-01 的 1770216 > 1762725，
            # 报出来的是「最好那组」却被贴上了「最慢」的标签。
            higher_better = True; i += 1; continue
        files.extend(glob.glob(a))
        i += 1
    if not field:
        # MEM-ALLOC-01 那条命令只给了 --group-by config,metric，把指标名放在 metric 列、
        # 数值放在 value 列。APP-GRAPH-01 又是 --group-by config、数值在 elapsed_ms。
        # 缺省时按候选顺序试，谁先取到值用谁——但不猜「任意数字列」，
        # 猜错会把节点数当成耗时算 CV，那种错在报告里看不出来。
        #
        # elapsed_ms 必须在 value 之前：APP-GRAPH-01 的产物同时带 nodes/edges/elapsed_ms，
        # 若先试 value 就会一路取到别的字段；先试 elapsed_ms 才是这条用例的口径。
        pass
    files = sorted(set(files))
    if not files:
        print("没有匹配到输入文件", file=sys.stderr)
        return 2

    def collect(fld):
        b = {}
        for p in files:
            obj = _load(p)
            if obj is None:
                continue
            for r in _rows(obj):
                v = _num(r.get(fld))
                if v is None:
                    continue
                key = tuple(str(r.get(g, "")) for g in groups) or ("all",)
                b.setdefault(key, []).append(v)
        return b

    buckets = {}
    if field:
        buckets = collect(field)
    else:
        for cand in ("elapsed_ms", "elapsed", "value", "ms"):
            buckets = collect(cand)
            if buckets:
                field = cand
                break
    if not field:
        field = "value"

    if not buckets:
        print("没有一份文件里找到字段 %s，无法汇总" % field, file=sys.stderr)
        return 3

    header = list(groups) + ["count", "median", "min", "max", "cv_pct"]
    lines = [",".join(header)]
    cvs = []
    # 分位量按「分组键里的指标名」分开收集：MEM-ALLOC-01 的 metric 列同时有
    # alloc_ns / free_ns / touch_ns，三种量的中位数混在一起报，就是把
    # 101ns 的分配和 7.7ns 的释放平均成一个谁也不对应的数。
    per_metric = {}
    mixed = False
    for key in sorted(buckets):
        vals = buckets[key]
        med = statistics.median(vals)
        mname = ""
        if groups and "metric" in groups:
            mname = key[groups.index("metric")] or ""
        per_metric.setdefault(mname, []).append(med)
        cv = None
        if len(vals) >= 2 and med:
            cv = round(statistics.pstdev(vals) / statistics.mean(vals) * 100.0, 2)
            cvs.append(cv)
        lines.append(",".join(list(key) + [str(len(vals)), "%.3f" % med,
                                           "%.3f" % min(vals), "%.3f" % max(vals),
                                           "" if cv is None else str(cv)]))
        # 分组键全空 = 记录里根本没有这个字段（如 CPU-BUILD-01 早期产物没有 J），
        # 此时所有样本被并成一组，算出来的 CV 既不代表任何一档、又会被当成
        # 「设备不稳」写进结论。必须说破：这是分组字段缺项。
        if groups and all(k == "" for k in key):
            mixed = True

    text = "\n".join(lines)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写 %s（%d 组）" % (out, len(buckets)))
    print(text)

    metrics = {}
    if len(cvs) == 1:
        metrics["cv_pct"] = cvs[0]
    elif cvs:
        # 多组时报最大值：判据是「任一组超 5% 就保留并标注」，
        # 报平均会把最差那组洗掉。
        metrics["cv_pct"] = max(cvs)
        metrics["cv_pct_max_group"] = max(cvs)

    # ---- 量化读数：CV 只回答「稳不稳」，不回答「多快」。
    # 原来这里只报 cv_pct，于是每条用例在报告里都只剩一个离散度，
    # 读者看不到 1762916 steps/s、101.2 ns/alloc 这些真正要对比的量。
    # 中位数本来就在上一行算出来了，丢掉它是这一整条链路上最没道理的一处。
    #
    # 字段名用 `median_<field>`，不带单位后缀：下游 metrics_v3 负责给单位，
    # 这里写死 "_ns" 之类的后缀会和 APP-GRAPH-01 的毫秒、APP-FIN-01 的毫秒混成一个名字。
    for mname, meds in per_metric.items():
        if not meds:
            continue
        # 有指标名（MEM-ALLOC-01）就按指标名分键，避免三种量挤在一个 median_value 里；
        # 没有指标名（APP-GRAPH-01/APP-FIN-01/APP-ORCH-01/SBX-RL-01/APP-EDA-01/CPU-BUILD-01）就用字段名。
        base = "median_" + (mname if mname else field)
        key = prefix + base
        metrics[key] = round(statistics.median(meds), 3)
        # 多组时最差值单独给一个键：只看全体中位会把最差那档抹平，
        # 而「最慢那档有多慢」才是容量判断要看的东西。
        # 方向按 --higher-better：耗时取 max，吞吐取 min，否则「最慢组」
        # 会比中位还快，标签与数值自相矛盾。
        if len(meds) > 1:
            worst = min(meds) if higher_better else max(meds)
            metrics[key + "_worst_group"] = round(worst, 3)

    if mixed:
        print("注意：分组键 %s 在记录里不存在，全部样本已并成一组，"
              "此时 cv_pct 不代表任何单一分组" % ",".join(groups), file=sys.stderr)
        metrics["group_key_missing"] = 1
    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
