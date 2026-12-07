#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""caselist_xlsx.py — 用例清单导成 .xlsx，只用标准库。

运行环境是标准库 + python-docx，为导一张表装 openpyxl 不划算，所以这里直接
写 OOXML（zip 里几个 XML）。只实现用到的部分：内联字符串、固定列宽、按内容
估算行高、冻结表头、自动筛选、横向一页宽打印。

表格不插"分组分隔行"：分组写进「分组」列，每行自包含，用户可以直接筛选、
排序、做透视，也不会因为插入合并行把自动筛选弄乱。
"""
from __future__ import annotations

import datetime
import zipfile
from xml.sax.saxutils import escape

CT = "http://schemas.openxmlformats.org/package/2006/content-types"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"

# 样式索引，与 styles.xml 的 cellXfs 顺序一一对应
S_BASE, S_TITLE, S_HEAD, S_BODY, S_CENTER, S_NOTE, S_META = range(7)


def _t(s):
    """XML 文本：转义 + 去掉 XML 1.0 不允许的控制字符（stdout 里常有）。"""
    s = "" if s is None else str(s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = "".join(ch for ch in s if ch == "\n" or ch == "\t" or ch >= " ")
    return escape(s)


def _col(n):
    """1 → A，27 → AA。"""
    out = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _wrap_lines(text, width):
    """估算一格文字要占几行：汉字按 2 个字符宽，扣掉单元格内边距。"""
    avail = max(4.0, float(width) - 1.2)
    n = 0
    for seg in ("" if text is None else str(text)).split("\n"):
        w = sum(2 if ord(ch) > 127 else 1 for ch in seg)
        n += max(1, int(w // avail) + (1 if w % avail else 0))
    return max(1, n)


class _Sheet(object):
    def __init__(self, name, widths, header=None, freeze=True,
                 autofilter=True, fit_width=True):
        self.name = name
        self.widths = widths
        self.header = header
        self.freeze = freeze
        self.autofilter = autofilter
        self.fit_width = fit_width
        self.rows = []          # [(cells, height|None)]
        if header:
            self.rows.append(([(h, S_HEAD) for h in header], 30))

    def add(self, cells, height=None):
        self.rows.append((list(cells), height))
        return self

    def xml(self, selected=False):
        ncol = len(self.widths)
        out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
               '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">']
        out.append('<sheetPr><pageSetUpPr fitToPage="%d"/></sheetPr>'
                   % (1 if self.fit_width else 0))
        out.append('<dimension ref="A1:%s%d"/>' % (_col(ncol), max(1, len(self.rows))))
        view = '<sheetView workbookViewId="0"%s>' % (' tabSelected="1"' if selected else "")
        if self.freeze and self.header:
            view += ('<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
                     '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/>')
        out.append('<sheetViews>%s</sheetViews>' % (view + "</sheetView>"))
        out.append('<sheetFormatPr defaultRowHeight="18"/>')

        cols = ["<cols>"]
        for i, w in enumerate(self.widths, 1):
            cols.append('<col min="%d" max="%d" width="%.2f" customWidth="1"/>' % (i, i, w))
        cols.append("</cols>")
        out.append("".join(cols))

        rows = ["<sheetData>"]
        for ri, (cells, height) in enumerate(self.rows, 1):
            h = height
            if h is None:
                need = max(_wrap_lines(v, self.widths[ci] if ci < len(self.widths) else 20)
                           for ci, (v, _s) in enumerate(cells)) if cells else 1
                h = min(409, max(18, round(need * 14.6, 1)))
            rows.append('<row r="%d" ht="%.1f" customHeight="1">' % (ri, h))
            for ci, (val, style) in enumerate(cells, 1):
                ref = "%s%d" % (_col(ci), ri)
                if val is None or val == "":
                    rows.append('<c r="%s" s="%d"/>' % (ref, style))
                elif isinstance(val, (int, float)) and not isinstance(val, bool):
                    rows.append('<c r="%s" s="%d"><v>%s</v></c>' % (ref, style, val))
                else:
                    rows.append('<c r="%s" s="%d" t="inlineStr"><is><t xml:space="preserve">%s</t>'
                                '</is></c>' % (ref, style, _t(val)))
            rows.append("</row>")
        rows.append("</sheetData>")
        out.append("".join(rows))

        if self.autofilter and self.header and len(self.rows) > 1:
            out.append('<autoFilter ref="A1:%s%d"/>' % (_col(ncol), len(self.rows)))
        out.append('<pageMargins left="0.4" right="0.4" top="0.5" bottom="0.5" header="0.3" footer="0.3"/>')
        out.append('<pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="0"/>')
        out.append("</worksheet>")
        return "".join(out)


STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="6">
<font><sz val="10.5"/><name val="宋体"/><charset val="134"/></font>
<font><b/><sz val="10.5"/><color rgb="FF1F2937"/><name val="宋体"/><charset val="134"/></font>
<font><b/><sz val="15"/><color rgb="FF1F2937"/><name val="黑体"/><charset val="134"/></font>
<font><sz val="9"/><color rgb="FF595959"/><name val="宋体"/><charset val="134"/></font>
<font><sz val="10"/><name val="宋体"/><charset val="134"/></font>
<font><b/><sz val="10"/><color rgb="FF126B4F"/><name val="宋体"/><charset val="134"/></font>
</fonts>
<fills count="4">
<fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFF2F4F7"/><bgColor indexed="64"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFEDF3F0"/><bgColor indexed="64"/></patternFill></fill>
</fills>
<borders count="2">
<border><left/><right/><top/><bottom/><diagonal/></border>
<border><left style="thin"><color rgb="FFD8DDE4"/></left><right style="thin"><color rgb="FFD8DDE4"/></right><top style="thin"><color rgb="FFD8DDE4"/></top><bottom style="thin"><color rgb="FFD8DDE4"/></bottom><diagonal/></border>
</borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="7">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment vertical="center"/></xf>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="0" fontId="5" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
</cellXfs>
<cellStyles count="1"><cellStyle name="常规" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""

CASE_COLS = [5, 11, 30, 16, 7, 6, 11, 20, 62, 56, 20, 30]
CASE_HEAD = ["序号", "用例编号", "用例名称", "分组", "优先级", "主层",
             "本机可执行性", "判定方式", "测试步骤", "预期结果", "档位适配", "用例说明"]

LAYER_ROWS = [
    ("执行层", "命令是否跑通、采集项是否齐全：退出码、产物是否存在、缺项须写明原因。"),
    ("数值层", "指标是否达标：与用例门禁阈值比较；含反向判据，如 HPCG 实际时长超过 1800 秒为不合格。"),
    ("质量层", "产物是否可用：召回率、JSON 符合率、残差、格式合法性等业务语义判据。"),
    ("重复性层", "跨轮离散度是否可接受：CV ≤ 5%；超限保留原值，不重跑至合格。"),
    ("生产容量层", "能否稳定承接生产负载：到达率、并发容量、内存与温区是否触顶。"),
]


def _case_sheet(meta):
    sh = _Sheet("用例清单", CASE_COLS, CASE_HEAD)
    n = 0
    for g in meta["groups"]:
        for c in g["cases"]:
            n += 1
            sh.add([
                (n, S_CENTER),
                (c["id"], S_CENTER),
                (c["name"], S_BODY),
                ("%s · %s" % (c["group"], c["group_name"]), S_BODY),
                (c["priority"], S_CENTER),
                (c["layer"], S_CENTER),
                ({"READY": "可执行", "DEGRADED": "降级可跑",
                  "BLOCKED": "不可执行"}.get(c["readiness"], c["readiness"]), S_CENTER),
                (c["judge"], S_BODY),
                ("\n".join("%d) %s" % (i, s) for i, s in enumerate(c["steps"], 1)), S_BODY),
                ("\n".join("%d) %s" % (i, s) for i, s in enumerate(c["expect"], 1)), S_BODY),
                (c["adapt"], S_BODY),
                (c["note"], S_BODY),
            ])
    return sh


def _note_sheet(meta):
    sh = _Sheet("导出口径", [22, 108], ["项目", "说明"],
                freeze=True, autofilter=False, fit_width=True)
    counts = meta.get("counts") or {}
    stat = " · ".join("%s %d" % ({"READY": "可执行", "DEGRADED": "降级",
                                  "BLOCKED": "不可执行"}[k],
                                  counts[k])
                      for k in ("READY", "DEGRADED", "BLOCKED") if counts.get(k)) or "-"
    rows = [
        ("平台", "%s %s" % (meta.get("platform") or "sandboxbenchlab 测试平台", meta.get("version") or "")),
        ("导出时间", meta.get("generated_at") or "-"),
        ("被测设备", meta.get("device") or "-"),
        ("测试档位", meta.get("tier") or "-"),
        ("用例范围", "%s；本机就绪度 %s" % (meta.get("scope") or "-", stat)),
        ("分组覆盖", " · ".join("%s %s %d 条" % (g["id"], g["name"], len(g["cases"]))
                             for g in meta["groups"]) or "-"),
        ("文件内容", "用例定义（步骤与判据），不含执行结果。执行过程与实测值见同一轮次的测试记录。"),
        ("编号规则", "3.组.序：第 3 章为用例，二级为分组，三级为组内序号；按用例库全量顺序编号，"
                     "只导出其中一部分时编号不变，可与测试记录逐条对应。"),
        ("判定层（五层）", "五层定义固定，换用例换机器都不变；每条用例实际产生判据的层不同，"
                          "「主层」只用来说明这条用例主要验哪一层，不代表只判那一层。"),
    ]
    for k, v in LAYER_ROWS:
        rows.append((k, v))
    rows += [
        ("判定方式", "三层：全局策略（CV≤5%、带内 75°C 停载、55°C 入场，全部用例共同生效）+ "
                    "用例门禁（阈值、产物核验、人工确认）+ 报告契约（缺字段则报告拒绝出结论）。"
                    "具体门禁条数写在每条用例的「判定方式」列。"),
        ("结论合成", "五层同时判：执行 / 数值 / 质量 / 重复性 / 生产容量。状态六种："
                    "PASS / LIMITED / FAIL / BLOCKED / NOT_RUN / N/A。"
                    "触发保护性停止（如 75°C 停载）记 LIMITED，不记 FAIL；"
                    "人工门禁未经确认时不给结论。"),
        ("列含义·本机可执行性", "可执行＝条件齐全；不可执行＝条件缺失，或执行引擎尚未接入，原因见「用例说明」。"),
        ("列含义·档位适配", "相对用例库原值被本档位改动的参数，如「轮次 12→6」；「按原值」表示未改。"),
        ("列含义·主层", "用例编写时标注的类别（基础 / 性能 / 稳定性等）；判定层另分五层，见「结论合成」。"),
        ("口径声明", "本表由平台按用例库与当前档位直接生成，未经人工改写；改动用例库后重新导出即可。"),
    ]
    for k, v in rows:
        sh.add([(k, S_META), (v, S_BODY)])
    return sh


def _core_xml(meta):
    now = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
            "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" "
            "xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\" "
            "xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\">"
            "<dc:title>%s</dc:title><dc:creator>%s</dc:creator>"
            "<cp:lastModifiedBy>%s</cp:lastModifiedBy>"
            "<dcterms:created xsi:type=\"dcterms:W3CDTF\">%s</dcterms:created>"
            "<dcterms:modified xsi:type=\"dcterms:W3CDTF\">%s</dcterms:modified>"
            "</cp:coreProperties>"
            % (_t("测试用例清单 %s" % (meta.get("version") or "")),
               _t(meta.get("platform") or "sandboxbenchlab 测试平台"),
               _t(meta.get("platform") or "sandboxbenchlab 测试平台"), now, now))


def build(meta, out_path):
    """把 caselist.build() 的结果写成 .xlsx，返回路径。"""
    sheets = [_case_sheet(meta), _note_sheet(meta)]

    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
          '<Types xmlns="%s">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
          '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
          '%s</Types>'
          % (CT, "".join('<Override PartName="/xl/worksheets/sheet%d.xml" '
                         'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                         % (i + 1) for i in range(len(sheets)))))

    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                 '<Relationships xmlns="%s">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                 '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                 '</Relationships>' % REL)

    wb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
          '<bookViews><workbookView activeTab="0"/></bookViews><sheets>%s</sheets></workbook>'
          % "".join('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (_t(s.name), i + 1, i + 1)
                    for i, s in enumerate(sheets)))

    wb_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
               '<Relationships xmlns="%s">%s'
               '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
               '</Relationships>'
               % (REL,
                  "".join('<Relationship Id="rId%d" '
                          'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                          'Target="worksheets/sheet%d.xml"/>' % (i + 1, i + 1)
                          for i in range(len(sheets))),
                  len(sheets) + 1))

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("docProps/core.xml", _core_xml(meta))
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/styles.xml", STYLES)
        for i, s in enumerate(sheets):
            z.writestr("xl/worksheets/sheet%d.xml" % (i + 1), s.xml(selected=(i == 0)))
    return out_path
