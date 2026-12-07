#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_report_v3.py — v3 单轮报告的渲染自测。

用真实 catalog 与真实判定引擎造一份 run，检查报告里该出现的东西都出现了：
六状态计数、结论边界、逐条判据、指标表、图表、缺口台账。
同时检查不该出现的东西：未替换的模板占位符、深色底、以及「没数就画 0 柱」。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "platform"))

import judge_v3  # noqa: E402
import report_v3  # noqa: E402

CAT = json.load(open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8"))
AX = CAT.get("axes") or {}
OK, BAD = [], []


def check(name, cond, detail=""):
    (OK if cond else BAD).append(name)
    print(("  ok  " if cond else "  FAIL") + " " + name +
          (("  「%s」" % detail) if detail and not cond else ""))


class FakeEngine(object):
    def __init__(self, run):
        self.catalog = CAT
        self.cases = {c["id"]: c for c in CAT["cases"]}
        self._run = run

    def get_run(self, rid, brief=False):
        return self._run


# 每例的执行记录：故意覆盖 PASS / FAIL / LIMITED / NOT_RUN 四种结局
RECS = {
    "SYS-HW-AUDIT-01": {"exec_ok": True, "metrics": {"machine_id_match": True, "boot_id_match": True},
             "verified": {"identity": True},
             "human_confirmed": {"complete": True, "nochange": True}},
    "CPU-RUNTIME-01": {"exec_ok": True, "metrics": {"precheck_pass": 3100, "temp_peak_c": 78.2},
             "primary_metric": "throughput",
             "rounds": [{"metrics": {"throughput": 100}}, {"metrics": {"throughput": 101}}]},
    "SBX-RUNTIME-01": {"exec_ok": True, "metrics": {"snapshot_diag_s": 41.0, "pooled_p99_lt_fresh": True},
             "verified": {"func": False},
             "verify_detail": {"func": {"ok": False,
                                        "detail": "六项 boolean 未逐项判定，缺：配额"}}},
    "DB-OLTP-01": {"exec_ok": True, "metrics": {"arrival_rate_pct": 92.4},
             "verified": {"gate": True}},
    "VEC-SEARCH-01": {"exec_ok": True, "metrics": {"recall_at10_pct": 98.1, "recall_at50_pct": 97.4},
             "verified": {"metric": True}},
    "REL-SOAK-01": {"exec_ok": True, "metrics": {"common_duration_s": 90000, "temp_peak_c": 71.0},
             "verified": {"health": True, "verify": True}},
}


def build_fixture(tmp):
    cases, ledger = [], []
    for seq, (cid, rec) in enumerate(RECS.items()):
        det = judge_v3.evaluate({c["id"]: c for c in CAT["cases"]}[cid], rec, AX)
        verdict = {"verdict": det["state"], "conclusive": det["conclusive"],
                   "reason": "；".join(det.get("reasons") or []),
                   "checks": det["checks"], "failed": det.get("failed"),
                   "pending": det.get("pending")}
        cdir = os.path.join(tmp, "20-run", cid)
        os.makedirs(os.path.join(cdir, "s1"), exist_ok=True)
        with open(os.path.join(cdir, "metrics.json"), "w", encoding="utf-8") as f:
            json.dump({"metrics": rec.get("metrics"), "verdict": verdict,
                       "verified": rec.get("verified") or {},
                       "human_confirmed": rec.get("human_confirmed") or {},
                       "exec_ok": True, "parse_note": rec.get("parse_note") or ""}, f,
                      ensure_ascii=False)
        with open(os.path.join(cdir, "s1", "cmd.txt"), "w", encoding="utf-8") as f:
            f.write("echo fixture\n")
        with open(os.path.join(cdir, "s1", "stdout"), "w", encoding="utf-8") as f:
            f.write("events per second: 12345.6\n")
        cases.append({"case_id": cid, "name": cid, "group": "", "state": "done",
                      "verdict": det["state"], "reason": verdict["reason"],
                      "readiness": "ready", "metrics": rec.get("metrics") or {},
                      "layers": det.get("layers") or {}, "seconds": 1.0, "seq": seq})
        ledger.append({"ts": "2026-12-01 10:00:00", "kind": "case", "case_id": cid,
                       "detail": "测试夹具"})
    counts = {}
    for c in cases:
        counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1
    run = {
        "id": "r-fixture", "plan_id": "p-fixture", "state": "done",
        "profile": "full", "started_at": "2026-12-01 09:00:00",
        "finished_at": "2026-12-01 11:00:00", "dir": tmp,
        "summary": {"counts": counts},
        "env": {"arch": "aarch64", "os": "Ubuntu 24.04", "kernel": "6.8.0",
                "cpu_model": "目标机 176C352T", "cpus_physical": 176,
                "cpus_logical": 352, "numa_nodes": 2,
                "mem_total_gib": 1024, "swap_total_gib": 0,
                "env_class": "target", "device": {"name": "目标样机"},
                "dut": {"label": "目标样机 #1"}},
        "cases": cases, "gate": {"summary": {}, "items": []}, "ledger": ledger,
    }
    return run


def main():
    tmp = tempfile.mkdtemp(prefix="rep3-")
    run = build_fixture(tmp)
    eng = FakeEngine(run)
    html = report_v3.build(eng, "r-fixture", tmp)

    print("[1] 骨架与占位符")
    check("生成了非空 HTML", len(html) > 20000, str(len(html)))
    import re
    left = re.findall(r"%\([a-z_]+\)s", html)
    check("模板占位符全部替换", not left, str(left))
    check("标题正确", "目标机 CPU 整机测试报告" in html)
    check("六状态都出现在顶部", all((">%s<" % s) in html for s in
                                    ("PASS", "LIMITED", "FAIL", "BLOCKED", "NOT_RUN", "N/A")))

    print("[2] 结论边界")
    check("统计了可出结论项", "可以出结论" in html)
    # 本夹具里只有 SBX-RUNTIME-01 真的失败（质量层 boolean 缺项）。DB-OLTP-01 到达率 92.4%
    # 与 VEC-SEARCH-01 召回 98.1/97.4 都是「只记录」的读数，按现行口径不进 FAIL——
    # 这正是这次要固化的行为：性能读数低不等于这一项没通过。
    check("把 PASS/FAIL 分开数", "PASS 4 / FAIL 1" in html)
    check("列了不成立的项", "不成立" in html or "暂不给结论" in html)
    check("性能读数不进 PASS/FAIL 统计", "PASS 5" not in html and "FAIL 2" not in html)
    check("保护性停止有专门段落", "保护性停止" in html)
    check("未结论门禁有段落", "存在未结论门禁的用例" in html)
    check("暂不给结论不等于通过", "不等于通过" in html)

    print("[3] 分组与逐项表")
    # 分组 ID 就是编号第一段，与本夹具里出现的用例一一对应
    for gid in ("CPU", "SBX", "DB", "VEC", "REL"):
        check("%s 组出现" % gid, (">%s</span>" % gid) in html)
    check("未跑的组不出现空表", ">MEM</span>" not in html)
    check("逐项表头完整", "关键指标" in html and "判据</th>" in html)

    print("[4] 判据明细")
    check("CPU-RUNTIME-01 温度判据显示实测值", "78.2" in html)
    check("CPU-RUNTIME-01 标出停止点", "停止点" in html)
    check("SBX-RUNTIME-01 核验原因带出来", "配额" in html)
    check("人工门禁未确认显示待确认", "待人工确认" in html or "PENDING" in html)

    print("[5] 指标与图")
    check("CPU-RUNTIME-01 指标表两行", html.count("带内温度峰值") >= 2)
    # 直接验渲染函数：给一个只有一半字段的 metrics，缺的键必须写「未取到」
    half = report_v3._metric_table("CPU-RUNTIME-01", {"temp_peak_c": 70.0})
    check("缺数的键写未取到", "未取到" in half, half[:200])
    check("缺数的键不写 0", "<span class=kpi>0</span>" not in half)
    check("SBX-RUNTIME-01 布尔指标写成立", "成立" in html)
    check("指标区用达成条而不是柱图", "达成（实测 ÷ 门槛）" in html and "<svg" not in html)
    check("下行指标算倍数：75 ÷ 78.2", "0.96×" in html, "温度 78.2 对 75 应得 0.96×")
# REL-SOAK-01 的「达成条」不按 86400 直接除：验证档声明的时长是 300 秒，
    # 按 86400 除会得到 0.35% 这种看起来像没跑的条。门槛落在「本档时长达成率」
    # 这一行（分母取 duration.txt 声明的时长），所以这里验的是它有门槛、
    # 而不是一个假的绝对倍数值。
    check("超长时段：绝对时长只记录、门槛落在本档达成率",
          "本档时长达成率" in html and "duration_achieve_pct" in html)
    # 召回/到达率这类已改标「只记录」的读数不该再画成达成条：
    # 画一条「0.97×」会给读者「离达标还差 3%」的印象，而那已经不是判据了。
    check("只记录的读数不画达成条", "无门槛" in html)
    check("覆盖率说明写清其余项", "不折算成统一分数" in html)

    print("[6] 缺口台账与环境")
    check("FAIL 台账列出 DB-OLTP-01", "DB-OLTP-01" in html)
    check("动作台账有行", "测试夹具" in html)
    check("环境表有被测对象", "目标样机 #1" in html)
    check("口径声明提到保护性停止", "记 LIMITED，不记 FAIL" in html)

    print("[7] 不出现的东西")
    dark = [x for x in ("#111820", "#0f1720", "#1a2330", "background:#000", "background:#111")
            if x in html]
    check("没有深色背景", not dark, str(dark))
    check("单轮报告不画来源对比柱图", "<svg" not in html)

    # 空数据场景：一条都没有时，不能崩，也不能编图
    print("[8] 无量化指标时不编图")
    tmp2 = tempfile.mkdtemp(prefix="rep3b-")
    run2 = build_fixture(tmp2)
    for c in run2["cases"]:
        c["metrics"] = {}
        p = os.path.join(tmp2, "20-run", c["case_id"], "metrics.json")
        d = json.load(open(p, encoding="utf-8"))
        d["metrics"] = {}
        json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False)
    html2 = report_v3.build(FakeEngine(run2), "r-fixture", tmp2)
    check("空数据也能出报告", len(html2) > 10000)
    # 没有数时表还在，但每一行都必须写「未取到」——把行藏起来才是撒谎
    check("空数据时每行都写未取到", html2.count("未取到") >= 9, str(html2.count("未取到")))
    check("空数据写明取到 0 项", "本次取到 0 项" in html2)

    print("\n通过 %d 项，失败 %d 项" % (len(OK), len(BAD)))
    if BAD:
        print("失败：" + "；".join(BAD))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
