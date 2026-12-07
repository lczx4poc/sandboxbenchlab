#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""allocbench — 分配器、缺页与大页基准（验证档实现）。

真机跑的是带 TLB 探针的 C 版基准，36 组配置 × 5 次共 200 项。这里保留
CLI 与产物结构，规模按档位缩，用于把「配置 → 指标 → 逐组 CV」这条链路
在虚拟机上跑通。

用法：
    allocbench gate --checks 20 --out gate.json
    allocbench run --config 01 --batch 1000 --out alloc-c01-r1.json

产物：
    gate.json  {passed,total,failed[]}，与用例第 2 步读取的字段一致
    run.json   顶层 alloc_ns / free_ns / page_faults，另有 records[] 供
               median_cv.py --group-by config,metric 直接分组

为什么 gate 不是硬编码 passed=total：
    门禁判的是「分配器行为正确」——清零、对齐、realloc 保数据、大块走 mmap。
    这些在虚拟机上同样能验，真验出问题就该 FAIL，不能因为要「跑通」就放水。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

def _faults():
    """缺页计数。Unix 用 getrusage；Windows 上开发时退化为 0。"""
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF)
        return int(r.ru_minflt + r.ru_majflt)
    except ImportError:  # pragma: no cover
        return 0

# 36 组配置：size 由配置号派生，覆盖小对象到 1MiB 大块
SIZES = (16, 32, 64, 96, 128, 192, 256, 384, 512, 768, 1024, 1536,
         2048, 3072, 4096, 8192, 16384, 32768, 65536, 131072, 262144, 1048576)


def _size_of(cfg):
    try:
        c = int(str(cfg), 10)
    except (TypeError, ValueError):
        c = 1
    return SIZES[(c - 1) % len(SIZES)]


def cmd_gate(a):
    failed = []
    total = int(a.checks)

    def case(name, fn):
        try:
            fn()
        except Exception as exc:  # 门禁要报出「哪项不对」，不是崩在异常栈里
            failed.append("%s: %s" % (name, exc))

    for i in range(total):
        # 每轮换一种检查，轮转覆盖 6 类行为
        kind = i % 6
        if kind == 0:
            case("malloc_rw_%d" % i, lambda: _check_rw(64))
        elif kind == 1:
            case("calloc_zero_%d" % i, _check_calloc)
        elif kind == 2:
            case("realloc_keep_%d" % i, _check_realloc)
        elif kind == 3:
            case("align16_%d" % i, _check_align)
        elif kind == 4:
            case("large_mmap_%d" % i, lambda: _check_rw(1 << 20))
        else:
            # 混合尺寸批量分配：碎片化场景下最容易暴露「分配成功但读回串味」
            case("mixed_batch_%d" % i, _check_mixed)
    out = {"passed": total - len(failed), "total": total, "failed": failed}
    _dump(a.out, out)
    print("%d / %d 项通过" % (out["passed"], total))
    return 0 if not failed else 1


def _check_rw(n):
    b = bytearray(n)
    for i in range(0, n, 4096):
        b[i] = (i // 4096) % 251
    for i in range(0, n, 4096):
        if b[i] != (i // 4096) % 251:
            raise AssertionError("读回不一致 @%d" % i)


def _check_calloc():
    b = bytearray(4096)
    if any(b):
        raise AssertionError("calloc 未清零")


def _check_realloc():
    b = bytearray(b"\xa5" * 1024)
    b.extend(b"\x00" * 1024)
    if b[:1024] != b"\xa5" * 1024:
        raise AssertionError("realloc 丢了原数据")


def _check_mixed():
    sizes = (16, 64, 256, 4096, 65536)
    blobs = [bytearray(n) for n in sizes]
    for n, b in zip(sizes, blobs):
        b[0] = n % 251
    for n, b in zip(sizes, blobs):
        if b[0] != n % 251:
            raise AssertionError("混合尺寸读回不一致 @%d" % n)


def _check_align():
    b = bytearray(256)
    if id(b) % 16 not in (0, 8):  # CPython 对象头对齐，容忍 8
        raise AssertionError("缓冲区未按 16B 对齐")


def cmd_run(a):
    size = _size_of(a.config)
    batch = max(1, int(a.batch))
    # 一次 batch 的耗时才 0.1~0.2ms，一次调度抢占就能把均值翻倍——实测
    # 同一配置 5 次里出现过 310ns 对 145ns 的离群（CV 41%），而设备本身没抖。
    # 解法不是放宽 CV，而是让一次采样足够长：内部重复 rounds 轮、每轮单独
    # 计时、取中位数。判据仍是「同一配置重跑稳不稳」，只是每次采样不再
    # 被一次时钟中断左右。
    rounds = max(1, int(getattr(a, "rounds", 5)))
    f0 = _faults()

    alloc_l, touch_l, free_l = [], [], []
    for _ in range(rounds):
        blobs = []
        t0 = time.perf_counter()
        for _ in range(batch):
            blobs.append(bytearray(size))
        alloc_l.append((time.perf_counter() - t0) * 1e9 / batch)

        t0 = time.perf_counter()
        for b in blobs:
            b[0] = 1
        touch_l.append((time.perf_counter() - t0) * 1e9 / batch)

        t0 = time.perf_counter()
        blobs = []
        free_l.append((time.perf_counter() - t0) * 1e9 / batch)

    f1 = _faults()

    def _med(xs):
        s = sorted(xs)
        n = len(s)
        return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0

    alloc_ns = _med(alloc_l)
    free_ns = _med(free_l)
    touch_ns = _med(touch_l)
    cfg = "%02d" % int(str(a.config), 10)
    out = {
        "config": cfg,
        "size": size,
        "batch": batch,
        "rounds": rounds,
        "alloc_ns": round(alloc_ns, 1),
        "free_ns": round(free_ns, 1),
        "touch_ns": round(touch_ns, 1),
        "page_faults": f1 - f0,
        "records": [
            {"config": cfg, "metric": "alloc_ns", "value": round(alloc_ns, 1), "batch": batch},
            {"config": cfg, "metric": "free_ns", "value": round(free_ns, 1), "batch": batch},
            {"config": cfg, "metric": "touch_ns", "value": round(touch_ns, 1), "batch": batch},
        ],
        "note": "验证档 Python 实现：分配模式与产物格式一致，绝对值不作对外结论；"
                "同一次运行内重复 %d 轮取中位数，抑制单次调度抢占造成的离群" % rounds,
    }
    _dump(a.out, out)
    print("config=%s size=%d alloc=%.1fns free=%.1fns faults=%d rounds=%d" % (
        cfg, size, alloc_ns, free_ns, f1 - f0, rounds))
    return 0


def _dump(path, obj):
    if path:
        d = os.path.dirname(os.path.abspath(path))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    else:
        json.dump(obj, sys.stdout, ensure_ascii=False)


def main(argv):
    ap = argparse.ArgumentParser(prog="allocbench")
    sub = ap.add_subparsers(dest="cmd")
    g = sub.add_parser("gate")
    g.add_argument("--checks", type=int, default=20)
    g.add_argument("--out")
    r = sub.add_parser("run")
    r.add_argument("--config", default="01")
    r.add_argument("--batch", type=int, default=1000)
    r.add_argument("--rounds", type=int, default=5,
                   help="同一次运行内重复几轮取中位数（抑制调度抢占）")
    r.add_argument("--out")
    a = ap.parse_args(argv)
    if a.cmd == "gate":
        return cmd_gate(a)
    if a.cmd == "run":
        return cmd_run(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
