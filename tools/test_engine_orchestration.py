#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_engine_orchestration.py — 编排层端到端自测（暂停 → 确认 → 续跑 → 收尾）。

验的是 S4 的三条主线，不是「函数能返回」：
  1. 跑到人工步骤就停，状态是 paused，不是 running 也不是 aborted；
  2. 确认后从断点接上，已跑过的步骤不重复执行，环境准备不重做；
  3. 门禁级人工确认只重判、不重跑命令，确认完判定从 LIMITED 变 PASS。

环境探测用真实实现（0.5 秒），门禁 20 项用桩替换——那 20 项依赖宿主，
和编排逻辑无关；把它跑进来只会让这份测试变成「这台机器体检过不过」。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

import engine as E  # noqa: E402
import probe  # noqa: E402

PASS = FAIL = 0
BAD = []


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [OK] %-50s %s" % (name, extra))
    else:
        FAIL += 1
        BAD.append("%s %s" % (name, extra))
        print("  [XX] %-50s %s" % (name, extra))


def stub_probe(settings=None):
    """环境探测的桩：只保留编排需要的形状，不真的去探测宿主。

    真实 probe.collect 要逐个试 25 个外部工具、每个最多等 8 秒，本机实测
    20 秒上下。编排测试的等待窗口只有 40 秒，碰上慢机器就会在 gating 阶段
    超时——报出来是「该轮不在等待人工确认（当前状态 gating）」，看起来像竞态，
    其实是这段探测把等待窗口吃掉了。编排逻辑与宿主装没装 fio 无关，
    所以这里换成固定值，测试就不再随机器快慢飘。
    """
    return {
        "arch": "x86_64", "kernel": "test", "os": "test", "python": "3",
        "hostname": "test-host", "vendor": "test", "product": "test",
        "cpu_model": "test", "cpus": 8, "cpus_logical": 8, "cpus_physical": 4,
        "cpus_smt": 2, "cpus_quota": 0, "mem_total_gib": 16.0,
        "mem_avail_gib": 8.0, "swap_total_gib": 0.0, "numa_nodes": 1,
        "cgroup": {"v2": False, "controllers": []}, "runtime": None, "thermal": [], "kvm": False, "ecc": True,
        "cpufreq": False, "netem": False, "dm_error": True, "overlay": True,
        "disks": {}, "tools": {}, "versions": {},
        "capabilities": {k: True for k in probe.TOOLS},
        "assets": {}, "env_class": "target", "sim": False,
    }


def stub_gates(env, outdir, settings, profile, tier=None):
    os.makedirs(outdir, exist_ok=True)
    return {"items": [], "pass": 0, "warn": 0, "fail": 0, "na": 0, "blocking": 0,
            "profile": profile, "tier": (tier or {}).get("tier"),
            "tier_name": (tier or {}).get("tier_name"),
            "strict": (tier or {}).get("strict"), "downgraded": False}


def mini_catalog():
    return {
        "schema": "sandboxbenchlab.case-catalog/v3",
        "groups": [{"id": "HW", "name": "自测组"}],
        "axes": {},
        "count": 2,
        "cases": [
            {"id": "T01", "group": "HW", "order": 1, "priority": "P0", "name": "带人工步骤的用例",
             "driver": "steps",
             "judge": {"layers": [{"id": "exec"}], "checks": []},
             "run": {"env": "true", "depends": "无", "privilege": "root",
                     "items": [{"no": "1", "act": "人工确认现场", "cmd": "true", "chk": "",
                                "human": True, "halt": False},
                               {"no": "2", "act": "继续执行", "cmd": "true", "chk": "",
                                "human": False, "halt": False}]}},
            {"id": "T02", "group": "HW", "order": 2, "priority": "P0", "name": "带门禁确认的用例",
             "driver": "steps",
             "judge": {"layers": [{"id": "exec"}],
                       "checks": [{"id": "g1", "k": "ok", "op": "eq", "v": True,
                                   "layer": "exec", "mode": "human", "msg": "许可未确认"}]},
             "run": {"env": "", "depends": "T01", "privilege": "root",
                     "items": [{"no": "1", "act": "跑一条命令", "cmd": "true", "chk": "",
                                "human": False, "halt": False}]}},
        ],
    }


def wait_state(e, rid, want, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        row = e.db.execute("SELECT state FROM run WHERE id=?", (rid,)).fetchone()
        st = row["state"] if row else None
        if st in want:
            return st
        time.sleep(0.15)
    row = e.db.execute("SELECT state FROM run WHERE id=?", (rid,)).fetchone()
    return row["state"] if row else None


def main():
    tmp = tempfile.mkdtemp(prefix="sandboxbenchlab-orch-")
    E.gate.run_gates = stub_gates          # 门禁 20 项与编排无关
    _real_probe = E.probe.collect
    E.probe.collect = stub_probe           # 25 次外部工具探测与编排无关
    e = E.Engine(tmp, mini_catalog())
    try:
        pv = e.plan_preview(["T01", "T02"], env={"capabilities": {}})
        check("预览报出人工点 1 处", pv["summary"]["human_steps"] == 1,
              str(pv["summary"]["human_steps"]))
        check("预览步数 3", pv["summary"]["steps"] == 3, str(pv["summary"]["steps"]))

        plan = e.create_plan("编排自测", ["T01", "T02"])
        check("建计划带出人工确认提醒",
              any("人工确认" in w for w in plan["warnings"]), str(plan["warnings"]))
        run = e.create_run(plan["id"])
        rid = run["id"]

        st = wait_state(e, rid, ("paused", "done", "aborted"))
        check("停在人工步骤", st == "paused", "state=%s" % st)
        full = e.get_run(rid)
        pend = full.get("pending") or {}
        check("暂停类型是步骤", pend.get("kind") == "step", str(pend.get("kind")))
        check("暂停在第 1 步", (pend.get("step") or {}).get("no") == "1", str(pend.get("step")))
        check("暂停用例是 T01", pend.get("case_id") == "T01", str(pend.get("case_id")))
        check("证据目录已建出来", os.path.isdir(full.get("dir") or ""), full.get("dir_name"))
        prog = os.path.join(full["dir"], "20-run", "T01", ".progress.json")
        check("断点进度已落盘", os.path.exists(prog))

        # 缺少结论不许续跑
        try:
            e.resume_run(rid, {})
            check("无结论续跑被拒绝", False, "居然接受了")
        except ValueError as exc:
            check("无结论续跑被拒绝", "缺少第 1 步" in str(exc), str(exc))

        e.resume_run(rid, {"1": True}, note="现场已确认")
        st = wait_state(e, rid, ("paused", "done", "aborted"))
        check("确认后继续并再次暂停（T02 门禁）", st == "paused", "state=%s" % st)
        full = e.get_run(rid)
        pend = full.get("pending") or {}
        check("暂停类型是门禁", pend.get("kind") == "gate", str(pend.get("kind")))
        check("门禁条目是 g1",
              [x.get("id") for x in pend.get("human") or []] == ["g1"], str(pend.get("human")))
        t01 = [c for c in full["cases"] if c["case_id"] == "T01"][0]
        check("T01 已判 PASS", t01["verdict"] == "PASS", t01["verdict"])
        t02 = [c for c in full["cases"] if c["case_id"] == "T02"][0]
        check("T02 确认前是 LIMITED", t02["verdict"] == "LIMITED", t02["verdict"])

        e.resume_run(rid, {"g1": True}, note="许可已核对")
        st = wait_state(e, rid, ("done", "aborted"))
        check("确认后本轮收尾", st == "done", "state=%s" % st)

        full = e.get_run(rid)
        verdicts = dict((c["case_id"], c["verdict"]) for c in full["cases"])
        check("T02 重判为 PASS", verdicts.get("T02") == "PASS", str(verdicts))
        check("T01 未被重跑覆盖成别的结论", verdicts.get("T01") == "PASS", str(verdicts))
        check("收尾后不再挂 pending", not full.get("pending"), str(full.get("pending")))
        kinds = [x["kind"] for x in full["ledger"]]
        check("台账记了两次暂停", kinds.count("pause") == 2, str(kinds))
        prog1 = json.load(open(os.path.join(full["dir"], "20-run", "T01", ".progress.json"),
                               encoding="utf-8"))
        check("T01 进度里记下人工确认", (prog1.get("confirm") or {}).get("1") is True,
              str(prog1.get("confirm")))

        # 备注落在 ledger 之外的 resume 里，本轮结束后 resume 被清空，
        # 所以从 DB 的 ledger + 各用例进度文件核对执行痕迹
        meta = os.path.join(full["dir"], "20-run", "T02", "metrics.json")
        check("T02 判定已写回 metrics.json",
              json.load(open(meta, encoding="utf-8"))["verdict"]["verdict"] == "PASS")
        steps_html = os.path.join(full["dir"], "90-report", "report.html")
        check("收尾生成了报告", os.path.exists(steps_html))

        # 已结束的轮次再续跑要被拒绝
        try:
            e.resume_run(rid, {"g1": True})
            check("结束后续跑被拒绝", False, "居然接受了")
        except ValueError as exc:
            check("结束后续跑被拒绝", "不在等待人工确认" in str(exc), str(exc))

        # 基线根必须是证据根（evidence/），不能是本次 run 目录（evidence/r-xxx）。
        # 传成 run 目录后 baseline_v3.load 在其下找 baseline/<cid>.json 永远找不到，
        # MEM-BANDWIDTH-01「源码哈希与开测登记值比对」就会一直停在 PENDING 未登记。
        import executor_v3 as EXV3
        seen = {}
        _real = EXV3.run_case

        def _spy(case, ctx):
            seen["baseline_root"] = ctx.get("baseline_root")
            return _real(case, ctx)

        EXV3.run_case = _spy
        try:
            run2 = e.create_run(plan["id"])
            rid2 = run2["id"]
            wait_state(e, rid2, ("paused",))
        finally:
            EXV3.run_case = _real
        check("基线根传给证据根而非 run 目录",
              os.path.abspath(seen.get("baseline_root") or "") == os.path.join(tmp, "evidence"),
              str(seen.get("baseline_root")))
        # 暂停时停止：本轮作废，不留 pending（run2 已在上面建好并停在暂停）
        ok = e.stop(rid2)
        check("暂停时停止返回成功", ok is True)
        st = wait_state(e, rid2, ("aborted", "done"))
        check("暂停时停止 → aborted", st == "aborted", "state=%s" % st)
        check("停止后不挂 pending", not (e.get_run(rid2, brief=True).get("pending")))
    finally:
        E.probe.collect = _real_probe
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n编排自测：%d 通过 / %d 失败" % (PASS, FAIL))
    for b in BAD:
        print("  ✗", b)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
