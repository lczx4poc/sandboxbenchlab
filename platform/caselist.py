#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""caselist.py — 「测试用例清单」的数据装配，Excel 与 Word 共用一份。

导出的是用例定义本身（做了什么、按什么判），不掺执行结果：
步骤取 casedoc 的逐步说明，预期取用例声明的判据阈值，末尾附判定口径。
两种格式都从这里取数，措辞不会分叉。

用例顺序固定按 catalog 的分组与组内顺序，编号与测试记录同一套（3.A.n），
筛掉一部分导出时编号也不变——否则拿"只导出的 12 条"和记录对不上号。
"""
from __future__ import annotations

import os

import casedoc
import record

# v3 的分组 ID 就是编号的第一段，顺序与 catalog 里 GROUPS 的声明顺序一致；
# v2 的 A–G 排在后面，导出历史记录时前 11 组不存在，会被 order 过滤掉，
# 顺序自然回到 A–G。
GROUPS_ORDER = ("SYS", "CPU", "MEM", "STOR", "NET", "SBX", "DB", "VEC", "HPC", "APP", "REL",
                "A", "B", "C", "D", "E", "F", "G")


def read_version(root):
    try:
        with open(os.path.join(root, "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or "-"
    except OSError:
        return "-"


def _judge(case):
    # v3 用例的判定是 judge.checks（门禁）+ judge.contract（报告契约），没有 judge.kind。
    # 直接丢给 casedoc 会被当成默认的 boolean，导出一片「真假判定」，是错的。
    j = case.get("judge") or {}
    if "checks" in j:
        n = len(j.get("checks") or [])
        nc = len(j.get("contract") or [])
        label = "门禁判定（%d 条）" % n
        if nc:
            label += " + 报告契约 %d 条" % nc
        return {"kind": "checks", "label": label,
                "rule": "五层判定：执行 / 数值 / 质量 / 重复性 / 生产容量；"
                        "状态六种 PASS / LIMITED / FAIL / BLOCKED / NOT_RUN / N/A"}
    try:
        return (casedoc.describe(case) or {}).get("judge") or {}
    except Exception:  # noqa: BLE001
        return {}


def _steps(case):
    # v3 的步骤在 run.items（no/act/cmd/chk），不是 params 里的脚本调用。
    # 先取它，取不到才回落到 v2 的提取逻辑，否则导出的是「执行脚本」这类兜底话。
    items = (case.get("run") or {}).get("items") or []
    if items:
        out = []
        for i, s in enumerate(items, 1):
            act = (s.get("act") or "").strip()
            if act:
                out.append("%s. %s" % (s.get("no") or i, act))
        if out:
            return out
    try:
        return [s for s in record._steps(case) if s]
    except Exception:  # noqa: BLE001
        return ["按用例定义执行"]


def _expect_lines(case):
    """预期结果：阈值正向表述，末尾补判定口径（与测试记录里的说法同源）。"""
    j = case.get("judge") or {}
    if "checks" in j:
        # v3 判据在 judge.checks + judge.contract，record._expect 读不到，
        # 会让导出写成「无量化判据」——那是假话（例如 SYS-HW-AUDIT-01 有 machine-id 一致性门禁）。
        n = len(j.get("checks") or [])
        nc = len(j.get("contract") or [])
        out = ["门禁 %d 条全部满足，报告契约 %d 条不得缺项" % (n, nc)]
        rule = _judge(case).get("rule")
        if rule:
            out.append("判定口径：%s" % rule)
        return out
    try:
        out = [s for s in record._expect(case, {}) if s]
    except Exception:  # noqa: BLE001
        out = []
    rule = _judge(case).get("rule")
    if rule and not any(x.startswith("判定口径") for x in out):
        out.append("判定口径：%s" % rule)
    return out or ["无量化判据，按执行是否成功判定"]


def build(cases, ids=None, meta=None):
    """装配成 {meta..., groups:[{id,name,desc,cases:[...]}]}。

    cases：catalog_with_state() 的用例列表（已按本机档位适配后的参数）
    ids：None = 全部；给定时只保留这些编号，顺序仍按 catalog
    """
    meta = dict(meta or {})
    want = set(ids) if ids else None
    gseq = {g: i + 1 for i, g in enumerate(GROUPS_ORDER)}

    picked = []
    counter = {}
    for c in cases:
        cid = c.get("id")
        g = c.get("group") or "?"
        counter[g] = counter.get(g, 0) + 1          # 编号按全量算，筛选不改变编号
        if want is not None and cid not in want:
            continue
        jd = _judge(c)
        picked.append({
            "id": cid,
            "no": "3.%d.%d" % (gseq.get(g, 9), counter[g]),
            "name": c.get("name") or cid,
            "group": g,
            "group_name": record.GROUP_NAME.get(g, "其他"),
            "priority": c.get("priority") or "-",
            "layer": c.get("layer") or "-",
            "stage": c.get("stage") or "-",
            "readiness": c.get("readiness") or "-",
            "universal": bool(c.get("universal")),
            "note": c.get("note") or "",
            "adapt": c.get("adapt") or "按原值",
            "judge": jd.get("label") or "-",
            "steps": _steps(c),
            "expect": _expect_lines(c),
        })

    order = [g for g in GROUPS_ORDER if any(x["group"] == g for x in picked)]
    order += [g for g in sorted({x["group"] for x in picked}) if g not in order]
    groups = []
    for g in order:
        rows = [x for x in picked if x["group"] == g]
        groups.append({"id": g, "no": gseq.get(g, 9),
                       "name": record.GROUP_NAME.get(g, "其他"),
                       "desc": record.GROUP_DESC.get(g, ""),
                       "cases": rows})

    counts = {}
    for x in picked:
        counts[x["readiness"]] = counts.get(x["readiness"], 0) + 1

    meta.update({
        "counts": counts,
        "groups": groups,
        "total": len(picked),
        "catalog_total": len(cases),
        "scope": ("指定 %d 条（用例库共 %d 条）" % (len(picked), len(cases))
                  if ids else "全部 %d 条" % len(picked)),
    })
    return meta


def readiness_text(code):
    # v2 时 BLOCKED 只有「环境不具备（占位）」一种；v3 还有「执行引擎未接入」，
    # 统一写「不可执行」，比「占位」准确。
    return {"READY": "可执行", "DEGRADED": "降级可跑", "BLOCKED": "不可执行"}.get(code, code or "-")
