#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""warp_summary.py — 汇总 warp 的 JSON 产物，报吞吐与逐配置 CV。

用法：
    warp_summary.py /opt/sandboxbenchlab/evidence/STOR-OBJ-01/c*-r*.json --out .../stor-obj-01-summary.csv

为什么不用 median_cv.py：
    warp 的 --json 在不同版本里有三种落法——单对象、每周期一行的 NDJSON、
    以及最后补一行 aggregate。median_cv.py 读的是扁平字段，套不上。这里
    把「从哪种形状里取吞吐」这件事收敛到一个函数，取不到就写空不写 0：
    写 0 会让 CV 看起来很漂亮，那是把缺数据当成好数据。

只依赖标准库。
"""
from __future__ import annotations

import glob
import json
import os
import re
import statistics
import sys

# 吞吐字段的候选路径，从新到旧。warp 1.x 用 avg_mb_per_sec，
# 更早的版本直接把 mb_per_sec 放在顶层。
THR_PATHS = (
    ("throughput", "avg_mb_per_sec"),
    ("throughput", "mb_per_sec"),
    ("throughput", "avg_obj_per_sec"),
    ("mb_per_sec",),
    ("throughput_mb_per_sec",),
)
OPS_PATHS = (
    ("throughput", "avg_ops_per_sec"),
    ("throughput", "ops_per_sec"),
    ("ops_per_sec",),
)

# warp v1.8.2 的 --json 是单个对象，吞吐不给「平均值」字段，只给累计量：
#   total.throughput.{bytes, objects, ops, measure_duration_millis, segmented}
# 光按 THR_PATHS 取会全空——四个配置全报不出吞吐，等于这一项白测。
# 所以补一条推算路径：MB/s = bytes / 1048576 / (duration_ms/1000)。
# 分段的 median_bps / slowest_bps 也一起取，慢档不看就只剩一个好看的均值。
def _derived_mb_s(o):
    th = (o.get("total") or {}).get("throughput") or {}
    d = th.get("measure_duration_millis")
    b = th.get("bytes")
    try:
        d = float(d)
        b = float(b)
    except (TypeError, ValueError):
        return None
    if d <= 0 or b <= 0:
        return None
    return b / 1048576.0 / (d / 1000.0)


def _derived_ops_s(o):
    th = (o.get("total") or {}).get("throughput") or {}
    d = th.get("measure_duration_millis")
    n = th.get("objects")
    try:
        d = float(d)
        n = float(n)
    except (TypeError, ValueError):
        return None
    if d <= 0 or n <= 0:
        return None
    return n / (d / 1000.0)


def _seg(o, field):
    seg = ((o.get("total") or {}).get("throughput") or {}).get("segmented") or {}
    try:
        return float(seg.get(field))
    except (TypeError, ValueError):
        return None


def _dig(d, path):
    cur = d
    for k in path:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    try:
        return float(cur)
    except (TypeError, ValueError):
        return None


def _load(path):
    """取一个文件里最后一份完整的 warp 汇总。

    NDJSON 时后面的行是累计值，前面的行是中途快照；取「有 throughput 且
    op 为 aggregate」的最后一行，没有 aggregate 标记就取最后一个带吞吐的行。
    """
    txt = open(path, encoding="utf-8", errors="replace").read()
    objs = []
    try:
        one = json.loads(txt)
        objs = one if isinstance(one, list) else [one]
    except ValueError:
        for line in txt.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                objs.append(json.loads(line))
            except ValueError:
                continue
    if not objs:
        return {}
    agg = [o for o in objs if isinstance(o, dict)
           and (o.get("type") == "aggregate" or o.get("op") == "aggregate")]
    pool = agg or [o for o in objs if isinstance(o, dict)]
    for o in reversed(pool):
        for p in THR_PATHS:
            v = _dig(o, p)
            if v is not None:
                rec = {"throughput": v, "op": _op_of(o)}
                for q in OPS_PATHS:
                    v2 = _dig(o, q)
                    if v2 is not None:
                        rec["ops"] = v2
                        break
                return rec
        # 老/新两种写法都没有，退回推算：v1.8.2 只给累计量。
        v = _derived_mb_s(o)
        if v is not None:
            rec = {"throughput": v, "op": _op_of(o)}
            v2 = _derived_ops_s(o)
            if v2 is not None:
                rec["ops"] = v2
            # 慢档单独留一份：只看均值会把最慢的一段抹平。
            for f, key in (("median_bps", "median_mb_s"),
                           ("slowest_bps", "slowest_mb_s"),
                           ("fastest_bps", "fastest_mb_s")):
                sv = _seg(o, f)
                if sv is not None:
                    rec[key] = sv / 1048576.0
            return rec
    return {}


def _op_of(o):
    """warp v2 把操作名放在 by_op_type 的键上，没有顶层 op 字段。"""
    if not isinstance(o, dict):
        return ""
    for k in ("op", "type"):
        if o.get(k):
            return str(o[k])
    by = o.get("by_op_type")
    if isinstance(by, dict) and by:
        return ",".join(sorted(by))
    return ""


def main(argv):
    out = ""
    files = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--out":
            i += 1
            out = argv[i] if i < len(argv) else ""
        elif a.startswith("-"):
            i += 1
            continue
        else:
            files.extend(sorted(glob.glob(a)) if any(c in a for c in "*?[") else [a])
        i += 1

    rows = []
    for p in files:
        if not os.path.isfile(p):
            continue
        r = _load(p)
        r["file"] = os.path.basename(p)
        rows.append(r)

    lines = ["file,op,throughput_mb_s,ops_per_s,median_mb_s,slowest_mb_s"]
    for r in rows:
        lines.append("%s,%s,%s,%s,%s,%s" % (
            r.get("file", ""), r.get("op", ""),
            "" if r.get("throughput") is None else round(r["throughput"], 3),
            "" if r.get("ops") is None else round(r["ops"], 3),
            "" if r.get("median_mb_s") is None else round(r["median_mb_s"], 3),
            "" if r.get("slowest_mb_s") is None else round(r["slowest_mb_s"], 3)))
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    print("\n".join(lines))

    # 逐配置 CV：重复性层判的是「同一配置重跑稳不稳」，不是所有配置合起来稳不稳。
    # 文件名 c1-r1.json → 配置身份 c1。
    by_cfg = {}
    for r in rows:
        if r.get("throughput") is None:
            continue
        cfg = re.sub(r"-r\d+$", "", os.path.splitext(r.get("file") or "")[0])
        by_cfg.setdefault(cfg, []).append(r["throughput"])

    metrics = {}
    if len(rows) < len(files):
        metrics["unparsed"] = len(files) - len(rows)
    cvs = []
    for cfg, vals in sorted(by_cfg.items()):
        if len(vals) < 2:
            continue
        m = statistics.mean(vals)
        if m:
            cvs.append(round(statistics.pstdev(vals) / m * 100.0, 2))
    if cvs:
        metrics["cv_pct"] = max(cvs)
        metrics["cv_pct_max_group"] = max(cvs)
        metrics["cv_groups"] = len(cvs)
    thr = [r["throughput"] for r in rows if r.get("throughput") is not None]
    if thr:
        metrics["throughput_mb_s_median"] = round(statistics.median(thr), 3)
        metrics["throughput_mb_s_min"] = round(min(thr), 3)
        metrics["samples"] = len(thr)
    # 分段读数是「这一配置跑的过程中最快/中位/最慢那秒」，与配置间比较无关，
    # 但慢档才是容量判断要看的，所以中位与最慢各留一个。
    med = [r["median_mb_s"] for r in rows if r.get("median_mb_s") is not None]
    if med:
        metrics["segment_median_mb_s"] = round(statistics.median(med), 3)
    slow = [r["slowest_mb_s"] for r in rows if r.get("slowest_mb_s") is not None]
    if slow:
        metrics["segment_slowest_mb_s"] = round(min(slow), 3)
    ops = [r["ops"] for r in rows if r.get("ops") is not None]
    if ops:
        metrics["ops_per_s_median"] = round(statistics.median(ops), 3)
    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
