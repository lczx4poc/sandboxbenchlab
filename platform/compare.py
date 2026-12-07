#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compare.py — 多份测试结果的横向对比与对比报告。

一次对比的输入是若干「来源」，每个来源已经规整成 runpack 的 schema（见 runpack.py）：

  · 本平台的某一轮 Run（直接取数）
  · 别人机器上导出的附件包（上传后读 00-run.json，老包回退读 metrics.json）

对比只做三件事，不做「综合评分」：

  1. **判定矩阵**：同一用例在不同设备上判成什么。判据是同一套阈值，跨设备可比。
  2. **差异清单**：判定不一致的用例单独拎出来，带上各自的理由——这才是要追的东西。
  3. **指标对照**：同用例同指标的数值与相对差异。数值跨设备**不可直接横比**，
     档位、核数、内存不同，数值本来就该不同；所以这里只给相对关系，并在
     可比性提示里写清「能不能比」。

不给总分、不给排名：方案本来就禁止把不同判定的项目合成一个通过率，
对比更不该发明一个「胜出者」。
"""
from __future__ import annotations

import datetime
import html
import json
import os
import re

import chart
import metrics
import metrics_v3
import runpack

VERDICTS = ("PASS", "LIMITED", "FAIL", "BLOCKED", "NOT_RUN", "NA")
VERDICT_LABEL = {"PASS": "通过", "LIMITED": "受限", "FAIL": "失败",
                 "BLOCKED": "阻断", "NOT_RUN": "未跑", "NA": "不适用"}
# 判定从好到坏：用于「哪一列更差」的判断，避免用字母序猜
RANK = {"PASS": 0, "LIMITED": 1, "FAIL": 2, "BLOCKED": 3, "NOT_RUN": 4, "NA": 5}

METRIC_DIFF_PCT = 5.0       # 相对差异超过这个值才进差异清单


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _e(s):
    return html.escape("" if s is None else str(s))


def _fmt_num(v, unit=""):
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (int, float)):
        if v == 0:
            return "0"
        # 计数类指标（并发密度 4、写入 18000 条）不该显示成 4.000
        if float(v).is_integer() and abs(v) < 1e9:
            return "{:,}".format(int(v))
        if abs(v) >= 1000:
            s = "{:,.1f}".format(v)
        elif abs(v) >= 10:
            s = "{:.2f}".format(v)
        elif abs(v) >= 1:
            s = "{:.3f}".format(v)
        else:
            s = "{:.4f}".format(v)
        return s
    return str(v)


# ------------------------------------------------------------------ 计算

_RID_RE = re.compile(r"^r-\d{4}(\d{2})(\d{2})-(\d{2})(\d{2})")


def _distinguish(label, p, n):
    """同名来源加尾巴：Run 用「月日-时分」，附件包用文件名。

    设备标识本身可能已经是「主机名（描述）」，所以尾巴要接在括号里——
    「cephnode（16核 · 1130-0415）」比「cephnode（16核）（041500）」好认。
    只标 (2) 在两台机器都叫默认名时毫无意义，必须能对上具体哪一轮。
    """
    rid = p.get("run_id") or ""
    m = _RID_RE.match(rid)
    if m:
        tail = "%s%s-%s%s" % m.groups()
    elif rid:
        tail = rid[-6:]
    else:
        src = (p.get("source") or {}).get("label") or ""
        tail = src[:16] if src else str(n)
    if label.endswith("）") and "（" in label:
        return "%s · %s）" % (label[:-1], tail)
    return "%s（%s）" % (label, tail)


def _metric_mod(packs):
    """按包的用例集挑指标口径。

    v2（沙箱 50 条，SB-C03 这种编号）与 v3（CPU 整机 36 项，CPU-RUNTIME-01 这种编号）
    的指标键没有一个是同义的，混用会让两边互相冒充：v2 的 median 是「沙箱内
    延迟中位」，v3 根本没有这个键。所以按包里的 case_set 选模块，不猜。
    """
    if any((p.get("case_set") or "") == "v3" for p in packs):
        return metrics_v3
    return metrics


def compute(packs, labels=None):
    """把若干 pack 合成一份对比数据。纯函数：同样的输入永远同样的输出。"""
    labels = labels or []
    mm = _metric_mod(packs)
    # 标签去重：同一台机器跑了两轮时，两列都叫「cephnode」就分不清哪个是哪个
    raw_labels = []
    for i, p in enumerate(packs):
        dev = p.get("device") or {}
        raw_labels.append((labels[i] if i < len(labels) and labels[i] else
                           dev.get("name") or p.get("run_id") or "来源 %d" % (i + 1)))
    seen = {}
    final_labels = []
    for i, lb in enumerate(raw_labels):
        if lb in seen:
            seen[lb] += 1
            final_labels.append(_distinguish(lb, packs[i], seen[lb]))
        else:
            seen[lb] = 1
            final_labels.append(lb)

    items = []
    for i, p in enumerate(packs):
        env = p.get("env") or {}
        dev = p.get("device") or {}
        tier = p.get("tier") or {}
        label = final_labels[i]
        is_pkg = (p.get("source") or {}).get("kind") == "package"
        items.append({
            "key": ("pkg:" if is_pkg else "run:") + (p.get("run_id") or label),
            "kind": "package" if is_pkg else "run",
            "label": label,
            "run_id": p.get("run_id") or "",
            "device": dev.get("name") or "",
            "started_at": p.get("started_at") or "",
            "finished_at": p.get("finished_at") or "",
            "platform_version": p.get("platform_version") or "",
            "legacy": bool((p.get("source") or {}).get("legacy")),
            "source_label": (p.get("source") or {}).get("label") or "",
            "env": env,
            "tier": tier,
            "gate": p.get("gate") or {},
            "counts": p.get("counts") or {},
            "total": p.get("total") or len(p.get("cases") or []),
        })

    # 用例并集：按 ID 排序（SB-A01 … G03），没有 catalog 也能稳定
    order = {}
    for p in packs:
        for c in (p.get("cases") or []):
            order.setdefault(c["id"], c.get("name") or c["id"])
    rows = []
    for cid in sorted(order):
        cells = []
        for p in packs:
            c = next((x for x in (p.get("cases") or []) if x["id"] == cid), None)
            if not c:
                cells.append({"present": False, "verdict": None, "value": None})
                continue
            m = c.get("metric") or {}
            raw = c.get("metrics") or {}
            # 矩阵里那一格显示哪个数，由 metrics.SPECS 决定（先比值、后绝对值）。
            # 以前是 runpack 随手挑一个，G01 会显示成裸的「96.04」——没名没单位。
            prim = mm.primary_of(cid, raw)
            cells.append({
                "present": True,
                "verdict": c.get("verdict") or "NOT_RUN",
                "reason": c.get("reason") or "",
                "metric": (prim or {}).get("name") or m.get("name") or "",
                "metric_key": (prim or {}).get("key") or m.get("name") or "",
                "value": (prim or {}).get("value") if prim else m.get("value"),
                "unit": (prim or {}).get("unit") or m.get("unit") or "",
                "retention_pct": m.get("retention_pct"),
                "cv_pct": m.get("cv_pct"),
                "samples": m.get("samples"),
                "seconds": c.get("seconds"),
                "metrics": raw,
            })
        # 指标方向：由 checks 的 op 决定，lt/le 表示越小越好
        lower_better = None
        for p in packs:
            c = next((x for x in (p.get("cases") or []) if x["id"] == cid), None)
            for ck in ((c or {}).get("checks") or []):
                if ck.get("op") in ("lt", "le", "lte"):
                    lower_better = True
                    break
                if ck.get("op") in ("gt", "ge", "gte") and lower_better is None:
                    lower_better = False
            if lower_better is not None:
                break
        # 相对差异：以第一份有数值的来源为基准
        base = None
        for cell in cells:
            if cell.get("present") and isinstance(cell.get("value"), (int, float)) and cell["value"]:
                base = cell["value"]
                break
        for cell in cells:
            v = cell.get("value")
            if base and isinstance(v, (int, float)) and v is not None:
                cell["diff_pct"] = round((v - base) * 100.0 / base, 2)
            else:
                cell["diff_pct"] = None
        rows.append({"id": cid, "name": order[cid],
                     "group": cid.split("-")[-1][:1],
                     "cells": cells, "lower_better": lower_better})

    diffs = []
    for r in rows:
        seen = [c for c in r["cells"] if c.get("present")]
        verdicts = {c["verdict"] for c in seen}
        if len(verdicts) > 1:
            diffs.append({"id": r["id"], "name": r["name"], "kind": "verdict",
                          "detail": "判定不一致：" + " / ".join(
                              "%s=%s" % (it["label"], c["verdict"])
                              for it, c in zip(items, r["cells"]) if c.get("present")),
                          "cells": [{"label": items[i]["label"],
                                     "verdict": c.get("verdict"),
                                     "reason": c.get("reason") or ""}
                                    for i, c in enumerate(r["cells"]) if c.get("present")]})
            continue
        vals = [(items[i]["label"], c.get("value"), c.get("diff_pct"))
                for i, c in enumerate(r["cells"])
                if c.get("present") and isinstance(c.get("value"), (int, float))]
        if len(vals) >= 2:
            # 基准为 0 时（如「RSS 增长 0%」）相对差异无定义，全部为 None——
            # 直接 max() 空序列会抛异常，这里给个默认值。
            worst = max((abs(x[2]) for x in vals if x[2] is not None), default=0)
            if worst and worst > METRIC_DIFF_PCT:
                # 基准那一列本来就是 0%，不写出来，否则每条差异都以「+0.0%」开头
                seg = []
                for lab, v, d in vals:
                    unit = (r["cells"][0].get("unit") or "")
                    s = "%s=%s%s" % (lab, _fmt_num(v), (" " + unit) if unit else "")
                    if d and abs(d) >= 0.05:
                        s += "（%+.1f%%）" % d
                    seg.append(s)
                diffs.append({"id": r["id"], "name": r["name"], "kind": "metric",
                              "detail": "；".join(seg),
                              "cells": []})

    warnings = _comparability(items, rows)

    # 指标明细：每例把所有量化指标摊开，不再只留一个代表值
    detail = []
    for r in rows:
        drows = mm.detail_rows(r["id"], [c.get("metrics") or {} for c in r["cells"]])
        if drows:
            detail.append({"id": r["id"], "name": r["name"],
                           "title": mm.title_of(r["id"]) or r.get("name") or "", "rows": drows})

    # 图表：同图同单位，跨表的图不画（画出来是错觉）
    charts = []
    for spec in mm.charts_for(packs, final_labels):
        svg = chart.grouped(spec)
        if svg:
            charts.append(dict(spec, svg=svg))

    return {
        "generated_at": _now(),
        "platform_version": _version(),
        "items": items,
        "rows": rows,
        "diffs": diffs,
        "warnings": warnings,
        "charts": charts,
        "detail": detail,
        "summary": _summary(items, rows, diffs, detail),
    }


def _version():
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _summary(items, rows, diffs, detail=None):
    # 只有「至少两个来源都跑过」的用例才谈得上一致与否。以前把单边有数据的行
    # 也算成「一致」，跨机对比里 48 条没跑过的用例全变成了「一致」——数字好看，
    # 结论是假的。
    multi = [r for r in rows if sum(1 for c in r["cells"] if c.get("present")) >= 2]
    same = sum(1 for r in multi if len({c.get("verdict") for c in r["cells"]
                                       if c.get("present")}) == 1)
    quantified = len(detail or [])
    return {"sources": len(items), "cases": len(rows),
            "comparable": len(multi),
            "consistent": same, "different": len(multi) - same,
            "single_sided": len(rows) - len(multi),
            "diffs": len(diffs),
            # 量化型 = 有数值可比的用例；判定型 = 只有通过/不通过。
            # 报告要显式写出这两个数，否则读者会以为「性能数据没取到」。
            "quantified": quantified, "verdict_only": len(rows) - quantified}


def _comparability(items, rows):
    """能不能直接比——先写清楚，再给表格。用户看报告的第一反应是「哪台更好」，
    但不同档位、不同核数的数值本来就不该相同，不先说清楚就是误导。"""
    out = []
    tiers = {(it["tier"] or {}).get("id") for it in items if (it["tier"] or {}).get("id")}
    if len(tiers) > 1:
        out.append({"level": "warn", "text": "各来源的测试档位不同（%s）。档位只改规模不改判据，"
                    "判定可以横比，数值不能直接横比——只能看相对关系。"
                    % " / ".join(sorted(t for t in tiers if t))})
    if any(it["legacy"] for it in items):
        out.append({"level": "info", "text": "有来源来自旧版附件包（不含 00-run.json），"
                    "设备与档位取自记录封面文字，指标与判定取自包内 metrics.json。"})
    missing = [(it["label"], it["total"]) for it in items if it["total"] and it["total"] < len(rows)]
    if missing:
        out.append({"level": "info", "text": "用例集合不完全一致：" + "；".join(
            "%s 只跑了 %d 条" % (l, n) for l, n in missing) +
            "。缺跑的用例在矩阵里留空，不按失败计。"})
    vers = {it["platform_version"] for it in items if it["platform_version"]}
    if len(vers) > 1:
        out.append({"level": "info", "text": "各来源的平台版本不同（%s）。"
                    "同一条用例的判据若在版本间调整过，差异会混进来。"
                    % " / ".join(sorted(vers))})
    kinds = {(it["env"] or {}).get("env_class") for it in items if (it["env"] or {}).get("env_class")}
    if "x86-vm" in kinds and len(kinds) > 1:
        out.append({"level": "info", "text": "部分来源在虚拟机（x86-vm）上执行：数值只用于验证流程，"
                    "不构成真机的性能结论。"})
    if not out:
        out.append({"level": "ok", "text": "各来源档位与用例集合一致，判定可直接横比。"})
    return out


# ------------------------------------------------------------------ 报告

CSS = """
:root{--ink:#14181f;--ink2:#3d4653;--ink3:#6b7684;--line:#e2e6ec;--line2:#eef1f5;
 --bg:#f6f7f9;--paper:#fff;--brand:#126b4f;--soft:#e8f4ef;--warn:#a8620a;--warnsoft:#fdf3e3;
 --danger:#b42318;--dangersoft:#fdeceb;--info:#1f4f8f;--infosoft:#eaf1fa;
 --mono:Consolas,"SFMono-Regular",Menlo,monospace}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.7 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1280px;margin:0 auto;padding:30px 26px 80px}
h1{font-size:24px;margin:0 0 6px;letter-spacing:-.3px}
h2{font-size:16px;margin:34px 0 10px}
h3{font-size:13px;margin:20px 0 8px;color:var(--ink2)}
.sub{color:var(--ink3);font-size:12.5px;margin:0}
.card{background:var(--paper);border:1px solid var(--line);border-radius:10px;padding:16px 18px}
.note{border-radius:10px;padding:11px 14px;font-size:12.5px;line-height:1.7;margin:10px 0}
.note.ok{background:var(--soft);color:#14513c;border:1px solid #cfe7dd}
.note.warn{background:var(--warnsoft);color:#7a4a08;border:1px solid #f0dcbb}
.note.info{background:var(--infosoft);color:#1b3f6e;border:1px solid #cfe0f5}
.tbl{background:#fff;border:1px solid var(--line);border-radius:10px;overflow:auto}
table{border-collapse:collapse;width:100%;font-size:12.5px;background:#fff}
th{background:#f4f6f9;text-align:left;font-size:11.5px;font-weight:600;color:var(--ink2);padding:9px 12px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:8px 12px;border-bottom:1px solid var(--line2);vertical-align:middle}
tbody tr:last-child td{border-bottom:none}
.mono{font-family:var(--mono);font-size:11.5px}
.dim{color:var(--ink3)}
.v{display:inline-block;padding:1px 8px;border-radius:20px;font-size:11px;font-weight:650;white-space:nowrap}
.v-PASS{background:#e8f4ef;color:#126b4f}
.v-LIMITED{background:#fdf3e3;color:#a8620a}
.v-FAIL{background:#fdeceb;color:#b42318}
.v-BLOCKED{background:#eef0f3;color:#6b7684}
.v-NOT_RUN,.v-NA{background:#f4f6f9;color:#8a94a3}
.v-miss{background:#fbfcfe;color:#c2c9d4}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(210px,1fr))}
.stat{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.stat .l{font-size:11px;color:var(--ink3);letter-spacing:.04em}
.stat .v2{font-size:21px;font-weight:650;line-height:1.3}
.stat .n{font-size:11.5px;color:var(--ink3)}
.bars{display:flex;gap:3px;height:6px;border-radius:4px;overflow:hidden;margin-top:8px;background:var(--line2)}
.bars i{display:block;height:100%}
.b-PASS{background:#1f9c74}.b-LIMITED{background:#e0a12a}.b-FAIL{background:#d0453b}
.b-BLOCKED{background:#9aa5b4}.b-NOT_RUN{background:#c8d0da}
.diff{border-left:3px solid var(--danger);padding:9px 12px;background:#fff;border-radius:0 8px 8px 0;margin:8px 0;border-top:1px solid var(--line);border-right:1px solid var(--line);border-bottom:1px solid var(--line)}
.diff.metric{border-left-color:var(--warn)}
footer{margin-top:40px;color:var(--ink3);font-size:11.5px;border-top:1px solid var(--line);padding-top:12px}
.col-head{font-size:12px}
.col-head b{display:block;font-size:12.5px}
.pos{color:var(--brand)}.neg{color:var(--danger)}
.charts{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(430px,1fr))}
.chart{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px 12px}
.ch-h{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.ch-h b{font-size:13.5px}
.ch-u{font-size:11.5px;color:var(--ink3)}
.ch-l{display:flex;gap:14px;flex-wrap:wrap;font-size:11.5px;color:var(--ink2);margin:7px 0 2px}
.ch-l .lg{display:inline-flex;align-items:center;gap:5px}
.ch-l i{width:9px;height:9px;border-radius:2px;display:inline-block}
.ch-n{font-size:11.5px;color:var(--ink3);line-height:1.65;margin-top:6px;
 border-top:1px dashed var(--line);padding-top:7px}
@media print{.chart{break-inside:avoid}}
"""


def render_html(data):
    its = data["items"]
    n = len(its)
    s = data["summary"]

    head = ["<h1>测试结果横向对比</h1>",
            '<p class="sub">%d 份结果 · 用例 %d 条 · 可对比 %d 条（一致 %d / 不一致 %d）%s · '
            '生成于 %s · 平台 %s</p>'
            % (n, s["cases"], s.get("comparable", s["cases"]),
               s["consistent"], s["different"],
               ("· 仅单边有数据 %d 条" % s["single_sided"]) if s.get("single_sided") else "",
               _e(data["generated_at"]), _e(data["platform_version"]))]

    warn = "".join('<div class="note %s">%s</div>' % (_e(w["level"]), _e(w["text"]))
                   for w in data["warnings"])

    # ---- 参与对象
    env_rows = [
        ("被测设备", lambda it: it["device"] or "-"),
        ("运行编号", lambda it: '<span class="mono">%s</span>' % _e(it["run_id"] or "-")),
        ("系统", lambda it: _e(it["env"].get("os") or "-")),
        ("架构 / 内核", lambda it: '<span class="mono">%s · %s</span>' % (
            _e(it["env"].get("arch") or "-"), _e(it["env"].get("kernel") or "-"))),
        ("CPU", lambda it: _e(_cpu_text(it["env"]))),
        ("内存 / swap", lambda it: _e("%s GiB / %s GiB" % (
            _fmt_num(it["env"].get("mem_total_gib")), _fmt_num(it["env"].get("swap_total_gib"))))),
        ("容器运行时", lambda it: _e(((it["env"].get("runtime") or {}).get("name") or "-"))),
        ("基础镜像", lambda it: '<span class="mono">%s</span>' % _e(it["env"].get("image") or "-")),
        ("测试档位", lambda it: _e((it["tier"] or {}).get("name") or "-")),
        ("开始 / 结束", lambda it: '<span class="mono">%s<br>%s</span>' % (
            _e(it["started_at"] or "-"), _e(it["finished_at"] or "-"))),
        ("环境判定", lambda it: _e(it["env"].get("env_class") or "-") +
         ("（虚拟机）" if it["env"].get("sim") else "")),
        ("来源", lambda it: "附件包" + ("（旧版）" if it["legacy"] else "") if it["kind"] == "package" else "本平台 Run"),
        ("来源文件", lambda it: '<span class="mono">%s</span>' % _e(it.get("source_label") or "—")),
    ]
    env_tbl = ['<div class="tbl"><table><thead><tr><th style="width:130px">项目</th>']
    for it in its:
        env_tbl.append('<th class="col-head"><b>%s</b>%s</th>' % (
            _e(it["label"]), ('<span class="dim">%s</span>' % _e(it["run_id"])) if it["run_id"] else ""))
    env_tbl.append("</tr></thead><tbody>")
    for label, fn in env_rows:
        env_tbl.append('<tr><td class="dim">%s</td>%s</tr>' % (
            _e(label), "".join("<td>%s</td>" % fn(it) for it in its)))
    env_tbl.append("</tbody></table></div>")

    # ---- 结论分布
    cards = []
    for it in its:
        c = it["counts"] or {}
        total = sum(c.get(k, 0) for k in VERDICTS) or it["total"] or 1
        bars = "".join('<i class="b-%s" style="width:%.2f%%"></i>' % (k, c.get(k, 0) * 100.0 / total)
                       for k in VERDICTS if c.get(k))
        cards.append('<div class="stat"><div class="l">%s</div><div class="v2">%d <span class="n">条</span></div>'
                     '<div class="bars">%s</div><div class="n" style="margin-top:6px">%s</div></div>'
                     % (_e(it["label"]), it["total"],
                        bars or '<i class="b-NOT_RUN" style="width:100%"></i>',
                        " · ".join("%s %d" % (k, c[k]) for k in VERDICTS if c.get(k)) or "无结论"))

    # ---- 判定矩阵
    mat = ['<div class="tbl"><table><thead><tr><th style="width:78px">编号</th>'
           '<th style="width:26%%">用例</th>']
    for it in its:
        mat.append('<th style="width:%dpx">%s</th>' % (max(96, int(760 / max(n, 1))), _e(it["label"])))
    mat.append("</tr></thead><tbody>")
    for r in data["rows"]:
        cells = []
        for c in r["cells"]:
            if not c.get("present"):
                cells.append('<td><span class="v v-miss">缺跑</span></td>')
                continue
            v = c["verdict"]
            val = ""
            if isinstance(c.get("value"), (int, float)):
                val = '<div class="mono dim">%s%s</div>' % (
                    _fmt_num(c["value"]), (" " + c["unit"]) if c.get("unit") else "")
            cells.append('<td><span class="v v-%s">%s</span>%s</td>'
                         % (_e(v), _e(VERDICT_LABEL.get(v, v)), val))
        mat.append('<tr><td class="mono">%s</td><td>%s</td>%s</tr>'
                   % (_e(r["id"]), _e(r["name"]), "".join(cells)))
    mat.append("</tbody></table></div>")

    # ---- 差异清单
    diffs = []
    for d in data["diffs"]:
        if d["kind"] == "verdict":
            body = "".join('<div class="dim">%s：%s%s</div>' % (
                _e(c["label"]), _e(c["verdict"]),
                ("（%s）" % _e(c["reason"][:120])) if c.get("reason") else "") for c in d["cells"])
            diffs.append('<div class="diff"><b>%s %s</b>　判定不一致<div style="margin-top:4px">%s</div></div>'
                         % (_e(d["id"]), _e(d["name"]), body))
        else:
            diffs.append('<div class="diff metric"><b>%s %s</b>　数值差异超过 %.0f%%'
                         '<div class="dim" style="margin-top:4px">%s</div></div>'
                         % (_e(d["id"]), _e(d["name"]), METRIC_DIFF_PCT, _e(d["detail"])))

    # ---- 性能图表
    chs = []
    for c in data.get("charts") or []:
        legend = "".join('<span class="lg"><i style="background:%s"></i>%s</span>'
                         % (_e(s.get("color") or "#2f7d5f"), _e(s.get("label") or ""))
                         for s in c.get("series") or [])
        chs.append('<div class="chart"><div class="ch-h"><b>%s</b>'
                   '<span class="ch-u">%s</span></div><div class="ch-l">%s</div>'
                   '%s<div class="ch-n">%s</div></div>'
                   % (_e(c["title"]), _e(c.get("unit") or ""), legend,
                      c.get("svg") or "", _e(c.get("note") or "")))
    s = data["summary"]
    ch_head = ('<p class="sub" style="margin-bottom:10px">%d 条用例有量化指标，画出 %d 张图；'
               '其余 %d 条是判定型（有/无、成功/失败），本来就没有数值可比，不是漏了数据。'
               '同图同单位，柱越接近说明两边越像；虚线空位表示该来源没跑这条用例。</p>'
               % (s.get("quantified", 0), len(chs), s.get("verdict_only", 0)))

    # ---- 指标明细（每条用例的全部量化指标）
    det = ['<div class="tbl"><table><thead><tr><th style="width:74px">编号</th>'
           '<th style="width:19%">用例</th><th>指标</th><th style="width:78px">单位</th>']
    for it in its:
        det.append('<th style="text-align:right">%s</th>' % _e(it["label"]))
    det.append("</tr></thead><tbody>")
    for d in data.get("detail") or []:
        n = len(d["rows"])
        for i, row in enumerate(d["rows"]):
            lead = ""
            if i == 0:
                lead = ('<td class="mono" rowspan="%d" style="vertical-align:top">%s</td>'
                        '<td rowspan="%d" style="vertical-align:top">%s%s</td>'
                        % (n, _e(d["id"]), n, _e(d["name"]),
                           ('<div class="dim" style="font-size:11.5px">%s</div>'
                            % _e(d["title"]))
                           if d.get("title") and d["title"] != d["name"] else ""))
            base = next((v for v in row["values"]
                         if isinstance(v, (int, float)) and not isinstance(v, bool)), None)
            tds = []
            for v in row["values"]:
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    tds.append('<td class="dim" style="text-align:right">-</td>')
                    continue
                arrow = ""
                if base and v != base:
                    d_pct = (v - base) * 100.0 / base
                    if abs(d_pct) >= 0.5 and row["dir"]:
                        better = (d_pct < 0) if row["dir"] == "down" else (d_pct > 0)
                        arrow = ('<span class="%s" style="font-size:11px"> %+.1f%%</span>'
                                 % ("pos" if better else "neg", d_pct))
                tds.append('<td class="mono" style="text-align:right">%s%s</td>'
                           % (_fmt_num(v), arrow))
            det.append('<tr>%s<td>%s</td><td class="dim">%s</td>%s</tr>'
                       % (lead, _e(row["label"]), _e(row["unit"] or "-"), "".join(tds)))
    det.append("</tbody></table></div>")
    if not data.get("detail"):
        det = ['<div class="note info">没有任何一条用例产出量化指标，本次只能比判定。</div>']

    # ---- 门禁
    gate = ['<div class="tbl"><table><thead><tr><th style="width:130px">项目</th>']
    for it in its:
        gate.append("<th>%s</th>" % _e(it["label"]))
    gate.append("</tr></thead><tbody>")
    for key, label in (("pass", "PASS"), ("warn", "WARN"), ("fail", "FAIL"), ("na", "不适用")):
        gate.append('<tr><td class="dim">%s</td>%s</tr>' % (label, "".join(
            '<td class="mono">%s</td>' % _e((it["gate"] or {}).get(key, "-")) for it in its)))
    gate.append("</tbody></table></div>")

    foot = ('<footer>本对比报告由 sandboxbenchlab 测试平台自动生成 · %s · '
            '判据阈值不随档位变化，数值随档位与机器规格变化。<br>'
            '结论只做分层对照，不合成总分、不排名：不同判定的项目不能相加。</footer>'
            % _e(data["generated_at"]))

    return "".join([
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">",
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
        "<title>测试结果横向对比 %s</title><style>%s</style></head><body><div class=\"wrap\">"
        % (_e(data["generated_at"]), CSS),
        "".join(head), warn,
        "<h2>一、参与对比的测试结果</h2>", "".join(env_tbl),
        "<h2>二、结论分布</h2>", '<div class="grid">%s</div>' % "".join(cards),
        "<h2>三、性能指标对比</h2>", ch_head,
        ('<div class="charts">%s</div>' % "".join(chs) if chs else
         ('<div class="note warn">有两边都取到数的用例（%d 条），但它们的指标不在'
          '「同单位可画」清单里，所以这一节没出图——不等于没有量化结果，'
          '数值见第六节指标明细。</div>' % s.get("quantified", 0)
          if s.get("quantified") else
          '<div class="note info">各来源都没有量化指标，本次只能比判定。'
          '旧版附件包只带单个指标，重新导出一次就能出图。</div>')),
        "<h2>四、判定矩阵</h2>",
        '<p class="sub" style="margin-bottom:8px">同一用例在不同设备上判成什么。'
        '判据是同一套阈值，判定可以横比；括号里的数值受档位与机器规格影响，只作参考。</p>',
        "".join(mat),
        "<h2>五、差异清单（%d 项）</h2>" % len(data["diffs"]),
        ('<p class="sub" style="margin-bottom:8px">判定不一致的用例全部列出；'
         '判定一致但数值相对差异超过 %.0f%% 的也列出。</p>' % METRIC_DIFF_PCT),
        ("".join(diffs) if diffs else
         '<div class="note ok">没有判定差异，也没有超过 %.0f%% 的数值差异。</div>' % METRIC_DIFF_PCT),
        "<h2>六、指标明细</h2>",
        '<p class="sub" style="margin-bottom:8px">每条用例的全部量化指标，按「先比值、后绝对值」排列。'
        '百分数是相对第一个有值来源的差异；箭头颜色按该指标的判据方向：绿色表示更好，红色表示更差。</p>',
        "".join(det),
        "<h2>七、环境门禁对照</h2>", "".join(gate),
        foot, "</div></body></html>",
    ])


def _cpu_text(env):
    p, l = env.get("cpus_physical"), env.get("cpus_logical")
    if p and l and p != l:
        return "%d 物理核 / %d 逻辑核" % (p, l)
    if p or l:
        return "%d 核%s" % (p or l, "（超线程关闭）" if env.get("cpus_smt") is False else "")
    return "-"


# ------------------------------------------------------------------ 落盘

def save(data, out_dir):
    """对比结果落盘：.json 给页面读，.html 给人看/下载。

    id 精确到秒，同一秒里连着做两次对比会撞名、后一份覆盖前一份——
    所以撞了就加序号，而不是让一次对比从历史里凭空消失。
    """
    os.makedirs(out_dir, exist_ok=True)
    base = "c-%s" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    cid, n = base, 1
    while os.path.exists(os.path.join(out_dir, "%s.json" % cid)):
        n += 1
        cid = "%s-%d" % (base, n)
    jp = os.path.join(out_dir, "%s.json" % cid)
    hp = os.path.join(out_dir, "%s.html" % cid)
    data = dict(data, id=cid)
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(hp, "w", encoding="utf-8") as f:
        f.write(render_html(data))
    return {"id": cid, "json": jp, "html": hp}


def loads(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_any(path):
    """本平台 Run 的证据目录 / 附件包 zip → pack。"""
    if os.path.isdir(path):
        return runpack.read_dir(path)
    if zipfile_is_zip(path):
        return runpack.read_zip(path)
    raise RuntimeError("不认识的来源：%s" % path)


def zipfile_is_zip(path):
    import zipfile
    return zipfile.is_zipfile(path)
