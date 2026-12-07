#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""device_profile.py — 设备档案：从探测快照派生物理量，按设备修正用例参数。

设计边界（2026-11-27 确认）：
  1. 平台不做多机管理。一份平台对应一台被测机，探测的是自己。
  2. 设备档案只解决两件事：记录本机配置、按配置修正用例里的物理量判据。
  3. 跨设备对比在报告层面离线人工做，平台内不实现对比。
  4. x86 / aarch64 的兼容性差异只标记（catalog 的 compat 字段），不在这里修正。

调参原则：
  只修「由物理量直接决定」的判据——核数决定密度档位，内存决定配方，
  磁盘决定余量门槛。性能阈值（保持率下限、p99 上限）不随设备改，
  否则等于给不同设备出不同的考卷，跨设备对比就没意义了。

  每一处修正都写进 tuning 日志并落证据，不做隐式调整。
"""
from __future__ import annotations

import json
import re

KIND_LABEL = {
    "target": "目标机（本机即被测服务器）",
    "aarch64": "aarch64（未识别为目标机）",
    "x86": "x86_64",
    "other": "其他架构",
}


def kind_of(env):
    """从探测结果判设备类型。env_class 由 probe.classify 给出。"""
    ec = (env or {}).get("env_class")
    if ec == "target":
        return "target"
    arch = ((env or {}).get("arch") or "").lower()
    if arch == "aarch64":
        return "aarch64"
    if arch in ("x86_64", "amd64", "i386", "i686", "x86"):
        return "x86"
    return "other"


def _ladder(n):
    """密度阶梯：1,2,4,8… 取不超过 n 的部分，末档补 n。"""
    n = max(2, int(n))
    seq = [1]
    while seq[-1] * 2 <= n:
        seq.append(seq[-1] * 2)
    if seq[-1] != n:
        seq.append(n)
    return seq


def derive(env, overrides=None):
    """从探测快照派生物理量。下游一切调参只用这里的结果。

    overrides 允许在设置页手工钉死（例如平台跑在容器里，探测到的是宿主核数）。
    """
    env = env or {}
    ov = overrides or {}
    cpus = max(1, int(env.get("cpus") or 1))
    mem = float(env.get("mem_total_gib") or 1.0)
    avail = float(env.get("mem_avail_gib") or 0.0)
    disks = env.get("disks") or {}
    best_disk = max([float(d.get("avail_gib") or 0) for d in disks.values()] or [0.0])
    root_disk = float((disks.get("/") or {}).get("avail_gib") or 0.0)

    d = {
        "kind": kind_of(env),
        "arch": env.get("arch") or "",
        # cpus 是逻辑核（含 SMT），与 {{CPUS}} 同口径；物理核另存一份用于展示，
        # 避免「16 核」在两台机器上指的不是同一个东西
        "cpus": cpus,
        "cpus_physical": int(env.get("cpus_physical") or cpus),
        "cpus_smt": env.get("cpus_smt"),
        "cpus_quota": env.get("cpus_quota"),
        "mem_gib": round(mem, 1),
        "mem_avail_gib": round(avail, 1),
        "best_disk_gib": round(best_disk, 1),
        "root_disk_gib": round(root_disk, 1),
        "numa_nodes": int(env.get("numa_nodes") or 1),
        "swap_gib": round(float(env.get("swap_total_gib") or 0), 1),
        "cpu_model": env.get("cpu_model") or "",
        "hostname": env.get("hostname") or "",
        "is_vm": bool(env.get("is_vm")),
    }
    # 单沙箱配额：按核数/内存的 1/4，设上限，避免大机器上单个沙箱吃掉整机
    d["sb_cpus"] = max(1, min(8, cpus // 4))
    d["sb_mem_gib"] = max(1, min(16, int(mem // 4)))
    # 密度档位：以单沙箱配额为单位铺满，上限 8 档
    d["density_max"] = max(2, min(8, cpus // d["sb_cpus"]))
    d["ladder"] = _ladder(d["density_max"])
    d["density_top"] = d["ladder"][-1]
    # 内存配方：可用量的一半，4–16GiB
    d["recipe_gib"] = max(4, min(16, int(mem // 2)))
    # 磁盘余量门槛：不超过留 30%，也不低于 5GiB
    d["root_gate_gib"] = int(max(5, min(25, best_disk * 0.3)))
    # 探测数据是否可用：Windows/容器里可能读不到内存与磁盘，此时不宜据此调参
    d["data_ok"] = bool(cpus >= 1 and mem >= 2 and best_disk > 0)

    for k, v in ov.items():
        if k in d:
            d[k] = v
    return d


def _rewrite_density_msg(msg, top):
    if not msg:
        return msg
    msg = re.sub(r"\d+(?=\s*沙箱)", str(top), msg)
    msg = re.sub(r"(密度未达到\s*)\d+", lambda m: m.group(1) + str(top), msg)
    return msg


def tune_case(case, d, log=None):
    """按「有效规格」修正单条用例的判据，返回修正后的副本。

    d 应当是 device_profile.derive() 与 tier.effective() 合并后的视图
    （见 engine._effective_device）——既含设备物理量，也含档位上限。
    规模类参数（密度阶梯、并发数、长测时长）由 tier.scale_case 先改好，
    这里只对齐判据，不再重复改 arg。

    只动三类东西：
      - params.checks 中由物理量/档位决定的阈值
      - 与档位绑定的判据键名（keep_<n>_pct）
      - judge.band_key 跟随判据键名
    其余一律不动。requires/degrade 属于能力判定，不在调参范围。
    """
    cid = (case or {}).get("id")
    out = json.loads(json.dumps(case))

    def rec(key, old, new, why):
        if log is not None and old != new:
            log.append({"case": cid, "key": key, "from": old, "to": new, "why": why})

    params = out.get("params") or {}
    top = d.get("density_top") or 1
    tier_tag = d.get("tier_name") or ""
    tag = ("%s·" % tier_tag) if tier_tag else ""
    keep_expanded = False

    # ---- 1) 密度保持率：每一档都要判，不能只判最高档 ----
    # 原来只留一条 keep_<top>_pct，结果 2 档掉到 86% 也没人管。
    # 这里按 arg 的真实档位展开成逐档判据，并补一条单调性检查。
    chs = params.get("checks") or []
    keep_idx = [i for i, ck in enumerate(chs)
                if re.match(r"^keep_(\d+)_pct$", ck.get("k") or "")]
    if keep_idx and isinstance(params.get("arg"), str):
        levels = []
        for tok in str(params["arg"]).split(","):
            try:
                levels.append(int(tok.strip()))
            except ValueError:
                continue
        levels = [n for n in levels if n >= 2]
        if len(levels) >= 1:
            base_ck = chs[keep_idx[0]]
            want = base_ck.get("v", 90)
            layer = base_ck.get("layer", "L4")
            assumed = bool(base_ck.get("assumed"))
            expanded = [{
                "k": "keep_%d_pct" % n, "op": "ge", "v": want, "layer": layer,
                "assumed": assumed,
                "msg": "%d 个沙箱并发时保持率 < %s%%" % (n, want),
            } for n in levels]
            # 合理性先于达标性：保持率跑到 105% 以上，不是性能变好，
            # 是基线偏低或该档测到了别的状态，这档数字必须作废。
            expanded.insert(0, {
                "k": "keep_sane_ok", "op": "eq", "v": 1, "layer": "L2",
                "skip_if_missing": True,
                "msg": "保持率超出 0–105%，基线或测量有误，该档数据作废",
            })
            expanded.append({
                "k": "keep_mono_ok", "op": "eq", "v": 1, "layer": "L3",
                "skip_if_missing": True,
                "msg": "保持率随密度非单调：高档显著高于低档，该档测量有噪声",
            })
            new_chs, inserted = [], False
            for i, ck in enumerate(chs):
                if i in keep_idx:
                    if not inserted:
                        new_chs.extend(expanded)
                        inserted = True
                    continue
                new_chs.append(ck)
            rec("checks.keep_*", "%d 条" % len(keep_idx), "%d 条逐档" % len(expanded),
                "%s 档每档独立判定（含单调性）" % ",".join(str(n) for n in levels))
            params["checks"] = new_chs
            keep_expanded = True

    # ---- 2) checks：逐项按白名单修正 ----
    for ck in params.get("checks") or []:
        k = ck.get("k") or ""
        old_v = ck.get("v")

        # 档位绑定的保持率判据：键名与文案都要对齐最高档，
        # 否则会出现「key 是 keep_2_pct、文案写 8 沙箱」这种自相矛盾。
        m = re.match(r"^keep_(\d+)_pct$", k)
        if m and not keep_expanded and int(m.group(1)) != top:
            new_k = "keep_%d_pct" % top
            rec("checks.%s.k" % k, k, new_k, "密度最高档由 %s 修正为 %d" % (m.group(1), top))
            ck["k"] = new_k
        if m and not keep_expanded:
            new_msg = _rewrite_density_msg(ck.get("msg"), top)
            if new_msg != ck.get("msg"):
                rec("checks.%s.msg" % ck["k"], ck.get("msg"), new_msg, "文案档位对齐")
                ck["msg"] = new_msg

        # 最大密度门槛：跟随派生的 density_max
        if k == "max_density" and old_v is not None:
            if int(old_v) != int(d["density_max"]):
                rec("checks.max_density.v", old_v, d["density_max"],
                    "%s密度上限 %d 档（单沙箱 %d 核，本机 %d 核）" % (
                        tag, d["density_max"], d["sb_cpus"], d["cpus"]))
                ck["v"] = d["density_max"]
            new_msg = _rewrite_density_msg(ck.get("msg"), d["density_max"])
            if new_msg != ck.get("msg"):
                rec("checks.max_density.msg", ck.get("msg"), new_msg, "文案档位对齐")
                ck["msg"] = new_msg

        # 根盘余量门槛：小磁盘机器上 25GiB 会误判，按实际余量折算
        # 注意只在原值本身是「门槛」（≥5GiB）时才改写：A 组基础测试用
        # root_avail_gib ≥ 1 表达「读得到根盘余量」，把它抬到 5GiB 就不是采集题了。
        if k == "root_avail_gib" and old_v is not None and int(old_v) >= 5:
            want = d["root_gate_gib"]
            if int(old_v) != int(want):
                rec("checks.root_avail_gib.v", old_v, want,
                    "%s按测试卷 %.0fGiB 的 30%% 折算（上限 %s）" % (
                        tag, d["best_disk_gib"], want))
                ck["v"] = want

        # 内存配方：settings 的固定 16GiB 在小机器上不可达
        if k == "mem_recipe_gib" and old_v is not None:
            if int(old_v) != int(d["recipe_gib"]):
                rec("checks.mem_recipe_gib.v", old_v, d["recipe_gib"],
                    "%s按 %.0fGiB 物理内存的一半、且不超档位配方折算" % (tag, d["mem_gib"]))
                ck["v"] = d["recipe_gib"]

    # ---- 3) judge.band_key 跟随判据键名 ----
    j = out.get("judge") or {}
    bk = j.get("band_key")
    if bk:
        m = re.match(r"^keep_(\d+)_pct$", bk)
        if m and int(m.group(1)) != top:
            new_bk = "keep_%d_pct" % top
            rec("judge.band_key", bk, new_bk, "跟随保持率判据的档位")
            j["band_key"] = new_bk
            out["judge"] = j

    out["params"] = params
    return out


# 历史版本曾把「被测机名称」默认写成一个固定机器名。通用平台上这个名字没有意义，
# 判定时视同未设置，让位给真实主机名。
LEGACY_DUT_NAME = ""   # 历史默认名，开源版不再兼容具体机器名
_AUTO_NAME_RE = re.compile(r"^本机 .+（.+）$")


def dut_label(env, dev=None, settings=None):
    """被测设备的展示标识：主机名（描述）。

    「主机名」取本次探测快照里的 hostname，是这台机器真实的、不会两台撞车的名字；
    「描述」取设备档案里人工填的 note，没填就退到人工改过的档案名。
    两者都没有时只出主机名；都没有才落到「未命名设备」。

    设置里的「被测机名称」仍然优先——有人就是想手工指定。但它的历史默认值
    历史默认名视作空，否则又回到「所有平台都叫同一个名字」。

    返回 dict，随 run 的环境快照一起落证据，报告与对比都读它，
    以后改设置也不会把老记录的名字改掉。
    """
    env = env or {}
    dev = dev or {}
    settings = settings or {}

    host = (env.get("hostname") or (dev.get("env") or {}).get("hostname") or "").strip()
    manual = (settings.get("dut_name") or "").strip()
    if manual == LEGACY_DUT_NAME:
        manual = ""
    if manual:
        return {"label": manual, "host": host, "desc": "", "source": "settings"}

    desc = (dev.get("note") or "").strip()
    if not desc:
        name = (dev.get("name") or "").strip()
        if name and name != host and not _AUTO_NAME_RE.match(name):
            desc = name
    if host and desc:
        label = "%s（%s）" % (host, desc)
    else:
        label = host or desc or "未命名设备"
    return {"label": label, "host": host, "desc": desc,
            "source": "hostname+desc" if (host and desc) else ("hostname" if host else
                                                               ("desc" if desc else "fallback"))}


def label_from_env(env, settings=None, dev=None):
    """从 run 的环境快照还原设备标识。

    新 run 在开跑时就把 dut.label 定死并落进快照，改设置不会回头改老记录。
    老 run 快照里没有 dut，按当时的旧口径回退（设置值 → 档案名 → 主机名），
    所以重导出老包时名字仍按当年记录，不会被新规则悄悄改掉。
    """
    env = env or {}
    dut = env.get("dut") or {}
    if dut.get("label"):
        return dut["label"]
    settings = settings or {}
    manual = (settings.get("dut_name") or "").strip()
    if manual:
        return manual
    dev = dev or env.get("device") or {}
    return (dev.get("name") or env.get("hostname") or "未命名设备")


def summarize(device):
    """给前端/报告用的设备摘要。"""
    d = (device or {}).get("derived") or {}
    return {
        "id": (device or {}).get("id"),
        "name": (device or {}).get("name"),
        "kind": (device or {}).get("kind"),
        "kind_label": KIND_LABEL.get((device or {}).get("kind"), (device or {}).get("kind")),
        "cpus": d.get("cpus"),
        "cpus_physical": d.get("cpus_physical"),
        "cpus_smt": d.get("cpus_smt"),
        "cpus_quota": d.get("cpus_quota"),
        "mem_gib": d.get("mem_gib"),
        "arch": d.get("arch"),
        "cpu_model": d.get("cpu_model"),
        "hostname": d.get("hostname"),
        "is_vm": d.get("is_vm"),
        "density_ladder": ",".join(str(x) for x in (d.get("ladder") or [])),
        "sb_cpus": d.get("sb_cpus"),
        "sb_mem_gib": d.get("sb_mem_gib"),
        "recipe_gib": d.get("recipe_gib"),
        "root_gate_gib": d.get("root_gate_gib"),
        "probed_at": (device or {}).get("probed_at"),
    }
