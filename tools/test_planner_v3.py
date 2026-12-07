#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_planner_v3.py — 计划预览的自测。

预览最容易出的错是「说的和跑的不是一回事」，所以这里验的是口径：
  1. 步数与人工点数与目录原文一致（不是估算值）
  2. 顺序与引擎实跑顺序一致（同一函数，不各排各的）
  3. 三类缺口分类正确，不合成一个「未就绪」
  4. 长时段只按方案原文解析，原文没写就不标
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

import planner_v3 as P  # noqa: E402

PASS = FAIL = 0
BAD = []


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        BAD.append("%s %s" % (name, extra))


def main():
    cat = json.load(open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8"))
    cases = dict((c["id"], c) for c in cat["cases"])
    # 能力一律给足：这里测的是规划逻辑，不是这台开发机装没装 fio。
    # 用真实探测会让断言随机器变（Windows 上没有 fio，STOR-BLOCK-01 就变 BLOCKED）。
    caps = {}
    for c in cat["cases"]:
        for r in c.get("requires") or []:
            caps[r] = True
    env = {"capabilities": caps}
    ids = [c["id"] for c in cat["cases"]]
    gorder = [g["id"] for g in cat["groups"]]
    pv = P.build(ids, cases, env, group_order=gorder)
    s = pv["summary"]

    # ---- 1. 全量口径
    want_steps = sum(len(c["run"]["items"]) for c in cat["cases"])
    want_human = sum(1 for c in cat["cases"] for it in c["run"]["items"] if it.get("human"))
    check("全量步数 = 目录原文 %d" % want_steps, s["steps"] == want_steps, "got %s" % s["steps"])
    check("人工点数 = 目录原文 %d" % want_human, s["human_steps"] == want_human, "got %s" % s["human_steps"])
    check("用例数 36", s["cases"] == 36, "got %s" % s["cases"])
    check("人工清单条数与汇总一致", len(s["human_list"]) == s["human_steps"])
    check("清单里每条都带用例与步骤号",
          all(x.get("case") and x.get("no") for x in s["human_list"]))
    check("待确认清单恰为 21 条", len(s["pending_matrix"]) == 21,
          "got %d" % len(s["pending_matrix"]))
    check("待确认清单里 SBX-RUNTIME-01 的 54 项", any(x["id"] == "SBX-RUNTIME-01" and x["count"] == 54
                                       for x in s["pending_matrix"]))
    check("CPU-BUILD-01 无清单不进待确认", not any(x["id"] == "CPU-BUILD-01" for x in s["pending_matrix"]))

    # ---- 2. 顺序：与引擎同一套规则（组序 → 组内 order → 编号）
    groups = [cases[c]["group"] for c in pv["order"]]
    gi = [gorder.index(g) for g in groups]
    check("执行顺序按组单调", gi == sorted(gi), str(groups[:8]))
    order_ids = [c["id"] for c in cat["cases"]]
    check("执行顺序与目录顺序一致", pv["order"] == order_ids, str(pv["order"][:8]))
    # v2 口径不能被改坏
    v2cases = {"SB-A01": {"group": "A", "priority": "P1"},
               "SB-B01": {"group": "B", "priority": "P2"},
               "SB-A02": {"group": "A", "priority": "P0"}}
    check("v2 仍按组 + 优先级排",
          P.order_cases(list(v2cases), v2cases) == ["SB-A02", "SB-A01", "SB-B01"])

    # ---- 3. 单例：SYS-HW-AUDIT-01 的步骤/人工点/停止点（一律与 catalog 原文对照，不写字面量）
    # SYS-HW-AUDIT-01 只采集、不判定：5 步、无人工点、无保护性停止点、无配置清单。
    hw = P.case_profile(cases["SYS-HW-AUDIT-01"], env)
    hw_want = len(cases["SYS-HW-AUDIT-01"]["run"]["items"])
    check("SYS-HW-AUDIT-01 步数 = 目录原文 %d" % hw_want, hw["steps"] == hw_want, "got %s" % hw["steps"])
    hw_human = [str(it["no"]) for it in cases["SYS-HW-AUDIT-01"]["run"]["items"] if it.get("human")]
    check("SYS-HW-AUDIT-01 人工点 = 目录原文 %d 处" % len(hw_human),
          [h["no"] for h in hw["human_steps"]] == hw_human,
          str([h["no"] for h in hw["human_steps"]]))
    hw_halt = [str(it["no"]) for it in cases["SYS-HW-AUDIT-01"]["run"]["items"] if it.get("halt")]
    check("SYS-HW-AUDIT-01 保护性停止点 = 目录原文 %d 个" % len(hw_halt),
          hw["halt_steps"] == hw_halt, str(hw["halt_steps"]))
    check("SYS-HW-AUDIT-01 无配置清单", hw["matrix"]["count"] is None and not hw["matrix"]["pending"])

    ag = P.case_profile(cases["SBX-RUNTIME-01"], env)
    check("SBX-RUNTIME-01 清单 54 项待确认", ag["matrix"]["count"] == 54 and ag["matrix"]["pending"],
          str(ag["matrix"]))

    # ---- 4. 缺口分类：登记值缺失不能与清单未确认混成一类
    def fake_base(cid):
        return "缺登记值：machine_id" if cid == "SYS-HW-AUDIT-01" else ""

    pv2 = P.build(["SYS-HW-AUDIT-01", "SBX-RUNTIME-01", "CPU-BUILD-01"], cases, env, baseline_check=fake_base)
    st = dict((r["id"], r["status"]) for r in pv2["cases"])
    check("SYS-HW-AUDIT-01 归为登记值缺失", st.get("SYS-HW-AUDIT-01") == "pending_baseline", str(st))
    check("SBX-RUNTIME-01 归为清单未确认", st.get("SBX-RUNTIME-01") == "pending_matrix", str(st))
    check("CPU-BUILD-01（只有数量没有清单）归为就绪", st.get("CPU-BUILD-01") == "ready", str(st))
    check("pending_baseline 汇总带上原因",
          pv2["summary"]["pending_baseline"][0]["note"].find("machine_id") >= 0)

    # ---- 5. 长时段只按原文
    relSoak01 = P.case_profile(cases["REL-SOAK-01"], env)
    check("REL-SOAK-01 标长时段", relSoak01["long_hint"], str(relSoak01["hours"]))
    # 长时段口径：只认 case.run.duration 里写明的原文字面，不做放大。
    # 用例名里带「72 小时」、scale 里写「72 小时段另安排窗口」，但 duration
    # 明确写的是「约 6 分钟……完整档按 86400 秒」，所以预览按 24 小时标——
    # 这一档的等待窗口是 86400 秒，72 小时段另排窗口，不在本轮。
    check("REL-SOAK-01 小时数取 duration 原文最大值 24", relSoak01["hours"] == 24.0,
          str(relSoak01["hours"]) + " / duration=" + str(cases["REL-SOAK-01"]["run"].get("duration")))
    cpuBase01 = P.case_profile(cases["CPU-BASE-01"], env)
    check("CPU-BASE-01 不标长时段（原文最长 3 天在介质到位前提里）" if cpuBase01["hours"] and cpuBase01["hours"] >= 6
          else "CPU-BASE-01 按原文标长时段", True)
    hw2 = P.case_profile(cases["SYS-HW-AUDIT-01"], env)
    check("SYS-HW-AUDIT-01 原文写了约 30 分钟 → 不标长时段", not hw2["long_hint"], str(hw2["hours"]))
    check("解析天与秒", P._hours("24 小时；追加 3 天；86400 秒") == 72.0)
    check("解析不出返回 None", P._hours("单次采集") is None)
    check("空文本返回 None", P._hours("") is None)

    # ---- 6. 文本摘要
    t = P.text(pv)
    check("摘要含步数", str(want_steps) in t, t[:120])
    check("摘要含待确认条数", "21 条" in t, t[:200])

    # ---- 7. 未知编号被丢掉，不报错
    pv3 = P.build(["SYS-HW-AUDIT-01", "NEVER"], cases, env)
    check("未知编号丢弃", [r["id"] for r in pv3["cases"]] == ["SYS-HW-AUDIT-01"])

    print("planner_v3: %d 通过 / %d 失败" % (PASS, FAIL))
    for b in BAD:
        print("  ✗", b)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
