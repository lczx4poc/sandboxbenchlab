#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APP-ORCH-01 的 Ray 任务组吞吐测量。

7 组，每组任务数与计算量不同（任务多/少、短/长）。判据是同一组重跑的
CV，所以每组必须能重复跑出「吞吐（任务/秒）」这一个数。

为什么按组分开：不同组的吞吐本来就不是一个量级（16 个大任务 vs 64 个小
任务），把它们并成一组算 CV 算的是「组间差异」，不是「重复性」——那是
CPU-BUILD-01 的 J 键、APP-GRAPH-01 的图规模一类错，本平台已经踩过三次。

输出一行 JSON：{"group": "g1", "tasks": N, "throughput": x, "wall_s": y}
"""
from __future__ import annotations

import argparse
import json
import sys
import time

# (任务数, 每任务计算量) —— 组号从 1 开始
GROUPS = {
    1: (32, 5000),
    2: (32, 20000),
    3: (64, 5000),
    4: (16, 80000),
    5: (32, 12000),
    6: (48, 20000),
    7: (32, 30000),
}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", type=int, required=True)
    ap.add_argument("--max-pending", type=int, default=32)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    if args.group not in GROUPS:
        print("组号越界：%d（共 %d 组）" % (args.group, len(GROUPS)), file=sys.stderr)
        return 2
    n, spin = GROUPS[args.group]

    try:
        import ray
    except ImportError:
        print("缺 ray（pip install ray）", file=sys.stderr)
        return 3

    def work(x):
        acc = 0
        for i in range(x):
            acc += (i * i) % 7
        return acc

    remote = ray.remote(num_cpus=1)(work)
    # 不指定 GCS 端口：ray.init() 自起本地集群时自己挑空闲端口；
    # gcs_server_port 不是 init 的关键字（2.5x/2.6x 会直接 TypeError）。
    ray.init(num_cpus=None, include_dashboard=False, log_to_driver=False)

    t0 = time.perf_counter()
    # 按 max-pending 分批提交：一次全塞进去测的是「队列能装多少」，
    # 分批才是「调度器持续供料的速度」。
    done, sent = 0, 0
    pending = []
    while sent < n or pending:
        while sent < n and len(pending) < args.max_pending:
            pending.append(remote.remote(spin))
            sent += 1
        ready, pending = ray.wait(pending, num_returns=1, timeout=600)
        done += len(ready)
    wall = time.perf_counter() - t0

    rec = {"group": "g%d" % args.group, "tasks": n, "done": done,
           "throughput": round(done / wall, 3) if wall > 0 else None,
           "wall_s": round(wall, 3), "max_pending": args.max_pending,
           "cpus": ray.cluster_resources().get("CPU")}
    ray.shutdown()
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps(rec, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
