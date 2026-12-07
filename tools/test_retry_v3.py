#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_retry_v3.py — 补测清单的归类自测。

补测清单只做一件事：把「这轮没成」的项按原因分门别类列出来。要验的是分得对：
PASS 不该进来，N/A 不该进来（本机补不出来），而 NOT_RUN / BLOCKED / LIMITED / FAIL
各自留在自己的格子里——原因不同，处理方式也不同。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "platform"))

import engine as E  # noqa: E402

OK, BAD = [], []


def check(name, cond, detail=""):
    (OK if cond else BAD).append(name)
    print(("  ok  " if cond else "  FAIL") + " " + name +
          (("  「%s」" % detail) if detail and not cond else ""))


class Fake(object):
    """只提供 retry_ids 依赖的两个东西：get_run。"""

    def __init__(self, run):
        self._run = run

    def get_run(self, rid, brief=False):
        return self._run

    retry_ids = E.Engine.retry_ids


def make(cases):
    return Fake({"id": "r1", "state": "done", "cases": cases})


def main():
    run = make([
        {"case_id": "SYS-HW-AUDIT-01", "name": "硬件审查", "verdict": "PASS", "reason": ""},
        {"case_id": "CPU-RUNTIME-01", "name": "语言运行时", "verdict": "FAIL", "reason": "触 75°C"},
        {"case_id": "SBX-RUNTIME-01", "name": "沙箱运行时", "verdict": "FAIL", "reason": "快照超 30s"},
        {"case_id": "REL-SOAK-01", "name": "稳定性", "verdict": "LIMITED", "reason": "待确认 1 项"},
        {"case_id": "DB-OLTP-01", "name": "PG 事务", "verdict": "NOT_RUN", "reason": "等人工"},
        {"case_id": "NET-RDMA-01", "name": "RDMA", "verdict": "BLOCKED", "reason": "无对端"},
        {"case_id": "VEC-GPU-01", "name": "GPU 带宽", "verdict": "NA", "reason": "无 GPU"},
    ])
    d = run.retry_ids("r1")

    print("[1] 分格")
    check("FAIL 两项", d["counts"]["FAIL"] == 2, str(d["counts"]))
    check("LIMITED 一项", d["counts"]["LIMITED"] == 1)
    check("NOT_RUN 一项", d["counts"]["NOT_RUN"] == 1)
    check("BLOCKED 一项", d["counts"]["BLOCKED"] == 1)

    print("[2] 谁进来、谁不进来")
    check("PASS 不进清单", "SYS-HW-AUDIT-01" not in d["ids"], str(d["ids"]))
    check("N/A 不进清单（本机补不出来）", "VEC-GPU-01" not in d["ids"], str(d["ids"]))
    check("其余六项都在", sorted(d["ids"]) == sorted(
        ["CPU-RUNTIME-01", "SBX-RUNTIME-01", "REL-SOAK-01", "DB-OLTP-01", "NET-RDMA-01"]), str(d["ids"]))
    check("合计等于清单长度", d["total"] == len(d["ids"]))

    print("[3] 顺序：先失败、再受限、再未跑、最后阻断")
    check("FAIL 排在最前", d["ids"][:2] == ["CPU-RUNTIME-01", "SBX-RUNTIME-01"], str(d["ids"]))
    check("BLOCKED 排在最后", d["ids"][-1] == "NET-RDMA-01", str(d["ids"]))

    print("[4] 说明与原因")
    check("写明须新建 Run", "新建 Run" in d["note"])
    check("每格都有处理方式", all(d["why"].get(k) for k in
                                ("FAIL", "LIMITED", "NOT_RUN", "BLOCKED")))
    check("项里带原因", d["buckets"]["FAIL"][0]["reason"] == "触 75°C")

    print("[5] 边界")
    check("全部 PASS 时清单为空", make([
        {"case_id": "SYS-HW-AUDIT-01", "verdict": "PASS"}]).retry_ids("r1")["ids"] == [])
    check("没有用例时也不报错", make([]).retry_ids("r1")["total"] == 0)
    check("run 不存在返回 None", Fake(None).retry_ids("nope") is None)
    check("未判定的用例不算进来", make([
        {"case_id": "CPU-BASE-01", "verdict": ""}]).retry_ids("r1")["ids"] == [])

    print("\n通过 %d 项，失败 %d 项" % (len(OK), len(BAD)))
    if BAD:
        print("失败：" + "；".join(BAD))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
