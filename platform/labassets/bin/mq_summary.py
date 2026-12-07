#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mq_summary.py — 汇总 kafka-producer-perf-test 的文本输出。

用法：
    mq_summary.py /opt/sandboxbenchlab/evidence/DB-MQ-01/c*-r*.txt --out .../db-mq-01-summary.csv

kafka-producer-perf-test 只在末尾打一行：
    20000 records sent, 5128.2 records/sec (5.01 MB/sec), 195.0 ms avg latency, ...
消费侧是表格，字段名是 data.consumed.in.MB / MB.sec 之类。两种都要能读，
否则生产侧能算 CV、消费侧一片空。

只依赖标准库；取不到的字段写空，不写 0。
"""
from __future__ import annotations

import glob
import json
import os
import re
import statistics
import sys

# "20000 records sent, 5128.2 records/sec (5.01 MB/sec), 195.0 ms avg latency, 312.0 ms max latency."
RE_PROD = re.compile(
    r"record[s]?\s+sent,\s*(?P<rec_s>[\d.]+)\s+records/sec\s*"
    r"\((?P<mb_s>[\d.]+)\s+MB/sec\).*?"
    r"(?P<avg>[\d.]+)\s*ms avg latency.*?"
    r"(?P<p99>[\d.]+)\s*ms (?:99th|p99)", re.S)
# 消费侧的表格行：bench, 100000, 1.0, 1.0, 100000, 90000.0, 90000.0, ... 
RE_CONS = re.compile(r"^bench,\s*(\d+),\s*([\d.]+),\s*([\d.]+),\s*(\d+),\s*([\d.]+)", re.M)


def parse(path):
    txt = open(path, encoding="utf-8", errors="replace").read()
    rec = {"file": os.path.basename(path)}
    m = RE_PROD.search(txt)
    if m:
        rec["op"] = "producer"
        rec["throughput"] = float(m.group("rec_s"))
        rec["mb_s"] = float(m.group("mb_s"))
        rec["lat_avg_ms"] = float(m.group("avg"))
        if m.group("p99"):
            rec["p99_ms"] = float(m.group("p99"))
        return rec
    m = RE_CONS.search(txt)
    if m:
        rec["op"] = "consumer"
        rec["mb_s"] = float(m.group("3")) if m.lastindex >= 3 else None
        rec["throughput"] = float(m.group(5))
        return rec
    # 输出被截断时至少把 records/sec 捞出来
    m2 = re.search(r"([\d.]+)\s+records/sec", txt)
    if m2:
        rec["op"] = "producer"
        rec["throughput"] = float(m2.group(1))
    return rec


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

    rows = [parse(p) for p in files if os.path.isfile(p)]
    lines = ["file,op,records_per_s,mb_per_s,lat_avg_ms,p99_ms"]
    for r in rows:
        lines.append("%s,%s,%s,%s,%s,%s" % (
            r.get("file", ""), r.get("op", ""),
            "" if r.get("throughput") is None else round(r["throughput"], 2),
            "" if r.get("mb_s") is None else round(r["mb_s"], 3),
            "" if r.get("lat_avg_ms") is None else round(r["lat_avg_ms"], 2),
            "" if r.get("p99_ms") is None else round(r["p99_ms"], 2)))
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    print("\n".join(lines))

    # 逐配置 CV：判的是同一配置重跑稳不稳。c3-r2.txt → 配置身份 c3。
    by_cfg = {}
    for r in rows:
        if r.get("throughput") is None:
            continue
        cfg = re.sub(r"-r\d+$", "", os.path.splitext(r.get("file") or "")[0])
        by_cfg.setdefault(cfg, []).append(r["throughput"])

    metrics = {"samples": sum(1 for r in rows if r.get("throughput") is not None)}
    cvs = []
    for cfg, vals in sorted(by_cfg.items()):
        if len(vals) < 2:
            continue
        mean = statistics.mean(vals)
        if mean:
            cvs.append(round(statistics.pstdev(vals) / mean * 100.0, 2))
    if cvs:
        metrics["cv_pct"] = max(cvs)
        metrics["cv_pct_max_group"] = max(cvs)
        metrics["cv_groups"] = len(cvs)

    # 吞吐与延迟的中位/最差值：只报 CV 等于「只证明稳、不证明快」，
    # 而这一项要回答的正是「单核 RF1 loopback 能压到多少」。
    def _pick(key, picker, digits=2):
        vals = [r[key] for r in rows if r.get(key) is not None]
        if not vals:
            return None
        return round(picker(vals), digits)

    for key, name in (("throughput", "throughput"),
                      ("mb_s", "mb_s"),
                      ("lat_avg_ms", "lat_avg_ms"),
                      ("p99_ms", "p99_ms")):
        med = _pick(key, statistics.median)
        if med is not None:
            metrics[name + "_median"] = med
        lo = _pick(key, min)
        if lo is not None:
            metrics[name + "_min"] = lo
        hi = _pick(key, max)
        if hi is not None:
            metrics[name + "_max"] = hi

    if metrics:
        print("##METRICS##" + json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
