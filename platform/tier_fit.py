#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tier_fit.py — v3 用例的档位适配（验证档 / 完整档）。

v3 的 36 项把规模直接写在命令里（`pgbench -s 1000`、`fio --size=128G`、
`--duration 86400`、`for r in 1 2 3 4 5`），没有 v2 那种 params 结构可缩放。
这里按 catalog 里声明的 `tier_fit.<档位>` 做三件事：

  1. subs    命令字面替换：把真机口径的数据量、时长、次数换成验证档的值
  2. checks  判据数量同步：只跑 3 项冒烟时，门禁不能还等 10 项——否则验证档
             永远 FAIL，这个档位就没法用来回答「沙箱能不能用」
  3. skip    步骤跳过：虚拟机上没有 NVMe / BMC / 对端时，把该步换成一条
             写证据的说明，**保留步骤编号**。删步骤会让逐步骤表与证据目录对不上。

三条约束：

  - 只认 catalog 声明，代码里不写用例编号。换用例、加用例都不用改这里。
  - subs 是字面串，不用正则。写错了当次就报「未命中」，不会静默失效。
  - 性能阈值（保持率下限、p99 上限、CV ≤ 5%）一律不动。随档缩的只有
    「覆盖几项」这类数量判据，缩过的必须在报告里写明是验证档口径。

完整档（full）通常没有 tier_fit 声明，等于「按原值」，这是有意的：
真机上就该跑全量，缩了口径的结论不能拿去对外承诺。
"""
from __future__ import annotations

import copy


def _skip_cmd(case_id, no, why):
    """把一步换成写证据的空转命令。

    不删除步骤：逐步骤表按 run.items 展开，删了序号就断，
    报告里也看不出「这一步为什么没有产物」。
    """
    path = "/opt/sandboxbenchlab/evidence/%s/skipped-%s.txt" % (case_id, no)
    return (
        'mkdir -p /opt/sandboxbenchlab/evidence/%s\n'
        'printf "%%s\\n" "本档跳过：%s" > %s\n'
        'echo "[skipped] %s"' % (case_id, why, path, why)
    )


def apply(case, eff, log=None):
    """按档位改一条 v3 用例的执行口径。

    返回 (新用例, 改动清单)。改动清单每项 {key, from, to, why}，
    与 v2 的 tuning 同结构，页面与报告直接可用。

    没有 tier_fit 声明的档位（一般是完整档）原样返回，不记录任何改动——
    「没缩」这件事要让报告能说清楚，就不能伪造一条「无变化」的记录。
    """
    out = copy.deepcopy(case or {})
    tier = (eff or {}).get("tier") or "verify"
    tier_name = (eff or {}).get("tier_name") or tier
    fits = (case or {}).get("tier_fit") or {}
    fit = fits.get(tier)
    if not fit:
        return out, []

    cid = out.get("id") or "?"
    tuning = []
    missed = []

    def rec(key, old, new, why):
        tuning.append({"case": cid, "key": key, "from": old, "to": new, "why": why})

    # ---- 1. 命令字面替换
    subs = [(str(a), str(b)) for a, b in (fit.get("subs") or [])]
    hit = [0] * len(subs)
    items = ((out.get("run") or {}).get("items")) or []

    # 环境准备脚本也要过一遍：MEM-BANDWIDTH-01 的 STREAM 编译、STOR-ALGO-01 的随机向量生成都写在
    # run.env 里，只改 items 等于「数据量降了、编译架构还是 armv8」——在 x86
    # 虚拟机上编译直接失败，这一档根本起不来。
    env = ((out.get("run") or {}).get("env")) or ""
    env_hits = 0
    if env:
        for i, (old, new) in enumerate(subs):
            if old and old in env:
                env = env.replace(old, new)
                hit[i] += 1
                env_hits += 1
        if env_hits:
            (out.setdefault("run", {}))["env"] = env
            rec("run.env", "环境准备脚本（原值）", "已按档位替换 %d 处" % env_hits,
                "档位 %s：%s" % (tier_name, fit.get("note") or "规模替换"))

    for it in items:
        cmd = it.get("cmd") or ""
        for i, (old, new) in enumerate(subs):
            if old and old in cmd:
                cmd = cmd.replace(old, new)
                hit[i] += 1
        it["cmd"] = cmd
    for (old, _new), n in zip(subs, hit):
        if n == 0:
            missed.append(old)
        else:
            rec("run.items.cmd", old, _new, "档位 %s：%s" % (tier_name, fit.get("note") or "规模替换"))

    # ---- 2. 步骤跳过
    skip = {str(x) for x in (fit.get("skip") or [])}
    skipped = []
    for it in items:
        if str(it.get("no")) in skip:
            why = (fit.get("skip_why") or {}).get(str(it.get("no"))) or "本机不具备该设备"
            it["cmd"] = _skip_cmd(cid, it.get("no"), why)
            it["skipped"] = why
            skipped.append(str(it.get("no")))
    if skipped:
        rec("run.items.skipped", ",".join(sorted(skip - set(skipped))) or "-",
            ",".join(skipped), "档位 %s：这些步骤本机无法执行，改为留证跳过" % tier_name)

    # ---- 3. 判据数量同步（只改数量，不改阈值方向）
    checks = ((out.get("judge") or {}).get("checks")) or []
    for ck in checks:
        k = ck.get("k")
        if k in (fit.get("checks") or {}):
            old = ck.get("v")
            new = fit["checks"][k]
            if old != new:
                ck["v"] = new
                rec("judge.checks.%s" % k, old, new,
                    "档位 %s：覆盖数量随规模调整（性能阈值不变）" % tier_name)

    if fit.get("note"):
        out["_fit_note"] = fit["note"]
    if missed:
        # 未命中不是小事：说明命令被改过、这条声明已经过期。写进 tuning，
        # 而不是抛异常——一条用例的档位口径失效，不该让整轮跑不起来。
        out["_fit_missed"] = missed
        tuning.append({"case": cid, "key": "tier_fit.missed", "from": "",
                       "to": "；".join(x[:40] for x in missed),
                       "why": "替换未命中：命令里已找不到这些字面串，本档规模可能没生效"})
    return out, tuning


def brief(case, eff):
    """给页面「档位适配」列的一句话。没缩就返回空串，不写「按原值」占位。"""
    tier = (eff or {}).get("tier") or "verify"
    fit = ((case or {}).get("tier_fit") or {}).get(tier)
    if not fit:
        return ""
    return fit.get("note") or "规模已按%s调整" % ((eff or {}).get("tier_name") or tier)
