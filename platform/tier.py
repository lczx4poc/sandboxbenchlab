#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tier.py — 测试档位（测试规模）与用例规格缩放。

v2.1 引入。解决两个瓶颈：

  1. 规格锁死：原来用例参数按 目标真机写死（8 核沙箱、16GiB 配方、
     24h 长测、20 并发池化），换到 4 核 / 16GiB 的 x86 虚拟机上要么跑不动，
     要么跑起来就 OOM。档位给出「这套机器上实际跑多大」的统一口径。

  2. 规模过大：完整档是给物理机的，验证档把长测压到分钟级、池化并发压到 6、
     密度压到 4 档。同一份 catalog，换档换规模，不改用例定义。

三条边界（与 device_profile 的调参原则一致）：

  - 档位只缩放「规模」，不缩放「判据方向」。保持率下限 90%、p99 上限这类
    性能阈值一律不动，否则不同档位出的分数不能横向比。
  - 有效规格 = min(档位上限, 设备派生)，两头都不突破。大机器选验证档就跑小规模，
    小机器选完整档就按设备能给的跑，并在结果里说明是设备在卡。
  - 档位不是准入闸门。设备不满足档位要求时只提示差距，不拒绝执行——通用工具
    不该因为机器小就罢工。阻断语义由 gate.strict 单独控制。
"""
from __future__ import annotations

# 档位定义。require 是「这套档位设计的标称机器」，用于页面上提示差距，
# 不是硬门槛；scale 是「这套档位允许的最大规模」。
TIER_DEFS = {
    "full": {
        "id": "full",
        "name": "物理机完整档",
        "short": "完整",
        "desc": "给 目标机 / x86 物理机的全量口径。长测按小时计，池化与密度按真机能力铺满。",
        "require": {"cpus": 16, "mem_gib": 128, "disk_gib": 1024},
        "scale": {
            "sb_cpus": 8, "sb_mem_gib": 16,
            "density_cap": 8,
            "pool_n": 20, "cold_n": 20,
            "lifecycle_n": 12, "confirm_n": 300,
            "soak_s": 86400,
            "fio_qd": 256, "bigobj_gib": 64,
            "repeats_cap": 5,
            "mem_recipe_gib": 16, "root_gate_gib": 25,
        },
        "strict": True,
    },
    "verify": {
        "id": "verify",
        "name": "验证档",
        "short": "验证",
        "desc": "给 4 核 / 16GiB / 200GiB 的验证机与虚拟机的口径。规模压到能在一轮内跑完，"
                "结论用于「这套沙箱能不能用」，不用于对外性能承诺。",
        "require": {"cpus": 4, "mem_gib": 16, "disk_gib": 200},
        "scale": {
            "sb_cpus": 2, "sb_mem_gib": 4,
            "density_cap": 4,
            "pool_n": 6, "cold_n": 6,
            "lifecycle_n": 6, "confirm_n": 60,
            "soak_s": 900,
            "fio_qd": 32, "bigobj_gib": 4,
            "repeats_cap": 3,
            "mem_recipe_gib": 4, "root_gate_gib": 5,
        },
        "strict": False,
    },
    "custom": {
        "id": "custom",
        "name": "自定义档",
        "short": "自定义",
        "desc": "在验证档的骨架上逐项改规模。只动规模，不动性能判据。",
        "require": {"cpus": 1, "mem_gib": 2, "disk_gib": 10},
        "scale": {
            "sb_cpus": 2, "sb_mem_gib": 4,
            "density_cap": 4,
            "pool_n": 6, "cold_n": 6,
            "lifecycle_n": 6, "confirm_n": 60,
            "soak_s": 900,
            "fio_qd": 32, "bigobj_gib": 4,
            "repeats_cap": 3,
            "mem_recipe_gib": 4, "root_gate_gib": 5,
        },
        "strict": False,
    },
}

TIER_ORDER = ("full", "verify", "custom")

# 可调规模项：键 → (名称, 最小, 最大, 单位, 说明)
# 前端自定义档按这张表渲染表单，后端按同一张表校验，避免两边各写一套。
SCALE_FIELDS = {
    "sb_cpus": ("单沙箱核数", 1, 64, "核", "每个沙箱分配多少核；决定密度阶梯的单档粒度"),
    "sb_mem_gib": ("单沙箱内存", 1, 512, "GiB", "每个沙箱内存配额"),
    "density_cap": ("密度档上限", 2, 64, "个", "并发沙箱档位的最高档"),
    "pool_n": ("池化并发", 1, 1000, "次", "池化/热启动类用例的取样次数"),
    "cold_n": ("冷启动并发", 1, 1000, "次", "冷启动类用例的取样次数"),
    "lifecycle_n": ("生命周期轮次", 1, 500, "轮", "创建→执行→销毁的循环次数"),
    "confirm_n": ("写入确认条数", 10, 10000, "条", "确认写/幂等用例的记录条数"),
    "soak_s": ("长测时长", 60, 604800, "秒", "稳定性长测的目标时长；达到才算跑满"),
    "fio_qd": ("fio 队列深度", 1, 512, "QD", "存储 IO 用例的队列深度"),
    "bigobj_gib": ("大对象体积", 1, 1024, "GiB", "边界与大对象用例的单文件体积"),
    "repeats_cap": ("重复轮数上限", 1, 50, "轮", "bench 类用例的最大重复轮数"),
    "mem_recipe_gib": ("内存配方上限", 2, 1024, "GiB", "门禁 G13 与配方类用例共用的内存量"),
    "root_gate_gib": ("根盘余量门槛", 1, 4096, "GiB", "磁盘余量检查的门槛"),
}

# 这些项由设备物理量派生，取 min(档位, 设备)；其余只由档位决定。
DEVICE_BOUND = {
    "sb_cpus": "sb_cpus",
    "sb_mem_gib": "sb_mem_gib",
    "density_cap": "density_max",
    "mem_recipe_gib": "recipe_gib",
    "root_gate_gib": "root_gate_gib",
}


def _ladder(n):
    """密度阶梯：1,2,4,8… 取不超过 n 的部分，末档补 n。"""
    n = max(2, int(n))
    seq = [1]
    while seq[-1] * 2 <= n:
        seq.append(seq[-1] * 2)
    if seq[-1] != n:
        seq.append(n)
    return seq


def get(tier_id):
    return TIER_DEFS.get(tier_id or "verify") or TIER_DEFS["verify"]


def normalize_custom(raw):
    """自定义档：只接受 SCALE_FIELDS 里声明的键，并把值夹到合法区间。"""
    out = dict(TIER_DEFS["custom"]["scale"])
    for k, (label, lo, hi, unit, _why) in SCALE_FIELDS.items():
        if k not in (raw or {}):
            continue
        try:
            v = int(float(raw[k]))
        except (TypeError, ValueError):
            continue
        out[k] = max(lo, min(hi, v))
    return out


def effective(tier_id, derived, custom_scale=None):
    """有效规格 = min(档位上限, 设备派生)。

    返回的 binding 记录每一项最终是谁在起约束（tier / device），
    报告与设置页都要能说清「这个数字为什么是这个数字」。
    """
    t = get(tier_id)
    scale = dict(t["scale"])
    if t["id"] == "custom":
        scale.update(normalize_custom(custom_scale))
    d = derived or {}
    eff = dict(scale)
    binding = dict((k, "tier") for k in scale)

    for key, dev_key in DEVICE_BOUND.items():
        if key not in eff:
            continue
        try:
            dv = int(float(d.get(dev_key) or 0))
        except (TypeError, ValueError):
            continue
        if dv <= 0:
            # 设备侧读不到，保持档位值，交给 data_ok 去说明
            continue
        if dv < int(eff[key]):
            eff[key] = dv
            binding[key] = "device"

    eff["sb_cpus"] = max(1, int(eff["sb_cpus"]))
    eff["sb_mem_gib"] = max(1, int(eff["sb_mem_gib"]))
    eff["density_cap"] = max(2, int(eff["density_cap"]))
    eff["mem_recipe_gib"] = max(2, int(eff["mem_recipe_gib"]))
    eff["root_gate_gib"] = max(1, int(eff["root_gate_gib"]))

    # 密度还要受内存约束：核数够但内存铺不下这么多沙箱，档位就是假的。
    # 按物理内存的 80% 留给沙箱，其余留给宿主与页缓存。
    try:
        mem_gib = float(d.get("mem_gib") or 0)
        if mem_gib > 0:
            by_mem = int(mem_gib * 0.8 // max(1, eff["sb_mem_gib"]))
            if by_mem < eff["density_cap"]:
                eff["density_cap"] = max(2, by_mem)
    except (TypeError, ValueError):
        pass

    eff["ladder"] = _ladder(eff["density_cap"])
    eff["density_top"] = eff["ladder"][-1]

    return {
        "tier": t["id"],
        "tier_name": t["name"],
        "strict": bool(t["strict"]),
        "scale": eff,
        "binding": binding,
        "device": {
            "cpus": d.get("cpus"),
            "mem_gib": d.get("mem_gib"),
            "best_disk_gib": d.get("best_disk_gib"),
        },
    }


def fitness(derived, tier_id):
    """设备与档位标称要求的差距。只提示，不阻断。

    判定留 10% 容差：档位写的是标称配置（16GiB / 200GiB），实际机器多为
    15.6GiB / 180GiB 这类取整后的可用量，卡在标称值上会把正常机器判成不满足。
    """
    t = get(tier_id)
    d = derived or {}
    req = t.get("require") or {}
    have = {
        "cpus": d.get("cpus") or 0,
        "mem_gib": d.get("mem_gib") or 0,
        "disk_gib": d.get("best_disk_gib") or 0,
    }
    label = {"cpus": "物理核数", "mem_gib": "内存", "disk_gib": "磁盘空间"}
    unit = {"cpus": "核", "mem_gib": "GiB", "disk_gib": "GiB"}
    gaps, tight = [], []
    for k, need in req.items():
        hv = float(have[k])
        if hv >= float(need):
            continue
        if hv >= float(need) * 0.9:
            tight.append({"k": k, "label": label[k], "need": need, "have": have[k],
                          "unit": unit[k]})
        else:
            gaps.append({"k": k, "label": label[k], "need": need, "have": have[k],
                         "unit": unit[k]})
    txt = []
    if gaps:
        txt.append("；".join("%s %s%s < 要求 %s%s" % (g["label"], g["have"], g["unit"],
                                                     g["need"], g["unit"]) for g in gaps))
    if tight:
        txt.append("；".join("%s %s%s 略低于标称 %s%s（按容差放行）" % (
            g["label"], g["have"], g["unit"], g["need"], g["unit"]) for g in tight))
    return {
        "tier": t["id"],
        "ok": not gaps,
        "gaps": gaps,
        "tight": tight,
        "require": req,
        "have": have,
        "text": ("满足本档标称要求" if not txt else "；".join(txt)),
    }


def scale_case(case, eff, log=None):
    """按有效规格缩放单条用例的规模参数（就地改副本，不动判据方向）。

    只处理两类：
      - params.arg 里的密度阶梯与计数
      - bench 的 cmd 字符串里的并发数占位符（由 drivers 替换，这里只补默认值）
    判据阈值（保持率 90%、p99 上限）一律不碰。
    """
    import json
    import re

    cid = (case or {}).get("id")
    out = json.loads(json.dumps(case))

    # v3 用例没有 params，规模写在 run.items 的命令里，走 tier_fit 的声明式替换。
    # 两种口径互斥：有 run.items 就是 v3，不再往下走 v2 的 params 分支。
    if (out.get("run") or {}).get("items"):
        import tier_fit
        tuned, changes = tier_fit.apply(out, eff)
        if log is not None:
            log.extend(changes)
        return tuned

    params = out.get("params") or {}
    scale = (eff or {}).get("scale") or {}

    def rec(key, old, new, why):
        if log is not None and old != new:
            log.append({"case": cid, "key": key, "from": old, "to": new, "why": why})

    # 密度阶梯：按有效密度上限重排
    ladder = scale.get("ladder") or [1, 2]
    if params.get("mode") == "density" and isinstance(params.get("arg"), str):
        old = params["arg"]
        try:
            first = int(str(old).split(",")[0])
        except (ValueError, IndexError):
            first = 1
        seq = [x for x in ladder if x >= first] or [min(ladder)]
        new = ",".join(str(x) for x in seq)
        if new != old:
            rec("params.arg", old, new,
                "档位 %s：密度上限 %d 档（单沙箱 %d 核）" % (
                    eff.get("tier_name"), scale.get("density_cap"), scale.get("sb_cpus")))
            params["arg"] = new

    # 生命周期轮次：arg 与 created 判据必须同步，否则 arg 调小了判据还在等 12 轮
    if cid == "SB-B01":
        n = int(scale.get("lifecycle_n") or 0)
        if n and str(params.get("arg")) != str(n):
            old = params.get("arg")
            params["arg"] = str(n)
            rec("params.arg", old, str(n), "档位 %s 的生命周期轮次" % eff.get("tier_name"))
        for ck in params.get("checks") or []:
            if ck.get("k") == "created" and int(ck.get("v") or 0) != n:
                old = ck.get("v")
                ck["v"] = n
                rec("checks.created.v", old, n, "跟随生命周期轮次")

    # 大对象体积：sb_fs.sh bigobj 的 arg 是 GiB 数
    if cid == "SB-B12":
        n = int(scale.get("bigobj_gib") or 0)
        if n and str(params.get("arg")) != str(n):
            old = params.get("arg")
            params["arg"] = str(n)
            rec("params.arg", old, str(n), "档位 %s 的大对象体积" % eff.get("tier_name"))

    # 写入确认条数
    if cid == "SB-E06":
        n = int(scale.get("confirm_n") or 0)
        if n and str(params.get("arg")) != str(n):
            old = params.get("arg")
            params["arg"] = str(n)
            rec("params.arg", old, str(n), "档位 %s 的写入确认条数" % eff.get("tier_name"))

    # 长测时长：混稳类用例的 arg 是秒数；D01 用的是 {{DURATION}} 占位符，也要按档位落值。
    # opt_in 的追加项（如 72h）不动——它本来就只在显式勾选时才跑，改小了名不副实。
    if params.get("long") and not params.get("opt_in"):
        n = int(scale.get("soak_s") or 0)
        arg = str(params.get("arg") or "")
        if n and (arg.isdigit() or arg.startswith("{{")):
            if arg != str(n):
                rec("params.arg", arg, str(n), "档位 %s 的长测时长" % eff.get("tier_name"))
                params["arg"] = str(n)
        # 判定要求跟着档位走：档位说跑 15 分钟，就不能只要求 30 秒——
        # 否则脚本提前退出仍然判「时长达标」，长测变成走过场。
        j = out.get("judge") or {}
        if n and j.get("kind") == "soak":
            want = int(n * 0.95)   # 留 5% 余量给脚本收尾
            if int(j.get("required_s_prestudy") or 0) != want:
                rec("judge.required_s_prestudy", j.get("required_s_prestudy"), want,
                    "档位 %s 的长测要求（%s 的 95%%）" % (eff.get("tier_name"), n))
                j["required_s_prestudy"] = want
                out["judge"] = j

    # 重复轮数：bench 类按档位上限压
    cap = int(scale.get("repeats_cap") or 0)
    if cap and int(out.get("default_repeats") or 1) > cap:
        old = out.get("default_repeats")
        out["default_repeats"] = cap
        rec("default_repeats", old, cap, "档位 %s 的重复轮数上限" % eff.get("tier_name"))

    out["params"] = params
    return out


def device_view(derived, eff):
    """把档位有效规格覆盖到设备派生视图上。

    device_profile.tune_case 只认这一个视图：既能看到设备物理量（cpus、mem_gib
    用于文案与合理性），也看到档位裁剪后的上限（density_max、recipe_gib 用于判据）。
    两个来源混在一处，是为了避免「判据按档位、文案按设备」这种自相矛盾。
    """
    d = dict(derived or {})
    s = (eff or {}).get("scale") or {}
    d.update({
        "sb_cpus": s.get("sb_cpus", d.get("sb_cpus")),
        "sb_mem_gib": s.get("sb_mem_gib", d.get("sb_mem_gib")),
        "density_max": s.get("density_cap", d.get("density_max")),
        "ladder": s.get("ladder", d.get("ladder")),
        "density_top": s.get("density_top", d.get("density_top")),
        "recipe_gib": s.get("mem_recipe_gib", d.get("recipe_gib")),
        "root_gate_gib": s.get("root_gate_gib", d.get("root_gate_gib")),
        "tier": (eff or {}).get("tier"),
        "tier_name": (eff or {}).get("tier_name"),
        "strict": (eff or {}).get("strict"),
        "binding": (eff or {}).get("binding"),
    })
    return d


def summary(derived, tier_id, custom_scale=None):
    """给设置页与报告用的一页摘要。"""
    t = get(tier_id)
    eff = effective(tier_id, derived, custom_scale)
    fit = fitness(derived, tier_id)
    s = eff["scale"]
    return {
        "id": t["id"], "name": t["name"], "short": t["short"], "desc": t["desc"],
        "strict": t["strict"], "require": t["require"],
        "fit": fit,
        "scale": dict((k, s[k]) for k in SCALE_FIELDS if k in s),
        "ladder": s["ladder"],
        "binding": eff["binding"],
        "device": eff["device"],
    }
