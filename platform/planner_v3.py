# -*- coding: utf-8 -*-
"""planner_v3.py — 开跑前的执行轮廓（不执行任何命令）。

回答的是「这一轮到底要做什么、要人做几次、卡在哪」这三个问题：

    多少条用例、多少步命令、几处要人确认、几处会保护性停止、
    哪些项本机跑不了、哪些项配置清单还没确认、哪些项缺登记值。

三条规则：
1. **不估时间。** 方案里给的是「约 30 分钟」「约 6 小时」这类文本，直接原样带上；
   自己按步数乘一个系数编出来的时长，现场对不上就会失去信任。
2. **顺序与实跑一致。** 排序走 engine 同一个函数（order_cases），预览里说
   「第 3 条」就是实跑的第 3 条，不然人工点数对不上。
3. **只报事实。** 缺口分成「本机不具备（BLOCKED）」「清单未确认」「登记值缺失」
   三类，分别给处理动作，不合成一个模糊的「未就绪」。
"""
from __future__ import annotations

import re

import probe

GROUP_ORDER = ["A", "B", "C", "D", "E", "F", "G"]
_PRIORITY = {"P0": 0, "P1": 1, "P2": 2}

# 超过这个钟点数的用例在预览里单独标出来。阈值本身是平台口径（一个工作日内
# 排不进去就要单独留窗口），不是从用例里推的；钟点数则完全按方案原文解析。
_LONG_HOURS = 6.0


def order_cases(case_ids, cases, group_order=None):
    """执行顺序。引擎与预览共用这一个函数，避免「预览第 3 条」与「实跑第 3 条」不一致。

    v3 的组号是两位缩写（HW/MM/IO…），组内顺序是目录里的 order 字段，
    不是优先级——「条件 P1」这类取值按字符串比会排到 P2 后面。
    v2 仍是组 + 优先级。两种口径都从调用方传进来的 group_order 判断。
    """
    go = list(group_order or GROUP_ORDER)
    v3 = bool(go) and go[0] not in ("A", "B", "C", "D", "E", "F", "G")

    def key(cid):
        c = cases.get(cid) or {}
        g = c.get("group") or ""
        gi = go.index(g) if g in go else len(go)
        if v3:
            try:
                oi = int(c.get("order") or 0)
            except (TypeError, ValueError):
                oi = 0
            return (gi, oi, cid)
        return (gi, _PRIORITY.get(c.get("priority") or "", 9), cid)
    return sorted(case_ids, key=key)


def _hours(text):
    """从方案原文里读最长时段，单位小时。读不出返回 None。

    只认原文写明的「N 小时 / N 天 / N 秒」，不做任何放大或估算——
    预览里写「约 6 小时」是因为方案里就这么写的，不是因为平台觉得大概要 6 小时。
    """
    if not text:
        return None
    s = str(text)
    best = None

    def _num(x):
        try:
            return float(x.replace(",", ""))
        except ValueError:
            return None

    for m in re.finditer(r"(\d[\d,]*)\s*(小时|天|秒)", s):
        v = _num(m.group(1))
        if v is None:
            continue
        h = v * {"小时": 1.0, "天": 24.0, "秒": 1.0 / 3600.0}[m.group(2)]
        best = h if best is None else max(best, h)
    return best


def _matrix_state(case):
    mx = case.get("matrix") or {}
    n = mx.get("count")
    items = mx.get("items") or []
    if not n:
        return {"count": None, "loaded": 0, "confirmed": True, "pending": False}
    confirmed = bool(mx.get("confirmed"))
    return {"count": n, "loaded": len(items), "confirmed": confirmed,
            # 只有「本来有清单、还没导入确认」才算待办；清单为空说明这项没有枚举
            "pending": bool(items) and not confirmed}


def case_profile(case, env, baseline_check=None):
    """单条用例的执行轮廓。baseline_check(cid) -> 缺失说明文本 or ""。"""
    run = case.get("run") or {}
    steps = run.get("items") or []
    caps = (env or {}).get("capabilities") or {}
    ready, reasons, missing = probe.readiness(case, caps, (env or {}).get("assets"))

    human_steps = [{"no": str(it.get("no")), "act": it.get("act") or ""}
                   for it in steps if it.get("human")]
    halt_steps = [str(it.get("no")) for it in steps if it.get("halt")]
    mx = _matrix_state(case)
    base_note = ""
    if baseline_check:
        try:
            base_note = baseline_check(case.get("id")) or ""
        except Exception:  # noqa: BLE001
            base_note = ""
    hours = _hours(run.get("duration"))

    # 三种缺口各管各的：跑不了 / 清单没确认 / 登记值没填。
    # 合成一个「未就绪」会让人分不清是补硬件、导表格还是填基线。
    if ready == "BLOCKED":
        status = "blocked"
    elif mx["pending"]:
        status = "pending_matrix"
    elif base_note:
        status = "pending_baseline"
    elif ready == "DEGRADED":
        status = "degraded"
    else:
        status = "ready"

    return {
        "id": case.get("id"),
        "name": case.get("name"),
        "group": case.get("group"),
        "priority": case.get("priority"),
        "class": case.get("class"),
        "readiness": ready,
        "status": status,
        "blocked_by": missing,
        # 搁置的原因要原样带出去：summary 里那条 blocked 记录只有 ID 没有原因，
        # 读的人第一反应是「为什么」，而答案就在 catalog 的 shelve 里。
        "reason": probe.shelve_why(case) or (probe.reason_text(caps, reasons, (env or {}).get("assets")) if missing else ""),
        "steps": len(steps),
        "human_steps": human_steps,
        "halt_steps": halt_steps,
        "tools": case.get("tools") or [],
        "duration": run.get("duration") or "",
        "depends": run.get("depends") or "",
        "privilege": run.get("privilege") or "",
        "matrix": mx,
        "confirm_n": len(case.get("confirm") or []),
        "baseline_note": base_note,
        "hours": None if hours is None else round(hours, 2),
        # 长时段只看方案原文：原文写了 ≥6 小时就提示单独留窗口，不按步数猜
        "long_hint": bool(hours is not None and hours >= _LONG_HOURS),
        "long": bool((case.get("params") or {}).get("long")),
        "opt_in": bool((case.get("params") or {}).get("opt_in")),
    }


def build(case_ids, cases, env, baseline_check=None, group_order=None):
    """整轮的执行轮廓。case_ids 里不存在的编号会被丢掉（与建计划同口径）。"""
    ids = [c for c in case_ids if c in cases]
    ordered = order_cases(ids, cases, group_order)
    rows = [case_profile(cases[cid], env, baseline_check) for cid in ordered]

    by_status = {}
    for r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1

    human_list = []
    for i, r in enumerate(rows, 1):
        for h in r["human_steps"]:
            human_list.append({"seq": i, "case": r["id"], "name": r["name"],
                               "no": h["no"], "act": h["act"]})

    tools = []
    for r in rows:
        for t in r["tools"]:
            if t not in tools:
                tools.append(t)

    return {
        "cases": rows,
        "order": ordered,
        "summary": {
            "cases": len(rows),
            "steps": sum(r["steps"] for r in rows),
            "human_steps": len(human_list),
            "halt_points": sum(len(r["halt_steps"]) for r in rows),
            "by_status": by_status,
            "blocked": [{"id": r["id"], "name": r["name"],
                         "why": r["reason"] or "、".join(r["blocked_by"])}
                        for r in rows if r["status"] == "blocked"],
            "pending_matrix": [{"id": r["id"], "name": r["name"], "count": r["matrix"]["count"],
                                "loaded": r["matrix"]["loaded"]}
                               for r in rows if r["status"] == "pending_matrix"],
            "pending_baseline": [{"id": r["id"], "name": r["name"], "note": r["baseline_note"]}
                                 for r in rows if r["status"] == "pending_baseline"],
            "long_cases": [r["id"] for r in rows if r["long"]],
            "long_hint": [{"id": r["id"], "name": r["name"], "hours": r["hours"],
                           "text": r["duration"]} for r in rows if r["long_hint"]],
            "hr_confirm": sum(r["confirm_n"] for r in rows),
            "tools": tools,
            "human_list": human_list,
        },
    }


def text(preview):
    """把预览压成几句人话，命令行与接口都能直接用。"""
    s = (preview or {}).get("summary") or {}
    out = ["本轮 %d 条用例，共 %d 步命令，%d 处需人工确认，%d 处会保护性停止。" % (
        s.get("cases", 0), s.get("steps", 0), s.get("human_steps", 0), s.get("halt_points", 0))]
    if s.get("blocked"):
        out.append("本机跑不了 %d 条：%s" % (
            len(s["blocked"]), "、".join("%s（%s）" % (x["id"], x["why"]) for x in s["blocked"])))
    if s.get("pending_matrix"):
        out.append("配置清单未确认 %d 条：%s" % (
            len(s["pending_matrix"]),
            "、".join("%s（%s 项，已导入 %s）" % (x["id"], x["count"], x["loaded"])
                     for x in s["pending_matrix"])))
    if s.get("pending_baseline"):
        out.append("登记值缺失 %d 条：%s" % (
            len(s["pending_baseline"]),
            "、".join("%s（%s）" % (x["id"], x["note"]) for x in s["pending_baseline"])))
    return "\n".join(out)


# 对外公开的别名：用例目录与页面都要判断「这条是不是长时段」，
# 口径必须与预览一致，不能各写一份正则。
duration_hours = _hours
