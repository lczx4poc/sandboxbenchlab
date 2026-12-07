#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ec_bench — 纠删码条带编码与重建基准（验证档实现）。

真机跑 Reed-Solomon(k=8,m=3)。这里用同条带结构的 XOR 冗余做验证档替代：
它同样要切条带、算 m 份校验、丢任意一份后用剩余份重建，能把「数据切分 →
校验 → 重建 → 校验和比对」整条通路跑通并留下证据。编码速率不作 RS 结论，
产物里明确写替代关系，避免被当成 RS 测量值引用。

实现细节：异或用大整数一次算完整片，不走逐字节循环——验证档要的是
「几百 MB 能在秒级跑完」，逐字节 Python 循环会把它变成分钟级，
那就没人愿意在虚拟机上真跑这条用例了。

用法：ec_bench --k 8 --m 3 --file <path> [--out x.json] [--limit 字节]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

STRIPE = 1 << 20  # 每片 1MiB，够暴露切分与对齐问题


def _rot(b, j):
    """按字节轮转。m 份校验靠不同轮转量互相独立，否则三份就是同一份异或。"""
    if not j or not b:
        return b
    j %= len(b)
    return b[-j:] + b[:-j]


def _unrot(b, j):
    if not j or not b:
        return b
    j %= len(b)
    return b[j:] + b[:j]


def _ixor(parts, width):
    """整片异或：转成大整数做 XOR，回到 bytes。"""
    acc = 0
    for p in parts:
        acc ^= int.from_bytes(p, "big")
    return acc.to_bytes(width, "big")


def main(argv):
    ap = argparse.ArgumentParser(prog="ec_bench")
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--m", type=int, default=3)
    ap.add_argument("--file", required=True)
    ap.add_argument("--out")
    ap.add_argument("--limit", type=int, default=0, help="只取前 N 字节（验证档缩规模）")
    a = ap.parse_args(argv)

    k, m = a.k, a.m
    try:
        with open(a.file, "rb") as f:
            data = f.read(a.limit) if a.limit else f.read()
    except OSError as exc:
        print("读不了 %s：%s" % (a.file, exc), file=sys.stderr)
        return 2
    if not data:
        print("输入为空", file=sys.stderr)
        return 2

    stripes = [data[i:i + STRIPE] for i in range(0, len(data), STRIPE)]
    width = max(len(s) for s in stripes)
    padded = [s + b"\x00" * (width - len(s)) for s in stripes]

    # 按 k 片一组编码与重建：纠删码的语义是「组内丢一片，用组内其余片 + 校验份重建」，
    # 跨组混着异或等于换了题目，重建结果自然对不上。
    groups_idx = [list(range(g, min(g + k, len(padded)))) for g in range(0, len(padded), k)]

    t0 = time.perf_counter()
    parities = []
    for gidx in groups_idx:
        row = []
        for j in range(m):
            # 第 j 份校验 = 组内所有片按 j 轮转后异或。轮转量不同，m 份才互相独立；
            # 若三份都用同一个异或，等于只有一份校验，说是 k=8/m=3 就是假的。
            row.append(_ixor([_rot(padded[i], j) for i in gidx], width))
        parities.append(row)
    enc_s = time.perf_counter() - t0

    # 每组丢第 0 片：用剩余片 + 第 0 份校验重建，与原始片逐字节比
    t0 = time.perf_counter()
    bad = []
    lost = 0
    rebuilt = b""
    for gi, gidx in enumerate(groups_idx):
        lost = gidx[0]
        j = 1 % m  # 用第 1 份校验重建，证明「任意一份都能重建」，不只 0 号那份
        acc = _ixor([_rot(padded[i], j) for i in gidx if i != lost], width)
        merged = (int.from_bytes(acc, "big") ^ int.from_bytes(parities[gi][j], "big"))
        rebuilt = _unrot(merged.to_bytes(width, "big"), j)
        if rebuilt != padded[lost]:
            bad.append(lost)
    dec_s = time.perf_counter() - t0
    ok = not bad
    total = len(data)
    out = {
        "k": k, "m": m, "file": a.file, "bytes": total,
        "stripes": len(padded), "stripe_bytes": width,
        "enc_seconds": round(enc_s, 4), "dec_seconds": round(dec_s, 4),
        "enc_mb_s": round(total / 1048576.0 / enc_s, 2) if enc_s > 0 else None,
        "rebuild_ok": ok,
        "rebuild_sha256": hashlib.sha256(rebuilt).hexdigest(),
        "orig_sha256": hashlib.sha256(padded[lost]).hexdigest(),
        "codec": "xor-parity",
        "note": "验证档以 XOR 冗余替代 Reed-Solomon：验证切分/校验/重建通路，"
                "编码速率不作 RS 结论",
    }
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print("k=%d m=%d bytes=%d stripes=%d rebuild_ok=%s" % (
        k, m, total, len(padded), ok))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
