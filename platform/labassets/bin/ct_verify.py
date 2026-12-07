#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ct_verify.py — STOR-CTX-01 第 4 步：双分片一致性核验。

做法：写 N 个键（按归属路由），再从两个实例分别读回，逐键比字节；
再对每个键确认「只有归属分片持有」，另一个分片必须给 404 或 421。

产出 <out>：{"keys": n, "consistent": bool, "wrong_shard_holds": n,
            "mismatch": [..前 5 个..], "shards": n}
判据是 consistent == true（verifiers_v3 读 shard_consistency）。
"""
import argparse
import json
import os


def _fnv(key):
    h = 0xCBF29CE484222325
    for b in key.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def _ep(a):
    """端点清单：允许写成 127.0.0.1:9101 或 http://127.0.0.1:9101。

    用例命令里写的是不带 scheme 的 host:port，原先直接拿去拼 URL 会变成
    "127.0.0.1:9101/kv/..."，urllib 报 unknown url type，整个一致性核验
    全判「写入失败」——看起来像服务端坏了，其实是客户端没补 scheme。
    """
    out = []
    for x in (a or "").split(","):
        x = x.strip()
        if not x:
            continue
        if "://" not in x:
            x = "http://" + x
        out.append(x)
    return out


def _req(method, url, body=None, timeout=10):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Length", str(len(body)))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception:
        return 0, b""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoints", required=True)
    ap.add_argument("--keys", default="", help="键清单文件，一行一个；不给就自动生成")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    eps = _ep(a.endpoints)
    n = len(eps)
    if a.keys and os.path.exists(a.keys):
        keys = [x.strip() for x in open(a.keys, encoding="utf-8") if x.strip()]
    else:
        keys = ["ctv-key-%05d" % i for i in range(a.n)]

    payload = {}
    mismatch, wrong_holds = [], 0
    for k in keys:
        body = k.encode() * 8  # 每条内容不同，便于发现串键
        payload[k] = body
        owner = _fnv(k) % n
        put_ok = False
        for i, ep in enumerate(eps):
            s, _ = _req("PUT", "%s/kv/%s" % (ep, k), body)
            if s == 200:
                put_ok = put_ok or (i == owner)
        if not put_ok:
            mismatch.append({"key": k, "why": "归属分片写入失败"})
            continue

    for k in keys:
        if any(m.get("key") == k for m in mismatch):
            continue
        body = payload[k]
        owner = _fnv(k) % n
        s, b = _req("GET", "%s/kv/%s" % (eps[owner], k))
        if s != 200 or b != body:
            mismatch.append({"key": k, "why": "归属分片读回不一致 status=%s" % s})
            continue
        for i, ep in enumerate(eps):
            if i == owner:
                continue
            s2, b2 = _req("GET", "%s/kv/%s" % (ep, k))
            if s2 == 200 and b2 == body:
                wrong_holds += 1

    out = {
        "keys": len(keys), "shards": n,
        "consistent": (not mismatch) and wrong_holds == 0,
        "mismatch": mismatch[:5], "mismatch_count": len(mismatch),
        "wrong_shard_holds": wrong_holds,
        "endpoints": eps,
    }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ("keys", "consistent", "mismatch_count",
                                          "wrong_shard_holds")}, ensure_ascii=False))
    return 0 if out["consistent"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
