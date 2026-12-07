#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""faiss_query.py — VEC-SEARCH-01 第 4 步：在已建索引上测 QPS 与召回。

查询配置（--query-config）：
    {"id": "q01", "k": 10, "nprobe": 16, "ef_search": 64}
未给的字段按索引类型取默认；k 决定 recall@k。

产出 <out>：
    {"query_config": id, "k": ..., "n_query": ...,
     "qps": ..., "lat_p50_ms": ..., "lat_p99_ms": ...,
     "recall_at10": 0.97, "recall_at50": 0.93, ...}

召回口径：以同一份 base 上的精确 L2 检索（Flat）为 ground truth，与近似
结果的 top-k 求交集比。这是「同一份数据、同一套度量」下的召回，不与外部
数据集或别的后端混比。ground truth 用 --gt 缓存，避免每条都重算。
"""
import argparse
import json
import os
import time

import numpy as np


def _load_query(root):
    p = os.path.join(root, "query.npy")
    if not os.path.exists(p):
        raise SystemExit("缺少 %s，先跑 vec_stat.py" % p)
    return np.load(p).astype(np.float32)


def _gt_path(gt, root, k):
    if gt:
        return gt
    return os.path.join(root, "gt-k%d.npy" % k)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--query-config", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--data", default="", help="vec_stat 目录，用于取 query.npy 与 ground truth")
    ap.add_argument("--gt", default="", help="ground truth 缓存路径")
    ap.add_argument("--n-query", type=int, default=0, help="只用前 n 条查询（0=全部）")
    a = ap.parse_args()

    import faiss

    with open(a.query_config, encoding="utf-8") as f:
        qc = json.load(f)
    qid = qc.get("id") or os.path.basename(a.query_config).replace(".json", "")
    k = int(qc.get("k", 10))

    idx = faiss.read_index(a.index)
    dim = idx.d
    if a.data:
        query = _load_query(a.data)
    else:
        # 没有数据集就退回到用索引里的向量自查询（仍能测 QPS）
        query = None
    if query is None:
        raise SystemExit("需要 --data 才能取查询集与 ground truth")
    if a.n_query and a.n_query < query.shape[0]:
        query = query[:a.n_query]

    # 按索引类型设搜索参数
    if hasattr(idx, "hnsw"):
        idx.hnsw.efSearch = int(qc.get("ef_search", 64))
        mode = "hnsw efSearch=%d" % idx.hnsw.efSearch
    elif hasattr(idx, "nprobe"):
        idx.nprobe = int(qc.get("nprobe", 16))
        mode = "ivf nprobe=%d" % idx.nprobe
    elif hasattr(idx, "nlist"):
        idx.nprobe = int(qc.get("nprobe", 16))
        mode = "ivf nprobe=%d" % idx.nprobe
    else:
        mode = "flat"

    # ground truth：对同一份 base 做精确检索
    gtp = _gt_path(a.gt, a.data, k)
    if os.path.exists(gtp):
        gt = np.load(gtp)
    else:
        # 重建 Flat 索引来算 ground truth（用 mmap 避免重复占内存）
        base = np.load(os.path.join(a.data, "base.npy"), mmap_mode="r")
        flat = faiss.IndexFlatL2(dim)
        flat.add(np.array(base, dtype=np.float32))
        _, gt = flat.search(query, k)
        np.save(gtp, gt.astype(np.int64))
        del flat

    # 正式计时：只计检索，含首个 warmup 之外的每次
    n_q = query.shape[0]
    lat = np.empty(n_q, dtype=np.float64)
    _, I = idx.search(query[:1], k)  # warmup
    t_all0 = time.perf_counter()
    for i in range(n_q):
        t0 = time.perf_counter()
        _, Ii = idx.search(query[i:i + 1], k)
        lat[i] = (time.perf_counter() - t0) * 1000.0
        if i == 0:
            I = np.empty((n_q, k), dtype=np.int64)
        I[i] = Ii[0]
    elapsed = time.perf_counter() - t_all0
    qps = n_q / elapsed if elapsed > 0 else 0.0

    # 召回：top-k 命中比例
    def _recall(kk):
        if kk > k:
            return None
        hit = 0
        for i in range(n_q):
            hit += len(set(I[i, :kk].tolist()) & set(gt[i, :kk].tolist()))
        return round(hit / float(n_q * kk), 4)

    out = {
        "query_config": qid, "k": k, "n_query": int(n_q),
        "qps": round(qps, 2), "elapsed_s": round(elapsed, 4),
        "lat_p50_ms": round(float(np.percentile(lat, 50)), 3),
        "lat_p99_ms": round(float(np.percentile(lat, 99)), 3),
        "lat_avg_ms": round(float(lat.mean()), 3),
        "mode": mode,
        "ntotal": int(idx.ntotal),
        "recall_at%d" % k: _recall(k),
    }
    if k >= 10:
        out["recall_at10"] = _recall(10)
    if k >= 50:
        out["recall_at50"] = _recall(50)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
