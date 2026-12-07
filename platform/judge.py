#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""judge.py — 判定策略层。

一条用例的「通过」含义根本不同，不能一套 CV 打天下：

  stability  跨轮数值稳定性（性能类）。看变异系数，超限降 LIMITED。
  passrate   通过率必须 100%（N 次操作里失败一次就不算过）。
  boolean    每轮必须为真（隔离生效 / 逃逸被拒 / 审计一致）。
  threshold  中位数与固定阈值比，方向由用例声明（越大越好 / 越小越好）。
  soak       长时任务。启动失败 → 触温 → 错误 → 闭环缺口 → 时长，逐级下落。

三条纪律（照抄审计口径，不给例外）：

  1. 轮次没跑满不得判 PASS。样本不足时不产生结论，只产生 FAIL。
  2. 只有 soak 允许出 NOT_RUN；且必须排在四项负面事实之后——
     「跑到 75°C 但只跑了 2 小时」必须报 FAIL，不能被 NOT_RUN 掩盖。
  3. 任何策略都不产生「近似通过」。不达标即 FAIL 或 LIMITED。

策略不替代逐项判据（checks）：checks 是证据明细，judge 是判定口径。
两者合成最终 verdict，报告里同时呈现。
"""
from __future__ import annotations

import statistics

KINDS = ("stability", "passrate", "boolean", "threshold", "soak")
CV_DEFAULT = 5.0
SOAK_KEYS = ("fatal", "touched_temp", "errors", "records_ok", "elapsed_s", "duration_s")


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def resolve(case):
    """取用例的判定配置；未声明时按驱动类型给默认策略。"""
    cfg = dict(case.get("judge") or {})
    if cfg.get("kind") not in KINDS:
        cfg["kind"] = "stability" if case.get("driver") == "bench" else "boolean"
    return cfg


def required_s(cfg, profile):
    """长测要求时长。预研/演示用缩短值，验收用真值——但缩短值仍必须达到，
    达不到同样判 NOT_RUN，绝不让「跑了 5 秒」冒充长测。"""
    if profile in ("acceptance", "real", "prod"):
        return _num(cfg.get("required_s"))
    return _num(cfg.get("required_s_prestudy")) or _num(cfg.get("required_s"))


def _cv(vals):
    if len(vals) < 2:
        return 0.0
    mean = sum(vals) / len(vals)
    if not mean:
        return 0.0
    sd = statistics.stdev(vals)
    return sd / abs(mean) * 100.0


def round_values(rounds):
    out = []
    for r in rounds or []:
        if r.get("state") != "done":
            continue
        v = _num(r.get("value"))
        if v is not None:
            out.append(v)
    return out


def describe(cfg, profile=None):
    """一句人话，给详情页和报告用。"""
    kind = cfg.get("kind")
    if kind == "stability":
        lim = _num(cfg.get("cv_limit")) or CV_DEFAULT
        return "跨轮变异系数 CV ≤ %g%%；超限降 LIMITED；轮次不足直接 FAIL" % lim
    if kind == "passrate":
        return "每轮通过率必须 100%，任一轮有失败即 FAIL"
    if kind == "boolean":
        return "每轮判定必须为真，任一轮为假即 FAIL"
    if kind == "threshold":
        better = "越大越好" if cfg.get("better", "higher") == "higher" else "越小越好"
        return "中位数与阈值比较（%s），不达阈值即 FAIL" % better
    if kind == "soak":
        req = required_s(cfg, profile) or 0
        warn = _num(cfg.get("warn_c")) or 75
        return ("优先序判定：启动失败 → 触温 ≥%g°C → 错误数 > 0 → 闭环缺口 → "
                "时长 < %g 秒。前四项任一命中即 FAIL，只有全部通过才可能因时长不足判 NOT_RUN"
                % (warn, req))
    return "未声明策略"


def judge(case, metrics, checks, rounds, exec_ok, error, profile="prestudy"):
    """返回 {kind, rule, verdict, reason, cv, median, not_run}。"""
    cfg = resolve(case)
    kind = cfg["kind"]
    out = {"kind": kind, "rule": describe(cfg, profile), "severity": ""}
    if not exec_ok:
        out.update(verdict="FAIL", reason=error or "执行失败", cv=None, median=None)
        return out
    if kind == "soak":
        out.update(_soak(cfg, metrics or {}, rounds, profile))
    elif kind == "stability":
        out.update(_stability(cfg, metrics or {}, checks or [], rounds, case))
    else:
        out.update(_check_based(kind, cfg, metrics or {}, checks or [], rounds, case))
    return out


# ------------------------------------------------------------------ 各策略
def _expect(case):
    """生效轮次。只有 bench 驱动真的重复执行；shell 单次执行，谈不上「轮」，
    catalog 里的 default_repeats 对它只是建议值，不能拿来卡轮次。"""
    if case.get("driver") != "bench":
        return 1
    return int(case.get("default_repeats") or 1)


def _split_fails(checks):
    """把失败判据分成「硬阈值」和「假设阈值」两类。

    假设阈值（assumed）是我们自己拍的数，还没有实测锚定；用它判 FAIL 会制造
    假的负面结论。这类不达标只降 LIMITED，并写明「阈值待锚定」。
    """
    hard, soft = [], []
    for c in checks or []:
        if c.get("status") != "FAIL":
            continue
        (soft if c.get("assumed") else hard).append(c)
    return hard, soft


def _fail_reason(rows):
    return "；".join("%s：%s（实测 %s，要求 %s %s）" % (
        c["k"], c.get("msg") or "未达标", _fmt(c.get("got")), c.get("op"), _fmt(c.get("want")))
        for c in rows)


def _stability(cfg, metrics, checks, rounds, case):
    vals = round_values(rounds)
    self_reported = False
    if not vals:
        # shell 驱动的数值型用例没有「轮值」，按用例声明的指标键兜底
        for key in (cfg.get("value_key"), "value", "median"):
            if not key:
                continue
            v = _num(metrics.get(key))
            if v is not None:
                vals = [v]
                self_reported = True
                break
    if not vals:
        return {"verdict": "FAIL", "reason": "无有效样本，不能出结论", "cv": None, "median": None}

    expect = _expect(case)
    # 自报指标型（脚本自己跑多轮、只交一个中位数 + CV）不能按单点算 CV，
    # 否则 CV 恒为 0，判据形同虚设——C04 之前就是这样一路 PASS 的。
    rep_cv = _num(metrics.get("cv")) if self_reported else None
    if rep_cv is not None:
        cv = round(rep_cv, 2)
        n = int(_num(metrics.get("samples")) or _num(metrics.get("rounds")) or 1)
    else:
        cv = round(_cv(vals), 2)
        n = len(vals)
    med = round(statistics.median(vals), 6)
    lim = _num(cfg.get("cv_limit")) or CV_DEFAULT

    # 纪律 1：轮次不足不产生 PASS
    if n < expect:
        return {"verdict": "FAIL", "cv": cv, "median": med,
                "reason": "有效重复 %d/%d 轮，样本不足以下结论" % (n, expect)}

    hard, soft = _split_fails(checks)
    if hard:
        return {"verdict": "FAIL", "cv": cv, "median": med, "reason": _fail_reason(hard)}
    if soft:
        return {"verdict": "LIMITED", "cv": cv, "median": med,
                "reason": "假设阈值未达标（尚未实测锚定）：%s" % _fail_reason(soft)}

    if cv > lim:
        return {"verdict": "LIMITED", "cv": cv, "median": med,
                "reason": "CV %g%% > %g%%，样本不稳定，数值可用但需注明波动" % (cv, lim)}
    return {"verdict": "PASS", "cv": cv, "median": med,
            "reason": "%d 轮中位 %g，CV %g%% ≤ %g%%" % (len(vals), med, cv, lim)}


def _check_based(kind, cfg, metrics, checks, rounds, case):
    """boolean / passrate / threshold 共用主干：逐项判据 + 策略附加检查。"""
    expect = _expect(case)
    hard, soft = _split_fails(checks)
    nas = [c for c in checks if c.get("status") == "NA" and c.get("na_kind") != "skipped"]

    # passrate：有 ok/total 就按通过率算，没有就退化为「逐项判据全过 = 100%」
    ratio = None
    if kind == "passrate":
        total = _num(metrics.get(cfg.get("total_key") or "total"))
        ok = _num(metrics.get(cfg.get("ok_key") or "ok"))
        if ok is None and total is not None:
            bad = _num(metrics.get("failed")) or 0
            ok = max(0.0, total - bad)
        if total:
            ratio = round(ok / total * 100.0, 2)

    if hard:
        reason = _fail_reason(hard)
        if ratio is not None:
            reason = "通过率 %.2f%%；" % ratio + reason
        return {"verdict": "FAIL", "reason": reason, "cv": None, "median": None}

    if kind == "passrate" and ratio is not None and ratio < 100.0:
        return {"verdict": "FAIL", "reason": "通过率 %.2f%% < 100%%" % ratio, "cv": None, "median": None}

    # 纪律 1：多轮用例轮次不足不判 PASS
    done = len([r for r in (rounds or []) if r.get("state") == "done"])
    if expect > 1 and done < expect:
        return {"verdict": "FAIL", "cv": None, "median": None,
                "reason": "有效重复 %d/%d 轮，样本不足以下结论" % (done, expect)}

    if soft:
        return {"verdict": "LIMITED", "cv": None, "median": None,
                "reason": "假设阈值未达标（尚未实测锚定）：%s" % _fail_reason(soft)}
    if nas:
        return {"verdict": "LIMITED", "cv": None, "median": None,
                "reason": "%s 在本环境无法判定，其余判据满足" % "、".join(c["k"] for c in nas)}
    if metrics.get("assumed"):
        return {"verdict": "LIMITED", "cv": None, "median": None,
                "reason": "含假设阈值（尚无实测锚定），结论需注明"}

    if kind == "passrate" and ratio is not None:
        return {"verdict": "PASS", "reason": "通过率 %.2f%%，全部达成" % ratio,
                "cv": None, "median": None}
    if kind == "threshold":
        # 保持率超过合理上限不是「性能更好」，是基线或对照边界有问题：
        # 先跑的一边吃冷缓存、或两边资源边界不等价，方向会被测反。
        band = cfg.get("expect_band")
        if band and len(band) == 2:
            got = _num(metrics.get(cfg.get("band_key") or "retention_pct"))
            if got is not None and got > float(band[1]):
                return {"verdict": "LIMITED", "cv": None, "median": None,
                        "reason": "保持率 %.1f%% 超过合理上限 %g%%：先跑的一边吃冷缓存、"
                                  "或两边资源边界不等价，该点不作性能结论" % (got, float(band[1]))}
        got = "、".join("%s=%s" % (c["k"], _fmt(c.get("got")))
                       for c in checks if c.get("status") == "PASS")
        return {"verdict": "PASS", "reason": "全部阈值判据满足（%s）" % got if got else "全部阈值判据满足",
                "cv": None, "median": None}
    if kind == "boolean":
        return {"verdict": "PASS", "reason": "全部布尔判据为真", "cv": None, "median": None}
    return {"verdict": "PASS", "reason": "全部判据满足", "cv": None, "median": None}


def _soak(cfg, metrics, rounds, profile):
    """长时任务。顺序是硬的：负面事实优先于「时长不够」。"""
    warn = _num(cfg.get("warn_c")) or 75.0
    req = required_s(cfg, profile)
    m = dict(metrics or {})

    # 多轮时长测：取各轮聚合最大值与总时长
    peaks = [_num(r.get("peak_temp_c")) for r in (rounds or []) if _num(r.get("peak_temp_c")) is not None]
    peak = _num(m.get("temp_peak_c"))
    if peaks:
        peak = max([peak] + peaks) if peak is not None else max(peaks)

    # 1 启动失败 / 进程异常
    fatal = m.get("fatal") or m.get("error_msg")
    if fatal:
        return {"verdict": "FAIL", "reason": "启动失败：%s" % fatal, "cv": None, "median": None}

    # 2 触温停载
    if m.get("touched_temp"):
        return {"verdict": "FAIL", "reason": "温区触及 %g°C 已停载，本轮作废" % warn,
                "cv": None, "median": None}
    if peak is not None and peak >= warn:
        return {"verdict": "FAIL", "reason": "峰值温区 %.1f°C ≥ %g°C" % (peak, warn),
                "cv": None, "median": None}

    # 3 错误
    errs = _num(m.get("errors")) or _num(m.get("error_count")) or 0
    if errs > 0:
        tail = (m.get("error_detail") or "")
        if isinstance(tail, list) and tail:
            tail = tail[-1]
        return {"verdict": "FAIL",
                "reason": "运行期错误 %g 项%s" % (errs, ("：" + str(tail)[:160]) if tail else ""),
                "cv": None, "median": None}

    # 4 闭环缺口（正确性）
    cps = _num(m.get("correct_pct"))
    if cps is not None and cps < 100.0:
        return {"verdict": "FAIL", "reason": "闭环记录正确性 %.2f%% < 100%%" % cps,
                "cv": None, "median": None}
    ok, exp = _num(m.get("records_ok")), _num(m.get("records_expected"))
    if exp and ok is not None and ok < exp:
        return {"verdict": "FAIL", "reason": "闭环记录 %g/%g，未达 100%%" % (ok, exp),
                "cv": None, "median": None}

    # 5 时长（唯一允许 NOT_RUN 的地方）
    el = _num(m.get("elapsed_s")) or _num(m.get("duration_s")) or 0.0
    if req and el < req:
        return {"verdict": "NOT_RUN", "cv": None, "median": None,
                "reason": "实际 %.0fs < 要求 %.0fs，时长不足不计入结论" % (el, req)}

    peak_txt = ("%.1f°C" % peak) if peak is not None else "不可读（无带内温区）"
    return {"verdict": "PASS", "cv": None, "median": round(peak, 1) if peak is not None else None,
            "reason": "时长 %.0fs 达要求，无错误，峰值温区 %s" % (el, peak_txt)}


def _fmt(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return ("%.6g" % v)
    return str(v)
