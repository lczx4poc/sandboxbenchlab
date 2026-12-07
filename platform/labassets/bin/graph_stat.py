#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""graph_stat.py — 统计 .sg 图文件的规模与出度，留证用。

用法：graph_stat.py --root /opt/sandboxbenchlab/data/graph [--out graph-stat.json]

.sg 采用 GAP Benchmark Suite 的 AdjacencyGraph 文本格式：
    AdjacencyGraph / 节点数 / 边数 / offsets(n+1 行) / neighbors(边数 行)

只做读取与统计，不改文件；解析失败的文件单独列出，不静默跳过——
「图读不进来」和「图是空的」在报告里必须是两件事。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys


def read_sg(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        toks = f.read().split()
    if not toks or not toks[0].lower().startswith("adjacencygraph"):
        raise ValueError("首行不是 AdjacencyGraph")
    n = int(toks[1])
    m = int(toks[2])
    off = [int(x) for x in toks[3:3 + n + 1]]
    if len(off) != n + 1:
        raise ValueError("offsets 数不足：%d != %d" % (len(off), n + 1))
    return n, m, off


def main(argv):
    ap = argparse.ArgumentParser(prog="graph_stat")
    ap.add_argument("--root", default="/opt/sandboxbenchlab/data/graph")
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    files = sorted(glob.glob(os.path.join(a.root, "*.sg")))
    graphs, bad = [], []
    for p in files:
        try:
            n, m, off = read_sg(p)
        except Exception as exc:
            bad.append({"file": os.path.basename(p), "error": str(exc)})
            continue
        deg = (off[-1] - off[0]) / float(n) if n else None
        graphs.append({
            "file": os.path.basename(p),
            "nodes": n,
            "edges": m,
            "out_degree_avg": None if deg is None else round(deg, 2),
            "bytes": os.path.getsize(p),
        })
    out = {
        "root": a.root,
        "count": len(graphs),
        "graphs": graphs,
        "bad": bad,
        "total_nodes": sum(g["nodes"] for g in graphs),
        "total_edges": sum(g["edges"] for g in graphs),
    }
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print("%d 张图，共 %d 节点 / %d 边" % (out["count"], out["total_nodes"], out["total_edges"]))
    for b in bad:
        print("  解析失败：%s（%s）" % (b["file"], b["error"]))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
