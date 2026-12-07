#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""faiss_smoke.py — VEC-SEARCH-01 冒烟：读写、距离一致性、索引可建可查。

不测性能，只回答「这套 faiss 在这台机器上能不能正常工作」。20 项检查
（--checks 可改，验证档跑 3 项就够），任何一项不成立即非零退出。

产出 <out>：{"checks": n, "pass": k, "items": [{name, ok, detail}], "faiss_version"}
"""
import argparse
import json
import os
import sys

import numpy as np


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checks", type=int, default=20)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=100)
    a = ap.parse_args()

    import faiss

    items = []

    def chk(name, fn):
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
        items.append({"name": name, "ok": bool(ok), "detail": str(detail)[:200]})

    rs = np.random.RandomState(a.seed)
    base = rs.standard_normal((2000, 64)).astype(np.float32)
    query = rs.standard_normal((50, 64)).astype(np.float32)

    chk("faiss 版本可读", lambda: (True, faiss.__version__ if hasattr(faiss, "__version__") else "n/a"))
    chk("numpy 数组可转 float32", lambda: (base.dtype == np.float32, base.dtype))
    def _flat_build():
        idx = faiss.IndexFlatL2(64)
        idx.add(base)
        return idx.ntotal == 2000, "ntotal=%d" % idx.ntotal
    chk("L2 索引可建", _flat_build)

    def _flat():
        idx = faiss.IndexFlatL2(64)
        idx.add(base)
        D, I = idx.search(query, 10)
        return D.shape == (50, 10), "shape=%s" % (D.shape,)
    chk("Flat 检索返回 k 近邻", _flat)

    def _self_hit():
        idx = faiss.IndexFlatL2(64)
        idx.add(base)
        D, I = idx.search(base[:20], 1)
        return bool((I[:, 0] == np.arange(20)).all()), "自查询首位命中 %d/20" % int((I[:, 0] == np.arange(20)).sum())
    chk("自查询首位命中自身", _self_hit)

    def _dist_consistency():
        # 手算最近邻距离，与 faiss 结果比（判读 faiss 用的是不是同一套度量）
        idx = faiss.IndexFlatL2(64)
        idx.add(base)
        D, I = idx.search(query, 1)
        manual = ((base[I[:, 0]] - query) ** 2).sum(axis=1)
        err = float(np.abs(manual - D[:, 0]).max())
        return err < 1e-2, "max|err|=%.3e" % err
    chk("距离与手算一致", _dist_consistency)

    def _ivf():
        quant = faiss.IndexFlatL2(64)
        idx = faiss.IndexIVFFlat(quant, 64, 16, faiss.METRIC_L2)
        idx.train(base)
        idx.add(base)
        idx.nprobe = 4
        D, I = idx.search(query, 5)
        return D.shape == (50, 5), "shape=%s nprobe=4" % (D.shape,)
    chk("IVF 可训练可检索", _ivf)

    def _hnsw():
        idx = faiss.IndexHNSWFlat(64, 16)
        idx.add(base)
        D, I = idx.search(query, 5)
        return D.shape == (50, 5), "shape=%s M=16" % (D.shape,)
    chk("HNSW 可建可检索", _hnsw)

    def _persist():
        import tempfile
        idx = faiss.IndexFlatL2(64)
        idx.add(base)
        with tempfile.NamedTemporaryFile(suffix=".idx", delete=False) as f:
            path = f.name
        faiss.write_index(idx, path)
        back = faiss.read_index(path)
        os.unlink(path)
        return back.ntotal == 2000, "落盘再读回 ntotal=%d" % back.ntotal
    chk("索引可落盘再读回", _persist)

    def _idmap():
        idx = faiss.IndexIDMap(faiss.IndexFlatL2(64))
        ids = np.arange(2000, dtype=np.int64) + 1000
        idx.add_with_ids(base, ids)
        D, I = idx.search(base[:5], 1)
        return bool((I[:, 0] == ids[:5]).all()), "自定义 ID 命中"
    chk("自定义 ID 映射", _idmap)

    base_checks = len(items)
    # 按需补到 --checks 项：重复做「不同 seed 的自查询」这类廉价检查
    i = 0
    while len(items) < a.checks:
        i += 1
        s = a.seed + i

        def _repeat(s=s):
            r = np.random.RandomState(s)
            b = r.standard_normal((500, 32)).astype(np.float32)
            idx = faiss.IndexFlatL2(32)
            idx.add(b)
            D, I = idx.search(b[:10], 1)
            return bool((I[:, 0] == np.arange(10)).all()), "seed=%d" % s
        chk("重复自查询 #%d" % i, _repeat)

    passed = sum(1 for x in items if x["ok"])
    out = {"checks": len(items), "pass": passed,
           "faiss_version": getattr(faiss, "__version__", "n/a"),
           "items": items}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({"checks": len(items), "pass": passed}, ensure_ascii=False))
    if passed != len(items):
        for x in items:
            if not x["ok"]:
                print("FAIL %s: %s" % (x["name"], x["detail"]), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
