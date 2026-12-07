#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""report_v3.py — v3（36 项 CPU 整机）单轮报告。

与 report.py 的关系：样式与几个格式化/证据内联函数直接复用（那是"怎么显示"），
判定与口径完全另起一套（那是"说什么"）。v2 报告讲的是一台沙箱机上 50 条用例的
L1–L4 四层结论，v3 讲的是 36 项、10 组、五层门禁与六状态——两边的目录、判据、
指标键没有一个是同义的，混用会把 v3 的结论写成 v2 的样子。

一条硬规则：任何状态旁边都要能追到判据与证据；任何「没结论」都要写清为什么，
不许留空、不许用 PASS 兜底。
"""
from __future__ import annotations

import json
import os

import metrics_v3 as M
import report as R

_e, _fmt, _badge = R._e, R._fmt, R._badge

STATE_ORDER = ("PASS", "LIMITED", "FAIL", "BLOCKED", "NOT_RUN", "N/A")

# 状态的中文补充说明：报告里只写英文缩写时，读者得先记住六状态的定义
STATE_NOTE = {
    "PASS": "全部门禁成立",
    "LIMITED": "有门禁未确认或重复性未达标，结论只对已覆盖范围成立",
    "FAIL": "有门禁明确不成立",
    "BLOCKED": "缺依赖或环境不具备，未产生结论",
    "NOT_RUN": "未执行或等待人工确认",
    "N/A": "本环境不具备该能力，不参与判定",
}

LAYER_NAME = {"exec": "执行", "value": "数值", "quality": "质量",
              "repeat": "重复性", "capacity": "容量"}

EXTRA_CSS = """
.grp{margin:26px 0 6px;display:flex;align-items:baseline;gap:10px}
.grp h2{margin:0}
.grp .code{flex:0 0 auto;min-width:30px;text-align:center;font:700 12px/1.5 Consolas,monospace;
color:#fff;background:var(--brand);padding:3px 7px;border-radius:4px}
.facts{grid-template-columns:repeat(6,1fr)}
.bar{position:relative;height:16px;background:#f1f4f8;border-radius:3px;overflow:hidden}
.bar i{display:block;height:100%}
.bar i.ok{background:#2f7d5f}.bar i.bad{background:#c4553f}
.nb{display:flex;align-items:center;gap:8px}
.nb .bar{flex:1 1 auto}
.nb .kpi{flex:0 0 auto;color:#3d4653}
.sum{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0 4px}
.sum .it{border:1px solid var(--line);border-radius:7px;padding:6px 10px;background:#fff;font-size:12px}
.sum .it b{font-size:15px;margin-right:5px}
.chart{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:12px 0}
.chart h4{margin:0 0 2px;font-size:13px}
.chart .note{color:var(--ink3);font-size:11.5px;margin:2px 0 10px;line-height:1.65}
.chart figure{margin:6px 0 0}
.q{color:var(--ink3);font-size:11.5px}
.kpi{font-family:Consolas,Menlo,monospace;font-size:12px}
.ok-txt{color:#126b4f;font-weight:600}.bad-txt{color:#b42318;font-weight:600}
.pend-txt{color:#a8620a;font-weight:600}
"""


# ---------------------------------------------------------------- 取数
def _load_case(run_dir, cid):
    path = os.path.join(run_dir, "20-run", cid, "metrics.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _checks_of(detail):
    return ((detail or {}).get("verdict") or {}).get("checks") or []


def _cnt_checks(checks):
    """(通过, 不通过, 待确认) —— 报告里每例都要能看到这三个数，而不是只有一个状态。

    待确认里不含 N/A：N/A 是「本机前提不成立、这条判据不适用」，不是「还差数据」。
    混在一起数，会让「机器没有温度传感器」看起来像「采样没跑完」，
    然后永远等下去。
    """
    p = sum(1 for c in checks if c.get("status") == "PASS")
    f = sum(1 for c in checks if c.get("status") == "FAIL")
    n = sum(1 for c in checks if c.get("status") == "PENDING")
    return p, f, n


def _key_cell(cid, metrics):
    """主表「关键指标」：先给契约里的量，没有就如实写本项无数值口径。"""
    p = M.primary_of(cid, metrics or {})
    if not p:
        return "<span class=q>无量化指标</span>"
    if "text" in p:
        cls = "ok-txt" if p["text"] == "成立" else "bad-txt"
        return "<span class='%s'>%s %s</span>" % (cls, _e(p["name"]), _e(p["text"]))
    return "<span class=kpi>%s %s<span class=q> %s</span></span>" % (
        _e(_fmt(p["value"])), _e(p["unit"]), _e(p["name"]))


def _layer_cell(layers):
    bits = []
    for lid in ("exec", "value", "quality", "capacity", "repeat"):
        st = (layers or {}).get(lid)
        if not st:
            continue
        s = st.get("state") if isinstance(st, dict) else st
        cls = {"pass": "ok-txt", "fail": "bad-txt", "pending": "pend-txt",
               "advisory": "q"}.get(s, "")
        label = _e(LAYER_NAME.get(lid, lid))
        # 「只记录」的层不判通过与否，名字后面直接标出来，
        # 免得读者把「没变红」当成「合格」。
        if s == "advisory":
            label += "（只记录）"
        bits.append("<span class='%s'>%s</span>" % (cls, label))
    return " / ".join(bits) or "<span class=q>—</span>"


def _ratio(r):
    """实测相对门槛的倍数：≥1 表示这一项成立。

    方向不同的量先各自归一，再放在同一根尺子上：上行（≥ 门槛）用 实值/门槛，
    下行（≤ 门槛）用 门槛/实值。这样「温度 78 对 75」与「召回 98 对 95」
    可以并排看，而不必读两套相反的坐标。
    """
    v, lv, d = r.get("value"), r.get("lv"), r.get("dir")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return None
    if not isinstance(lv, (int, float)) or not lv:
        return None
    if d == "down":
        if v <= 0:
            return None
        return float(lv) / float(v)
    if d == "up":
        return float(v) / float(lv)
    return None


def _bars(cases, order, engine):
    """单轮报告的指标区：一行一个指标，带一条相对门槛的达成条。

    这里不画分组柱状图：柱状图是拿多份来源相比用的，单轮只有一个来源，
    画出来是几根挤在中间的柱子，什么也看不出来。单轮要看的是「离门槛还差多少」。
    同一条用例的多行用 rowspan 合并，重复写用例名只会把表拉长一倍。
    """
    groups = []
    for cid in order:
        case = next((x for x in cases if x["case_id"] == cid), {})
        rows = M.rows_for(cid, case.get("metrics") or {})
        if rows:
            groups.append((cid, rows))
    if not groups:
        return ""

    trs = []
    for cid, rows in groups:
        name = (engine.cases.get(cid) or {}).get("name") or cid
        for i, r in enumerate(rows):
            head = ("<td class=mono rowspan=%d>%s<br><span class=q>%s</span></td>"
                    % (len(rows), _e(cid), _e(name))) if i == 0 else ""
            if r["missing"]:
                val = "<span class=q>未取到</span>"
                cell = "<span class=q>无数据，不给估算值</span>"
            elif r["kind"] == "bool":
                ok = bool(r["value"])
                val = ("<span class=ok-txt>成立</span>" if ok
                       else "<span class=bad-txt>不成立</span>")
                cell = "<div class=bar><i class='%s' style='width:100%%'></i></div>" % (
                    "ok" if ok else "bad")
            else:
                val = "<span class=kpi>%s</span> <span class=q>%s</span>" % (
                    _e(_fmt(r["value"])), _e(r["unit"]))
                rt = _ratio(r)
                if rt is None:
                    cell = "<span class=q>无门槛</span>"
                else:
                    w = max(2.0, min(1.4, rt) / 1.4 * 100.0)
                    cell = ("<div class=nb><div class=bar><i class='%s' "
                            "style='width:%.1f%%'></i></div><span class=kpi>%.2f×</span></div>"
                            % ("ok" if rt >= 1 else "bad", w, rt))
            trs.append("<tr>%s<td>%s</td><td class=mono>%s</td><td>%s</td><td>%s</td></tr>"
                       % (head, _e(r["label"]), _e(r["limit"]), val, cell))
    return ("<table><thead><tr><th style='width:150px'>用例</th><th>指标</th>"
            "<th style='width:90px'>门槛</th><th style='width:130px'>实测</th>"
            "<th style='width:230px'>达成（实测 ÷ 门槛）</th></tr></thead>"
            "<tbody>%s</tbody></table>"
            "<p class=q>达成条按方向归一：上行指标用「实值 ÷ 门槛」，下行指标用「门槛 ÷ 实值」，"
            "两者都是 1.0 即刚好达标。条长上限 1.4×，超出部分不再拉长，只把数字写全。</p>"
            % "".join(trs))


def _check_table(checks, metrics):
    """逐条判据表。行的顺序 = catalog 里的门禁顺序，不按结果重排——
    重排会让人以为失败项是「新增的」，而它的位置本身就是方案里的位置。"""
    if not checks:
        return "<p class=q>本项没有逐条判据记录（可能在执行前就停止了）。</p>"
    trs = []
    for c in checks:
        mode = {"auto": "自动判", "script": "核验器", "human": "人工"}.get(c.get("mode"), c.get("mode"))
        if c.get("mode") == "auto":
            judge = "%s <span class=kpi>%s</span>" % (
                _e(c.get("k")), _e(_cmp_text(c.get("op"), c.get("want"))))
            got = _e(_fmt(c.get("got"))) if c.get("got") is not None else "<span class=q>缺数据</span>"
        elif c.get("mode") == "script":
            judge = "<span class=q>%s</span>" % _e(c.get("rule") or "按产物核对")
            got = ("<span class=q>%s</span>" % _e(c.get("files") or ""))
        else:
            judge = _e(c.get("msg") or "现场确认")
            got = "<span class=q>—</span>"
        status = c.get("status")
        # N/A 单独给灰，不并入 WARN（WARN 读作「待确认」，N/A 读作「不适用」）。
        cls = {"PASS": "PASS", "FAIL": "FAIL", "NA": "NA",
               "ADVISORY": "NOTE"}.get(status, "WARN")
        shown = "只记录" if status == "ADVISORY" else status
        why = c.get("why") or c.get("detail") or ""
        if status == "PASS":
            why = ""
        halt = " <span class='b WARN'>停止点</span>" if c.get("halt") else ""
        trs.append(
            "<tr><td class=mono>%s</td><td>%s</td><td>%s</td><td>%s</td>"
            "<td><span class='b %s'>%s</span>%s</td><td>%s</td><td class=sub>%s</td></tr>" % (
                _e(c.get("id")), _e(LAYER_NAME.get(c.get("layer"), c.get("layer"))),
                _e(mode), judge, cls, _e(shown), halt, got, _e(why)[:200]))
    return ("<table><thead><tr><th>门禁</th><th>层</th><th>方式</th><th>判据</th>"
            "<th>结论</th><th>实测 / 产物</th><th>依据与原因</th></tr></thead>"
            "<tbody>%s</tbody></table>" % "".join(trs))


def _cmp_text(op, want):
    sym = {"lt": "<", "le": "≤", "ge": "≥", "gt": ">", "eq": "="}.get(op, op or "")
    if isinstance(want, bool):
        return "%s %s" % (sym, "成立" if want else "不成立")
    return "%s %s" % (sym, _fmt(want))


def _metric_table(cid, metrics, note=""):
    rows = M.rows_for(cid, metrics or {})
    if not rows:
        return ""
    trs = []
    for r in rows:
        if r["missing"]:
            val = "<span class=q>未取到</span>"
        elif r["kind"] == "bool":
            val = ("<span class=ok-txt>成立</span>" if r["value"] else
                   "<span class=bad-txt>不成立</span>")
        else:
            val = "<span class=kpi>%s</span> <span class=q>%s</span>" % (
                _e(_fmt(r["value"])), _e(r["unit"]))
        trs.append("<tr><td>%s</td><td class=mono>%s</td><td>%s</td><td class=mono>%s</td>"
                   "<td class=sub>%s</td><td class=sub>%s</td></tr>" % (
                       _e(r["label"]), _e(r["k"]), val, _e(r["limit"]), _e(r["unit"]),
                       _e(r["how"])))
    tail = ("<p class=q>%s</p>" % _e(note)) if note else ""
    return ("<table style='margin-top:10px'><thead><tr><th>指标</th><th>键</th><th>实测</th>"
            "<th>门槛</th><th>单位</th><th>怎么算</th></tr></thead><tbody>%s</tbody></table>%s"
            % ("".join(trs), tail))


# ---------------------------------------------------------------- 主体
def build(engine, rid, run_dir):
    run = engine.get_run(rid)
    env = run.get("env") or {}
    cases = run.get("cases") or []
    cat = engine.catalog or {}
    groups = cat.get("groups") or []
    counts = (run.get("summary") or {}).get("counts") or {}
    by_id = {c["case_id"]: c for c in cases}
    order = [c["case_id"] for c in cases]

    details = {cid: _load_case(run_dir, cid) for cid in order}
    checks_by = {cid: _checks_of(details[cid]) for cid in order}

    # ---- 结论边界：哪些项不能出结论、为什么
    no_concl, halted, pending_ck = [], [], []
    for cid in order:
        v = (details[cid].get("verdict") or {})
        st = by_id[cid].get("verdict")
        # 「不可以出结论」= 判定层自己说了 conclusive=False，或这一项根本没判
        if (v and v.get("conclusive") is False) or not st:
            no_concl.append((cid, st or "NOT_RUN"))
        if details[cid].get("halted"):
            halted.append(cid)
        n = _cnt_checks(checks_by[cid])[2]
        if n:
            pending_ck.append((cid, n))

    # ---- 一、分组矩阵
    grp_ids = [g.get("id") for g in groups] or \
              sorted({(engine.cases.get(c) or {}).get("group") or "?" for c in order})
    grp_html = []
    for gid in grp_ids:
        gname = next((g.get("name") for g in groups if g.get("id") == gid), gid)
        ids = [c for c in order if (engine.cases.get(c) or {}).get("group") == gid]
        if not ids:
            continue
        cnt = {}
        for cid in ids:
            st = by_id[cid].get("verdict") or "NOT_RUN"
            cnt[st] = cnt.get(st, 0) + 1
        chips = "".join(
            "<div class=it><b>%d</b>%s<span class=q> %s</span></div>" % (
                cnt[s], s, _e(STATE_NOTE[s])) for s in STATE_ORDER if cnt.get(s))
        # 组名在前、计数在后：反过来的话，读者会把计数当成上一组的
        grp_html.append(
            "<div class=grp><span class=code>%s</span><h3 style='margin:0'>%s</h3></div>"
            "<div class=sum>%s</div>" % (_e(gid), _e(gname), chips))

    # ---- 二、逐项判定表（按组切小节）
    tables = []
    for gi, gid in enumerate(grp_ids):
        gname = next((g.get("name") for g in groups if g.get("id") == gid), gid)
        gdesc = next((g.get("desc") for g in groups if g.get("id") == gid), "")
        ids = [c for c in order if (engine.cases.get(c) or {}).get("group") == gid]
        if not ids:
            continue
        rows = []
        for cid in ids:
            c = by_id[cid]
            cc = engine.cases.get(cid) or {}
            p, f, n = _cnt_checks(checks_by[cid])
            judge = ("%d 条 · %d/%d/%d" % (p + f + n, p, f, n)) if (p + f + n) else "无逐条判据"
            rows.append(
                "<tr><td class=mono>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                "<td>%s</td><td class=sub>%s</td><td>%s</td></tr>" % (
                    _e(cid), _e(c.get("name") or cc.get("name")),
                    _badge(c.get("verdict")), _e(judge),
                    _key_cell(cid, c.get("metrics") or {}),
                    _e((c.get("reason") or "")[:200]), _layer_cell(c.get("layers"))))
        tables.append(
            "<div class=grp><span class=code>%s</span><h2>%s</h2></div>"
            "<p class=q>%s</p>"
            "<table><thead><tr><th>编号</th><th>名称</th><th>判定</th><th>判据（总/过/败/待）</th>"
            "<th>关键指标</th><th>理由</th><th>层</th></tr></thead><tbody>%s</tbody></table>"
            % (_e(gid), _e(gname), _e(gdesc or ""), "".join(rows)))

    # ---- 三、逐项判据与证据
    blocks = []
    for cid in order:
        c = by_id[cid]
        det = details[cid]
        cc = engine.cases.get(cid) or {}
        axes_note = ""
        if cc.get("cond"):
            axes_note = "<p class=q>适用条件：%s</p>" % _e(cc.get("cond"))
        notes = []
        for k, lab in (("parse_note", "指标提取"), ("verify_note", "核验"),
                       ("error", "执行")):
            if det.get(k):
                notes.append("<p class=q><b>%s</b>：%s</p>" % (lab, _e(det[k])))
        blocks.append(
            "<details><summary>%s · %s — %s</summary><div class=bd>%s%s%s%s%s</div></details>" % (
                _e(cid), _e(c.get("name") or cc.get("name")), _badge(c.get("verdict")),
                axes_note, "".join(notes),
                _check_table(checks_by[cid], c.get("metrics") or {}),
                _metric_table(cid, c.get("metrics") or {},
                              "以下指标取自本项产物，键与单位来自证据契约。"),
                R._evidence_block(run_dir, rid, cid)))

    # ---- 四、量化指标（单轮只比门槛，不画来源对比图）
    bars_html = _bars(cases, order, engine)
    declared, got_n, missing_n = M.coverage(
        [{"id": cid, "metrics": by_id[cid].get("metrics") or {}} for cid in order])
    cov_txt = ("本轮 %d 项中，%d 项有可机器解析的量化指标（证据契约覆盖），本次取到 %d 项。"
               % (len(order), declared, got_n))
    if missing_n:
        cov_txt += ("未取到：%s —— 命令跑完但产物不满足契约，或该项未执行；"
                    "这类项不以估算值替代，结论只看门禁。" % "、".join(missing_n))
    if declared < len(order):
        cov_txt += ("其余 %d 项在方案里的产出是「正确性 / 计数 / 布尔」型判据，"
                    "由核验器或人工给结论，不折算成统一分数。" % (len(order) - declared))

    # ---- 五、缺口台账
    def ledger_of(state):
        items = [c for c in cases if c.get("verdict") == state]
        if not items:
            return "<p class=sub>无</p>"
        return "<ul>%s</ul>" % "".join(
            "<li><span class=mono>%s</span> %s — %s</li>" % (
                _e(c["case_id"]), _e(c.get("name")), _e(c.get("reason") or ""))
            for c in items)

    # ---- 六、动作台账
    led = "".join("<tr><td class=mono>%s</td><td>%s</td><td class=mono>%s</td>"
                  "<td>%s</td></tr>" % (_e(l.get("ts")), _e(l.get("kind")),
                                        _e(l.get("case_id")), _e(l.get("detail")))
                  for l in (run.get("ledger") or []))

    dev = env.get("device") or {}
    dut = (env.get("dut") or {}).get("label") or dev.get("name") or "未建档"
    axes = cat.get("axes") or {}
    pol = dict(axes.get("repeat_policy") or {})
    # 报告里写的阈值必须是这次实际用的那一个：验证档按 3 次样本放宽到 8%，
    # 判定层照它判、报告却印 5%，两边对不上就成了「报告自相矛盾」。
    _over = (pol.pop("by_tier", None) or {}).get(dev.get("tier") or "")
    if _over:
        pol.update(_over)
    limit = axes.get("limits") or {}
    env_rows = [
        ("架构 / 系统", "%s · %s · 内核 %s" % (_fmt(env.get("arch")), _fmt(env.get("os")),
                                          _fmt(env.get("kernel")))),
        ("处理器", "%s" % _fmt(env.get("cpu_model"))),
        ("核心", "物理 %s · 逻辑 %s · NUMA %s" % (
            _fmt(env.get("cpus_physical")), _fmt(env.get("cpus_logical")),
            _fmt(env.get("numa_nodes")))),
        ("内存 / swap", "%s GiB / %s GiB" % (_fmt(env.get("mem_total_gib")),
                                             _fmt(env.get("swap_total_gib")))),
        ("被测对象", dut),
        ("形态", "仿真环境（%s），数值不作验收结论" % _fmt(env.get("env_class"))
         if env.get("sim") else "目标机"),
    ]
    env_tbl = "".join("<tr><th style='width:130px'>%s</th><td class=mono>%s</td></tr>"
                      % (_e(k), _e(v)) for k, v in env_rows)

    facts = "".join("<div><div class=l>%s</div><div class=v>%d</div></div>"
                    % (s, counts.get(s, 0)) for s in STATE_ORDER)

    body = """<html><head><meta charset="utf-8"><title>目标机 CPU 测试报告 · %(rid)s</title>
<style>%(css)s%(extracss)s</style></head><body><div class="wrap">
<h1>目标机 CPU 整机测试报告</h1>
<p class="sub">Run %(rid)s · Plan %(pid)s · %(start)s 起 · 用例集 %(schema)s · %(ncase)s 项 / %(ngrp)s 组</p>
%(sim_banner)s
<div class="facts">%(facts)s</div>
<div class="banner info">六种状态<b>互不相加</b>。方案不允许把不同判定的项折成一个总分，
所以本报告只给分层结论。用例合计 %(ncase)s 项，其中可出结论的 %(nconcl)s 项。</div>

<h2>一、结论边界</h2>
<div class="card">
<p><b>可以出结论 %(nconcl)s 项</b>（PASS %(npass)s / FAIL %(nfail_top)s）。
<b>暂不给结论 %(nnoconcl)s 项</b>：%(noconcl_list)s</p>
<p class=q>「暂不给结论」不等于通过：这些项的门禁里有未确认、未核验或读不到的条目。
补齐确认后按执行快照重判即可，不需要重跑命令。</p>
<p><b>保护性停止 %(nhalt)s 项</b>：触发温区或负载上限后主动停载，记 LIMITED 而非 FAIL——
停载说明机器在保护自己，不能读成性能不达标。%(halt_list)s</p>
<p><b>存在未结论门禁的用例 %(npendingck)s 项</b>：含待人工确认与缺数据两类，
两种都不会被当成通过%(pendingck_list)s</p>
</div>

<h2>二、分组结论</h2>
%(grp_html)s

<h2>三、逐项判定</h2>
<p class="sub">「判据」列给出该例门禁的通过/不通过/待确认条数，只看状态会漏掉「3 条通过 1 条待确认」
这种情形。「层」列只列该例实际涉及的判定层，未列出的表示本用例不涉及，不是通过。</p>
%(tables)s

<h2>四、逐项判据与证据</h2>
%(blocks)s

<h2>五、量化指标</h2>
<p class="sub">%(cov_txt)s</p>
%(bars)s
<p class="sub">跨轮次、跨机器的同类指标对比在多轮对比页里做；本页只回答「这一轮离各自门槛差多少」。</p>

<h2>六、缺口台账</h2>
<h3>FAIL（%(nfail)s）</h3>%(fail_list)s
<h3>LIMITED（%(nlim)s）</h3>%(lim_list)s
<h3>BLOCKED（%(nblk)s）</h3>%(blk_list)s
<h3>NOT_RUN（%(nnr)s）</h3>%(nr_list)s
<h3>动作台账</h3>
<table><thead><tr><th>时间</th><th>类型</th><th>用例</th><th>说明</th></tr></thead>
<tbody>%(led)s</tbody></table>

<h2>七、环境与被测对象</h2>
<table><tbody>%(env_tbl)s</tbody></table>

<h2>八、口径声明</h2>
<ul>
<li>全局策略对 36 项一致生效：重复性 %(cv)s；停载温度 %(tstop)s°C；入场温度 %(tenter)s°C。
任一策略触发都不免除该项其余判据的记录义务。</li>
<li>保护性停止（温区触顶、负载上限）记 LIMITED，不记 FAIL；原值保留，不重跑覆盖。</li>
<li>「带内温区」是监测点，不等于厂商校准的 CPU 结温。</li>
<li>人工确认项只有「已确认成立」才算通过；未确认即无结论，不以默认值、历史值或同类项替代。</li>
<li>核验器类门禁必须由产物算出三态结论（成立 / 不成立 / 核不了）；核不了时留待确认，
不以「读不到就是没问题」处理。</li>
<li>失败原值保留，重测须新建 Run；同一 Run 内不重跑覆盖失败记录。</li>
<li>本报告只描述本次 Run 的实测与判定，不代表整机验收结论。</li>
</ul>
<div class="foot">sandboxbenchlab 测试平台 v3 · 报告由 %(rid)s 的证据目录生成，证据封存后只读</div>
</div></body></html>
""" % {
        "css": R.CSS, "extracss": EXTRA_CSS,
        "rid": _e(rid), "pid": _e(run.get("plan_id")),
        "start": _e(run.get("started_at")), "schema": _e(cat.get("schema") or "-"),
        "ncase": len(order), "ngrp": len([g for g in grp_ids
                                          if any((engine.cases.get(c) or {}).get("group") == g
                                                 for c in order)]),
        "sim_banner": ("<div class='banner'><b>本报告的执行环境不是 目标机（%s）。</b>"
                       "所有数值仅用于验证流程与驱动可用性，不构成性能或验收结论。</div>"
                       % _e(env.get("env_class"))) if env.get("sim") else "",
        "facts": facts,
        "nconcl": len(order) - len(no_concl),
        "nnoconcl": len(no_concl),
        "npass": counts.get("PASS", 0),
        "nfail_top": counts.get("FAIL", 0),
        "noconcl_list": ("、".join("<span class=mono>%s</span><span class=q>（%s）</span>"
                                   % (_e(x), _e(st)) for x, st in no_concl)
                         if no_concl else "无"),
        "nhalt": len(halted),
        "halt_list": ("：" + "、".join("<span class=mono>%s</span>" % _e(x) for x in halted)
                      if halted else "本轮未触发。"),
        "npendingck": len(pending_ck),
        "pendingck_list": ("：" + "、".join("<span class=mono>%s</span>（%d 条）" % (
            _e(c), n) for c, n in pending_ck) if pending_ck else "。"),
        "grp_html": "".join(grp_html) or "<p class=sub>无分组信息。</p>",
        "tables": "".join(tables) or "<p class=sub>本轮无用例记录。</p>",
        "blocks": "".join(blocks) or "<p class=sub>无逐项判据记录。</p>",
        "cov_txt": cov_txt,
        "bars": bars_html or
                "<p class=sub>本轮的用例都不产生可机器解析的量化指标。这不是「性能为零」，"
                "是本轮跑到的用例都以正确性 / 计数类判据给结论。</p>",
        "nfail": counts.get("FAIL", 0), "fail_list": ledger_of("FAIL"),
        "nlim": counts.get("LIMITED", 0), "lim_list": ledger_of("LIMITED"),
        "nblk": counts.get("BLOCKED", 0), "blk_list": ledger_of("BLOCKED"),
        "nnr": counts.get("NOT_RUN", 0), "nr_list": ledger_of("NOT_RUN"),
        "led": led or "<tr><td colspan=4 class=sub>无</td></tr>",
        "env_tbl": env_tbl,
        "cv": "%s %s%%（%s）" % (_e(pol.get("op")), _fmt(pol.get("v")),
                                _e(pol.get("on_exceed") or "")),
        "tstop": _fmt(limit.get("temp_stop_c") or 75),
        "tenter": _fmt(limit.get("temp_enter_c") or 55),
    }
    return body
