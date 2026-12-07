#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vec_stat.py — 生成合成向量数据集与留出集（VEC-SEARCH-01 第 1 步）。

设计意图：不下载任何外部数据集。用固定 seed 的随机正交向量，任意两台机器生成
完全相同的字节流，这样比较的是机器而不是数据。

规模由参数控制，验证档用 --n 与 --dim 压到小规模：
    python3 vec_stat.py --root /opt/sandboxbenchlab/data/vec/1m-768 --n 1000000 --dim 768

产出：
    <root>/base.npy    基础向量（float32，行主序）
    <root>/query.npy   留出集（与 base 不重叠，固定 seed）
    <root>/stat.json   {"n", "dim", "seed", "bytes", "sha256_base", "n_query"}
"""
import argparse
import hashlib
import json
import os
import sys

import numpy as np


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--n", type=int, default=1000000)
    ap.add_argument("--dim", type=int, default=768)
    ap.add_argument("--n-query", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=100)
    a = ap.parse_args()

    os.makedirs(a.root, exist_ok=True)
    # 固定 seed：两台机器必须生成同一份数据
    rs = np.random.RandomState(a.seed)
    base = rs.standard_normal((a.n, a.dim)).astype(np.float32)
    query = rs.standard_normal((a.n_query, a.dim)).astype(np.float32)

    bp = os.path.join(a.root, "base.npy")
    qp = os.path.join(a.root, "query.npy")
    np.save(bp, base)
    np.save(qp, query)

    h = hashlib.sha256()
    with open(bp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)

    stat = {
        "n": a.n, "dim": a.dim, "seed": a.seed, "n_query": a.n_query,
        "bytes": os.path.getsize(bp), "sha256_base": h.hexdigest(),
        "dtype": "float32", "rows_query": a.n_query,
    }
    sp = os.path.join(a.root, "stat.json")
    with open(sp, "w", encoding="utf-8") as f:
        json.dump(stat, f, ensure_ascii=False, indent=1)
    print(json.dumps(stat, ensure_ascii=False))


if __name__ == "__main__":
    main()
