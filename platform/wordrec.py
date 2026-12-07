#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wordrec.py — 把「测试记录」导出成 .docx，并转成 .pdf。

record.html 仍是主交付物；这里只是同一份内容的 Word / PDF 载体，供走签批/归档流程。
内容全部取自 record 的同一组函数（context / result_model / _steps / _expect /
_cmd_of / _walk_files / _shots_html 的同一批字段），不另算一套判定口径，
所以两边的编号、结论措辞、截图与图注天然一致。

版式（按使用者确认的口径）：

  · 每条用例另起一页
  · 截图按 14 cm 宽插入（表格内容列 14.4 cm，A4 页边距 2 cm）
  · 备注只列附件清单；脚本前 40 行放在「测试记录」行，日志全文留在附件包

依赖 python-docx（RHEL: python3-docx / Debian: python3-docx）。缺失时不抛到
调用方，由 server 侧给出可读的提示。

PDF 由同一份 .docx 经 LibreOffice 无头转换得到——不另写一套 PDF 排版，
否则「Word 版」和「PDF 版」迟早会讲出两个版本的事实。缺 LibreOffice 时
只影响 PDF 按钮，Word / HTML / 附件包照常。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

import record
import device_profile

SCRIPT_LINES_W = 40         # Word 里脚本摘录行数（HTML 版是 18 行）
IMAGE_W_CM = 14.0           # 截图宽度，等于表格内容列宽减内边距
COL_LABEL_CM = 2.6
COL_VALUE_CM = 14.4
PAGE_W_CM, PAGE_H_CM = 21.0, 29.7      # A4
MARGIN_CM = 2.0

F_CN = "宋体"
F_HEAD = "黑体"
F_MONO = "Consolas"

FILL_LABEL = "F2F3F5"
FILL_CODE = "F5F5F6"
FILL_HEAD = "EDF1F7"

C_INK = (0x1A, 0x1A, 0x1A)
C_DIM = (0x59, 0x59, 0x59)
C_CODE = (0x33, 0x33, 0x33)

VERDICT_COLOR = {
    "PASS": (0x1B, 0x7F, 0x4B),
    "LIMITED": (0x8A, 0x5A, 0x00),
    "FAIL": (0xB4, 0x23, 0x18),
    "BLOCKED": (0x5A, 0x5A, 0x5A),
    "NOT_RUN": (0x5A, 0x5A, 0x5A),
    "NA": (0x5A, 0x5A, 0x5A),
}


# ------------------------------------------------------------------ 依赖

def _docx():
    """延迟导入：没装 python-docx 时给出可操作的报错，而不是 ImportError 栈。"""
    try:
        import docx  # noqa: F401
        from docx import Document
        from docx.shared import Pt, Cm, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
        from docx.enum.table import WD_TABLE_ALIGNMENT
        from docx.oxml.ns import qn
        from docx.oxml import OxmlElement
    except ImportError:
        raise RuntimeError(
            "未安装 python-docx，无法导出 Word。"
            "RHEL: dnf install python3-docx；Debian/Ubuntu: apt-get install python3-docx")
    return {"Document": Document, "Pt": Pt, "Cm": Cm, "RGBColor": RGBColor,
            "WD_ALIGN_PARAGRAPH": WD_ALIGN_PARAGRAPH,
            "WD_TAB_ALIGNMENT": WD_TAB_ALIGNMENT,
            "WD_TABLE_ALIGNMENT": WD_TABLE_ALIGNMENT,
            "qn": qn, "OxmlElement": OxmlElement}


# ------------------------------------------------------------------ 排版原语

def _set_font(run, api, font=F_CN, size=10.5, bold=False, color=None, mono=False):
    name = F_MONO if mono else font
    run.font.name = name
    run.font.size = api["Pt"](size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = api["RGBColor"](*color)
    rPr = run._element.get_or_add_rPr()
    rf = rPr.find(api["qn"]("w:rFonts"))
    if rf is None:
        rf = api["OxmlElement"]("w:rFonts")
        rPr.append(rf)
    rf.set(api["qn"]("w:ascii"), name)
    rf.set(api["qn"]("w:hAnsi"), name)
    # 等宽块里的中文注释仍用宋体，否则 Word 会挑一个随机的中文字体补位；
    # 其余情况中文字体跟西文走（标题要黑体、正文要宋体），不能一律覆盖成宋体。
    rf.set(api["qn"]("w:eastAsia"), F_CN if mono else font)


def _shade_par(p, api, fill):
    pPr = p._p.get_or_add_pPr()
    shd = api["OxmlElement"]("w:shd")
    shd.set(api["qn"]("w:val"), "clear")
    shd.set(api["qn"]("w:color"), "auto")
    shd.set(api["qn"]("w:fill"), fill)
    pPr.append(shd)


def _shade_cell(cell, api, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = api["OxmlElement"]("w:shd")
    shd.set(api["qn"]("w:val"), "clear")
    shd.set(api["qn"]("w:color"), "auto")
    shd.set(api["qn"]("w:fill"), fill)
    tcPr.append(shd)


def _field(par, api, instr, placeholder="1", size=8, color=C_DIM):
    """插入一个 Word 域（目录 / 页码）。打开文档后需要「更新域」才会算出结果。"""
    r1 = par.add_run()
    fc = api["OxmlElement"]("w:fldChar")
    fc.set(api["qn"]("w:fldCharType"), "begin")
    r1._r.append(fc)

    r2 = par.add_run()
    it = api["OxmlElement"]("w:instrText")
    it.set(api["qn"]("xml:space"), "preserve")
    it.text = instr
    r2._r.append(it)

    r3 = par.add_run()
    fs = api["OxmlElement"]("w:fldChar")
    fs.set(api["qn"]("w:fldCharType"), "separate")
    r3._r.append(fs)

    r4 = par.add_run(placeholder)
    _set_font(r4, api, size=size, color=color)

    r5 = par.add_run()
    fe = api["OxmlElement"]("w:fldChar")
    fe.set(api["qn"]("w:fldCharType"), "end")
    r5._r.append(fe)


class _Writer(object):
    """往 Document 或表格单元格里写字；单元格复用第一个空段落，避免多出空行。"""

    def __init__(self, container, api, cell=False):
        self.c = container
        self.api = api
        self._first = cell

    def par(self, text=None, size=10.5, bold=False, font=F_CN, color=C_INK,
            align=None, before=0, after=2, mono=False, indent=None):
        if self._first:
            p = self.c.paragraphs[0]
            self._first = False
        else:
            p = self.c.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = self.api["Pt"](before)
        pf.space_after = self.api["Pt"](after)
        pf.line_spacing = 1.18
        if indent:
            pf.left_indent = self.api["Cm"](indent)
        if align is not None:
            p.alignment = align
        if text:
            _set_font(p.add_run(text), self.api, font, size, bold, color, mono)
        return p

    def code(self, text, size=8.0):
        """代码块：逐行加底纹，行距压到 1.0，读起来像终端里的一段。"""
        body = (text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = body.split("\n")
        while lines and not lines[-1].strip():
            lines.pop()
        for line in (lines or [""]):
            p = self.par(None, after=0)
            pf = p.paragraph_format
            pf.space_before = self.api["Pt"](0)
            pf.line_spacing = 1.0
            pf.left_indent = self.api["Cm"](0.15)
            pf.right_indent = self.api["Cm"](0.15)
            _shade_par(p, self.api, FILL_CODE)
            _set_font(p.add_run(line if line.strip() else " "), self.api,
                      size=size, color=C_CODE, mono=True)

    def pic(self, path, width_cm=IMAGE_W_CM):
        p = self.c.add_paragraph()
        p.alignment = self.api["WD_ALIGN_PARAGRAPH"].CENTER
        pf = p.paragraph_format
        pf.space_before = self.api["Pt"](6)
        pf.space_after = self.api["Pt"](2)
        p.add_run().add_picture(path, width=self.api["Cm"](width_cm))
        return p

    def note(self, text, size=8.0, color=C_DIM, align=None, after=2):
        return self.par(text, size=size, color=color, align=align, after=after)


def _collapse_trailing_par(cell, api):
    """表格后面那个必需的空段落压到 1pt 高。

    python-docx 补的段落继承 Normal 的 10.5pt 行高，表格与下一个标题之间
    会空出约 1cm，看上去像漏了内容。这里把它压扁，结构合法但几乎不占位。
    """
    kids = [k for k in cell._tc if k.tag != api["qn"]("w:tcPr")]
    if not kids or kids[-1].tag != api["qn"]("w:p"):
        cell.add_paragraph()
        kids = [k for k in cell._tc if k.tag != api["qn"]("w:tcPr")]
    p = kids[-1]
    qn = api["qn"]
    pPr = p.find(qn("w:pPr"))
    if pPr is None:
        pPr = api["OxmlElement"]("w:pPr")
        p.insert(0, pPr)
    sp = api["OxmlElement"]("w:spacing")
    sp.set(qn("w:before"), "0")
    sp.set(qn("w:after"), "0")
    sp.set(qn("w:line"), "20")
    sp.set(qn("w:lineRule"), "exact")
    pPr.append(sp)
    r = api["OxmlElement"]("w:r")
    rPr = api["OxmlElement"]("w:rPr")
    sz = api["OxmlElement"]("w:sz")
    sz.set(qn("w:val"), "2")
    rPr.append(sz)
    r.append(rPr)
    p.append(r)


def _add_kv_row(table, api, label):
    row = table.add_row()
    c0, c1 = row.cells
    c0.width = api["Cm"](COL_LABEL_CM)
    c1.width = api["Cm"](COL_VALUE_CM)
    _shade_cell(c0, api, FILL_LABEL)
    p = c0.paragraphs[0]
    p.paragraph_format.space_before = api["Pt"](3)
    p.paragraph_format.space_after = api["Pt"](3)
    _set_font(p.add_run(label), api, F_HEAD, 9.5, True, C_INK)
    return c1


def _new_table(doc, api):
    t = doc.add_table(rows=0, cols=2)
    t.style = doc.styles["Table Grid"]
    t.autofit = False
    t.alignment = api["WD_TABLE_ALIGNMENT"].CENTER
    layout = api["OxmlElement"]("w:tblLayout")
    layout.set(api["qn"]("w:type"), "fixed")
    t._tbl.tblPr.append(layout)
    t.columns[0].width = api["Cm"](COL_LABEL_CM)
    t.columns[1].width = api["Cm"](COL_VALUE_CM)
    return t


# ------------------------------------------------------------------ 各行内容

def _ordered_list(w, items, size=9.5):
    for i, s in enumerate(items, 1):
        w.par("%d. %s" % (i, s), size=size, after=1, indent=0.2)


def _record_cell(w, case, det, base, script_text, api):
    """测试记录：执行命令 → 执行过程（逐轮）→ 关键输出 → 执行脚本摘录。"""
    cmd, meta = record._cmd_of(base)
    driver = (case or {}).get("driver")

    if cmd:
        w.par("执行命令", size=9, bold=True, color=C_DIM, before=0, after=2)
        w.code(cmd, size=8.5)
        if meta:
            w.note(" ".join(x for x in meta if x), size=8)
    elif driver == "manual":
        w.note("人工评审项：不执行命令。按「测试步骤」清单逐条核对，结论登记在「测试结果」。")
    elif driver == "placeholder":
        w.note("本环境不具备条件，未执行（%s）。补齐后可重跑本条。"
               % ((case.get("params") or {}).get("needs") or "缺依赖"))
    else:
        w.note("未找到执行命令记录（cmd.txt）。")

    rounds = det.get("rounds") or []
    if rounds:
        has_base = any(r.get("baseline") is not None for r in rounds)
        w.par("执行过程", size=9, bold=True, color=C_DIM, before=6, after=2)
        w.par("实跑 %d 轮" % len(rounds), size=8, color=C_DIM, after=2)

        cols = 6 if has_base else 5
        mini = w.c.add_table(rows=1, cols=cols)
        mini.style = "Table Grid"
        mini.autofit = False
        # 不设列宽时 python-docx 会均分，5 列等宽会把「轮次」撑得比数字列还宽；
        # 但总宽也不能超过内容列（14.4cm），否则整张表会顶出单元格右边框。
        col_w = [1.8, 2.2, 2.0, 1.6, 4.4] if not has_base \
            else [1.6, 1.9, 1.7, 1.4, 3.8, 3.6]
        for i, cw in enumerate(col_w):
            mini.columns[i].width = api["Cm"](cw)
        head = ["轮次", "状态", "耗时(s)", "退出码", "本轮实测"]
        if has_base:
            head.append("同轮基线（裸机）")
        for i, title in enumerate(head):
            cell = mini.rows[0].cells[i]
            cell.width = api["Cm"](col_w[i])
            _shade_cell(cell, api, FILL_HEAD)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = api["Pt"](1)
            p.paragraph_format.space_after = api["Pt"](1)
            _set_font(p.add_run(title), api, F_HEAD, 8, True, C_INK)

        for r in rounds[:20]:
            row = mini.add_row()
            cells = row.cells
            val = r.get("value")
            if val is None:
                vtxt = "—"
            else:
                vtxt = record._fmt(val)
                smp = r.get("samples") or []
                if len(smp) > 1:
                    vtxt += "（%d 样本）" % len(smp)
            data = ["第 %s 轮" % r.get("seq"), r.get("state") or "-",
                    record._fmt(r.get("seconds")), "—" if r.get("rc") is None else str(r.get("rc")),
                    vtxt]
            if has_base:
                b = r.get("baseline")
                data.append("—" if b is None else record._fmt(b))
            for i, txt in enumerate(data):
                cell = cells[i]
                cell.width = api["Cm"](col_w[i])
                p = cell.paragraphs[0]
                p.paragraph_format.space_before = api["Pt"](0)
                p.paragraph_format.space_after = api["Pt"](0)
                _set_font(p.add_run(txt), api, size=8, mono=(i >= 2))
        # 单元格里表格后面必须跟一个段落，否则 Word 认为结构损坏；
        # 这个段落会被撑成整行高，压扁它。
        _collapse_trailing_par(w.c, api)

    shots = det.get("shots") or []
    if not shots:
        out = record._stdout_of(base)
        if out and out.strip():
            lines = [x for x in out.splitlines() if x.strip()]
            keep = lines[:record.OUT_LINES]
            w.par("关键输出", size=9, bold=True, color=C_DIM, before=6, after=2)
            w.code("\n".join(keep))
            if len(lines) > len(keep):
                w.note("共 %d 行，此处摘录前 %d 行，全文见附件包。"
                       % (len(lines), len(keep)), size=8)
        elif det.get("error"):
            w.par("关键输出", size=9, bold=True, color=C_DIM, before=6, after=2)
            w.code(str(det.get("error")))

    if script_text:
        name, body = script_text
        lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if lines and not lines[-1].strip():
            lines.pop()
        n = len(lines)
        w.par("执行脚本", size=9, bold=True, color=C_DIM, before=6, after=2)
        w.note("scripts/%s · 共 %d 行" % (name, n), size=8)
        w.code("\n".join(lines[:SCRIPT_LINES_W]), size=7.5)
        if n > SCRIPT_LINES_W:
            w.note("其余 %d 行见附件包 scripts/%s。" % (n - SCRIPT_LINES_W, name), size=8)


def _result_cell(w, case, c, det, api):
    r = record.result_model(case, c, det)
    color = VERDICT_COLOR.get(r["verdict"], C_INK)

    p = w.par(None, after=2)
    _set_font(p.add_run("【%s】" % r["verdict"]), api, F_HEAD, 11, True, color)
    if r["metric"]:
        m = r["metric"]
        _set_font(p.add_run("  " + m["label"] + "  "), api, size=9.5, color=C_DIM)
        _set_font(p.add_run(m["value"]), api, F_MONO, 12, True, C_INK)
        if m["unit"]:
            _set_font(p.add_run(" " + m["unit"]), api, size=9.5, color=C_DIM)
    if r["extras"]:
        p2 = w.par(None, after=2)
        txt = "　".join("%s=%s%s" % (k, v, s) for k, v, s in r["extras"])
        _set_font(p2.add_run(txt), api, size=9, color=C_DIM)
    if r["fallback"]:
        w.note(r["fallback"], size=9, after=2)
    if r["reason"]:
        w.par(r["reason"], size=9, color=C_DIM, before=3, after=2)
    if r["layers"]:
        w.par("判定层：%s" % " · ".join("%s=%s" % (k, v) for k, v in r["layers"]),
              size=8.5, color=C_DIM, before=2, after=2)
    if r["match"]:
        w.par("对照预期结果：%s" % r["match"], size=8.5, color=C_DIM, before=2, after=2)

    shots = det.get("shots") or []
    if shots:
        w.par("测试结果截图", size=9, bold=True, color=C_DIM, before=8, after=2)
        n = 0
        for s in shots:
            png = s.get("png")
            if not png or not os.path.exists(png):
                continue
            n += 1
            w.pic(png)
            rng = "、".join("第 %d–%d 行" % (a, b) for a, b in (s.get("ranges") or []))
            cap = ["图 %d" % n, "源文件 %s" % (s.get("src") or "?")]
            if rng:
                cap.append("%s（共 %d 行）" % (rng, int(s.get("total") or 0)))
            cap.append("sha256 %s…" % (s.get("sha256") or "")[:16])
            w.note(" · ".join(cap), size=8,
                   align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=8)


def _memo_cell(w, files, case_folder, api):
    """备注：只列附件清单。日志全文与脚本全文在附件包里，不塞进 Word。"""
    if not files:
        w.note("本用例无独立证据文件。")
        return
    w.par("原始证据 %d 个文件（附件包 %s/）" % (len(files), case_folder),
          size=9, color=C_DIM, after=3)
    for rel, _full, size in files:
        p = w.par(None, after=0)
        p.paragraph_format.left_indent = api["Cm"](0.2)
        _set_font(p.add_run("· " + rel), api, size=8, mono=True, color=C_CODE)
        _set_font(p.add_run("（%s）" % record._size(size)), api, size=8, color=C_DIM)


# ------------------------------------------------------------------ 版面

def _setup_page(doc, api, rid, host, header_left=None, header_right=None):
    sec = doc.sections[0]
    sec.page_width = api["Cm"](PAGE_W_CM)
    sec.page_height = api["Cm"](PAGE_H_CM)
    sec.left_margin = sec.right_margin = api["Cm"](MARGIN_CM)
    sec.top_margin = api["Cm"](2.2)
    sec.bottom_margin = api["Cm"](2.0)
    sec.header_distance = api["Cm"](1.2)
    sec.footer_distance = api["Cm"](1.2)

    normal = doc.styles["Normal"]
    normal.font.name = F_CN
    normal.font.size = api["Pt"](10.5)
    rPr = normal.element.get_or_add_rPr()
    rf = rPr.find(api["qn"]("w:rFonts"))
    if rf is None:
        rf = api["OxmlElement"]("w:rFonts")
        rPr.append(rf)
    rf.set(api["qn"]("w:eastAsia"), F_CN)

    for lvl, size in ((1, 14), (2, 12)):
        st = doc.styles["Heading %d" % lvl]
        st.font.name = F_HEAD
        st.font.size = api["Pt"](size)
        st.font.bold = True
        st.font.color.rgb = api["RGBColor"](*C_INK)
        st.paragraph_format.space_before = api["Pt"](14 if lvl == 1 else 10)
        st.paragraph_format.space_after = api["Pt"](4)
        srPr = st.element.get_or_add_rPr()
        srf = srPr.find(api["qn"]("w:rFonts"))
        if srf is None:
            srf = api["OxmlElement"]("w:rFonts")
            srPr.append(srf)
        srf.set(api["qn"]("w:eastAsia"), F_HEAD)

    # 页眉：左设备、右记录编号，下面一条细线；页脚：第 X 页 共 Y 页
    hp = sec.header.paragraphs[0]
    hp.alignment = api["WD_ALIGN_PARAGRAPH"].LEFT
    # 默认页眉样式带居中制表位（8.25cm），单个 \t 会跳到页中而不是右端；
    # 先清掉继承来的制表位，再补一个贴着右边界的右对齐制表位。
    hst = doc.styles["Header"]
    hpPr = hst.element.get_or_add_pPr()
    for tabs in hpPr.findall(api["qn"]("w:tabs")):
        hpPr.remove(tabs)
    hp.paragraph_format.tab_stops.add_tab_stop(
        api["Cm"](PAGE_W_CM - MARGIN_CM * 2), api["WD_TAB_ALIGNMENT"].RIGHT)
    left = "测试记录　·　被测设备 %s" % host if header_left is None else header_left
    right = rid if header_right is None else header_right
    _set_font(hp.add_run(left), api, size=8, color=C_DIM)
    if right:
        _set_font(hp.add_run("\t%s" % right), api, F_MONO, 8, color=C_DIM)
    pPr = hp._p.get_or_add_pPr()
    bdr = api["OxmlElement"]("w:pBdr")
    bottom = api["OxmlElement"]("w:bottom")
    bottom.set(api["qn"]("w:val"), "single")
    bottom.set(api["qn"]("w:sz"), "6")
    bottom.set(api["qn"]("w:space"), "1")
    bottom.set(api["qn"]("w:color"), "BFBFBF")
    bdr.append(bottom)
    pPr.append(bdr)

    fp = sec.footer.paragraphs[0]
    fp.alignment = api["WD_ALIGN_PARAGRAPH"].CENTER
    _set_font(fp.add_run("第 "), api, size=8, color=C_DIM)
    _field(fp, api, " PAGE ", "1", size=8)
    _set_font(fp.add_run(" 页  共 "), api, size=8, color=C_DIM)
    _field(fp, api, " NUMPAGES ", "1", size=8)
    _set_font(fp.add_run(" 页"), api, size=8, color=C_DIM)


def _title_page(doc, api, ctx, rid):
    w = _Writer(doc, api)
    host = device_profile.label_from_env(ctx["env"], ctx.get("settings")) or "-"
    run = ctx["run"]

    for _ in range(4):
        w.par(None, after=0)
    w.par("测试记录", size=26, bold=True, font=F_HEAD,
          align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=6)
    w.par("TEST RECORD", size=10, color=C_DIM,
          align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=28)

    rows = [
        ("记录编号", rid),
        ("被测设备", host),
        ("测试档位", ctx["tier_name"]),
        ("开始时间", run.get("started_at") or "-"),
        ("结束时间", run.get("finished_at") or "-"),
        ("用例数量", "%d 条" % len(ctx["cases"])),
        ("测试口径", run.get("profile") or "-"),
    ]
    spec = record._cpu_line(ctx["env"])
    if spec:
        rows.append(("设备规格", spec))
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
        _set_font(p0.add_run(k + "："), api, size=10, color=C_DIM)
        p1 = c1.paragraphs[0]
        p1.paragraph_format.space_after = api["Pt"](3)
        _set_font(p1.add_run(str(v)), api, size=10, color=C_INK,
                  mono=(k in ("记录编号",)))

    stat = []
    for k in ("PASS", "LIMITED", "FAIL", "BLOCKED", "NOT_RUN"):
        if ctx["counts"].get(k):
            stat.append("%s %d" % (k, ctx["counts"][k]))
    for _ in range(2):
        w.par(None, after=0)
    w.par("结论分布：%s" % (" · ".join(stat) if stat else "无"), size=9.5,
          color=C_INK, align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=4)
    w.par("本文件按用例逐条记录执行过程与实测值；汇总结论见同一轮次的分析报告。",
          size=8.5, color=C_DIM, align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=0)

    doc.add_page_break()


def _toc_page(doc, api, entries):
    """目录页：TOC 域 + 预置条目。

    纯域在没更新过域的机器上只显示一行占位文字，像坏掉的空页；
    把条目写进域的缓存结果里，打开就能看到结构，更新域后变成带页码的正式目录。
    """
    w = _Writer(doc, api)
    w.par("目　　录", size=16, bold=True, font=F_HEAD,
          align=api["WD_ALIGN_PARAGRAPH"].CENTER, before=12, after=4)
    w.par("页码在 Word 中右键「更新域」后生成；未更新时按下列条目查阅。",
          size=8, color=C_DIM, align=api["WD_ALIGN_PARAGRAPH"].CENTER, after=12)

    if not entries:
        doc.add_page_break()
        return

    last = None
    first = True
    for lvl, text in entries:
        p = w.par(None, after=3)
        p.paragraph_format.left_indent = api["Cm"](0 if lvl == 1 else 0.7)
        if first:
            r1 = p.add_run()
            fc = api["OxmlElement"]("w:fldChar")
            fc.set(api["qn"]("w:fldCharType"), "begin")
            r1._r.append(fc)
            r2 = p.add_run()
            it = api["OxmlElement"]("w:instrText")
            it.set(api["qn"]("xml:space"), "preserve")
            it.text = ' TOC \\o "1-2" \\h \\z \\u '
            r2._r.append(it)
            r3 = p.add_run()
            fs = api["OxmlElement"]("w:fldChar")
            fs.set(api["qn"]("w:fldCharType"), "separate")
            r3._r.append(fs)
            first = False
        _set_font(p.add_run(text), api, size=10 if lvl == 1 else 9.5,
                  bold=(lvl == 1), color=C_INK)
        last = p

    if last is not None:
        r = last.add_run()
        fe = api["OxmlElement"]("w:fldChar")
        fe.set(api["qn"]("w:fldCharType"), "end")
        r._r.append(fe)
    doc.add_page_break()


def _case_block(doc, api, engine, ctx, g, c, first_in_group, title):
    cid = c["case_id"]
    cc = engine.cases.get(cid) or {}
    base = record._case_dir(ctx["run"]["dir"], cid)
    try:
        import json
        with open(os.path.join(base, "metrics.json"), encoding="utf-8") as f:
            det = json.load(f)
    except Exception:  # noqa: BLE001
        det = {}
    det.setdefault("readiness", c.get("readiness"))

    script_text = None
    try:
        doc_desc = record.casedoc.describe(cc)
        name = doc_desc.get("script")
    except Exception:  # noqa: BLE001
        name = None
    if name:
        txt = record._read_text(os.path.join(record.SCRIPTS, name))
        if txt:
            script_text = (name, txt)

    h = doc.add_heading(title, level=2)
    h.paragraph_format.page_break_before = not first_in_group
    h.paragraph_format.keep_with_next = True

    table = _new_table(doc, api)

    cell = _add_kv_row(table, api, "用例编号")
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = api["Pt"](2)
    _set_font(p.add_run(cid), api, F_MONO, 10, True)
    _set_font(p.add_run("　·　%s　·　%s 层　·　阶段 %s" % (
        cc.get("priority") or "-", cc.get("layer") or "-", cc.get("stage") or "-")),
        api, size=8.5, color=C_DIM)

    _Writer(_add_kv_row(table, api, "用例名称"), api, cell=True) \
        .par(c.get("name") or cid, size=9.5)

    _ordered_list(_Writer(_add_kv_row(table, api, "测试步骤"), api, cell=True),
                  record._steps(cc))
    _ordered_list(_Writer(_add_kv_row(table, api, "预期结果"), api, cell=True),
                  record._expect(cc, det))

    _record_cell(_Writer(_add_kv_row(table, api, "测试记录"), api, cell=True),
                 cc, det, base, script_text, api)
    _result_cell(_Writer(_add_kv_row(table, api, "测试结果"), api, cell=True),
                 cc, c, det, api)

    files = record._walk_files(base)
    folder = "%s_%s" % (cid, record._safe_name(c.get("name")))
    _memo_cell(_Writer(_add_kv_row(table, api, "备注"), api, cell=True), files, folder, api)


# ------------------------------------------------------------------ 主入口

def build(engine, rid, run_dir, out_path):
    """生成 .docx 并返回路径。内容与 record.html 同源。"""
    api = _docx()
    ctx = record.context(engine, rid, run_dir)
    Document = api["Document"]

    doc = Document()
    props = doc.core_properties
    props.title = "测试记录 %s" % rid
    props.author = "sandboxbenchlab 测试平台"
    props.comments = "由 sandboxbenchlab 测试平台根据证据目录自动生成"

    host = device_profile.label_from_env(ctx["env"], ctx.get("settings")) or "-"
    _setup_page(doc, api, rid, host)
    _title_page(doc, api, ctx, rid)

    # 目录条目与正文标题用同一份字符串，避免目录和正文对不上号
    plan = []
    entries = []
    for g in ctx["order"]:
        items = sorted(ctx["by_group"][g], key=lambda c: ctx["cid_no"].get(c["case_id"], (9, 0)))
        gno = ctx["gseq"].get(g, 9)
        gname = record.GROUP_NAME.get(g, "其他")
        gtitle = "3.%d %s（%d 条）" % (gno, gname, len(items))
        entries.append((1, gtitle))
        titles = []
        for c in items:
            _g, cno = ctx["cid_no"].get(c["case_id"], (gno, 0))
            t = "3.%s.%s %s" % (gno, cno or "?", c.get("name") or c["case_id"])
            entries.append((2, t))
            titles.append(t)
        plan.append((g, items, gtitle, titles))

    _toc_page(doc, api, entries)

    for gi, (g, items, gtitle, titles) in enumerate(plan):
        h = doc.add_heading(gtitle, level=1)
        h.paragraph_format.page_break_before = gi > 0
        h.paragraph_format.keep_with_next = True
        w = _Writer(doc, api)
        w.par(record.GROUP_DESC.get(g, ""), size=9, color=C_DIM, after=8)
        for ci, c in enumerate(items):
            _case_block(doc, api, engine, ctx, g, c, ci == 0, titles[ci])

    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    doc.save(out_path)
    return out_path


# ------------------------------------------------------------------ PDF

PDF_TIMEOUT = 420           # 50 条用例带 50 张图，冷启动 LibreOffice 约 1 分钟
_SOFFICE_FALLBACK = (
    "/usr/lib64/libreoffice/program/soffice",
    "/usr/lib/libreoffice/program/soffice",
    "/usr/lib64/libreoffice6.4/program/soffice",
    "/opt/libreoffice/program/soffice",
    "/snap/bin/libreoffice",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
)


def find_soffice():
    """找 LibreOffice 的无头转换器，找不到返回 None。"""
    for name in ("soffice", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    for p in _SOFFICE_FALLBACK:
        if os.path.exists(p):
            return p
    return None


def pdf_status():
    """给页面用：能不能出 PDF，用的哪个转换器。"""
    exe = find_soffice()
    return {"ok": bool(exe), "tool": exe or ""}


def to_pdf(docx_path, pdf_path, timeout=PDF_TIMEOUT):
    """把 .docx 转成 .pdf 并落到 pdf_path。

    输出先写临时目录再 os.replace 原子替换：多个请求同时导出同一轮时，
    不会出现「下载到半个 PDF」。每次转换用独立 UserInstallation，
    避免 LibreOffice 的单实例锁把并发请求变成串行或直接失败。
    """
    exe = find_soffice()
    if not exe:
        raise RuntimeError(
            "未找到 LibreOffice，无法导出 PDF。"
            "RHEL: dnf install libreoffice-writer；Debian/Ubuntu: apt-get install libreoffice-writer")
    if not os.path.exists(docx_path):
        raise RuntimeError("源文件不存在：%s" % docx_path)

    out_dir = os.path.dirname(os.path.abspath(pdf_path))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    work = tempfile.mkdtemp(prefix="sandboxbenchlab-pdf-")
    try:
        profile = os.path.join(work, "lo-profile")
        cmd = [exe, "--headless", "--invisible", "--norestore",
               "--nofirststartwizard", "--nolockcheck",
               "-env:UserInstallation=file://" + profile,
               "--convert-to", "pdf:writer_pdf_Export",
               "--outdir", work, docx_path]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError("LibreOffice 转换超时（>%d 秒），请稍后重试" % timeout)
        log = (proc.stdout or b"").decode("utf-8", "replace").strip()

        # LibreOffice 按输入文件名（换扩展名）输出，中文文件名也照搬
        made = os.path.join(work, os.path.splitext(os.path.basename(docx_path))[0] + ".pdf")
        if not os.path.exists(made):
            # 兜底：目录里唯一一个 pdf 也算（某些版本会改写文件名）
            pdfs = [f for f in os.listdir(work) if f.lower().endswith(".pdf")]
            if len(pdfs) == 1:
                made = os.path.join(work, pdfs[0])
        if not os.path.exists(made) or os.path.getsize(made) == 0:
            raise RuntimeError("LibreOffice 未产出 PDF（退出码 %s）%s"
                               % (proc.returncode, ("：" + log) if log else ""))
        shutil.move(made, pdf_path)
        return pdf_path
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    import json
    import sys

    import engine as engine_mod

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rid = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(root, "data", "%s.docx" % rid)
    with open(os.path.join(root, "catalog", "cases_v3.json"), encoding="utf-8") as f:
        catalog = json.load(f)
    eng = engine_mod.Engine(root, catalog)
    run = eng.get_run(rid, brief=True)
    if not run:
        raise SystemExit("run not found: %s" % rid)
    if out.lower().endswith(".pdf"):
        tmp = os.path.join(root, "data", "%s.docx" % rid)
        build(eng, rid, run["dir"], tmp)
        p = to_pdf(tmp, out)
    else:
        p = build(eng, rid, run["dir"], out)
    print(p, os.path.getsize(p))
