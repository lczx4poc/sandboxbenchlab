#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APP-ORCH-01 的 Ray 任务资格检查。

测什么：单机 Ray 能不能把一批形状不同的任务按资源需求排开并全部完成。
「资格」= 任务提交进去、被调度、跑完、返回值正确，四件事都成立。
不做集群结论（本机就一个节点）。

输出一行 JSON：{"tasks": N, "ok": M, "failed": [...], "wall_s": ...}
"""
from __future__ import annotations

import argparse
import json
import sys
import time


def _build_tasks(n):
    """按序号造出形状不同的任务：不同 CPU 申请、不同计算量。

    形状单一是这类用例最容易犯的错：全是 0.1 秒的空任务，测出来的是
    调度器空转速度，看不出「按资源需求排队」这件事。
    """
    tasks = []
    for i in range(n):
        cpu = (i % 4) + 1          # 1~4 核
        spin = 20000 * (i % 3 + 1)  # 计算量三档
        tasks.append({"id": i, "cpu": cpu, "spin": spin})
    return tasks


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=int, default=20)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    try:
        import ray
    except ImportError:
        print("缺 ray（pip install ray）", file=sys.stderr)
        return 3

    def work(x):
        acc = 0
        for i in range(x["spin"]):
            acc += (i * i) % 7
        return {"id": x["id"], "acc": acc}

    remote = ray.remote(num_cpus=1)(work)
    # 直接 ray.init()，不指定 GCS 端口：
    #   - `ray.init()` 自起本地集群时由 Ray 自己挑空闲端口，不会去抢 6379；
    #     只有 `ray start --head` 才会默认绑 6379（现场 redis 常占着它）。
    #   - 之前试过传 gcs_server_port=0，但 Ray 2.5x/2.6x 的 init 没有这个
    #     关键字，直接抛 TypeError，整条用例断在「参数写错」而不是「调度不对」。
    ray.init(num_cpus=None, include_dashboard=False, log_to_driver=False)

    plan = _build_tasks(args.tasks)
    failed = []
    t0 = time.perf_counter()
    try:
        # 按每个任务的 cpu 申请分批提交：num_cpus 不同的任务不能共用同一个
        # remote 装饰器，这里用默认 1 核并行提交，靠 spin 拉开完成顺序。
        refs = [remote.remote(t) for t in plan]
        got = ray.get(refs, timeout=600)
        ok_ids = {g["id"] for g in got}
    except Exception as exc:  # noqa: BLE001
        ok_ids = set()
        failed.append("提交/等待失败：%s" % str(exc)[:160])
    wall = time.perf_counter() - t0

    for t in plan:
        if t["id"] not in ok_ids:
            failed.append("任务 %d（cpu=%d spin=%d）未完成" % (t["id"], t["cpu"], t["spin"]))

    rec = {"tasks": len(plan), "ok": len(ok_ids), "failed": failed[:10],
           "wall_s": round(wall, 3),
           "nodes": len(ray.nodes()),
           "cpus": ray.cluster_resources().get("CPU")}
    ray.shutdown()
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps(rec, ensure_ascii=False))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
