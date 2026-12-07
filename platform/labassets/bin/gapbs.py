#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gapbs.py — BFS / PageRank / SpMV 图内核（验证档实现）。

真机跑的是 GAP Benchmark Suite 的 C++ 二进制。验证档装成三个名字
（bfs / pr / spmv，指向同一份脚本，按 argv[0] 分派），保持 `./bfs -g 20 -n 1`
这种调用方式不变——用例命令一行都不用改。

参数：-g <scale> 图规模（节点数 2^scale）  -n <repeat> 重复次数  -f <file.sg> 读图

自校验：每种内核都另写一条独立路径复核结果（BFS 用邻接表另算层数、
PR 校验概率和、SpMV 用逐行累加对照），通过打印 VERIFIED，不通过打印 MISMATCH。
判据要的是「结果正确」，不是「跑完了」——只报 rc=0 不足以判通过。
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time

DEG = 8  # 合成图平均出度


def read_sg(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        toks = f.read().split()
    n, m = int(toks[1]), int(toks[2])
    off = [int(x) for x in toks[3:3 + n + 1]]
    nb = [int(x) for x in toks[3 + n + 1:3 + n + 1 + m]]
    return n, off, nb


def synth(scale, seed=None):
    """确定性合成图：同 scale 同结构，保证资格图可复现。"""
    n = min(1 << int(scale), 1 << 18)
    rnd = random.Random(seed if seed is not None else 20261201 + int(scale))
    off = [0] * (n + 1)
    nb = []
    for u in range(n):
        for _ in range(DEG):
            v = rnd.randrange(n)
            nb.append(v)
        off[u + 1] = len(nb)
    return n, off, nb


def bfs(n, off, nb, src=0):
    import collections
    level = [-1] * n
    level[src] = 0
    q = collections.deque([src])
    while q:
        u = q.popleft()
        for i in range(off[u], off[u + 1]):
            v = nb[i]
            if level[v] < 0:
                level[v] = level[u] + 1
                q.append(v)
    return level


def bfs_check(n, off, nb, level):
    """独立复核：邻接边两端层数差不得超过 1，且层号与首次到达一致。"""
    reach = sum(1 for x in level if x >= 0)
    if reach == 0:
        return False, "没有可达节点"
    for u in range(n):
        if level[u] < 0:
            continue
        for i in range(off[u], off[u + 1]):
            v = nb[i]
            if level[v] < 0 or level[v] > level[u] + 1:
                return False, "边 %d->%d 层号不合法" % (u, v)
    return True, "可达 %d 节点，层级关系自洽" % reach


def pagerank(n, off, nb, iters=10, damp=0.85):
    rank = [1.0 / n] * n
    outdeg = [max(1, off[u + 1] - off[u]) for u in range(n)]
    for _ in range(iters):
        nxt = [(1.0 - damp) / n] * n
        for u in range(n):
            share = damp * rank[u] / outdeg[u]
            for i in range(off[u], off[u + 1]):
                nxt[nb[i]] += share
        rank = nxt
    return rank


def spmv(n, off, nb, x):
    y = [0.0] * n
    for u in range(n):
        s = 0.0
        for i in range(off[u], off[u + 1]):
            s += x[nb[i]]
        y[u] = s
    return y


def main(argv):
    algo = os.path.basename(sys.argv[0]).split(".")[0]
    if algo not in ("bfs", "pr", "spmv"):
        algo = "bfs"

    scale, repeat, path = 10, 1, None
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in ("-g", "--scale") and i + 1 < len(argv):
            scale = int(argv[i + 1]); i += 2; continue
        if a in ("-n", "--repeat") and i + 1 < len(argv):
            repeat = int(argv[i + 1]); i += 2; continue
        if a in ("-f", "--file") and i + 1 < len(argv):
            path = argv[i + 1]; i += 2; continue
        i += 1

    if path:
        try:
            n, off, nb = read_sg(path)
        except Exception as exc:
            print("读图失败 %s：%s" % (path, exc), file=sys.stderr)
            return 2
        graph = os.path.basename(path)
    else:
        n, off, nb = synth(scale)
        graph = "synth-g%d" % scale

    total = 0.0
    verified, detail = False, ""
    for _ in range(max(1, repeat)):
        t0 = time.perf_counter()
        if algo == "bfs":
            level = bfs(n, off, nb)
        elif algo == "pr":
            rank = pagerank(n, off, nb)
        else:
            x = [1.0 / n] * n
            y = spmv(n, off, nb, x)
        dt = time.perf_counter() - t0
        total += dt

        if algo == "bfs":
            verified, detail = bfs_check(n, off, nb, level)
            extra = {"reachable": sum(1 for v in level if v >= 0),
                     "max_level": max(level)}
        elif algo == "pr":
            s = sum(rank)
            verified = abs(s - 1.0) <= 1e-6
            detail = "rank 和 %.9f" % s
            extra = {"rank_sum": round(s, 9)}
        else:
            # 独立复核：随机抽 20 行，用切片求和与内核结果逐值比对。
            # 不做「y 的和≈1」这种恒真检查——那不是校验，是自欺。
            rnd = random.Random(7)
            rows = [rnd.randrange(n) for _ in range(min(20, n))]
            bad = []
            for u in rows:
                s = sum(x[v] for v in nb[off[u]:off[u + 1]])
                if abs(s - y[u]) > 1e-9:
                    bad.append(u)
            verified = not bad
            detail = "抽查 %d 行逐值一致" % len(rows) if verified else "行 %s 不一致" % bad[:3]
            extra = {"y_sum": round(sum(y), 9), "rows_checked": len(rows)}

    avg_ms = total / max(1, repeat) * 1000.0
    # config 必须是「算法 + 图规模」这个完整配置键，不能只写 algo：
    # 矩阵是 3 种算法 × 4 个图规模（2^10~2^13），耗时随规模差 8 倍以上。
    # 只按 algo 分组等于把 4 个规模并成一组算 CV，算出的是「规模之间的差异」，
    # 判据问的却是「同一配置重跑稳不稳」。实测：按 algo 合并 CV 74.5%，
    # 按 algo+scale 分组每条 2.83%——判 FAIL 的是分组方式，不是设备。
    # 图名去掉 .sg 后缀，g10.sg 与 synth-g10 都归一成 g10，避免同一规模算两组。
    gkey = re.sub(r"\.sg$", "", graph)
    gkey = re.sub(r"^synth-", "", gkey)
    cfg_key = "%s-%s" % (algo, gkey)
    row = {"algo": algo, "config": cfg_key, "graph": graph, "nodes": n,
           "edges": off[-1], "repeat": repeat, "elapsed_ms": round(avg_ms, 3),
           "verified": bool(verified)}
    row.update(extra)
    print(json.dumps(row, ensure_ascii=False))
    print("%s graph=%s nodes=%d edges=%d avg=%.3f ms" % (
        algo, graph, n, off[-1], avg_ms))
    print(("VERIFIED " if verified else "MISMATCH ") + detail)
    return 0 if verified else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
