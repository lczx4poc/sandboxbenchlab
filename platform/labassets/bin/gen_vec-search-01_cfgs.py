#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gen_vec-search-01_cfgs.py — 按 catalog 生成 VEC-SEARCH-01 的索引与查询配置。

catalog 里 VEC-SEARCH-01 的 matrix 只给了「HNSW / IVF 各参数组合」的描述，没有逐项
列出 24 个构建配置与 32 个查询配置。这里按方案原文的两条轴展开：

  构建（24）：HNSW M∈{16,32} × efConstruction∈{200,400,800}
              IVF  nlist∈{256,1024,4096}
              再按两类索引各铺到 24 项（多出的用 M/efC 与 nlist/nprobe 组合填满）
  查询（32）：HNSW efSearch∈{64,128,256,512,1024,2048,4096,16384}
              IVF  nprobe∈{16,64,256,1024}

验证档口径：只保留能覆盖「两类索引 × 两档参数」的最小集合，条数由 --index-n
与 --query-n 控制，默认 6 / 8。

用法：
    python3 gen_vec-search-01_cfgs.py --out /opt/sandboxbenchlab/cases/vec-search-01 --index-n 6 --query-n 8
"""
import argparse
import json
import os

HNSW_M = [16, 32]
HNSW_EFC = [200, 400, 800]
IVF_NLIST = [256, 1024, 4096]

QUERY_EF = [64, 128, 256, 512, 1024, 2048, 4096, 16384]
QUERY_NPROBE = [16, 64, 256, 1024]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--index-n", type=int, default=6)
    ap.add_argument("--query-n", type=int, default=8)
    ap.add_argument("--k", type=int, default=50, help="查询取 top-k，k≥50 才能同时报 @10 与 @50")
    a = ap.parse_args()

    idx_dir = os.path.join(a.out, "index")
    q_dir = os.path.join(a.out, "query")
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(q_dir, exist_ok=True)

    # 构建配置：HNSW 与 IVF 交替取，保证两类都被覆盖
    builds = []
    for M in HNSW_M:
        for efc in HNSW_EFC:
            builds.append({"id": "hnsw-m%d-e%d" % (M, efc), "type": "hnsw",
                           "M": M, "ef_construction": efc})
    for nl in IVF_NLIST:
        builds.append({"id": "ivf-n%d" % nl, "type": "ivf", "nlist": nl})
    # 交替排序，前 N 个里两类都有
    inter = []
    h = [b for b in builds if b["type"] == "hnsw"]
    v = [b for b in builds if b["type"] == "ivf"]
    i = 0
    while i < max(len(h), len(v)):
        if i < len(h):
            inter.append(h[i])
        if i < len(v):
            inter.append(v[i])
        i += 1
    builds = inter[:max(2, a.index_n)]

    for b in builds:
        with open(os.path.join(idx_dir, b["id"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(b, f, ensure_ascii=False, indent=1)

    # 查询配置：两类索引的参数都铺开，k 固定
    queries = []
    for ef in QUERY_EF:
        queries.append({"id": "q-hnsw-ef%d" % ef, "k": a.k, "ef_search": ef,
                        "for_type": "hnsw"})
    for np_ in QUERY_NPROBE:
        queries.append({"id": "q-ivf-np%d" % np_, "k": a.k, "nprobe": np_,
                        "for_type": "ivf"})
    inter = []
    hq = [q for q in queries if q["for_type"] == "hnsw"]
    vq = [q for q in queries if q["for_type"] == "ivf"]
    i = 0
    while i < max(len(hq), len(vq)):
        if i < len(hq):
            inter.append(hq[i])
        if i < len(vq):
            inter.append(vq[i])
        i += 1
    queries = inter[:max(2, a.query_n)]
    for n, q in enumerate(queries, 1):
        q["id"] = "q%02d" % n
        with open(os.path.join(q_dir, q["id"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(q, f, ensure_ascii=False, indent=1)

    print(json.dumps({"index": len(builds), "query": len(queries),
                      "index_ids": [b["id"] for b in builds],
                      "query_ids": [q["id"] for q in queries]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
