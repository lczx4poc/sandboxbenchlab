#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""traj_stat.py — 统计轨迹集的条数、步数与算子分布。

用例第 1 步用它把「这轮回放了多少东西」写进证据：只报吞吐不报分母，
读者没法判断这个数是 12 条轨迹跑 40 轮、还是 400 条轨迹跑 1 轮。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys


def main(argv):
    ap = argparse.ArgumentParser(prog="traj_stat.py")
    ap.add_argument("--root", required=True)
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    files = sorted(glob.glob(os.path.join(a.root, "trajs", "*.json")))
    trajs, steps, ops = 0, 0, {}
    for p in files:
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        st = d.get("steps") or []
        if not st:
            continue
        trajs += 1
        steps += len(st)
        for s in st:
            k = s.get("op") or "?"
            ops[k] = ops.get(k, 0) + 1

    out = {"root": a.root, "trajectories": trajs, "steps": steps,
           "avg_steps": round(steps / trajs, 2) if trajs else 0, "ops": ops}
    if a.out:
        d = os.path.dirname(os.path.abspath(a.out))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print("轨迹 %d 条 / %d 步，算子分布 %s" % (trajs, steps, ops))
    return 0 if trajs else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
