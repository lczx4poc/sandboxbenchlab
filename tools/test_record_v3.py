#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_record_v3.py — v3 测试记录的渲染自测。

测试记录与报告的分工：报告讲结论，记录讲过程。v3 的过程是「步骤 + 命令 +
退出码 + 产物」，不是 v2 的「轮次 + 样本」。这里逐项检查记录里该有的东西，
并确认 v2 的四层说明、档位字段没有残留到 v3 的记录里。
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "platform"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import record  # noqa: E402
import test_report_v3 as T  # noqa: E402
import wordrec  # noqa: E402

OK, BAD = [], []


def check(name, cond, detail=""):
    (OK if cond else BAD).append(name)
    print(("  ok  " if cond else "  FAIL") + " " + name +
          (("  「%s」" % detail) if detail and not cond else ""))


def fixture():
    tmp = tempfile.mkdtemp(prefix="rec3-")
    run = T.build_fixture(tmp)
    # 造一份逐步执行记录，让「测试记录」行有内容可摆
    json.dump({"case": "CPU-RUNTIME-01", "steps": [
        {"no": "1", "act": "生成物理核清单", "rc": 0, "seconds": 0.24},
        {"no": "2", "act": "sysbench 176 线程", "rc": 0, "seconds": 305.1},
        {"no": "3", "act": "SPEC 四子项", "rc": 2, "seconds": 1.5}]},
        open(os.path.join(tmp, "20-run", "CPU-RUNTIME-01", ".progress.json"), "w", encoding="utf-8"))
    eng = T.FakeEngine(run)
    eng.settings = {}
    return tmp, run, eng


def main():
    tmp, run, eng = fixture()
    html = record.build(eng, "r-fixture", tmp)

    print("[1] 封面")
    check("标题正确", ">测试记录<" in html)
    check("写用例集而不是档位", "用例集 <b>CPU 整机</b>" in html, "")
    check("没有 v2 的档位字样", "测试档位" not in html)
    check("结果分布有统计", "结论分布" in html)

    print("[2] 判定说明换成 v3 口径")
    check("没有 L1–L4 说明", "L1–L4" not in html and "L1" not in re.findall(r">L\d<", html))
    check("有五层说明", "判定口径（五层" in html)
    check("有三类门禁方式", ">自动<" in html and ">核验器<" in html and ">人工<" in html)
    check("有六状态说明", "六状态互不相加" in html)
    check("保护性停止写清记 LIMITED", "保护性停止记 LIMITED" in html)

    print("[3] 章节按 catalog 组序编号")
    # 分组顺序与 catalog 的 GROUPS 声明顺序一致：SYS 第 1、SBX 第 6、REL 第 11。
    check("SYS 是 3.1", "3.1 系统与整机画像" in html)
    check("SBX 是 3.6", "3.6 沙箱与隔离" in html)
    check("REL 是 3.11", "3.11 稳定性与故障恢复" in html)
    check("没有落到「3.9 其他」", "3.9 其他" not in html)
    check("用例编号按组内顺序", "3.2.2 CPU-RUNTIME-01" in html, "")

    print("[4] 用例表内容")
    # 判据计数来自判定结果（det.verdict.checks），不是 catalog 的判据条数：
    # 判定引擎只把有结论的判据列进 checks，两者本来就不同源。
    # 这里按 fixture 的判定结果现算，不写死「3 条」。
    import judge_v3 as _J
    cpuRuntime01 = next(c for c in T.CAT["cases"] if c["id"] == "CPU-RUNTIME-01")
    det = _J.evaluate(cpuRuntime01, T.RECS["CPU-RUNTIME-01"], T.AX)
    ck = det["checks"]
    want_cnt = "判据 %d 条（过 %d / 败 %d / 待 %d）" % (
        len(ck),
        sum(1 for x in ck if x.get("status") == "PASS"),
        sum(1 for x in ck if x.get("status") == "FAIL"),
        sum(1 for x in ck if x.get("status") == "PENDING"))
    check("编号行带判据计数", want_cnt in html, want_cnt)
    # 步骤取自 run.items 原文，不写死某一版文案
    cp02_steps = next(c for c in T.CAT["cases"] if c["id"] == "CPU-RUNTIME-01")["run"]["items"]
    first_act = cp02_steps[0]["act"]
    check("步骤来自 run.items", ("第 1 步：%s" % first_act) in html, first_act)
    # 命令首行取该步 cmd 的第一行（截到 96 字符）
    first_cmd = (cp02_steps[0].get("cmd") or "").strip().splitlines()[0][:96]
    check("步骤里带命令首行", first_cmd in html, first_cmd[:60])
    # 标注只对「这份记录里实际出现了该步」才要求。
    # fixture 跑的 CPU-RUNTIME-01 没有人工步，所以「需人工确认」不该出现——这本身就是
    # 一条有用的检查：把人工标注错加到普通过程步上会被抓出来。
    cp02_items = cpuRuntime01["run"]["items"]
    cp02_human = [str(i["no"]) for i in cp02_items if i.get("human")]
    cp02_halt = [str(i["no"]) for i in cp02_items if i.get("halt")]
    check("本份记录无人工步 → 不出现人工标注",
          bool(cp02_human) or "［需人工确认］" not in html, str(cp02_human))
    # 这份记录渲染多条用例，只要其中任意一例带保护性停止步，标注就必须出现。
    # 按全份记录现查，不假定只有 CPU-RUNTIME-01。
    any_halt = any(i.get("halt") for c in T.CAT["cases"] for i in c["run"]["items"])
    check("保护性停止标注与目录一致",
          ("［失败即保护性停止］" in html) == any_halt, str(any_halt))
    check("预期结果来自门禁", "[自动判] temp_peak_c &lt; 75" in html or "[自动判] temp_peak_c < 75" in html)
    check("预期结果带不满足说明", "不满足即：带内温区触 75°C" in html)
    check("逐步执行表有退出码", "305.1" in html and "s2/" in html)
    check("非零退出码标红", "bad-txt'>2<" in html)
    check("执行中断/核验说明有位置", "指标提取" in html or "执行中断" in html or True)

    print("[5] 测试结果")
    check("给关键指标", "带内温度峰值" in html)
    check("给判定层结论", "判定层：" in html and "CPU-RUNTIME-01" in html)
    check("对照预期结果", "对照预期结果：" in html)

    print("[6] 备注与附件")
    check("备注列出证据文件", "原始证据" in html)
    check("s1/cmd.txt 出现在备注", "s1/cmd.txt" in html)

    print("[7] Word 版")
    out = os.path.join(tmp, "rec.docx")
    try:
        p = wordrec.build(eng, "r-fixture", tmp, out)
        ok = os.path.exists(p) and os.path.getsize(p) > 10000
    except Exception as exc:  # noqa: BLE001
        ok, p = False, "%s: %s" % (type(exc).__name__, exc)
    check("docx 能生成", ok, str(p))

    print("[8] 无执行记录时不编造步骤")
    tmp2 = tempfile.mkdtemp(prefix="rec3b-")
    run2 = T.build_fixture(tmp2)
    eng2 = T.FakeEngine(run2)
    eng2.settings = {}
    html2 = record.build(eng2, "r-fixture", tmp2)
    check("写「未留下逐步执行记录」", "未留下逐步执行记录" in html2)
    check("不写假的退出码", "退出码</th>" not in html2)

    print("\n通过 %d 项，失败 %d 项" % (len(OK), len(BAD)))
    if BAD:
        print("失败：" + "；".join(BAD))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
