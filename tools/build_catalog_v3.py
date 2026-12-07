# -*- coding: utf-8 -*-
"""把 36 项方案数据合成 v3.0 用例目录。

数据来源：
    方案侧   tools/plan36_data.py   —— 台账原文（目标、矩阵、判据、门禁、前置）
             tools/plan36_brief.py  —— 改写为"尚未开测"的执行条件与开测前确认
    执行侧   tools/steps_a..d.py    —— 环境准备、执行步骤、证据清单、中止与降级
    判定侧   tools/catalog_v3_spec.py —— 五判定层、六状态、全局策略、36 项专属门禁

输出：catalog/cases_v3.json（不覆盖 v2 的 catalog/cases.json）
"""
from __future__ import annotations

import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import plan36_data as D          # noqa: E402
import plan36_brief as B         # noqa: E402
import catalog_v3_spec as S      # noqa: E402
import steps_a, steps_b, steps_c, steps_d  # noqa: E402
import matrix_v3  # noqa: E402

STEPS = {}
for _m in (steps_a, steps_b, steps_c, steps_d):
    STEPS.update(_m.STEPS)

MATRIX_ITEMS = matrix_v3.build()

HUMAN_HINT = ("授权", "物理", "BIOS", "插拔", "温箱", "现场", "人工", "线缆", "背板", "拆装")
HALT_HINT = ("立即停载", "停载", "中止", "终止", "作废", "不得继续")

# 矩阵来源必须显式标：正则判断不出来。
#   fixed         配置维度已写清，可直接按描述展开
#   to_be_defined 只给了「N 配置 × M 次」，清单待开测前导入；未导入即 BLOCKED
#   partial       维度给了但查询/参数档未列全
#   external      按实际设备枚举，无设备即 N/A
# 计数为可枚举的配置个数，None 表示不是「配置 × 次数」型。
MATRIX_META = {
    "SYS-HW-AUDIT-01": (None, "fixed", "带内/带外/身份三条采集线，无配置枚举"),
    "CPU-BASE-01": (None, "fixed", "sysbench 两档线程 + SPEC 四子项"),
    "CPU-RUNTIME-01": (None, "fixed", "Python 240 + pyperformance 96 + 标准组 97 + 受限组 46；worker 两档各 5 轮"),
    "CPU-BUILD-01": (8, "fixed", "1/88/176/352 四档布局 × clean 与 incremental"),
    "MEM-BANDWIDTH-01": (20, "to_be_defined", "20 种内存布局清单未在依据中给出"),
    "MEM-LATENCY-01": (180, "to_be_defined", "180 组窗口配置清单未给出"),
    "MEM-NUMA-01": (16, "to_be_defined", "锁竞争 16 配置清单未给出"),
    "MEM-ALLOC-01": (36, "to_be_defined", "36 配置清单未给出"),
    "STOR-BLOCK-01": (24, "to_be_defined", "24 配置清单未给出；仅明确 4K 随机读/写 QD32"),
    "NET-TCP-01": (None, "fixed", "单流/多流 × MTU × bond 两模式 × TLS"),
    "NET-RDMA-01": (None, "fixed", "单向/双向 × 2B–8MB 消息阶梯"),
    "SBX-TRAJ-01": (12, "to_be_defined", "12 配置清单未给出"),
    "SBX-RUNTIME-01": (54, "to_be_defined", "54 配置清单未给出；另有 18 组池化配对"),
    "SBX-CODETASK-01": (None, "to_be_defined", "可执行子集未列；分母固定 100 项"),
    "SBX-RL-01": (8, "to_be_defined", "8 配置清单未给出"),
    "DB-OLAP-01": (None, "fixed", "SF10 30 项 + SF100 八核 11 项，两版本各 3 次"),
    "DB-OLTP-01": (19, "to_be_defined", "19 配置清单未给出；规模与到达率维度已明确"),
    "DB-KV-01": (57, "to_be_defined", "57 配置清单未给出"),
    "DB-MQ-01": (9, "to_be_defined", "9 配置清单未给出"),
    "VEC-SEARCH-01": (32, "partial", "数据集 4 种与索引参数已给；32 查询配置档未列全"),
    "VEC-EMBED-01": (24, "to_be_defined", "24 配置清单未给出"),
    "VEC-LLM-01": (None, "fixed", "32B/7B × 并发档 × context，已写清"),
    "VEC-GPU-01": (None, "external", "按实际 GPU 与适用链路枚举"),
    "VEC-GPUBACKEND-01": (None, "external", "按实际后端枚举"),
    "STOR-ALGO-01": (96, "to_be_defined", "96 配置清单未给出"),
    "STOR-OBJ-01": (4, "to_be_defined", "4 配置清单未给出"),
    "STOR-CTX-01": (24, "to_be_defined", "24 配置清单未给出"),
    "HPC-LINPACK-01": (None, "fixed", "BLAS/FFTW/NVPL 24 组 + HPL 两档 N + HPCG 128³"),
    "HPC-CFD-01": (None, "fixed", "OpenFOAM 阶梯流 + LAMMPS 40 资格 / 15 正式"),
    "APP-GRAPH-01": (12, "to_be_defined", "12 配置清单未给出；节点与出度已明确"),
    "APP-MEDIA-01": (44, "to_be_defined", "24 视频配置 + 20 图像配置，明细未给出"),
    "APP-FIN-01": (6, "to_be_defined", "6 配置清单未给出"),
    "APP-EDA-01": (20, "to_be_defined", "20 资格组未列；9 次构建 + 30 次仿真"),
    "APP-ORCH-01": (7, "to_be_defined", "7 组任务未列；共 33 次正式"),
    "REL-SOAK-01": (None, "fixed", "单一配方：160 worker / 192GiB / 86400s"),
    "REL-FAULT-01": (8, "to_be_defined", "8 配置清单未给出"),
}


def _matrix(cid, texts):
    """保留原文，另给出可机读的规模与来源（来源取自显式表）。"""
    if cid not in MATRIX_META:
        raise SystemExit("MATRIX_META 缺少：%s" % cid)
    count, source, note = MATRIX_META[cid]
    m = {"desc": list(texts), "count": count, "source": source, "note": note}
    items = MATRIX_ITEMS.get(cid)
    if items:
        m["items"] = items
        m["items_derived"] = True
        m["confirmed"] = False
        m["items_note"] = (
            "条数按方案原文；清单按工具标准用法推导，非客户依据原文，"
            "开测前须逐项确认后方可执行"
        )
    else:
        m["items"] = []
    return m


def _repeat(text, items):
    """单组次数一致的项给出 n；APP-MEDIA-01 视频 3 次、图像 5 次这类不均匀的，
    n 置空，次数落在每条的 repeats 上。"""
    per_item = [i["repeats"] for i in items if "repeats" in i]
    if per_item:
        uniform = len(set(per_item)) == 1
        return {"desc": text, "n": per_item[0] if uniform else None,
                "per_item": not uniform,
                "total_runs": sum(per_item)}
    n = None
    m = re.search(r"[×x]\s*(\d+)", text) or re.search(r"(\d+)\s*(?:次|轮)", text)
    if m:
        n = int(m.group(1))
    return {"desc": text, "n": n}


def _tools(text):
    """按顿号切分工具名，逗号只在括号外才算分隔符。

    否则「ipmitool（带外，需 BMC 授权）」会被那个中文逗号切成
    「ipmitool（带外」和「需 BMC 授权）」，展示出来是两件不存在的工具。
    """
    out, buf, depth = [], [], 0
    for ch in text:
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        if ch in "、，," and depth == 0:
            seg = "".join(buf).strip()
            if seg:
                out.append(seg)
            buf = []
            continue
        buf.append(ch)
    seg = "".join(buf).strip()
    if seg:
        out.append(seg)
    return out


def _steps_block(cid):
    st = STEPS[cid]
    items = []
    humans, halts = [], []
    for s in st["steps"]:
        blob = s["act"] + s["chk"]
        # 步骤自己声明了就以声明为准（见 steps_a.s 的说明），没声明才按关键词猜。
        # 关键词兜底是为了不必给 200 多个步骤逐条补声明，但它的代价是把
        # 「判读里提到现场」误当成「这一步要人到现场操作」。
        human = s["human"] if s.get("human") is not None else any(h in blob for h in HUMAN_HINT)
        halt = s["halt"] if s.get("halt") is not None else any(h in blob for h in HALT_HINT)
        if human:
            humans.append(s["no"])
        if halt:
            halts.append(s["no"])
        items.append({
            "no": s["no"], "act": s["act"], "cmd": s["cmd"], "chk": s["chk"],
            "human": human, "halt": halt,
        })
    return {
        "env": st["env"],
        "items": items,
        "art": st["art"],
        "abort": st["abort"],
        "duration": st["dur"],
        "depends": st["dep"],
        "privilege": st["priv"],
        "human_points": humans,
        "halt_points": halts,
    }


def _confirm_points(prep):
    """开测前确认项按分号拆成条目，这些天然是人工核对，平台只负责勾选留痕。"""
    parts = [p.strip("。 ") for p in re.split(r"[；;]", prep) if p.strip("。 ")]
    return parts


def build():
    B.apply(D.CASES)
    by_id = {c["id"]: c for c in D.CASES}

    order_of = {}
    for gid, _gname, ids in S.GROUPS:
        for i, cid in enumerate(ids, 1):
            order_of[cid] = (gid, i)

    assert set(order_of) == set(by_id), (
        "分组与台账不一致：缺 %s，多 %s"
        % (sorted(set(by_id) - set(order_of)), sorted(set(order_of) - set(by_id)))
    )

    cases = []
    for cid in [c for _g, _n, ids in S.GROUPS for c in ids]:
        c = by_id[cid]
        if cid not in S.SPEC:
            raise SystemExit("SPEC 缺少判定规格：%s" % cid)
        spec = S.SPEC[cid]
        gid, order = order_of[cid]

        layers = [{"id": l, "name": dict((a, b) for a, b, _d in S.LAYERS)[l]}
                  for l in spec["layers"]]

        cases.append({
            "id": cid,
            "group": gid,
            "order": order,
            "priority": c["prio"],
            "class": c["cls"],
            "name": c["name"],
            "goal": c["goal"],
            "metric": c["metric"],
            "scale": c["scale"],
            "tools": _tools(c["tool"]),
            "tool_note": c["tool"],
            "driver": "steps",
            "matrix": _matrix(cid, c["matrix"]),
            "repeat": _repeat(c["repeat"], MATRIX_ITEMS.get(cid, [])),
            "judge": {
                "layers": layers,
                "checks": spec["checks"],
                "contract": spec["contract"],
                "notes": [{"title": t, "desc": d} for t, d in c["judge"]],
            },
            "gate": c["gate"],
            "pre": c["pre"],
            "cond": c["cond"],
            "prep": c["prep"],
            "confirm": _confirm_points(c["prep"]),
            "fallback": c["fallback"],
            "run": _steps_block(cid),
        })

    groups = []
    for gid, gname, ids in S.GROUPS:
        groups.append({
            "id": gid, "name": gname, "charter": S.GROUP_CHARTER[gid],
            "count": len(ids), "ids": list(ids),
        })

    # 档位口径与能力门槛（开发侧数据，见 tools/fit_v3.py）
    import fit_v3
    fit_v3.apply_catalog(cases)

    # 发行版适配（见 tools/fit_os.py）：env 里的 apt 包名换算成各族的包名，
    # 以及发行版专属路径/参数。放在档位之后——档位会先把「验证档不装包」
    # 那条换上，适配层就不必再管已经换掉的命令。
    import fit_os
    n_fit = fit_os.apply_catalog(cases)
    print("发行版适配声明：%d 条用例" % n_fit)

    return {
        "schema": S.SCHEMA,
        "platform": S.PLATFORM,
        "groups": groups,
        "axes": {
            "judge_layers": [{"id": a, "name": b, "desc": c} for a, b, c in S.LAYERS],
            "states": [{"id": a, "name": b, "action": c} for a, b, c in S.STATES],
            "repeat_policy": S.REPEAT_POLICY,
            "thermal": S.THERMAL,
            "duration": S.DURATION,
        },
        "count": len(cases),
        "cases": cases,
    }


def _validate(cat):
    errs = []
    ids = [c["id"] for c in cat["cases"]]
    if len(set(ids)) != len(ids):
        errs.append("用例 id 重复")
    layer_ids = {l["id"] for l in cat["axes"]["judge_layers"]}
    for c in cat["cases"]:
        for chk in c["judge"]["checks"]:
            if chk["layer"] not in layer_ids:
                errs.append("%s check %s 层非法：%s" % (c["id"], chk["id"], chk["layer"]))
            if chk["op"] not in ("eq", "ne", "ge", "gt", "le", "lt"):
                errs.append("%s check %s op 非法：%s" % (c["id"], chk["id"], chk["op"]))
            if chk["mode"] not in ("auto", "script", "human"):
                errs.append("%s check %s mode 非法" % (c["id"], chk["id"]))
        if c["run"]["human_points"] and not c["judge"]["checks"]:
            # 允许：有些项全靠报告契约，人工点在执行步骤里
            pass
    return errs


def main():
    cat = build()
    errs = _validate(cat)
    if errs:
        print("校验失败：")
        for e in errs[:20]:
            print("  -", e)
        raise SystemExit(1)

    out = os.path.join(ROOT, "catalog", "cases_v3.json")
    with io.open(out, "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False, indent=1)
        f.write("\n")

    # ---------------- 统计
    checks = [chk for c in cat["cases"] for chk in c["judge"]["checks"]]
    contracts = [x for c in cat["cases"] for x in c["judge"]["contract"]]
    steps = [s for c in cat["cases"] for s in c["run"]["items"]]
    humans = [s for s in steps if s["human"]]
    print("用例 %d 项，%d 组" % (cat["count"], len(cat["groups"])))
    print("判定门禁 %d 条（auto %d / script %d / human %d）" % (
        len(checks),
        sum(1 for c in checks if c["mode"] == "auto"),
        sum(1 for c in checks if c["mode"] == "script"),
        sum(1 for c in checks if c["mode"] == "human")))
    print("报告契约 %d 条" % len(contracts))
    print("判据原文 %d 条（保留供文档使用）" % sum(len(c["judge"]["notes"]) for c in cat["cases"]))
    print("执行步骤 %d 步，其中人工确认点 %d 步、含中止条件 %d 步" % (
        len(steps), len(humans), sum(1 for s in steps if s["halt"])))
    from collections import Counter
    src = Counter(c["matrix"]["source"] for c in cat["cases"])
    print("矩阵来源：" + " / ".join("%s %d" % (k, v) for k, v in src.most_common()))
    print("开测前确认项 %d 条（人工核对）" % sum(len(c["confirm"]) for c in cat["cases"]))
    nitems = sum(len(c["matrix"]["items"]) for c in cat["cases"])
    print("配置清单 %d 条（%d 项已补齐，全部待开测前确认）" % (
        nitems, sum(1 for c in cat["cases"] if c["matrix"]["items"])))
    print("输出：catalog/cases_v3.json  %.1f KB" % (os.path.getsize(out) / 1024))
    print("\n分组：")
    for g in cat["groups"]:
        print("  %-3s %-14s %2d 项" % (g["id"], g["name"], g["count"]))


if __name__ == "__main__":
    main()
