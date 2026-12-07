#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""crc32c_bench — CRC 吞吐兜底实现（宿主没有编译器时才装这个）。

真正常用的是同目录的 crc32c_bench.c：编译成原生程序，有 SSE4.2 时走硬件
CRC 指令。这里只在 gcc 缺失时占位，保证 STOR-ALGO-01 第 5 步不会因为「没编译器」
整步失败；产物里把 mode 写成 zlib-crc32，报告里能一眼看出这一轮没测到
CRC32C 的硬件路径，不会被当成同口径数据引用。

用法与 C 版一致：--file <path> [--threads 1] [--repeat 3] --out <json>
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import zlib


def main(argv):
    ap = argparse.ArgumentParser(prog="crc32c_bench")
    ap.add_argument("--file", required=True)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    try:
        data = open(a.file, "rb").read()
    except OSError as exc:
        print("读不了 %s：%s" % (a.file, exc), file=sys.stderr)
        return 2
    if not data:
        print("空文件", file=sys.stderr)
        return 2

    t0 = time.perf_counter()
    crc = 0
    for _ in range(max(1, a.repeat)):
        crc = zlib.crc32(data) & 0xFFFFFFFF
    dt = (time.perf_counter() - t0) / max(1, a.repeat)
    mb = len(data) / 1048576.0
    out = {
        "file": a.file, "bytes": len(data), "crc32": "0x%08x" % crc,
        "mode": "zlib-crc32", "threads": a.threads, "repeat": max(1, a.repeat),
        "seconds": round(dt, 4), "mb_s": round(mb / dt, 1) if dt else None,
        "note": "宿主无编译器，走 Python zlib CRC32 兜底；不具 CRC32C 硬件路径代表性",
    }
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print("crc %s %.1f MB/s (mode=zlib-crc32)" % (out["crc32"], out["mb_s"] or 0))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
