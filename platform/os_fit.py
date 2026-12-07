#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""os_fit.py — 按被测机的发行版族与架构，把用例的「环境准备」改写成本机能执行的写法。

为什么要有这一层：
    catalog 里的 `run.env` 是照着 Ubuntu 写的（`apt-get install -y ...`）。同一份用例搬到
    RHEL/Rocky 上，第一行就是 `apt-get: command not found`；包名也不一样（build-essential
    对 gcc/gcc-c++/make，postgresql-client 对 postgresql）。命令本身不该为发行版改一遍，
    要改的只是「装包命令 + 包名 + 发行版专属路径」这几处字面串。

和另外两层的分工（三层各管一件事，互不越界）：
    tier 挡规模 → tier_fit 改「跑多大」：数据量、轮次、时长、判据数量
    os_fit      改「怎么装」：包管理器、包名、发行版专属路径与参数
    arch        改「指令集口径」：真机 目标机(aarch64) 的 -march、绑核编号（预留 arch 段）
    probe 报事实（os_family / pkg_mgr / arch），两层只做声明式替换，都不碰性能阈值。

为什么用字面串替换而不搞正则加工：
    和 tier_fit 同一个理由——catalog 是人写的，替换也必须能在原文里原样找到。
    找不到就记「未命中」，那是声明过期或命令改过的信号，不是可以忽略的警告。

为什么不改写 items 里的装包：
    用例的执行步骤里不应出现装包动作（会让「测什么」和「装什么」混在一起）。
    装包只在 env 段；这一层也只认 env 段里以包管理器开头的整行。
"""
from __future__ import annotations

import copy
import re

# 族 → 装包命令。zypper 与 dnf 的 -y 位置不同，按各自语法写。
MGR = {"rhel": "dnf", "debian": "apt-get", "suse": "zypper"}
FAMILY_LABEL = {"rhel": "RHEL 系", "debian": "Debian/Ubuntu 系", "suse": "SUSE 系",
                "unknown": "未识别的发行版"}

# env 里以包管理器开头的整行（含 sudo 前缀）。只认行首，避免误伤
# `which warp || apt-get install -y warp` 这种条件写法——那类交给逐例 subs。
INSTALL_LINE = re.compile(
    r"^[ \t]*(?:sudo[ \t]+)?(?:apt-get|apt|dnf|yum|zypper)[ \t]+(?:-y[ \t]+)?install(?:[ \t].*)?$")


def _install_cmd(family, pkgs):
    """按族生成装包命令。装包失败不阻断整条用例：能力矩阵（requires）已经在上游
    拦过一轮，这里的装包是「尽力而为」——把镜像临时不可达当成用例失败是误判。
    但失败要留一句显眼的标记，不能静默。"""
    mgr = MGR.get(family)
    if not mgr or not pkgs:
        return None
    pk = " ".join(pkgs)
    if mgr == "zypper":
        line = "zypper --non-interactive install %s" % pk
    elif mgr == "dnf":
        line = "dnf install -y %s" % pk
    else:
        line = "apt-get install -y %s" % pk
    return ("%s || echo '[装包未成功] %s %s —— 已装的工具不受影响，缺的会在下面命令里暴露'"
            % (line, mgr, pk))


def _subs(text, pairs):
    """按字面串替换，返回 (新文本, 命中数, 未命中列表)。"""
    hits, missed = 0, []
    for a, b in pairs or []:
        a, b = str(a), str(b)
        if a and a in text:
            text = text.replace(a, b)
            hits += 1
        else:
            missed.append(a)
    return text, hits, missed


def apply(case, env):
    """按被测机改写一条用例。

    返回 (case2, notes)。notes 是给日志与详情页看的短句——它回答的是
    「这台机器上，这条用例的准备步骤跟方案原文差在哪」，不是告警。
    """
    env = env or {}
    fam = env.get("os_family") or "unknown"
    arch = env.get("arch") or ""
    spec = case.get("env_fit") or {}
    out = copy.deepcopy(case)
    notes, missed = [], []

    run = out.get("run")
    if not isinstance(run, dict):
        return out, notes

    text = run.get("env") or ""
    pkgs = (spec.get("pkg") or {}).get(fam)

    if text:
        lines, n_inst, saw_inst = [], 0, False
        for ln in text.splitlines():
            # debian 一侧不动：catalog 原文就是照 Ubuntu 写的，改它等于换掉基准口径，
            # 以后两台机器的结果就不可比了。要改的只有「非原产地」的发行版。
            if fam != "debian" and INSTALL_LINE.match(ln):
                saw_inst = True
                cmd = _install_cmd(fam, pkgs)
                if cmd:
                    lines.append(cmd)
                    n_inst += 1
                    continue
            lines.append(ln)
        text = "\n".join(lines)

        if n_inst:
            notes.append("%s：装包改 %s，%d 个包名按本族换算"
                         % (FAMILY_LABEL[fam], MGR[fam], len(pkgs)))
        elif saw_inst:
            notes.append("%s：没有这一族的包名声明，装包命令保留原文（可能装不上，"
                         "缺的工具会在后续命令里暴露）" % FAMILY_LABEL.get(fam, fam))

        text, h1, m1 = _subs(text, (spec.get("subs") or {}).get(fam))
        if h1:
            notes.append("%s：替换 %d 处发行版专属写法" % (FAMILY_LABEL[fam], h1))
        missed += m1
        run["env"] = text

    # 执行步骤里也有发行版专属的字面串（如 PG 的安装路径、镜像名）。
    # 只替换声明过的，不猜。
    pairs = (spec.get("subs") or {}).get(fam)
    if pairs:
        h_all = 0
        for it in run.get("items") or []:
            cmd = it.get("cmd") or ""
            cmd2, h, m = _subs(cmd, pairs)
            if h:
                it["cmd"] = cmd2
                h_all += h
            missed += [x for x in m if x not in missed]
        if h_all:
            notes.append("执行步骤：替换 %d 处发行版专属写法" % h_all)

    # 架构段：目标真机（aarch64）上才用得到，x86 上为空。
    # 形如 {"aarch64": [["-march=armv8.2-a+simd", "-march=armv8.2-a"]]}。
    apairs = (spec.get("arch") or {}).get(arch)
    if apairs and arch:
        text = run.get("env") or ""
        text, h2, m2 = _subs(text, apairs)
        if h2:
            run["env"] = text
            notes.append("%s：替换 %d 处架构相关写法" % (arch, h2))
        missed += m2
        for it in run.get("items") or []:
            cmd2, h, m = _subs(it.get("cmd") or "", apairs)
            if h:
                it["cmd"] = cmd2
                notes.append("%s：执行步骤替换 %d 处架构相关写法" % (arch, h))
            missed += [x for x in m if x not in missed]

    if missed:
        out["_os_fit_missed"] = missed
    if notes:
        out["_os_fit_note"] = "；".join(notes)
    return out, notes


def brief(case, env):
    """详情页「本机适配」列用的一句话。没有可适配的内容就返回空串。"""
    _o, notes = apply(case, env)
    return "；".join(notes)


def family_text(env):
    """给页面用：这台机器按哪一族适配。"""
    env = env or {}
    fam = env.get("os_family") or "unknown"
    mgr = env.get("pkg_mgr") or MGR.get(fam) or "—"
    return "%s · 包管理器 %s" % (FAMILY_LABEL.get(fam, fam), mgr)
