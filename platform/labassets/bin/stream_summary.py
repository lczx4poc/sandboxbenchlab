#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stream_summary.py — 从 STREAM 日志取 Copy/Triad，算跨轮中位数。

用法：stream_summary.py <log ...> --ops Copy,Triad [--out x.csv]

口径（判据原文）：报最优值的跨轮中位数，不得用平均带宽或单轮峰值替代。
STREAM 每次运行会打印多轮（NTIMES=10）的 Best Rate，本脚本先取每份日志里
每个算子的 Best Rate，再跨日志取中位数。

日志缺项只跳过，不补 0：少一份是「没测到」，不是「带宽 0」。
"""
from __future__ import annotations

import glob
import json
import os
import re
import statistics
import sys

# 匹配 "Copy:    12345.6     0.1234    0.0567  0.0456" 这类行
LINE = re.compile(r"^\s*(Copy|Scale|Add|Triad):\s+([\d.]+)\s+([\d.]+)", re.M)


def parse(path):
    try:
        t = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return {}
    out = {}
    for op, best, _avg in LINE.findall(t):
        # 同一份日志跑多轮，第一次出现的已是该轮 Best，取最大值即最优值
        v = float(best)
        if op not in out or v > out[op]:
            out[op] = v
    m = re.search(r"Total memory required\.?\s*=\s*([\d.]+)\s*MiB", t, re.I)
    if m:
        out["_mem_mib"] = float(m.group(1))
    return out


def main(argv):
    files, ops, out = [], ["Copy", "Triad"], None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--ops" and i + 1 < len(argv):
            ops = [x.strip() for x in argv[i + 1].split(",") if x.strip()]; i += 2; continue
        if a == "--out" and i + 1 < len(argv):
            out = argv[i + 1]; i += 2; continue
        files.extend(glob.glob(a))
        i += 1
    files = sorted(set(files))
    if not files:
        print("没有匹配到 STREAM 日志", file=sys.stderr)
        return 2

    per_op = {op: [] for op in ops}
    mems = []
    for p in files:
        d = parse(p)
        for op in ops:
            if op in d:
                per_op[op].append(d[op])
        if "_mem_mib" in d:
            mems.append(d["_mem_mib"])

    lines = ["op,count,median_mb_s,min_mb_s,max_mb_s,cv_pct"]
    med = {}
    cvs = {}
    for op in ops:
        vals = per_op[op]
        if not vals:
            lines.append("%s,0,,,," % op)
            continue
        m = statistics.median(vals)
        med[op] = round(m, 1)
        # 重复性层要的是「跨轮离散度」。没有这一列，判据那边永远只能说
        # 「样本不足 2 轮」——3 轮数据明明在，却拿不出 CV，结论只能停在 LIMITED。
        cv = None
        if len(vals) >= 2 and m:
            cv = round(statistics.pstdev(vals) / statistics.mean(vals) * 100.0, 2)
            cvs[op] = cv
        lines.append("%s,%d,%.1f,%.1f,%.1f,%s" % (
            op, len(vals), m, min(vals), max(vals), "" if cv is None else cv))
    text = "\n".join(lines)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("已写 %s" % out)
    print(text)
    if mems:
        print("工作集：%s" % "、".join("%.0f MiB" % x for x in sorted(set(mems))))
        print("##METRICS##" + json.dumps(
            {"working_set_gib": round(max(mems) / 1024.0, 2)}, ensure_ascii=False))
    if med:
        print("##METRICS##" + json.dumps(med, ensure_ascii=False))
    # Copy 与 Triad 是两条独立口径，CV 取最差那个：判据是「任一组超 5% 即标注」，
    # 报平均会把最差那组洗掉。单算子档位（只报 Copy）就直接报它自己的 CV。
    if cvs:
        worst = max(cvs.values())
        print("##METRICS##" + json.dumps(
            {"cv_pct": worst, "cv_pct_by_op": cvs}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
