#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""faiss_build.py — VEC-SEARCH-01 第 3 步：按配置建索引并计时。

配置是一份 JSON（--config），字段：
    {"id": "hnsw-m16-e200", "type": "hnsw", "M": 16, "ef_construction": 200}
    {"id": "ivf-n1024",     "type": "ivf",  "nlist": 1024}

产出 <out>：
    {"config": id, "type": ..., "n": ..., "dim": ...,
     "build_s": 秒, "ntotal": ..., "index_path": ..., "params": {...}}

索引落盘到同一目录的 <id>.idx，供 faiss_query.py 用。验证档把 n/dim 压小后
构建时间从分钟级降到秒级，测的仍是「这类索引能不能建、建得多快」。
"""
import argparse
import json
import os
import time

import numpy as np


def _load_base(root):
    p = os.path.join(root, "base.npy")
    if not os.path.exists(p):
        raise SystemExit("缺少 %s，先跑 vec_stat.py" % p)
    return np.load(p, mmap_mode="r")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--data", required=True, help="vec_stat.py 产出的目录")
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=0, help="只用前 n 条（0=全部）")
    ap.add_argument("--seed", type=int, default=100)
    a = ap.parse_args()

    import faiss

    with open(a.config, encoding="utf-8") as f:
        cfg = json.load(f)
    cid = cfg.get("id") or os.path.basename(a.config).replace(".json", "")
    typ = (cfg.get("type") or "hnsw").lower()

    base = _load_base(a.data)
    if a.n and a.n < base.shape[0]:
        base = np.array(base[:a.n], dtype=np.float32)
    n, dim = base.shape

    t0 = time.perf_counter()
    if typ == "hnsw":
        M = int(cfg.get("M", 16))
        idx = faiss.IndexHNSWFlat(dim, M, faiss.METRIC_L2)
        idx.hnsw.efConstruction = int(cfg.get("ef_construction", 200))
        idx.add(base)
    elif typ == "ivf":
        nlist = int(cfg.get("nlist", 1024))
        quant = faiss.IndexFlatL2(dim)
        idx = faiss.IndexIVFFlat(quant, dim, nlist, faiss.METRIC_L2)
        idx.train(base)
        idx.add(base)
    elif typ in ("flat", "bruteforce"):
        idx = faiss.IndexFlatL2(dim)
        idx.add(base)
    else:
        raise SystemExit("不认识的索引类型：%s" % typ)
    build_s = time.perf_counter() - t0

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    idx_path = os.path.join(os.path.dirname(os.path.abspath(a.out)), cid + ".idx")
    faiss.write_index(idx, idx_path)

    out = {
        "config": cid, "type": typ, "n": int(n), "dim": int(dim),
        "build_s": round(build_s, 4), "ntotal": int(idx.ntotal),
        "build_rows_per_s": round(n / build_s, 1) if build_s > 0 else None,
        "index_path": idx_path,
        "params": {k: v for k, v in cfg.items() if k not in ("id", "type")},
        "faiss_version": getattr(faiss, "__version__", "n/a"),
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
