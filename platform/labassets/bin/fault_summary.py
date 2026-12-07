#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fault_summary.py — 汇总故障注入结果：确认写入的丢失/损坏数与恢复时长。

用法：
    fault_summary.py /opt/sandboxbenchlab/evidence/REL-FAULT-01/cfg*.json --out .../rel-fault-01-summary.csv

为什么单独一个脚本：判据要的是「确认写入零丢失零损坏」，这个结论必须能
一眼复核——CSV 里逐组列出 acked / lost / corrupted / recovery_s，
哪些组回复不确定（unknown）也一并列出，不并进成功数里。
只依赖标准库。
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import sys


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
        try:
            d = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        d["file"] = os.path.basename(p)
        rows.append(d)

    lines = ["file,inject,acked,unknown,lost,corrupted,recovery_s,elapsed_s"]
    for r in rows:
        lines.append("%s,%s,%s,%s,%s,%s,%s,%s" % (
            r.get("file", ""), (r.get("inject") or "").replace(",", ";"),
            r.get("acked", ""), r.get("unknown", ""), r.get("lost", ""),
            r.get("corrupted", ""), r.get("recovery_s", ""), r.get("elapsed_s", "")))
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    print("\n".join(lines))

    metrics = {"samples": len(rows)}
    lost = [int(r.get("lost") or 0) for r in rows if r.get("lost") is not None]
    corrupt = [int(r.get("corrupted") or 0) for r in rows if r.get("corrupted") is not None]
    acked = [int(r.get("acked") or 0) for r in rows]
    rec = [float(r.get("recovery_s") or 0) for r in rows]
    if lost:
        metrics["lost_total"] = sum(lost)
    if corrupt:
        metrics["corrupted_total"] = sum(corrupt)
    if acked:
        metrics["acked_total"] = sum(acked)
    if rec:
        metrics["recovery_s_median"] = round(statistics.median(rec), 3)
        metrics["recovery_s_max"] = round(max(rec), 3)
    # ---- 量化读数：确认写入量除以各自耗时 = 故障注入下的有效写入速率。
    # 只报「丢失 0」说明的是「没丢」，不说明「扛住了多少」。这个速率才是
    # 同一台机器横向对比时能拿出来的数。elapsed_s 为 0 或缺失的不计入。
    rates = []
    for r in rows:
        a, e = r.get("acked"), r.get("elapsed_s")
        try:
            a, e = float(a or 0), float(e or 0)
        except (TypeError, ValueError):
            continue
        if e > 0 and a > 0:
            rates.append(a / e)
    if rates:
        metrics["acked_per_s"] = round(statistics.median(rates), 1)
        metrics["acked_per_s_min"] = round(min(rates), 1)
    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
