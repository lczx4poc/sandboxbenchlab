#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""env_survey.py — 按一台机器的能力矩阵，把 36 项用例逐条判一遍并出清单。

它回答的是三个问题，分开写，不合成一个「可就绪」：
    1. 这台机器能不能跑（requires 缺什么）
    2. 这条用例是不是本机就不做（shelve，补不上或补了也不是同一件事）
    3. 能跑的话，还缺哪些实验资产（/opt/sandboxbenchlab 下的脚本、矩阵、数据集）

用法：
    python tools/env_survey.py --host <host-a>              # 从在跑的平台取能力矩阵
    python tools/env_survey.py --caps caps.json --note "本机"
    python tools/env_survey.py --host <host-b> --write caps-host-b.json

为什么要单独跑：能力矩阵在机器上会变（装个包、插张卡），而结论要能复现。
把"哪台机器、什么时间、缺什么"写成文件，比在对话里说一遍更可靠。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "platform"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import probe  # noqa: E402
import check_lab_assets as cla  # noqa: E402


def load_catalog():
    with io.open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8") as f:
        return json.load(f)


def caps_from(args):
    """返回 [(标签, caps)]。两台机器一起看时，差异（宿主 gcc、node）一眼能比出来。"""
    if args.caps:
        with io.open(args.caps, encoding="utf-8") as f:
            d = json.load(f)
        return [(args.note or "本机", d.get("capabilities") or d)]
    if args.host:
        out = []
        for h in args.host:
            url = "http://%s:%d/api/env" % (h, args.port)
            d = json.load(urllib.request.urlopen(url, timeout=180))
            out.append((h, d.get("capabilities") or {}))
        return out
    return [(args.note or "本机", probe.collect({})["capabilities"])]


def asset_gaps(cases):
    files, dirs = cla.load_manifest()
    out = {}
    for c in cases:
        r = cla.classify(c, files, dirs)
        out[c["id"]] = len(r["缺"])
    return out


def labels(caps, names):
    return "、".join(probe.CAP_LABEL.get(n, n) for n in names)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", action="append", default=[],
                    help="可重复：--host <host-a> --host <host-b>")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--caps", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--write", default="")
    ap.add_argument("--remark", action="append", default=[],
                    help="可重复：追加到「说明」段的主机事实（装包源、网络限制…）。"
                         "写在命令行里而不是事后手改文档，重跑一遍才不会丢。")
    a = ap.parse_args()

    cat = load_catalog()
    machines = caps_from(a)
    gaps = asset_gaps(cat["cases"])

    def bucket(c, caps):
        state, _r, missing = probe.readiness(c, caps)
        if probe.shelve_why(c):
            return "搁置", missing
        if state == "BLOCKED":
            return "缺能力", missing
        return "可跑", missing

    rows = []
    for c in cat["cases"]:
        per = [(name, *bucket(c, caps)) for name, caps in machines]
        first_b, _m = per[0][1], per[0][2]
        rows.append({
            "id": c["id"], "group": c["group"], "name": c["name"],
            "per": per, "bucket": first_b,
            "requires": c.get("requires") or [],
            "why": probe.shelve_why(c), "gap": gaps.get(c["id"], 0),
        })

    lines = []
    lines.append("# 用例环境门槛与搁置清单")
    lines.append("")
    for name, caps in machines:
        n = {k: sum(1 for r in rows if [x[1] for x in r["per"]][machines.index((name, caps))] == k)
             for k in ("可跑", "缺能力", "搁置")}
        lines.append("- `%s`：%d 项能力 → 可跑 %d / 缺能力 %d / 搁置 %d"
                     % (name, len(caps), n["可跑"], n["缺能力"], n["搁置"]))
    lines.append("")
    lines.append("口径：能力矩阵来自 `probe.capabilities()`，逐条判据来自 catalog 的 `requires` / `shelve`。"
                 "「可跑」只说明环境具备，不等于资产齐备——最后一列是还缺多少实验资产。")
    lines.append("")

    hdr = "| 用例 | 名称 | " + " | ".join("结论(%s)" % m[0] for m in machines) + " | 门槛 | 缺什么 / 搁置原因 | 资产缺口 |"
    for g in cat["groups"]:
        lines.append("## %s %s" % (g["id"], g["name"]))
        lines.append("")
        lines.append(hdr)
        lines.append("|" + "---|" * (len(machines) + 5))
        for r in rows:
            if r["id"] not in g["ids"]:
                continue
            need = "、".join(probe.CAP_LABEL.get(n, n) for n in r["requires"]) or "—"
            # 缺什么取各台的并集：读的人要的是「装哪几样能让两台都转可跑」，
            # 只看第一台会漏掉另一台独有的缺口（例如另一台没装 gcc）。
            union = []
            for x in r["per"]:
                for n in x[2]:
                    if n not in union:
                        union.append(n)
            miss = "、".join(probe.CAP_LABEL.get(n, n) for n in union) or "—"
            if r["why"]:
                miss = r["why"]
            cells = " | ".join(x[1] for x in r["per"])
            lines.append("| %s | %s | %s | %s | %s | %d |" % (
                r["id"], r["name"], cells, need, miss, r["gap"]))
        lines.append("")

    lines.append("## 说明")
    lines.append("")
    lines.append("- 资产缺口 = `tools/check_lab_assets.py` 判出的、用例命令引用但 `/opt/sandboxbenchlab` 下还没有的路径数。"
                 "「可跑但缺口不为 0」表示环境没问题、还得补资产。")
    lines.append("- 「缺能力」按 probe 能力名逐条给出；补包能解决的（ffmpeg、verilator、duckdb、memtier、gcc…）"
                 "装完点「重新探测环境」即转可跑，不需要改 catalog。")
    lines.append("- 「搁置」不参与任何汇总，也不进推荐计划；写清原因是为了不再被反复追问。")
    lines.append("- 「缺什么」取各台机器的并集：装齐这几样，两台都能转「可跑」。")
    for r in a.remark:
        lines.append("- " + r)

    text = "\n".join(lines) + "\n"
    if a.write:
        path = a.write if os.path.isabs(a.write) else os.path.join(ROOT, a.write)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        io.open(path, "w", encoding="utf-8", newline="\n").write(text)
        print("已写入 %s" % path)
    for name, caps in machines:
        idx = machines.index((name, caps))
        cnt = {}
        for r in rows:
            cnt[r["per"][idx][1]] = cnt.get(r["per"][idx][1], 0) + 1
        print("%s：可跑 %d / 缺能力 %d / 搁置 %d" % (
            name, cnt.get("可跑", 0), cnt.get("缺能力", 0), cnt.get("搁置", 0)))


if __name__ == "__main__":
    main()
