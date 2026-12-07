# -*- coding: utf-8 -*-
"""v3.0 判定引擎（与 v2 的 judge.py 并行，互不干扰）。

判定三层：
    全局策略   重复性 CV ≤ 5%、75°C 停载、55°C 入场 —— 对 36 项一致生效
    用例门禁   catalog 里 case.judge.checks，按层归属判
    报告契约   case.judge.contract，不判 PASS/FAIL，但缺指标时禁止出结论

六状态：
    PASS / LIMITED / FAIL / BLOCKED / NOT_RUN / N/A

一个刻意的取舍：门禁里 mode=human 的条目在没被确认前，结论一律不算数
（conclusive=False），状态降为 LIMITED。宁可少报，不把"没人看过"当成通过。
"""
from __future__ import annotations

import math

import evidence_contract

STATE_PASS = "PASS"
STATE_LIMITED = "LIMITED"
STATE_FAIL = "FAIL"
STATE_BLOCKED = "BLOCKED"
STATE_NOT_RUN = "NOT_RUN"
STATE_NA = "N/A"
# 门禁级的 N/A：这条判据在本机不成立（不是没测到，是测不了）。
# 与 PENDING 严格区分——PENDING 是「还缺数据，补齐后可判」，
# N/A 是「前提不存在，再等也等不出数」。两者的处理完全不同：
# PENDING 会让结论停在 LIMITED，N/A 只是把这一项标出来，其余照常出结论。
RESULT_NA = "NA"
# 只记录、不判定的条目：性能类量（到达率、召回、耗时、CV）落在这里。
# 它不参与 failed/pending，也不影响总判定——数照样算出来、照样写进报告，
# 但不把「这台机器的性能没到某个数」表述成「这一项没通过」。
RESULT_ADVISORY = "ADVISORY"

LAYER_EXEC = "exec"
LAYER_VALUE = "value"
LAYER_QUALITY = "quality"
LAYER_REPEAT = "repeat"
LAYER_CAPACITY = "capacity"


# ---------------------------------------------------------------- 工具
def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def cv_pct(vals):
    """变异系数，总体标准差口径（与 v2 的 drivers.cv_pct 一致）。"""
    xs = [_num(v) for v in vals if _num(v) is not None]
    if len(xs) < 2:
        return None
    mean = sum(xs) / len(xs)
    if mean == 0:
        return None
    var = sum((x - mean) ** 2 for x in xs) / len(xs)
    return math.sqrt(var) / mean * 100.0


def _cmp(op, got, want):
    a, b = _num(got), _num(want)
    if a is None:
        return None
    if isinstance(want, bool) or isinstance(got, bool):
        a, b = bool(got), bool(want)
    elif b is None:
        return None
    if op == "eq":
        return a == b
    if op == "ne":
        return a != b
    if op == "ge":
        return a >= b
    if op == "gt":
        return a > b
    if op == "le":
        return a <= b
    if op == "lt":
        return a < b
    raise ValueError("未知比较符：%s" % op)


# ---------------------------------------------------------------- 取数
def _metric_value(rec, key):
    """先看 rec.metrics，再看各轮的 metrics。返回标量或列表。"""
    m = rec.get("metrics") or {}
    if key in m:
        return m[key]
    rounds = rec.get("rounds") or []
    vals = []
    for r in rounds:
        rm = r.get("metrics") or {}
        if key in rm:
            vals.append(rm[key])
    return vals or None


def _repeat_metric(rec, policy):
    """重复性层：优先用记录里直接给的值，否则由各轮算 CV。"""
    m = rec.get("metrics") or {}
    if "cv_pct" in m:
        return _num(m["cv_pct"])
    key = rec.get("primary_metric")
    rounds = rec.get("rounds") or []
    if key and rounds:
        vals = [r.get("metrics", {}).get(key) for r in rounds]
        return cv_pct(vals)
    return None


# ---------------------------------------------------------------- 单条门禁
def _check_row(case, chk, rec, ok, why):
    """一条门禁的判据明细（判据 / 实测 / 结论 / 依据）。

    为什么在判定层生成、而不是报告层现拼：判据、实测、结论必须出自同一次判定。
    门禁级人工确认是「拿执行快照重判、不重跑命令」，报告层若自己再去取 metrics，
    就可能配上一份不同的数，同一行里出现「实测 68、说明写不满足 75」的自相矛盾。
    """
    row = {"id": chk["id"], "layer": chk["layer"], "mode": chk["mode"],
           "msg": chk.get("msg") or "", "halt": bool(chk.get("halt")),
           "status": ("PASS" if ok is True else "FAIL" if ok is False
                      else RESULT_NA if ok == RESULT_NA
                      else RESULT_ADVISORY if ok == RESULT_ADVISORY
                      else "PENDING"),
           "why": why or ""}
    if chk["mode"] == "auto":
        row["k"] = chk.get("k")
        row["op"] = chk.get("op")
        row["want"] = chk.get("v")
        got = _metric_value(rec, chk.get("k"))
        # 单元素列表还原成标量：报告里显示「[68.0]」没有意义
        if isinstance(got, list) and len(got) == 1:
            got = got[0]
        row["got"] = got
    elif chk["mode"] == "script":
        spec = evidence_contract.script_spec((case or {}).get("id"), chk["id"]) or {}
        row["files"] = spec.get("files") or ""
        row["rule"] = spec.get("rule") or ""
        row["detail"] = (((rec.get("verify_detail") or {}).get(chk["id"]) or {})
                         .get("detail") or "")
    else:
        row["confirmed"] = (rec.get("human_confirmed") or {}).get(chk["id"])
    return row


def _judge_check(chk, rec, policy):
    """返回 (结果, 说明)。结果为 True/False/None（None 表示缺数据）。"""
    mode = chk["mode"]

    if mode == "human":
        confirmed = (rec.get("human_confirmed") or {}).get(chk["id"])
        if confirmed is None:
            return None, "待人工确认"
        return (True if confirmed else False), ("" if confirmed else chk["msg"])

    if mode == "script":
        ver = (rec.get("verified") or {}).get(chk["id"])
        detail = ((rec.get("verify_detail") or {}).get(chk["id"]) or {}).get("detail")
        if ver is None:
            # 核验做不了（缺产物、缺登记值、缺容差）就把原因带出来，
            # 不要只说「待核验」——现场看不出到底卡在哪一步。
            return None, ("待核验：" + detail) if detail else "待核验脚本得出结论"
        if ver:
            return True, ""
        return False, (detail or chk["msg"])

    # auto
    key = chk["k"]
    # 先看「前提」而不是先看「值」。CPU-RUNTIME-01 的温度判据要的是负载期间的带内温区
    # 峰值：虚拟机没有 thermal_zone，这个数在本机永远采集不到。原来的实现
    # 只会报「缺 temp_peak_c」，于是这条用例永远停在待确认上，看不出到底是
    # 机器没有温区、还是采样脚本没写对。na_if 把这件事说清楚：当某个指标
    # 达到声明值时，这条判据按 N/A 处理，并把原因带出去。
    na = chk.get("na_if") or {}
    if na:
        nv = _metric_value(rec, na.get("k"))
        if na.get("eq") is not None and nv is not None and bool(nv) == bool(na["eq"]):
            return RESULT_NA, (chk.get("na_msg") or ("%s 在本机不成立" % key))
    got = _metric_value(rec, key)
    if isinstance(got, list):
        if not got:
            return None, "无 %s 样本" % key
        # 列表口径：按判据方向取最差的那一轮
        op = chk["op"]
        worst = None
        for g in got:
            r = _cmp(op, g, chk["v"])
            if r is None:
                continue
            if r is False:
                return False, "%s，第 %d 轮实测 %s（阈值 %s %s）" % (
                    chk["msg"], got.index(g) + 1, g, op, chk["v"])
            if worst is None:
                worst = r
        return (True if worst is not None else None), ("" if worst is not None else "无有效样本")
    if got is None:
        return None, "缺 %s" % key
    r = _cmp(chk["op"], got, chk["v"])
    if r is None:
        return None, "%s 无法比较" % key
    return r, ("" if r else "%s（实测 %s，要求 %s %s）" % (chk["msg"], got, chk["op"], chk["v"]))


# ---------------------------------------------------------------- 主判定
def evaluate(case, rec, axes=None):
    """判定一次执行记录。

    rec 结构：
        exec_ok         bool   命令是否跑通
        error           str    失败原因
        blocked         str    依赖缺失原因（许可、对端、设备）
        na              str    不具备该能力的原因
        halted          bool   是否触发保护性停止
        halt_reason     str
        metrics         dict   实测指标
        rounds          list   各轮记录，每轮含 metrics
        primary_metric  str    用于算 CV 的主指标名
        verified        dict   script 类核验结果 {check_id: bool}
        human_confirmed dict   human 类确认结果 {check_id: bool}
    """
    rec = rec or {}
    policy = (axes or {}).get("repeat_policy") or {
        "metric": "cv_pct", "op": "le", "v": 5,
        "on_exceed": "keep_raw",
        "msg": "样本 CV > 5%，不得用于横向对比；原值保留，不剔除不补跑",
    }

    out = {
        "case": case.get("id"),
        "state": STATE_NOT_RUN,
        "layers": {},
        "failed": [],
        "pending": [],
        "na": [],
        "advisories": [],
        "reasons": [],
        "checks": [],
        "conclusive": True,
    }

    # ---- 前置：不具备条件
    if rec.get("na"):
        out["state"] = STATE_NA
        out["reasons"].append(rec["na"])
        out["conclusive"] = False
        return out
    if rec.get("blocked"):
        out["state"] = STATE_BLOCKED
        out["reasons"].append(rec["blocked"])
        out["conclusive"] = False
        return out
    if not rec.get("exec_ok") and not rec.get("error") and not rec.get("halted"):
        out["reasons"].append("未执行")
        out["conclusive"] = False
        return out

    # ---- 逐层判
    layer_fail = {}
    layer_pending = {}
    layer_na = {}
    # 只含「只记录」条目的层：既没通过也没不通过，状态单列为 advisory。
    # 写成 pass 会让报告读成「这一层合格」，而它其实一条判定都没有。
    layer_adv = set()
    halt_hits = []
    checks = (case.get("judge") or {}).get("checks") or []

    for chk in checks:
        layer = chk["layer"]
        if layer == LAYER_REPEAT:
            continue
        ok, why = _judge_check(chk, rec, policy)
        if chk.get("advisory"):
            layer_adv.add(layer)
            # 只记录不判定：阈值在这里只是「读数旁的参考线」。
            # 超了照实写进 why，但它不进 failed，也不进 pending。
            note = why or ("实测在参考线之内（%s %s，仅记录）" % (chk.get("op"), chk.get("v")))
            out["checks"].append(_check_row(case, chk, rec, RESULT_ADVISORY, note))
            out["advisories"].append({"id": chk["id"], "layer": layer, "msg": note,
                                      "got": _metric_value(rec, chk.get("k")),
                                      "want": chk.get("v"), "op": chk.get("op")})
            continue
        out["checks"].append(_check_row(case, chk, rec, ok, why))
        if ok is False and chk.get("halt"):
            # 保护性停止：记 LIMITED，不记 FAIL
            halt_hits.append(why)
        elif ok is False:
            layer_fail.setdefault(layer, []).append(chk["id"])
            out["failed"].append({"id": chk["id"], "layer": layer, "msg": why})
        elif ok is None:
            layer_pending.setdefault(layer, []).append(chk["id"])
            out["pending"].append({"id": chk["id"], "layer": layer, "msg": why})
        elif ok == RESULT_NA:
            # 本机不成立：既不进 failed，也不进 pending。
            # 进 pending 会让整条用例永远停在 LIMITED，等一个永远不会有的数；
            # 进 failed 更糟，等于拿「机器没有温度传感器」判这台机器散热不合格。
            layer_na.setdefault(layer, []).append(chk["id"])
            out["na"].append({"id": chk["id"], "layer": layer, "msg": why})

    # 重复性层：只记录不判定。
    # CV 回答的是「这个数能不能拿去横向对比」，不是「这项合不合格」。阈值仍作为
    # 参照线写进说明，但不再据此把整条用例降级——现场要的是「实测 CV 多少」，
    # 而不是「重复性没通过」这个结论。样本不足 2 轮也照实写，不挂成待确认。
    involved = {l["id"] for l in (case.get("judge") or {}).get("layers") or []}
    if LAYER_REPEAT in involved:
        cv = _repeat_metric(rec, policy)
        got = round(cv, 2) if isinstance(cv, (int, float)) else None
        row = {"id": "cv_pct", "layer": LAYER_REPEAT, "mode": "auto", "k": "cv_pct",
               "op": policy["op"], "want": policy["v"], "msg": policy["msg"],
               "halt": False, "got": got}
        if cv is None:
            note = "样本不足 2 轮，CV 无法计算（只记录，不影响结论）"
            out["checks"].append(dict(row, status=RESULT_ADVISORY, why=note))
            out["advisories"].append({"id": "cv_pct", "layer": LAYER_REPEAT, "msg": note,
                                      "got": None, "want": policy["v"], "op": policy["op"]})
        elif cv > policy["v"]:
            note = ("实测 %.2f%%，高于参考线 %.0f%%：单次读数可用，横向对比需谨慎；"
                    "原值保留，不剔除不补跑") % (cv, policy["v"])
            out["checks"].append(dict(row, status=RESULT_ADVISORY, why=note))
            out["advisories"].append({"id": "cv_pct", "layer": LAYER_REPEAT, "msg": note,
                                      "got": got, "want": policy["v"], "op": policy["op"]})
        else:
            out["checks"].append(dict(row, status="PASS", why=""))
        out["layers"][LAYER_REPEAT] = {"state": "advisory", "cv_pct": got}

    for lid in (LAYER_EXEC, LAYER_VALUE, LAYER_QUALITY, LAYER_CAPACITY):
        if lid in layer_fail:
            out["layers"][lid] = {"state": "fail", "ids": layer_fail[lid]}
        elif lid in layer_pending:
            out["layers"][lid] = {"state": "pending", "ids": layer_pending[lid]}
        elif lid in layer_na:
            # 该层只剩「本机不成立」的条目：结论是「未评估」，不是「通过」。
            # 两者都写 pass，等于把「没测」洗成「合格」。
            out["layers"][lid] = {"state": "na", "ids": layer_na[lid]}
        elif lid in layer_adv:
            out["layers"][lid] = {"state": "advisory"}
        elif lid in involved:
            out["layers"][lid] = {"state": "pass"}

    # ---- 汇总
    hard_fail = any(l in layer_fail for l in (LAYER_VALUE, LAYER_QUALITY, LAYER_CAPACITY))
    exec_fail = LAYER_EXEC in layer_fail
    halted = bool(rec.get("halted")) or bool(halt_hits)
    if halt_hits and not rec.get("halt_reason"):
        rec = dict(rec, halt_reason=halt_hits[0])
    any_pending = bool(out["pending"])

    # 保护性停止优先：触顶停载时跑出来的数据本来就不完整，
    # 拿它去比阈值会得出「性能不达标」的假结论，这是最不该出的错。
    if halted:
        out["state"] = STATE_LIMITED
        out["reasons"].append("触发保护性停止：%s" % (rec.get("halt_reason") or "未注明"))
        out["conclusive"] = False
    elif not rec.get("exec_ok"):
        out["state"] = STATE_FAIL
        out["reasons"].append(rec.get("error") or "执行失败")
    elif exec_fail:
        out["state"] = STATE_FAIL
        out["reasons"].append("执行层门禁未通过")
    elif hard_fail:
        out["state"] = STATE_FAIL
        out["reasons"].append("数值层或质量层未达门禁")
    elif any_pending:
        out["state"] = STATE_LIMITED
        out["reasons"].append("尚有 %d 项未确认，结论暂不成立" % len(out["pending"]))
        out["conclusive"] = False
    else:
        out["state"] = STATE_PASS

    if any_pending:
        out["conclusive"] = False
    # 有判据在本机不适用时，「全部门禁成立」这句话就不成立：那条判据
    # 根本没被评估过。这里不给 PASS，也不给 FAIL——按既定口径降为 LIMITED，
    # 并把缺的那条依据写进原因。只有全部判据都不适用时才给 N/A（本项在本机
    # 整体不参与判定）。这一条比「没失败就记 PASS」更保守，是有意为之：
    # 报告里一个 PASS 会被读成「散热合格」，而这里其实只是没读到温区。
    judged = [c for c in out["checks"]
              if c.get("status") in ("PASS", "FAIL", "PENDING")]
    if out["na"] and out["state"] == STATE_PASS:
        if judged:
            out["state"] = STATE_LIMITED
            out["reasons"].append(
                "有 %d 条判据在本机不适用（%s），结论不含其依据" % (
                    len(out["na"]), "、".join(n["id"] for n in out["na"])))
        else:
            out["state"] = STATE_NA
            out["reasons"].append(out["na"][0].get("msg") or "前提在本机不成立")
        out["conclusive"] = False
    return out


# ---------------------------------------------------------------- 报告契约
def check_contract(case, rec):
    """报告生成前的契约校验：该同报的字段缺没缺。

    返回缺失清单；非空时报告不得以该项出结论。
    """
    missing = []
    m = (rec or {}).get("metrics") or {}
    for item in (case.get("judge") or {}).get("contract") or []:
        need = item.get("fields") or []
        lack = [f for f in need if f not in m or m[f] in (None, "")]
        if lack:
            missing.append({"k": item.get("k"), "missing": lack, "msg": item.get("msg")})
    return missing


def summarize(results):
    """一批判定的汇总：状态计数 + 是否可出整体结论。"""
    from collections import Counter
    c = Counter(r["state"] for r in results)
    return {
        "count": len(results),
        "states": dict(c),
        "all_conclusive": all(r.get("conclusive", False) for r in results) if results else False,
    }
