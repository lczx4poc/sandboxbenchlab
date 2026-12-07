#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""replay.py — 合成任务回放器（平台自带，替代原方案的 Node 回放器）。

闭环任务：解析 JSON → 算术校验 → 记录；用于并发吞吐与混部稳定性。
不追求业务真实性，只保证「可计数、可校验、可复算」。
"""
import argparse, json, os, sys, threading, time

PAYLOAD = json.dumps({"a": 1, "b": [1, 2, 3], "tag": "sandboxbenchlab-replay"})


def worker(stop, counters, errors):
    n = 0
    bad = 0
    while not stop.is_set():
        obj = json.loads(PAYLOAD)
        if sum(obj["b"]) + obj["a"] != 7:
            bad += 1
        n += 1
    counters.append(n)
    errors.append(bad)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--mode", default="tasks")
    args = ap.parse_args()

    stop = threading.Event()
    counters, errors = [], []
    threads = [threading.Thread(target=worker, args=(stop, counters, errors))
               for _ in range(max(1, args.workers))]
    t0 = time.time()
    for t in threads:
        t.start()
    time.sleep(args.seconds)
    stop.set()
    for t in threads:
        t.join(timeout=30)
    elapsed = time.time() - t0
    total = sum(counters)
    bad = sum(errors)
    tps = total / elapsed if elapsed else 0

    if args.mode == "metrics":
        print("##METRICS##" + json.dumps({
            "tasks": total, "seconds": round(elapsed, 3),
            "tasks_per_sec": round(tps, 1), "workers": args.workers,
            "correct_pct": 100.0 if bad == 0 else round(100.0 * (1 - bad / max(1, total)), 4),
        }))
    else:
        print("VAL %d" % round(tps, 1))


if __name__ == "__main__":
    main()
