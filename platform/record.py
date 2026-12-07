#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""record.py — 生成「测试记录」HTML 与配套附件包。

与 report.py 的分工：

  report.html 是结论导向的汇总报告——一页看完所有用例判了什么、为什么。
  record.html 是过程导向的测试记录——每条用例一张表，按传统测试记录的要求
  逐项填：用例编号 / 用例名称 / 测试步骤 / 预期结果 / 测试记录 / 测试结果 / 备注。

三条原则：

  1. 只写跑出来的东西。测试记录里的命令、退出码、耗时、输出摘录全部来自
     证据目录，不臆造步骤级的「已执行」。
  2. 预期结果来自判据本身（checks 的阈值 + 判定口径），不是事后补的形容词。
  3. 备注里的小文件（<100KB 纯文本）直接内联，超出的给附件包内的相对路径，
     保证这份 HTML 单独发出去也能核对。

附件包按「用例编号_名称」分文件夹，每个用例一个目录，内含该用例的全部
原始证据与本次用到的脚本副本。
"""
from __future__ import annotations

import html
import json
import os
import re
import zipfile

import casedoc
import device_profile
import drivers

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "platform", "scripts")

MEMO_MAX_BYTES = 100 * 1024       # 备注里单个文件内联上限（用户口径：<100k）
MEMO_BUDGET = 8 * 1024 * 1024     # 整份记录的内联总预算，超出后只留清单
OUT_LINES = 24                    # 测试记录里关键输出的摘录行数
SCRIPT_LINES = 18                 # 测试记录里脚本片段行数（全文在备注）

GROUP_NAME = {
    # v3（36 项，11 组）—— 分组 ID 就是编号第一段
    "SYS": "系统与整机画像", "CPU": "处理器与运行时", "MEM": "内存与互连",
    "STOR": "存储", "NET": "网络", "SBX": "沙箱与隔离", "DB": "数据库与中间件",
    "VEC": "检索与推理", "HPC": "高性能计算", "APP": "领域应用", "REL": "稳定性与故障恢复",
    # v2（50 条，A–G 七组）——历史记录仍要能按原名渲染
    "A": "基础测试", "B": "沙箱能力与隔离", "C": "性能损耗",
    "D": "稳定性", "E": "故障与恢复", "F": "证据与审计", "G": "数据库负载",
}

GROUP_DESC = {
    # v3
    "SYS": "这一组只回答「这台机器是什么」，不做合格判定。它同时是其余 35 项的分母——"
           "核数、频率、NUMA 归属、固件与内核版本一旦变化，其他任何数值都失去可比性。",
    "CPU": "基线用固定线程的整数/浮点吞吐，运行时用编译与解释两条路径，构建用真实源码编译。"
           "三者共同的要求是逐线程绑核、重复次数写明、CV 超限保留原值。",
    "MEM": "从带宽、延迟、核间交接、分配器四个角度刻画内存子系统。共同要求是绑定可复现、"
           "CV 逐组报出、超限保留原值。",
    "STOR": "块设备、算法与校验、对象存储、上下文服务四类。前两类可离线自证，"
            "后两类需要本机单卷口径；结论不得外推到共享存储或网络端到端。",
    "NET": "网络必须有独立对端才有端到端结论。无对端时只保留单机协议栈口径，"
           "RDMA 无设备即记 BLOCKED，不用 TCP 回环替代。",
    "SBX": "沙箱运行时的生命周期、隔离与快照恢复是平台侧核心；Agent 回放与代码任务给出"
           "上层负载的可执行证据；RL 只覆盖离散环境与合成 reward。",
    "DB": "PostgreSQL 同时给闭环与开放到达两种口径；Redis 与 Kafka 限定本机单卷/单核形态；"
          "DuckDB 只作研究 QphH，不声称 TPC 认证。",
    "VEC": "FAISS 的召回门槛、ORT 的量化质量、llama.cpp 的 JSON 符合率，三处都是跑通不等于达标；"
           "GPU 两项无设备即 N/A。",
    "HPC": "HPCG 以实际时长 1800 秒为有效门槛，HPL 以残差为合格判据；"
           "两项都是格式合法、数值合规的双重判定。",
    "APP": "五项覆盖图、媒体、金融、EDA、编排，全部为合成或选定问题，用于验证通用性，"
           "不替代业务验收。",
    "REL": "稳定性只对指定配方成立；故障恢复只对私有进程成立。两项都必须保留不利证据，"
           "不能因为别处通过就推定这里通过。",
    # v2
    "A": "只采集不评判：把真实硬件与运行环境如实记录下来，读到即通过。",
    "B": "沙箱该具备的能力逐项验证：生命周期、隔离、配额、密度、网络、安全边界。",
    "C": "同一负载在裸机与沙箱各跑一遍，比保持率与绝对性能。",
    "D": "长时稳定性与泄漏趋势，按档位决定时长。",
    "E": "主动注入故障，看沙箱是否按预期降级、恢复、不越权。",
    "F": "对证据本身做自证：索引、抽样复算、封存只读。",
    "G": "数据库类负载在沙箱内外的吞吐与排队表现。",
}

CSS = """
:root{--ink:#14181f;--ink2:#3d4653;--ink3:#6b7684;--line:#d8dde4;--bg:#fff;
--brand:#126b4f;--warn:#a8620a;--danger:#b42318;--info:#1f4f8f;--thbg:#f2f4f7}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:var(--ink);
font:14px/1.75 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:36px 30px 100px}
.cover{border-bottom:2px solid var(--ink);padding-bottom:22px;margin-bottom:8px}
h1{font-size:27px;margin:0 0 8px;letter-spacing:-.3px}
h2{font-size:17px;margin:44px 0 6px;padding-bottom:6px;border-bottom:1px solid var(--line)}
.gdesc{color:var(--ink3);font-size:12.5px;margin:0 0 16px}
h3{font-size:14.5px;margin:30px 0 10px;color:var(--ink)}
.meta{color:var(--ink3);font-size:12.5px}
.meta b{color:var(--ink2);font-weight:600}
table{width:100%;border-collapse:collapse;background:#fff}
table.kv{border:1px solid var(--ink2);margin:0 0 4px}
table.kv th{width:96px;background:var(--thbg);border:1px solid var(--ink2);
text-align:center;vertical-align:middle;font-weight:600;font-size:13px;padding:8px 6px;color:var(--ink)}
table.kv td{border:1px solid var(--ink2);padding:9px 12px;vertical-align:top;font-size:13px}
td.mono,.mono{font-family:Consolas,Menlo,"Courier New",monospace;font-size:12px}
pre{margin:6px 0;background:#f7f9fb;border:1px solid #e3e8ee;border-radius:3px;
padding:9px 11px;font:11.5px/1.6 Consolas,Menlo,monospace;white-space:pre-wrap;
word-break:break-all;max-height:340px;overflow:auto;color:#22282f}
pre.term{background:#f7f9fb}
.lbl{display:inline-block;min-width:52px;color:var(--ink3);font-size:12px}
ol.steps{margin:2px 0;padding-left:22px}
ol.steps li{margin:3px 0}
.b{display:inline-block;padding:1px 8px;border-radius:3px;font-size:11px;font-weight:700;
font-family:Consolas,monospace}
.PASS{background:#e8f4ef;color:#126b4f}.LIMITED{background:#fdf3e3;color:#a8620a}
.FAIL{background:#fdeceb;color:#b42318}.BLOCKED{background:#eef1f5;color:#5c6673}
.NOT_RUN{background:#eef1f5;color:#5c6673}.NA{background:#eef1f5;color:#5c6673}
.WARN{background:#fdf3e3;color:#a8620a}.NOTE{background:#eef2f8;color:#33507a}
.res{font-size:14px}
.res .val{font-size:16px;font-weight:700;font-family:Consolas,monospace}
.sub{color:var(--ink3);font-size:12px}
table.mini{border:1px solid var(--line);margin:6px 0;font-size:12px}
table.mini th{background:var(--thbg);border:1px solid var(--line);padding:5px 8px;
text-align:left;font-weight:600;font-size:11.5px;color:var(--ink2);white-space:nowrap}
table.mini td{border:1px solid var(--line);padding:5px 8px;vertical-align:top}
details{border:1px solid #e3e8ee;border-radius:3px;background:#fcfdfe;margin:5px 0}
summary{cursor:pointer;padding:5px 9px;font-size:12px;color:var(--ink2);list-style:none}
summary::-webkit-details-marker{display:none}
summary::before{content:"▸ ";color:var(--ink3)}
details[open] summary::before{content:"▾ "}
details .bd{padding:0 9px 8px}
.files{font-size:12px;color:var(--ink2);margin:4px 0 8px}
.files .p{font-family:Consolas,monospace;font-size:11.5px;color:var(--ink3)}
.toc{border:1px solid var(--line);border-radius:4px;padding:12px 18px;margin:18px 0 0;font-size:12.5px;column-count:2;column-gap:34px}
.toc a{color:var(--ink2);text-decoration:none;display:block;padding:1.5px 0}
.toc a:hover{color:var(--brand);text-decoration:underline}
.toc .g{font-weight:600;color:var(--ink);margin-top:6px;break-after:avoid}
.foot{margin-top:46px;border-top:1px solid var(--line);padding-top:14px;
color:var(--ink3);font-size:11.5px}
.note{background:#f7f9fb;border-left:3px solid var(--info);padding:9px 13px;
font-size:12.5px;margin:10px 0;color:var(--ink2)}
figure.shot{margin:8px 0 12px}
figure.shot img{display:block;max-width:100%;height:auto;border:1px solid #2a2f36;border-radius:3px}
figure.shot figcaption{color:var(--ink3);font-size:11.5px;margin-top:5px;
font-family:Consolas,Menlo,monospace;line-height:1.6}
figure.shot figcaption b{color:var(--ink2);font-weight:600}
@media print{body{font-size:12px}.wrap{max-width:none;padding:0}
h2{break-before:auto;page-break-after:avoid}h3{page-break-after:avoid}
table.kv{page-break-inside:auto}details{display:block}details>summary{display:none}
details .bd{display:block}}
"""


def _e(x):
    return html.escape("" if x is None else str(x))


def _badge(v):
    v = v or "-"
    return '<span class="b %s">%s</span>' % (_e(v), _e(v))


def _fmt(x):
    """数字按量级取有效位，避免 16811.69 被写成 1.681e+04。"""
    if x is None:
        return "-"
    if isinstance(x, bool):
        return "是" if x else "否"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        if x != x or x in (float("inf"), float("-inf")):
            return "-"
        if x == int(x) and abs(x) < 1e15:
            return "%d" % int(x)
        a = abs(x)
        if a >= 1000:
            return "%.0f" % x
        if a >= 100:
            return ("%.1f" % x).rstrip("0").rstrip(".")
        if a >= 1:
            return ("%.2f" % x).rstrip("0").rstrip(".")
        return "%.3g" % x
    return str(x)


def _size(n):
    if n >= 1024 * 1024:
        return "%.1f MB" % (n / 1048576.0)
    if n >= 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%d B" % n


def _safe_name(s):
    """目录名清洗：去掉 Windows 非法字符，压缩空白，限长。"""
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (s or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" ._")
    return (s or "unnamed")[:60]


def _read_text(path, limit=None):
    """读文本；二进制或读失败返回 None。"""
    try:
        with open(path, "rb") as f:
            raw = f.read() if limit is None else f.read(limit + 1)
    except OSError:
        return None
    if b"\x00" in raw[:4096]:
        return None
    txt = raw.decode("utf-8", "replace")
    if limit is not None and len(raw) > limit:
        return txt[:limit] + "\n…（已截断，全文见附件包）"
    return txt


def _case_dir(run_dir, cid):
    return os.path.join(run_dir, "20-run", cid)


def _cmd_of(base):
    """取实际执行的命令；bench 型在 r1/cmd.txt。"""
    for rel in ("cmd.txt", os.path.join("r1", "cmd.txt")):
        p = os.path.join(base, rel)
        if os.path.exists(p):
            txt = _read_text(p) or ""
            lines = [x for x in txt.splitlines() if x.strip()]
            if not lines:
                continue
            return lines[0], lines[1:]
    return None, []


def _stdout_of(base):
    for rel in ("stdout", os.path.join("r1", "stdout")):
        p = os.path.join(base, rel)
        if os.path.exists(p):
            return _read_text(p, MEMO_MAX_BYTES)
    return None


def _walk_files(base):
    out = []
    if not os.path.isdir(base):
        return out
    for root, _dirs, files in os.walk(base):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            out.append((os.path.relpath(full, base).replace(os.sep, "/"), full, size))
    out.sort(key=lambda x: x[0])
    return out


# ---------------------------------------------------------------- 各行的渲染

def is_v3_case(case):
    """v3 用例的形态标记：带 run.items（36 项），编号是 CPU-RUNTIME-01 这种两位组码。"""
    case = case or {}
    return bool(((case.get("run") or {}).get("items")) or
                re.match(r"^[A-Z]{2}\d{2}$", str(case.get("id") or "")))


def _steps(case):
    """测试步骤：v3 直接展开 run.items（每步的动作、命令、判据）；
    v2 走 casedoc 的逐步说明。"""
    items = ((case or {}).get("run") or {}).get("items") or []
    if items:
        out = []
        for it in items:
            tag = ""
            if it.get("human"):
                tag = "　［需人工确认］"
            elif it.get("halt"):
                tag = "　［失败即保护性停止］"
            cmd = (it.get("cmd") or "").strip().splitlines()
            head = ("　`%s`" % cmd[0][:96]) if cmd else ""
            out.append("第 %s 步：%s%s%s" % (it.get("no"), it.get("act") or "", tag, head))
        return out
    try:
        doc = casedoc.describe(case or {})
    except Exception:  # noqa: BLE001
        doc = {}
    steps = [s for s in (doc.get("steps") or []) if s]
    return steps or ["按用例定义执行"]


def _expect(case, det):
    """预期结果：把 checks 的阈值正向表述，再接判定口径。"""
    checks_v3 = ((case or {}).get("judge") or {}).get("checks") or []
    if checks_v3 and is_v3_case(case):
        op_txt = {"ge": "≥", "le": "≤", "gt": ">", "lt": "<", "eq": "=", "ne": "≠"}
        out = []
        for ck in checks_v3:
            mode = {"auto": "自动判", "script": "核验器判", "human": "人工判"}.get(
                ck.get("mode"), ck.get("mode"))
            if ck.get("mode") == "auto":
                want = ck.get("v")
                wtxt = ("成立" if want else "不成立") if isinstance(want, bool) else _fmt(want)
                out.append("[%s] %s %s %s%s" % (mode, ck.get("k"),
                                               op_txt.get(ck.get("op"), ck.get("op")),
                                               wtxt,
                                               ("；不满足即：" + ck["msg"]) if ck.get("msg") else ""))
            else:
                out.append("[%s] %s%s" % (mode, ck.get("msg") or ck.get("id"),
                                          ("（不满足即判不通过）" if ck.get("msg") else "")))
        return out
    driver = (case or {}).get("driver")
    if driver == "placeholder":
        needs = (case.get("params") or {}).get("needs") or "缺失的依赖"
        return ["补齐条件后本用例自动转为可执行：%s" % needs,
                "当前环境不满足，本条不产生测量值，结论记为 BLOCKED 并登记缺口"]
    if driver == "manual":
        return ["按「测试步骤」清单逐条核对，全部满足即为通过",
                "任一条不满足即判 FAIL，并在报告中写明具体不符项"]

    params = (det.get("params") or {}) or (case.get("params") or {})
    checks = params.get("checks") or []
    out = []
    mdoc = (case or {}).get("metric_doc") or {}
    for ck in checks:
        k = ck.get("k")
        op = {"ge": "≥", "le": "≤", "gt": ">", "lt": "<", "eq": "=", "ne": "≠"}.get(ck.get("op"), ck.get("op"))
        want = ck.get("v")
        if want is None and ck.get("op") in ("gt",):
            want = 0
        label = (mdoc.get(k) or {}).get("name") or k
        unit = _unit_of((mdoc.get(k) or {}).get("unit"))
        seg = "%s %s %s%s" % (label, op, _fmt(want), (" " + unit) if unit else "")
        if ck.get("msg"):
            seg += "（不满足即：%s）" % ck["msg"]
        out.append(seg)
    jd = (det.get("verdict") or {}).get("judge") or {}
    if jd.get("rule"):
        out.append("判定口径：%s" % jd["rule"])
    if det.get("readiness") in ("DEGRADED", "BLOCKED"):
        out.append("环境就绪度 %s：即使判据全过，结论也不会判 PASS" % det.get("readiness"))
    if not out:
        out = ["本用例无量化判据，按执行是否成功判定"]
    return out


def _steps_table_v3(base, case):
    """v3 的执行过程：每步的命令、退出码、耗时、产物。

    命令与输出都不在这里重写——executor 已把它们落到 sNN/cmd.txt、sNN/stdout，
    这里只按 .progress.json 的顺序摆出来并给出跳转，读到的是原始证据本身。
    """
    prog = {}
    for name in (".progress.json",):
        try:
            with open(os.path.join(base, name), encoding="utf-8") as f:
                prog = json.load(f) or {}
        except Exception:  # noqa: BLE001
            prog = {}
    rows = []
    for st in (prog.get("steps") or []):
        sdir = "s%s" % st.get("no")
        out_bytes = 0
        for fn in ("stdout", "stderr"):
            try:
                out_bytes += os.path.getsize(os.path.join(base, sdir, fn))
            except OSError:
                pass
        rc = st.get("rc")
        mark = "<span class='ok-txt'>0</span>" if rc == 0 else (
            "<span class='bad-txt'>%s</span>" % _e(rc) if rc is not None else "—")
        rows.append("<tr><td class=mono>%s</td><td>%s</td><td class=mono>%s</td>"
                    "<td class=mono>%s</td><td class=mono>%s</td><td class=p>%s/</td></tr>"
                    % (_e(st.get("no")), _e(st.get("act") or ""), mark,
                       _e(_fmt(st.get("seconds"))),
                       (("%.1f KB" % (out_bytes / 1024.0)) if out_bytes >= 1024
                        else ("%d B" % out_bytes)) if out_bytes else "—",
                       _e(sdir)))
    if not rows:
        items = ((case or {}).get("run") or {}).get("items") or []
        return ('<div class=sub>本项未留下逐步执行记录（共 %d 步未执行或未开始）。</div>'
                % len(items))
    return ('<div class=sub>逐步执行记录（命令与输出见附件包中 sNN/ 目录）</div>'
            '<table class=mini><thead><tr><th style="width:44px">步</th><th>动作</th>'
            '<th style="width:60px">退出码</th><th style="width:70px">耗时(s)</th>'
            '<th style="width:80px">输出</th><th style="width:56px">目录</th></tr></thead>'
            '<tbody>%s</tbody></table>' % "".join(rows))


def _record(case, det, base, script_text):
    """测试记录：执行环境 + 执行过程 + 关键输出 + 脚本内容。"""
    if is_v3_case(case):
        out = [_steps_table_v3(base, case)]
        if det.get("parse_note"):
            out.append('<div class=sub>指标提取：%s</div>' % _e(det["parse_note"]))
        if det.get("verify_note"):
            out.append('<div class=sub>核验：%s</div>' % _e(det["verify_note"]))
        if det.get("error"):
            out.append('<div class=sub>执行中断：%s</div>' % _e(det["error"]))
        return "".join(out)
    blocks = []
    cmd, meta = _cmd_of(base)
    driver = (case or {}).get("driver")
    if cmd:
        sub = " ".join(x for x in meta if x)
        blocks.append(
            '<div><span class=lbl>执行命令</span></div><pre class=term>%s</pre>%s'
            % (_e(cmd), ('<div class=sub>%s</div>' % _e(sub)) if sub else ""))
    elif driver == "manual":
        blocks.append('<div class=sub>人工评审项：不执行命令。按「测试步骤」清单逐条核对，'
                      '结论登记在「测试结果」。</div>')
    elif driver == "placeholder":
        blocks.append('<div class=sub>本环境不具备条件，未执行（%s）。补齐后可重跑本条。</div>'
                      % _e((case.get("params") or {}).get("needs") or "缺依赖"))
    else:
        blocks.append('<div class=sub>未找到执行命令记录（cmd.txt）。</div>')

    # 执行过程：每轮的退出码、耗时、实测值与基线
    rounds = det.get("rounds") or []
    if rounds:
        has_base = any(r.get("baseline") is not None for r in rounds)
        rows = []
        for r in rounds[:20]:
            val = r.get("value")
            cell = '<span class=sub>—</span>'
            if val is not None:
                cell = _e(_fmt(val))
                smp = r.get("samples") or []
                if len(smp) > 1:
                    cell += ' <span class=sub>(%d 样本)</span>' % len(smp)
            bcell = ""
            if has_base:
                b = r.get("baseline")
                bcell = "<td class=mono>%s</td>" % (_e(_fmt(b)) if b is not None else "—")
            rows.append("<tr><td>第 %s 轮</td><td>%s</td><td class=mono>%s</td>"
                        "<td class=mono>%s</td><td class=mono>%s</td>%s</tr>" % (
                            _e(r.get("seq")), _e(r.get("state") or "-"),
                            _e(_fmt(r.get("seconds"))), _e(r.get("rc")), cell, bcell))
        head = ("<tr><th>轮次</th><th>状态</th><th>耗时(s)</th><th>退出码</th>"
                "<th>本轮实测</th>%s</tr>" % ("<th>同轮基线（裸机）</th>" if has_base else ""))
        blocks.append(
            '<div style="margin-top:10px"><span class=lbl>执行过程</span>'
            '<span class=sub> 实跑 %d 轮</span></div>'
            '<table class=mini>%s%s</table>' % (len(rounds), head, "".join(rows)))

    # 关键输出：有测试结果截图时，输出文本一律不放——
    # 结果行只留截图一个来源，避免读者去看一段可以被改掉的字。
    # 执行失败（没有截图）时才退回文本摘录，作为失败原因的兜底。
    shots = det.get("shots") or []
    if not shots:
        out = _stdout_of(base)
        if out and out.strip():
            lines = [x for x in out.splitlines() if x.strip()]
            keep = lines[:OUT_LINES]
            tail = ("<div class=sub>共 %d 行，此处摘录前 %d 行，全文见备注与附件包。</div>"
                    % (len(lines), len(keep))) if len(lines) > len(keep) else ""
            blocks.append('<div style="margin-top:10px"><span class=lbl>关键输出</span></div>'
                          '<pre class=term>%s</pre>%s' % (_e("\n".join(keep)), tail))
        elif det.get("error"):
            blocks.append('<div style="margin-top:10px"><span class=lbl>关键输出</span></div>'
                          '<pre class=term>%s</pre>' % _e(det.get("error")))

    # 脚本内容（只放片段；完整脚本在备注与附件包里）
    if script_text:
        name, body = script_text
        lines = body.splitlines()
        n = len(lines)
        head = "\n".join(lines[:SCRIPT_LINES])
        more = ("…（共 %d 行，此处摘录前 %d 行；完整脚本见备注「测试脚本」）"
                % (n, SCRIPT_LINES)) if n > SCRIPT_LINES else ""
        blocks.append(
            '<div style="margin-top:10px"><span class=lbl>执行脚本</span>'
            '<span class=sub>scripts/%s · 共 %d 行</span></div>'
            '<pre>%s%s</pre>' % (_e(name), n, _e(head), _e(("\n" + more) if more else "")))

    return "".join(blocks) if blocks else '<span class=sub>本用例无执行记录</span>'


def _img_b64(path):
    """图片内嵌成 data URI：记录单独发出去也能看图，不依赖附件包。"""
    if not path or not os.path.exists(path):
        return None
    try:
        import base64
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode("ascii")
    except Exception:  # noqa: BLE001
        return None


def _shots_html(shots):
    """截图块。来源文件、行号区间、SHA 一律写在图注里，不压进画面。"""
    out = []
    for i, s in enumerate(shots or [], 1):
        b64 = _img_b64(s.get("png"))
        if not b64:
            continue
        rng = "、".join("第 %d–%d 行" % (a, b) for a, b in (s.get("ranges") or []))
        cap = ["图 %d" % i, "源文件 <b>%s</b>" % _e(s.get("src") or "?")]
        if rng:
            cap.append("%s（共 %d 行）" % (_e(rng), int(s.get("total") or 0)))
        cap.append("sha256 %s…" % _e((s.get("sha256") or "")[:16]))
        out.append('<figure class=shot><img src="data:image/png;base64,%s" alt="%s">'
                   '<figcaption>%s</figcaption></figure>'
                   % (b64, _e("%s 现场输出" % (s.get("src") or "")), " · ".join(cap)))
    return "".join(out)


def _unit_of(u):
    """单位只保留真正的量纲；「1=可达」这类说明文字不往数值后面拼。"""
    u = (u or "").strip()
    if u in ("见列", ""):
        return ""
    if "=" in u or len(u) > 8:
        return ""
    return u


MATCH_TEXT = {"PASS": "符合预期", "LIMITED": "判据全部满足，但结论受环境限制",
              "FAIL": "不符合预期", "BLOCKED": "未测：环境条件缺失",
              "NOT_RUN": "未产生结论", "NA": "本机不适用"}


V3_LAYER_NAME = {"exec": "执行", "value": "数值", "quality": "质量",
                 "repeat": "重复性", "capacity": "容量"}


def _result_model_v3(case, c, det):
    """v3 的结果形态：关键指标取证据契约里的口径，层取五层判定的实际结果。

    与 v2 的区别在这里：v2 的关键指标是「用例指定的那一个键」，v3 是「契约里
    排第一且有值的那个量」——顺序由 metrics_v3.ROWS 定，不在这里挑。
    """
    import metrics_v3 as M

    cid = (case or {}).get("id") or c.get("case_id") or ""
    m = c.get("metrics") or {}
    verdict = c.get("verdict") or "NOT_RUN"
    prim = M.primary_of(cid, m) or {}

    metric = None
    if prim:
        if "text" in prim:
            metric = {"label": prim.get("name") or "",
                      "value": prim["text"], "unit": ""}
        else:
            metric = {"label": prim.get("name") or "",
                      "value": _fmt(prim.get("value")),
                      "unit": prim.get("unit") or ""}

    # 缺数的键也报出来：记录里写「未取到」比不写更接近事实
    extras = []
    for r in M.rows_for(cid, m):
        if len(extras) >= 4:
            break
        if r["missing"]:
            extras.append((r["label"], "未取到", ""))
    fallback = None
    if metric is None and not extras:
        fallback = "本项无数值口径，按门禁结论判定"

    layers = c.get("layers") or {}
    ll = []
    for lid in ("exec", "value", "quality", "capacity", "repeat"):
        st = layers.get(lid)
        if isinstance(st, dict):
            st = st.get("state")
        if st:
            ll.append((V3_LAYER_NAME.get(lid, lid),
                       {"pass": "成立", "fail": "不成立", "pending": "未结论"}.get(st, st)))
    return {"verdict": verdict, "metric": metric, "extras": extras, "fallback": fallback,
            "reason": c.get("reason"), "layers": ll, "match": MATCH_TEXT.get(verdict)}


def result_model(case, c, det):
    """测试结果的纯数据形态：HTML 与 Word 共用，避免两套措辞各自漂移。

    取数规则（性能给值、功能给是否通过）都在这里，渲染层只负责摆放。
    """
    if is_v3_case(case) or is_v3_case(c):
        return _result_model_v3(case, c, det)
    m = c.get("metrics") or {}
    verdict = c.get("verdict") or "NOT_RUN"
    key = (case or {}).get("key_metric") or ""
    mdoc = (case or {}).get("metric_doc") or {}

    metric = None
    if key and key in m:
        metric = {"label": (mdoc.get(key) or {}).get("name") or key,
                  "value": _fmt(m.get(key)),
                  "unit": _unit_of((mdoc.get(key) or {}).get("unit"))}
    elif m.get("metric") and (m.get("value") is not None or m.get("median") is not None):
        # bench 型的聚合结构：metric 是真正的指标名，值在 median/value
        kname = m["metric"]
        metric = {"label": (mdoc.get(key) or {}).get("name")
                           or (mdoc.get(metric) or {}).get("name") or kname,
                  "value": _fmt(m.get("median") if m.get("median") is not None else m.get("value")),
                  "unit": _unit_of(m.get("unit") or (mdoc.get(key) or {}).get("unit"))}

    # 关键补充：保持率、离散度、否决项。上限沿用「整行不超过 4 项」，
    # 否则一条 bench 用例会把七零八碎的字段全铺在结果行上。
    extras = []
    room = 5 - (2 if metric else 1)
    for extra in ("retention_pct", "cv_pct", "p99", "ok_langs", "fail_cnt"):
        if len(extras) >= room:
            break
        if extra in m and extra != key:
            extras.append((extra, _fmt(m.get(extra)), "%" if extra.endswith("_pct") else ""))

    fallback = None
    if metric is None and not extras:
        if verdict == "PASS":
            fallback = "功能项：通过"
        elif verdict in ("BLOCKED", "NOT_RUN"):
            fallback = "无实测值"
        else:
            fallback = "无量化指标，按执行结果判定"

    layers = c.get("layers") or {}
    inv = drivers.layers_involved((det or {}).get("checks"), (det or {}).get("metrics"))
    ll = [(k, layers.get(k)) for k in ("L1", "L2", "L3", "L4")
          if k in inv and layers.get(k)]
    return {"verdict": verdict, "metric": metric, "extras": extras, "fallback": fallback,
            "reason": c.get("reason"), "layers": ll, "match": MATCH_TEXT.get(verdict)}


def _result(case, c, det):
    """测试结果：性能填数值，功能填是否通过，并给出判定层。"""
    r = result_model(case, c, det)
    parts = [_badge(r["verdict"])]

    if r["metric"]:
        metric = r["metric"]
        parts.append('<span class=sub>%s</span> <span class=val>%s</span>%s'
                     % (_e(metric["label"]), _e(metric["value"]),
                        (" " + _e(metric["unit"])) if metric["unit"] else ""))
    for name, val, suffix in r["extras"]:
        parts.append('<span class=sub>%s=%s%s</span>' % (_e(name), _e(val), suffix))
    if r["fallback"]:
        parts.append('<span class=sub>%s</span>' % _e(r["fallback"]))

    if r["reason"]:
        parts.append('<div class=sub style="margin-top:5px">%s</div>' % _e(r["reason"]))
    if r["layers"]:
        parts.append('<div class=sub style="margin-top:4px">判定层：%s</div>'
                     % " · ".join("%s=%s" % (k, v) for k, v in r["layers"]))
    # 对照预期结果的结论口径：读记录的人不必自己把 badge 翻译成「过没过」
    if r["match"]:
        parts.append('<div class=sub style="margin-top:3px">对照预期结果：%s</div>'
                     % _e(r["match"]))

    # 测试结果截图直接放在结果下面：这一行是判定依据，佐证就要贴在它旁边。
    # 图上不带任何说明文字，来源与行号写在图注里。
    shots_html = _shots_html(det.get("shots"))
    if shots_html:
        parts.append('<div style="margin-top:8px"><span class=lbl>测试结果截图</span></div>'
                     + shots_html)
    return '<div class="res">%s</div>' % " ".join(parts)


def _memo(case, c, det, base, files, script_text, case_folder, budget):
    """备注：附件清单 + 小文件内联（脚本与日志都能直接看）。"""
    out = []
    if files:
        out.append('<div class=files>原始证据 %d 个文件 · 附件包路径 '
                   '<span class=p>%s/</span></div>'
                   % (len(files), _e(case_folder)))

    # 脚本永远内联（本身是纯文本且远小于 100k）
    if script_text:
        name, body = script_text
        size = len(body.encode("utf-8"))
        out.append('<details><summary>测试脚本 scripts/%s · %s</summary>'
                   '<div class=bd><pre>%s</pre></div></details>'
                   % (_e(name), _size(size), _e(body)))

    inlined = 0
    for rel, full, size in files:
        if budget[0] <= 0:
            out.append('<div class=sub>内联预算已用尽，其余文件请从附件包获取。</div>')
            break
        tag = '<span class=mono>%s</span><span class=sub> · %s</span>' % (_e(rel), _size(size))
        txt = None
        if size <= MEMO_MAX_BYTES and not rel.lower().endswith((".png", ".jpg", ".jpeg", ".gz", ".zip")):
            txt = _read_text(full)
        if txt is None:
            out.append('<div class=files>%s <span class=sub>· 非文本或超出内联上限，'
                       '见附件包</span></div>' % tag)
            continue
        budget[0] -= len(txt.encode("utf-8"))
        inlined += 1
        if rel.endswith("metrics.json"):
            # 判据与轮次已在上面表格里展开，这里只留折叠层给核对原始 JSON
            out.append('<details><summary>%s</summary><div class=bd><pre>%s</pre></div></details>'
                       % (tag, _e(txt)))
        else:
            out.append('<details><summary>%s</summary><div class=bd><pre>%s</pre></div></details>'
                       % (tag, _e(txt)))
    if not files and not script_text:
        out.append('<span class=sub>本用例无独立证据文件。</span>')
    return "".join(out)


# ---------------------------------------------------------------- 主构建

def _cpu_line(env):
    """设备规格行：物理核与逻辑核都写出来，不让人猜「16 核」是哪种。

    CPU 类用例（C03/C04）的线程数按逻辑核取，开了超线程的机器与同核数
    关超线程的机器，同一份记录上的指标不可直接比。写明 SMT 状态才能判断。
    """
    phys = env.get("cpus_physical") or env.get("cpus")
    logi = env.get("cpus_logical") or env.get("cpus")
    bits = []
    if env.get("cpu_model"):
        bits.append(str(env["cpu_model"]))
    if phys:
        bits.append("物理核 %s" % phys)
    if logi:
        smt = env.get("cpus_smt")
        if smt is None:
            bits.append("逻辑核 %s" % logi)
        else:
            bits.append("逻辑核 %s（%s）" % (logi, "SMT 开" if smt else "SMT 关"))
    if env.get("cpus_quota"):
        bits.append("cgroup 限额 %s 核" % env["cpus_quota"])
    if env.get("mem_total_gib"):
        bits.append("内存 %s GiB" % env["mem_total_gib"])
    return " · ".join(bits)


def context(engine, rid, run_dir):
    """记录与 Word 版共用的装配信息：分组、跨 run 稳定的编号、档位名。

    编号必须按 catalog 的组顺序与组内顺序分配（不按本次执行顺序），否则只跑 B 组
    时 B09 会变成 3.1.9，和历史记录对不上。HTML 与 .docx 是同一份记录的两个载体，
    编号只能有一个来源，所以抽到这里共用。
    """
    run = engine.get_run(rid)
    if not run:
        raise RuntimeError("run not found: %s" % rid)
    env = run.get("env") or {}
    summary = run.get("summary") or {}
    counts = summary.get("counts") or {}
    settings = getattr(engine, "settings", {}) or {}

    cat = getattr(engine, "catalog", None) or {}
    is_v3 = str(cat.get("schema") or "").startswith("sandboxbenchlab.case-catalog/v3")
    cases = [c for c in (run.get("cases") or []) if c.get("verdict") is not None]
    by_group = {}
    for c in cases:
        # case_run 的 group 列可能为空（老记录、或用例目录换过），回退到目录定义，
        # 否则整批用例会被归到「3.9 其他」，章节号就乱了
        g = c.get("group") or (engine.cases.get(c["case_id"]) or {}).get("group") or "?"
        c["group"] = g
        by_group.setdefault(g, []).append(c)
    # v3 的组是两位缩写（HW/MM/IO…），组序由 catalog 给定——照 A–G 排会把
    # 十组全落到兜底序号，记录里章节号与方案对不上。
    gorder = ([g.get("id") for g in (cat.get("groups") or [])] if is_v3
              else ["A", "B", "C", "D", "E", "F", "G"])
    order = [g for g in gorder if g in by_group]
    order += [g for g in sorted(by_group) if g not in order]

    gseq = {g: i + 1 for i, g in enumerate(gorder)}
    cid_no = {}
    _counter = {}
    for cc0 in (getattr(engine, "catalog", None) or {}).get("cases", []):
        g0 = cc0.get("group") or "?"
        _counter[g0] = _counter.get(g0, 0) + 1
        cid_no[cc0["id"]] = (gseq.get(g0, 9), _counter[g0])

    tier_name = "-"
    for c in cases:
        try:
            with open(os.path.join(_case_dir(run_dir, c["case_id"]), "metrics.json"),
                      encoding="utf-8") as f:
                tier_name = json.load(f).get("tier_name") or tier_name
            if tier_name != "-":
                break
        except Exception:  # noqa: BLE001
            continue

    return {"run": run, "env": env, "counts": counts, "settings": settings,
            "cases": cases, "by_group": by_group, "order": order,
            "gseq": gseq, "cid_no": cid_no, "tier_name": tier_name,
            "is_v3": is_v3, "groups": (cat.get("groups") or [])}


def _layer_section_v3():
    """v3 的判定说明：五层 + 三类门禁方式 + 六状态。

    与 v2 的四层不是同一件事，不能共用一份说明：v2 的四层是「判据归属」，
    v3 的五层之外还有「判据怎么得出的」（自动 / 核验器 / 人工）这一维，
    后者决定了结论能不能出，混着讲会让人以为人工项也是算出来的。
    """
    rows = [
        ("执行", "命令是否跑通、产物是否齐", "取决于该例声明的层，由 catalog 指定"),
        ("数值", "指标是否达到门槛", "产物 → 证据契约解析 → 与闸值比"),
        ("质量", "数值达标但仍不可接受的项", "核验器从产物算，或人工看现场"),
        ("容量", "规模上限与余量", "核验器 / 自动判据"),
        ("重复性", "跨轮是否稳定", "全局策略：样本 CV ≤ 5%，超限保留原值"),
    ]
    out = ['<h2 id="layers">判定口径（五层 · 三类门禁 · 六状态）</h2>',
           '<p class=gdesc>36 项的判据归属按下面五层归位，全平台统一；'
           '每条判据另有一个「怎么得出」的属性，两者共同决定结论。</p>',
           '<table class=mini><thead><tr><th style="width:70px">层</th>'
           '<th style="width:230px">回答的问题</th><th>判据从哪来</th></tr></thead><tbody>']
    for k, q, src in rows:
        out.append('<tr><td class=mono>%s</td><td>%s</td><td>%s</td></tr>' % (k, q, src))
    out.append('</tbody></table>')
    out.append('<table class=mini style="margin-top:10px"><thead><tr>'
               '<th style="width:80px">方式</th><th style="width:230px">含义</th>'
               '<th>未完成时怎么记</th></tr></thead><tbody>'
               '<tr><td class=mono>自动</td><td>读产物里的数，与阈值直接比</td>'
               '<td>缺数据 → 待确认，不给结论，不写 0</td></tr>'
               '<tr><td class=mono>核验器</td><td>由代码核对一件事（CRC 全过、残差合格、两份计数一致）</td>'
               '<td>三态：成立 / 不成立 / 核不了；核不了即待确认</td></tr>'
               '<tr><td class=mono>人工</td><td>现场看：许可、窗口期、对端、设备在位</td>'
               '<td>未确认即无结论，不默认通过</td></tr>'
               '</tbody></table>')
    out.append('<div class=note>'
               '<b>六状态互不相加。</b>PASS 全部门禁成立；LIMITED 有门禁未结论或重复性未达标，'
               '结论只对已覆盖范围成立；FAIL 有门禁明确不成立；BLOCKED 缺依赖未产生结论；'
               'NOT_RUN 未执行或等人工确认；N/A 本环境不具备该能力。<br>'
               '<b>保护性停止记 LIMITED，不记 FAIL。</b>触温区或负载上限后主动停载，'
               '说明机器在保护自己，不能读成性能不达标。<br>'
               '结果行<b>只列本用例实际涉及的层</b>：没列出的层表示本用例不涉及，不等于通过。'
               '</div>')
    return "".join(out)


def _layer_section():
    """判定层说明书：四层定义全平台一份，逐条用例不再重复解释。"""
    rows = [
        ("L1", "执行层", "命令是否真的跑通",
         "驱动执行成功、退出码 0、输出里有 ##METRICS##；跑不起来就到此为止，后三层没有意义"),
        ("L2", "正确性层", "指标是否达标",
         "用例声明的阈值、布尔真假、通过率逐项比对，差多少写在逐项判据里"),
        ("L3", "重复性层", "跨轮是否稳定",
         "多轮取值的 CV 是否在限值内；密度类用例还看保持率是否随并发档单调变化"),
        ("L4", "业务质量层", "是否满足业务假设",
         "保持率、尾延迟膨胀、隔离强度等「数值达标但业务上不可接受」的项"),
    ]
    out = ['<h2 id="layers">判定层说明（L1–L4）</h2>',
           '<p class=gdesc>结果行里的「判定层」按下面四层归位，定义全平台统一，'
           '换用例、换机器都不变。</p>',
           '<table class=mini><thead><tr><th style="width:44px">层</th>'
           '<th style="width:78px">名称</th><th style="width:150px">回答的问题</th>'
           '<th>判据来源</th></tr></thead><tbody>']
    for k, name, q, src in rows:
        out.append('<tr><td class=mono>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
                   % (k, name, q, src))
    out.append('</tbody></table>')
    out.append('<div class=note>'
               '<b>四层定义相同，判据类型按用例不同。</b>'
               '每条用例的判据来自它自己的判定口径（布尔 / 阈值 / 稳定性 / 长测 / 通过率），'
               '写在「预期结果」里；层只把这些逐项判据归到失败位置，不存在第二套判定方式。<br>'
               '结果行<b>只列本用例实际产生判据的层</b>：没列出的层表示本用例不涉及，'
               '不等于通过。<br>'
               '用例编号后的「主层」是该用例主要考察的层级，属于分类信息，不是本次结论。<br>'
               '结论合成：L1 / L2 / L4 任一层 FAIL 直接判 FAIL；只有 L3 FAIL 时判 LIMITED'
               '（数值可用，但须注明波动）。'
               '</div>')
    return "".join(out)


def build(engine, rid, run_dir, with_memo=True):
    ctx = context(engine, rid, run_dir)
    run = ctx["run"]
    env = ctx["env"]
    counts = ctx["counts"]
    settings = ctx["settings"]
    cases = ctx["cases"]
    by_group = ctx["by_group"]
    order = ctx["order"]
    gseq = ctx["gseq"]
    cid_no = ctx["cid_no"]

    is_v3 = ctx.get("is_v3")
    budget = [MEMO_BUDGET]
    layer_title = "判定口径（五层 · 三类门禁 · 六状态）" if is_v3 else "判定层说明（L1–L4）"
    toc = ['<div class="g"><a href="#layers">%s</a></div>' % layer_title]
    body = [_layer_section_v3() if is_v3 else _layer_section()]
    for g in order:
        # 正文与目录都按用例编号排，不跟执行顺序——记录是要按图索骥查的
        items = sorted(by_group[g], key=lambda c: cid_no.get(c["case_id"], (9, 0)))
        gname = GROUP_NAME.get(g, "其他")
        gno = gseq.get(g, 9)
        body.append('<h2 id="g%s">3.%d %s（%d 条）</h2>' % (_e(g), gno, _e(gname), len(items)))
        body.append('<p class=gdesc>%s</p>' % _e(GROUP_DESC.get(g, "")))
        toc.append('<div class="g"><a href="#g%s">3.%d %s</a></div>' % (_e(g), gno, _e(gname)))
        for c in items:
            cid = c["case_id"]
            cc = engine.cases.get(cid) or {}
            base = _case_dir(run_dir, cid)
            try:
                with open(os.path.join(base, "metrics.json"), encoding="utf-8") as f:
                    det = json.load(f)
            except Exception:  # noqa: BLE001
                det = {}
            det.setdefault("readiness", c.get("readiness"))
            script_name = None
            script_text = None
            try:
                doc = casedoc.describe(cc)
                script_name = doc.get("script")
            except Exception:  # noqa: BLE001
                pass
            if script_name:
                sp = os.path.join(SCRIPTS, script_name)
                txt = _read_text(sp)
                if txt:
                    script_text = (script_name, txt)

            files = _walk_files(base)
            folder = "%s_%s" % (cid, _safe_name(c.get("name")))
            gno_, cno_ = cid_no.get(cid, (gseq.get(g, 9), 0))
            title = "3.%s.%s %s" % (gno_, cno_ or "?", c.get("name") or cid)
            toc.append('<a href="#%s">%s</a>' % (_e(cid), _e(title)))

            body.append('<h3 id="%s">%s</h3>' % (_e(cid), _e(title)))
            body.append('<table class=kv>')
            if is_v3:
                ck = ((det.get("verdict") or {}).get("checks") or [])
                ok_n = sum(1 for x in ck if x.get("status") == "PASS")
                bad_n = sum(1 for x in ck if x.get("status") == "FAIL")
                pend_n = sum(1 for x in ck if x.get("status") == "PENDING")
                body.append('<tr><th>用例编号</th><td class=mono>%s <span class=sub>· %s'
                            ' · 判据 %d 条（过 %d / 败 %d / 待 %d）</span></td></tr>'
                            % (_e(cid), _e(cc.get("priority") or "-"),
                               len(ck), ok_n, bad_n, pend_n))
            else:
                body.append('<tr><th>用例编号</th><td class=mono>%s <span class=sub>· %s · 主层 %s'
                            ' · 阶段 %s</span></td></tr>'
                            % (_e(cid), _e(cc.get("priority") or "-"), _e(cc.get("layer") or "-"),
                               _e(cc.get("stage") or "-")))
            body.append('<tr><th>用例名称</th><td>%s</td></tr>' % _e(c.get("name")))
            steps = _steps(cc)
            body.append('<tr><th>测试步骤</th><td><ol class=steps>%s</ol></td></tr>'
                        % "".join("<li>%s</li>" % _e(s) for s in steps))
            exp = _expect(cc, det)
            body.append('<tr><th>预期结果</th><td><ol class=steps>%s</ol></td></tr>'
                        % "".join("<li>%s</li>" % _e(s) for s in exp))
            body.append('<tr><th>测试记录</th><td>%s</td></tr>'
                        % _record(cc, det, base, script_text))
            body.append('<tr><th>测试结果</th><td>%s</td></tr>' % _result(cc, c, det))
            memo = _memo(cc, c, det, base, files, script_text, folder, budget) if with_memo \
                else '<span class=sub>（附件见附件包）</span>'
            body.append('<tr><th>备注</th><td>%s</td></tr>' % memo)
            body.append('</table>')

    started = run.get("started_at") or "-"
    finished = run.get("finished_at") or "-"
    host = device_profile.label_from_env(env, settings) or "-"
    tier_name = ctx["tier_name"]

    cover = [
        '<div class=cover>',
        '<h1>测试记录</h1>',
        ('<div class=meta>记录编号 <b>%s</b> · 被测设备 <b>%s</b> · 用例集 <b>%s</b>（%d 项）</div>'
         % (_e(rid), _e(host), _e("CPU 整机" if is_v3 else tier_name),
            len((getattr(engine, "catalog", None) or {}).get("cases") or []) if is_v3
            else len(cases)))
        if is_v3 else
        '<div class=meta>记录编号 <b>%s</b> · 被测设备 <b>%s</b> · 测试档位 <b>%s</b></div>'
        % (_e(rid), _e(host), _e(tier_name)),
        '<div class=meta>开始 <b>%s</b> · 结束 <b>%s</b> · 用例 <b>%d</b> 条 · 口径 <b>%s</b></div>'
        % (_e(started), _e(finished), len(cases), _e(run.get("profile") or "-")),
    ]
    spec = _cpu_line(env)
    if spec:
        cover.append('<div class=meta>设备规格 <b>%s</b></div>' % _e(spec))
    cover.append('</div>')
    stat = []
    for k in ("PASS", "LIMITED", "FAIL", "BLOCKED", "NOT_RUN"):
        if counts.get(k):
            stat.append("%s %d" % (k, counts[k]))
    cover.append('<div class=note>结论分布：%s。本文件按用例逐条记录执行过程与实测值；'
                 '汇总结论见同一轮次的分析报告。</div>' % _e(" · ".join(stat) if stat else "无"))

    toc_html = '<div class=toc>%s</div>' % "".join(toc) if toc else ""
    foot = ('<div class=foot>本记录由 sandboxbenchlab 测试平台自动生成 · 证据目录 <span class=mono>%s</span> · '
            '每条用例的附件在附件包中按「用例编号_名称」分目录存放。</div>'
            % _e(os.path.basename(run_dir)))

    return ("<!DOCTYPE html><html lang=zh-CN><head><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>测试记录 %s</title><style>%s</style></head><body><div class=wrap>%s%s%s%s</div>"
            "</body></html>" % (_e(rid), CSS, "".join(cover), toc_html, "".join(body), foot))


# ---------------------------------------------------------------- 附件包

def attachments(engine, rid, run_dir, out_zip, record_html=None, report_html=None):
    """按「用例编号_名称」分文件夹打包：原始证据 + 本次用到的脚本 + 记录本身。

    根目录放三份可直接打开的文件：
      00-测试报告.html  结论（门禁、主表、判据明细）——报告不再单独给下载按钮，
                        收进包里，一个文件就是一轮的完整交付
      00-测试记录.html  过程（每条用例一张七行表，结果行是测试结果截图）
      00-run.json       结构化摘要，跨机器对比读它（见 runpack.py）
    """
    run = engine.get_run(rid)
    if not run:
        raise RuntimeError("run not found: %s" % rid)
    manifest = []
    tmp = out_zip + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        if report_html:
            zf.writestr("00-测试报告.html", report_html)
        if record_html:
            zf.writestr("00-测试记录.html", record_html)
        dut = ""
        try:
            import runpack
            pack = runpack.export(engine, rid, run_dir)
            zf.writestr("00-run.json", runpack.dumps(pack))
            # 清单里的设备名与包内摘要同源，避免包内包外两个名字
            dut = (pack.get("device") or {}).get("name") or ""
        except Exception:  # noqa: BLE001
            # 摘要失败不该让整包缺失：老包路径仍可从 metrics.json 重建
            pass
        for c in (run.get("cases") or []):
            if c.get("verdict") is None:
                continue
            cid = c["case_id"]
            folder = "%s_%s" % (cid, _safe_name(c.get("name")))
            base = _case_dir(run_dir, cid)
            kept = 0
            for rel, full, _size_b in _walk_files(base):
                try:
                    zf.write(full, "%s/%s" % (folder, rel))
                    kept += 1
                except OSError:
                    continue
            cc = engine.cases.get(cid) or {}
            sname = None
            try:
                sname = casedoc.describe(cc).get("script")
            except Exception:  # noqa: BLE001
                pass
            if sname:
                sp = os.path.join(SCRIPTS, sname)
                if os.path.exists(sp):
                    zf.write(sp, "%s/scripts/%s" % (folder, sname))
                    kept += 1
            manifest.append((cid, c.get("name") or "", folder, c.get("verdict") or "-", kept))

        lines = ["附件包清单", "=" * 60,
                 "记录编号：%s" % rid,
                 "被测设备：%s" % (dut or "-"),
                 "生成时间：%s" % (run.get("finished_at") or "-"),
                 "", "根目录文件：",
                 "  00-测试报告.html   结论（门禁、主表、判据明细）",
                 "  00-测试记录.html   过程（每条用例一张七行表，结果行是测试结果截图）",
                 "  00-run.json        结构化摘要，导入「对比」页可与其他设备横向比",
                 "",
                 "每个用例一个文件夹，含该用例的全部原始证据与本次执行的脚本副本。", "",
                 "%-9s %-28s %-8s %s" % ("用例编号", "用例名称", "结论", "文件数"),
                 "-" * 60]
        for cid, name, folder, verdict, kept in manifest:
            lines.append("%-9s %-28s %-8s %d" % (cid, name[:26], verdict, kept))
        lines += ["", "目录对照：", ""]
        for cid, name, folder, _v, _k in manifest:
            lines.append("%s  ->  %s/" % (cid, folder))
        zf.writestr("附件清单.txt", "\n".join(lines))
    os.replace(tmp, out_zip)
    return {"zip": out_zip, "cases": len(manifest),
            "files": sum(m[4] for m in manifest),
            "bytes": os.path.getsize(out_zip)}
