#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_lab_assets.py — 核对「用例命令引用的 /opt/sandboxbenchlab 路径」有没有着落。

v3 的命令是照真机现场写的：/opt/sandboxbenchlab/bin/xxx.py、/opt/sandboxbenchlab/cases/stor-block-01/matrix.txt、
/opt/sandboxbenchlab/fio/test.img……换到虚拟机上，缺一个就是 No such file。
这个工具把 36 项命令扫一遍，按三类归档：

    资产   包里带了（platform/labassets/manifest.json 里有目标路径）
    自建   用例自己会生成（命令里 mkdir -p / 重定向写入 / --out 指向它）
    缺     两者都不是——这一条在目标机器上跑不通，得补

用法：
    python tools/check_lab_assets.py            # 全量
    python tools/check_lab_assets.py STOR-BLOCK-01       # 只看一条
    python tools/check_lab_assets.py --verify   # 只按验证档口径看（套用 tier_fit）
"""
from __future__ import annotations

import fnmatch
import glob
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

CAT = os.path.join(ROOT, "catalog", "cases_v3.json")
LAB = os.path.join(ROOT, "platform", "labassets")

REF = re.compile(r"/opt/sandboxbenchlab/[A-Za-z0-9_./*+\-]+")
# 通配符与目录：结尾的 * 或 . 不算具体文件
SELF_MADE = (
    re.compile(r"mkdir\s+(?:-p\s+)?([^\n;&|]+)"),
    re.compile(r">>?\s*([^\s;&|]+)"),
    re.compile(r"--out[= ]([^\s;&|]+)"),
    re.compile(r"--output[= ]([^\s;&|]+)"),
    re.compile(r"--output-format[= ]([^\s;&|]+)"),
    re.compile(r"--filename[= ]([^\s;&|]+)"),
    re.compile(r"tee\s+([^\s;&|]+)"),
    re.compile(r"-D\s+(/[^\s;&|]+)"),
    re.compile(r"--write[= ]([^\s;&|)]+)"),
)


def load_manifest():
    """返回 (文件清单, 目录清单)。

    两者必须分开：目录存在不等于目录里的文件都在。把 dirs 混进文件清单，
    /opt/sandboxbenchlab/bin 一存在，/opt/sandboxbenchlab/bin/随便什么.py 都会被判「有资产」，
    这个工具就失去了报警的意义。

    trees（整目录安装）折成「目录 + 目录下 * 」两条：目录本身算有，
    目录里的文件也能被通配覆盖到。
    """
    p = os.path.join(LAB, "manifest.json")
    if not os.path.exists(p):
        return [], []
    with io.open(p, encoding="utf-8") as f:
        d = json.load(f)
    files = [x["dst"] for x in d.get("items") or []]
    dirs = [x.rstrip("/") for x in d.get("dirs") or []]
    for t in d.get("trees") or []:
        dst = t["dst"].rstrip("/")
        dirs.append(dst)
        files.append(dst + "/*")
    return files, dirs


LS_REF = re.compile(r"cd\s+(/opt/sandboxbenchlab[^\s&;|]*)\s*&&\s*.*?\bls\s+(?:-\w+\s+)*([A-Za-z0-9_.\-]+)")
DOT_REF = re.compile(r"(?:^|[\s;&|])\./([A-Za-z0-9_.\-]+)")
# v3 里用 ./ 调「安装好的工具」的只有 APP-GRAPH-01（./bfs、./pr、./spmv），装在 bench/gapbs。
# 其他 ./xxx 是同一用例里刚编译出来的产物（MEM-BANDWIDTH-01 的 stream.v510），属于自建，
# 不能按「缺资产」报——否则每次编译完都提示缺一个刚生成的文件。
DOT_TOOLS = {"bfs", "pr", "spmv"}
DOT_BASE = "/opt/sandboxbenchlab/bench/gapbs"


def refs_of(case):
    txt = [case.get("run", {}).get("env") or ""]
    txt += [it.get("cmd") or "" for it in (case.get("run") or {}).get("items") or []]
    seen = []
    for t in txt:
        for m in REF.finditer(t):
            p = m.group(0).rstrip(".,;)")
            if p.startswith("/opt/sandboxbenchlab/evidence"):
                continue
            if p not in seen:
                seen.append(p)
    # ENV 里「先 cd 到目录再看一眼工具在不在」的写法，此前被漏掉了：
    # MEM-LATENCY-01/MEM-ALLOC-01 因此假报「缺口 0」，实际 /opt/sandboxbenchlab/bin/mem-lat 根本不存在。
    for line in (case.get("run", {}).get("env") or "").splitlines():
        for m in LS_REF.finditer(line):
            p = m.group(1).rstrip("/") + "/" + m.group(2)
            if p not in seen:
                seen.append(p)
    for t in txt:
        for m in DOT_REF.finditer(t):
            name = m.group(1)
            if name not in DOT_TOOLS:
                continue
            p = DOT_BASE + "/" + name
            if p not in seen:
                seen.append(p)
    return seen


# 开测前人工作业产物：不是随包资产，也不该报「缺」。
# rate-max.txt 必须由「先对 SF1000 无限速跑一轮取 tps」写出来，
# 包一份预置值进去等于给一个没测过的基准，那是造假。
BY_HAND = {
    "/opt/sandboxbenchlab/logs/rate-max.txt": "开放到达的 100% 基准：开测前先无限速跑一轮取 tps 写入",
}


def self_made_of(case):
    """用例自己会写出来的路径（mkdir / 重定向 / --out / tee）。"""
    made = set()
    txt = [case.get("run", {}).get("env") or ""]
    txt += [it.get("cmd") or "" for it in (case.get("run") or {}).get("items") or []]
    for t in txt:
        for pat in SELF_MADE:
            for m in pat.finditer(t):
                made.add(m.group(1).strip().strip('"\''))
    return made


def covered(path, done):
    """path 是否被 done 里的某个路径覆盖（相等、是其子路径、或通配匹配）。"""
    for d in done:
        if d == path:
            return d
        base = d.rstrip("/")
        if path.startswith(base + "/"):
            return d
        if "*" in d and fnmatch.fnmatch(path, d):
            return d
    # 引用本身带通配（/opt/sandboxbenchlab/data/stor-algo-01/*）：只要有同目录下的具体文件就算有，
    # 否则「目录里放了三个向量」也会被判成「什么都没放」。
    if path.endswith("/*"):
        pref = path[:-2].rstrip("/") + "/"
        for d in done:
            if d.startswith(pref):
                return d
    return None


def classify(case, files, dirs):
    refs = refs_of(case)
    made = self_made_of(case)
    out = {"资产": [], "自建": [], "缺": []}
    for p in refs:
        # files 里可能有树通配（/opt/sandboxbenchlab/cases/db-oltp-01/*），所以要按通配比；
        # dirs 必须精确比 —— 目录存在就把它下面所有路径都算「有资产」的话，
        # /opt/sandboxbenchlab/cases 一建，SBX-TRAJ-01 的 trajectories.tar.zst 就再也不报警了。
        if covered(p, files) or p in dirs:
            out["资产"].append(p)
        elif p in BY_HAND:
            out["自建"].append(p)
        elif covered(p, made):
            # 自建允许前缀：用例 mkdir 了一个目录，目录下的文件都算它自己生成
            out["自建"].append(p)
        else:
            out["缺"].append(p)
    return out


def main(argv):
    only = None
    verify = "--verify" in argv
    ids = [a for a in argv if not a.startswith("--")]
    if ids:
        only = set(ids)

    with io.open(CAT, encoding="utf-8") as f:
        cat = json.load(f)
    assets, dirs = load_manifest()

    if verify:
        import tier_fit
        from tier import TIER_DEFS
        eff = {"tier": "verify", "tier_name": TIER_DEFS["verify"]["name"]}
        cases = [tier_fit.apply(c, eff)[0] for c in cat["cases"]]
        print("口径：验证档（已套用 tier_fit 的替换）")
    else:
        cases = cat["cases"]
        print("口径：完整档（按 catalog 原值）")

    print("资产 %d 个文件 / %d 个目录\n" % (len(assets), len(dirs)))
    total_missing = 0
    for c in cases:
        if only and c["id"] not in only:
            continue
        r = classify(c, assets, dirs)
        if not (r["缺"] or r["资产"] or r["自建"]):
            continue
        flag = "缺 %d" % len(r["缺"]) if r["缺"] else "ok"
        print("%-6s %-2s 资产 %2d / 自建 %2d / %s" % (
            c["id"], "!", len(r["资产"]), len(r["自建"]), flag))
        for p in r["缺"]:
            print("        缺：%s" % p)
        total_missing += len(r["缺"])

    print("\n合计缺失 %d 处" % total_missing)
    if total_missing:
        print("补法：加进 platform/labassets + manifest.json，或在用例 prep 里生成")
    return 0 if total_missing == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
