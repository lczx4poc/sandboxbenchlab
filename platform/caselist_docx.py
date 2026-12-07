#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""caselist_docx.py — 用例清单导成 .docx，版式沿用测试记录。

只保留用例本身的四行：用例编号 / 用例名称 / 测试步骤 / 预期结果。
记录类内容（执行命令、逐轮实测、截图、备注附件）在用例文档里没有意义，
这里不出现，也不会留空行占位。

底层的字体、表格、页面设置全部复用 wordrec——两份文档出自同一套排版，
页边距、字号、表格底色不会各写一套然后慢慢漂移。
"""
from __future__ import annotations

import os

import wordrec as W


def _cover(doc, api, meta):
    """封面：文档是什么、覆盖多少条、按什么档位导出。"""
    w = W._Writer(doc, api)
    for _ in range(4):
        w.par(None, after=0)
    w.par(meta.get("cover_title") or "测试用例", size=26, bold=True, font=W.F_HEAD,
          align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=6)
    w.par("TEST CASE SPECIFICATION", size=10, color=W.C_DIM,
          align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=28)

    rows = [
        ("平台版本", "%s %s" % (meta.get("platform") or "sandboxbenchlab 测试平台",
                                meta.get("version") or "")),
        ("被测设备", meta.get("device") or "-"),
        ("测试档位", meta.get("tier") or "-"),
        ("用例数量", "%d 条" % meta.get("total", 0)),
        ("覆盖分组", " · ".join("%s %s %d\u00a0条" % (g["id"], g["name"], len(g["cases"]))
                             for g in meta.get("groups") or []) or "-"),
        ("用例范围", meta.get("scope") or "-"),
        ("生成时间", meta.get("generated_at") or "-"),
    ]
    t = doc.add_table(rows=0, cols=2)
    t.alignment = api["WD_TABLE_ALIGNMENT"].CENTER
    t.autofit = False
    layout = api["OxmlElement"]("w:tblLayout")
    layout.set(api["qn"]("w:type"), "fixed")
    t._tbl.tblPr.append(layout)
    t.columns[0].width = api["Cm"](3.0)
    t.columns[1].width = api["Cm"](12.0)
    for k, v in rows:
        row = t.add_row()
        c0, c1 = row.cells
        c0.width = api["Cm"](3.0)
        c1.width = api["Cm"](12.0)
        p0 = c0.paragraphs[0]
        p0.alignment = api["WD_ALIGN_PARAGRAPH"].RIGHT
        p0.paragraph_format.space_after = api["Pt"](3)
        W._set_font(p0.add_run(k + "："), api, size=10, color=W.C_DIM)
        p1 = c1.paragraphs[0]
        p1.paragraph_format.space_after = api["Pt"](3)
        W._set_font(p1.add_run(str(v)), api, size=10, color=W.C_INK)

    for _ in range(2):
        w.par(None, after=0)
    w.par(meta.get("note") or ("本文件是用例定义：每条用例做了什么、按什么判。"
                               "不含执行过程与实测值，结论与证据见同一轮次的测试记录。"),
          size=8.5, color=W.C_DIM, align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=0)
    doc.add_page_break()


def _case_block(doc, api, c, first_in_group):
    h = doc.add_heading("%s %s" % (c["no"], c["name"]), level=2)
    h.paragraph_format.space_before = api["Pt"](10 if not first_in_group else 14)
    h.paragraph_format.keep_with_next = True

    table = W._new_table(doc, api)

    cell = W._add_kv_row(table, api, "用例编号")
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = api["Pt"](2)
    W._set_font(p.add_run(c["id"]), api, W.F_MONO, 10, True)
    bits = ["%s · 主层 %s" % (c["priority"], c["layer"])]
    if c.get("stage") not in (None, "", "-"):
        bits.append("阶段 %s" % c["stage"])
    bits.append({"READY": "可执行", "DEGRADED": "降级可跑",
                 "BLOCKED": "不可执行"}.get(c["readiness"], c["readiness"]))
    bits.append("判定方式 %s" % c["judge"])
    W._set_font(p.add_run(" · " + " · ".join(bits)), api, size=8.5, color=W.C_DIM)

    cw = W._Writer(W._add_kv_row(table, api, "用例名称"), api, cell=True)
    cw.par(c["name"], size=9.5, after=1 if c.get("note") else 2)
    if c.get("note"):
        cw.par(c["note"], size=8.5, color=W.C_DIM)

    # 以下三行只在「按完整规模导出」时出现：平台运行时导出的用例清单
    # 取自 casedoc，没有 pre / judge_detail / data 三个键，版式保持不变。
    if c.get("pre"):
        W._Writer(W._add_kv_row(table, api, "前置条件"), api, cell=True).par(
            c["pre"], size=9, after=2)

    W._ordered_list(W._Writer(W._add_kv_row(table, api, "测试步骤"), api, cell=True),
                    c["steps"])
    W._ordered_list(W._Writer(W._add_kv_row(table, api, "预期结果"), api, cell=True),
                    c["expect"])

    if c.get("judge_detail"):
        W._Writer(W._add_kv_row(table, api, "判定标准"), api, cell=True).par(
            c["judge_detail"], size=9, after=2)
    if c.get("data"):
        W._Writer(W._add_kv_row(table, api, "数据量"), api, cell=True).par(
            c["data"], size=9, after=2)

    # 一条用例的表别被分页切开：除最后一行外都「与下段同页」。
    # 内容本身超过一页时 Word 会自动忽略这个约束，不会把表格挤出页面。
    for row in table.rows[:-1]:
        for tc in row.cells:
            for par in tc.paragraphs:
                par.paragraph_format.keep_with_next = True


def build(meta, out_path):
    """把 caselist.build() 的结果写成 .docx，返回路径。"""
    api = W._docx()
    doc = api["Document"]()
    props = doc.core_properties
    props.title = "测试用例清单 %s" % (meta.get("version") or "")
    props.author = "sandboxbenchlab 测试平台"
    props.comments = "由 sandboxbenchlab 测试平台按用例库与当前档位导出"

    W._setup_page(doc, api, meta.get("version") or "-", meta.get("device") or "-",
                  header_left="测试用例　·　%s" % (meta.get("platform") or "sandboxbenchlab 测试平台"),
                  header_right="v%s" % (meta.get("version") or "-"))
    _cover(doc, api, meta)

    # 目录条目与正文标题同一份字符串，避免对不上号
    entries = []
    for g in meta["groups"]:
        entries.append((1, "3.%d %s（%d 条）" % (g["no"], g["name"], len(g["cases"]))))
        for c in g["cases"]:
            entries.append((2, "%s %s" % (c["no"], c["name"])))
    W._toc_page(doc, api, entries)

    for gi, g in enumerate(meta["groups"]):
        h = doc.add_heading("3.%d %s（%d 条）" % (g["no"], g["name"], len(g["cases"])),
                            level=1)
        h.paragraph_format.page_break_before = gi > 0
        h.paragraph_format.keep_with_next = True
        W._Writer(doc, api).par(g.get("desc") or "", size=9, color=W.C_DIM, after=8)
        for ci, c in enumerate(g["cases"]):
            _case_block(doc, api, c, ci == 0)

    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    doc.save(out_path)
    return out_path
