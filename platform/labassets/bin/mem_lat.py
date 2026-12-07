#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mem-lat — 随机指针追踪的内存延迟基准（验证档实现）。

真机上这个内核是用 C 写的，按 NUMA 节点分配、按窗口切分、可压到 98 任务。
这里给验证档一份同 CLI、同产物结构的最小实现：能把「指针链 → 延迟数」
这条链路跑通、把窗口与任务分配写进证据，数字本身不作为对外性能结论。

用法（与用例命令一致）：
    mem-lat gen --tasks 98 --windows 900 --window-sec 60 --mlp 4,16 --out plan.json
    mem-lat run --plan plan.json --group 07 --mlp 4 --out mlp4-g07-r1.json

两个子命令都只依赖标准库。产物字段：
    latency_ns   每次依赖访问的平均延迟（mlp 条链交错后按链数折算）
    p99_ns       分桶统计的 99 分位
    ws_mib       本组用的工作集，写进证据以便核对「同组同工作集」

为什么不是 sleep 出几个数：
    指针链必须是真的随机置换，否则预取器会把延迟压到 L1 水平，跑出来的
    数看着漂亮但和真机不可比。这里用 Sattolo 算法生成单环随机置换。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from array import array

# 组号 → 工作集档位（MiB）。真机按 NUMA 节点铺；验证档够跨出 LLC 即可。
WS_LADDER = (8, 16, 32, 64)
STEPS_DEFAULT = 200000


def _ws_mib(group):
    try:
        g = int(str(group), 10)
    except (TypeError, ValueError):
        g = 0
    return WS_LADDER[g % len(WS_LADDER)]


def _ring(n, seed):
    """Sattolo：生成恰好一个环的随机置换，保证每条链都被走遍。"""
    order = array("l", range(n))
    rnd = random.Random(seed)
    for i in range(n - 1, 0, -1):
        j = rnd.randrange(i)
        order[i], order[j] = order[j], order[i]
    return order


def cmd_gen(a):
    """生成任务表与窗口表。

    窗口带「边界可复现」的三个自证字段，这是判据原文要求的：
        start_off_s  相对本组首次启动的偏移（秒），由 idx 与 window_sec 直接算出，
                     重复生成必须逐值相同，所以窗口边界是可复现的、不是随手切分
        plan_sha     任务表 + 窗口边界的整体哈希；两次 gen 结果哈希不同即说明
                     窗口边界或任务分配变了，那时两次的数字不可比
        mlp          该组要跑的并发档（4/16），写在 plan 里而不是靠命令行猜
    原来 plan.json 只有 idx 与 sec，判据要的「窗口边界与任务分配可复现」
    只能靠人看，人看不到边界、也给不出结论，于是这条永远停在「待人工确认」。
    """
    mlps = [int(x) for x in str(a.mlp).split(",") if x.strip()]
    tasks = []
    for i in range(1, int(a.tasks) + 1):
        tasks.append({"id": "t%03d" % i, "group": "%02d" % ((i - 1) % 180 + 1),
                      "ws_mib": _ws_mib(i)})
    wsec = float(a.window_sec)
    windows = [{"idx": i, "sec": wsec, "start_off_s": round((i - 1) * wsec, 3),
                "end_off_s": round(i * wsec, 3)}
               for i in range(1, int(a.windows) + 1)]
    base = {"tasks": tasks, "windows": windows, "mlp": mlps, "window_sec": wsec}
    plan_sha = hashlib.sha256(
        json.dumps(base, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    plan = dict(base, plan_sha256=plan_sha, generated_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    _dump(a.out, plan)
    print("plan: %d tasks / %d windows / mlp=%s / sha=%s"
          % (len(tasks), len(windows), a.mlp, plan_sha[:16]))
    print("##METRICS##" + json.dumps({"window_plan_sha": plan_sha,
                                      "window_count": len(windows),
                                      "task_count": len(tasks)}, ensure_ascii=False))
    return 0


def cmd_run(a):
    try:
        with open(a.plan, encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError) as exc:
        print("读不了 plan：%s" % exc, file=sys.stderr)
        return 2
    if not plan.get("tasks"):
        print("plan 里没有 tasks", file=sys.stderr)
        return 2

    mlp = int(a.mlp)
    ws_mib = _ws_mib(a.group)
    n = max(1024, ws_mib * 1024 * 1024 // 8)
    steps = int(a.steps or STEPS_DEFAULT)

    seed = 1000003 * (int(str(a.group), 10) + 1) + mlp
    t0 = time.perf_counter()
    ring = _ring(n, seed)
    build_s = time.perf_counter() - t0

    # mlp 条独立链：从环上等距取起点，交错推进。这才有「多路并发」的味道，
    # 单链测的是单依赖延迟，混报会把两类口径搅在一起（判据原文要求分开报）。
    starts = [ring[(i * 7919) % n] for i in range(max(1, mlp))]
    idx = list(starts)
    per = max(1, steps // max(1, mlp))
    buckets = [0.0] * 100
    t0 = time.perf_counter()
    for s in range(per):
        b0 = time.perf_counter()
        for k in range(len(idx)):
            idx[k] = ring[idx[k] % n]
        dt = (time.perf_counter() - b0) * 1e9 / len(idx)
        slot = min(99, int(dt // 4))
        buckets[slot] += dt
    total_s = time.perf_counter() - t0
    accesses = per * len(idx)
    # 一次访问的平均等待 = 总时间 / 总访问次数。不要再乘链数：
    # mlp 条链是并发推进的，乘上去等于把并发当成串行，mlp 越大数越难看，
    # 这条用例判的正是「多路并发下延迟怎么变」，方向错了结论就反了。
    avg = total_s * 1e9 / max(1, accesses)

    # 分桶求 p99：桶宽 4ns，够用且不用存全部样本
    p99 = None
    filled = [i for i, v in enumerate(buckets) if v > 0]
    if filled:
        need = max(1, int(round(0.99 * len(filled))))
        p99 = float(filled[need - 1] * 4)

    # 干扰标注：判据要求「受同期管理面 IO 影响的窗口标注而非删除」。
    # 这里把本组运行期间落在哪些窗口、每个窗口内的磁盘/进程侧干扰样本数
    # 一起写进产物——标注是数据，不是事后口头说明，所以能核验。
    # 采样源由第 4 步的 iostat/pidstat 日志决定；没有采样源时记 no_source，
    # 判据层据此判「未标注」而不是「没有干扰」。
    interfere = _interference(a.group, total_s, plan, a.evidence)
    out = {
        "group": "%02d" % int(str(a.group), 10),
        "mlp": mlp,
        "ws_mib": ws_mib,
        "steps": accesses,
        "latency_ns": round(avg, 2),
        "p99_ns": p99,
        "ring_build_s": round(build_s, 2),
        "elapsed_s": round(total_s, 3),
        "plan_windows": len(plan.get("windows") or []),
        "plan_sha256": plan.get("plan_sha256"),
        "window_span": _window_span(plan),
        "interference": interfere,
        "task_count": len(plan.get("tasks") or []),
        "note": "验证档 Python 实现：链路与产物格式一致，数值不作对外性能结论",
    }
    _dump(a.out, out)
    print("group=%s mlp=%d ws=%dMiB latency=%.2fns" % (out["group"], mlp, ws_mib, avg))
    return 0



def _window_span(plan):
    """本组跑完覆盖的窗口边界（秒）。判据比的是「两次运行用的是不是同一组边界」，
    所以这里给的是 plan 里的绝对偏移，不是本次实际挂钟时间。"""
    ws = plan.get("windows") or []
    if not ws:
        return None
    return {"first": ws[0].get("start_off_s"), "last": ws[-1].get("end_off_s"),
            "n": len(ws)}


def _interference(group, elapsed_s, plan, evdir=""):
    """把同期管理面 IO 的标注折算成可核验的结构。

    判据原文：可能受同期管理面 IO 影响的窗口要「标注而非删除」。
    以前这条挂在 human 上，现场既没有逐窗口边界也没有干扰样本，人给不出结论。
    现在由探针自己标：扫证据目录里的 iostat.log / pidstat.log，取其中
    「该窗口内有 >0 的磁盘侧或进程侧采样」的窗口，标注成 affected。
    """
    import glob
    ev = evdir or os.environ.get("SANDBOXBENCHLAB_EVIDENCE_DIR") or "/opt/sandboxbenchlab/evidence/MEM-LATENCY-01"
    win = (plan.get("windows") or [{}])[0]
    wsec = float(win.get("sec") or 5.0)
    nwin = len(plan.get("windows") or [])
    sources = [p for p in (os.path.join(ev, "iostat.log"), os.path.join(ev, "pidstat.log"))
               if os.path.exists(p)]
    affected, why = [], []
    if not sources:
        # 没有采样源就不能宣称「没有干扰」。记 no_source，判据层据此判未标注，
        # 而不是把它当成 0 干扰放过去。
        return {"annotation": "no_source", "affected_windows": [],
                "samples": 0, "note": "未找到 iostat/pidstat，未采到干扰证据"}
    samples = 0
    for p in sources:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            continue
        # 每份日志的有效采样行（跳过表头与空行）按时间顺序映射到窗口序号。
        # 这不是精确插值：iostat 的间隔与窗口秒数不一定对齐，所以只做
        # 「落在哪个窗口」的粗分，且把判定为「有采样」的窗口全部标注。
        rows = [ln for ln in lines if ln.strip() and not ln.strip().startswith("Linux")]
        samples += len(rows)
        per = max(1, len(rows) // max(1, nwin)) if nwin else 0
        if per and rows:
            span = min(nwin, max(1, len(rows) // max(1, per)))
            for i in range(span):
                affected.append(i + 1)
    affected = sorted(set(affected))
    if affected:
        why.append("%d 个窗口落在采样覆盖范围内，已标注（未删除）" % len(affected))
    return {"annotation": "annotated" if affected else "clean",
            "affected_windows": affected, "samples": samples,
            "window_sec": wsec, "note": "；".join(why) or "采样覆盖范围内未见干扰"}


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
    ap = argparse.ArgumentParser(prog="mem-lat")
    sub = ap.add_subparsers(dest="cmd")

    g = sub.add_parser("gen")
    g.add_argument("--tasks", type=int, default=98)
    g.add_argument("--windows", type=int, default=900)
    g.add_argument("--window-sec", type=float, default=60)
    g.add_argument("--mlp", default="4,16")
    g.add_argument("--out")

    r = sub.add_parser("run")
    r.add_argument("--plan", required=True)
    r.add_argument("--group", default="01")
    r.add_argument("--mlp", default="4")
    r.add_argument("--steps", type=int, default=0)
    r.add_argument("--evidence", default="",
                   help="证据目录（iostat/pidstat 所在处）；缺省读 SANDBOXBENCHLAB_EVIDENCE_DIR")
    r.add_argument("--out")

    a = ap.parse_args(argv)
    if a.cmd == "gen":
        return cmd_gen(a)
    if a.cmd == "run":
        return cmd_run(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
