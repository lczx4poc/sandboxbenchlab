#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_metrics_v3.py — metrics_v3 的口径自测。

重点不是「函数能跑」，而是三条可追溯性：
1. DECLARED 必须与 catalog 的 metric 字段逐字一致——口径不能在这里被改写；
2. ROWS 的键必须真的在 evidence_contract.CONTRACT 里——不能凭空造指标键；
3. ROWS 的 limit 必须与 catalog 里对应 auto 门禁的阈值一致——表里的门槛和
   判定用的门槛是同一个数，否则读者会看到「表说 ≥3200、判据说 ≥3000」。
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "platform"))

import evidence_contract as EC  # noqa: E402
import metrics_v3 as M  # noqa: E402

FAILED = []


def check(name, cond, detail=""):
    print(("  ok  " if cond else "  FAIL") + " " + name + (("  「%s」" % detail) if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def load_catalog():
    with open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8") as f:
        return json.load(f)


def t_declared(cat):
    print("[1] DECLARED 与方案原文一致")
    got = {c["id"]: c.get("metric") or "" for c in cat["cases"]}
    check("条目数一致（36）", len(got) == len(M.DECLARED) == 36,
          "%d / %d" % (len(got), len(M.DECLARED)))
    diff = [k for k in got if got[k] != M.DECLARED.get(k)]
    check("逐字一致", not diff, str(diff))
    extra = [k for k in M.DECLARED if k not in got]
    check("没有多余的编号", not extra, str(extra))


def t_keys_traceable(cat):
    print("[2] ROWS 的键都能在产物里找到")
    # 这张表登记的是「测出来的数」，不再只是「判据门槛量」。所以键分两种来源：
    #   ① 解析契约（evidence_contract.CONTRACT）：平台从产物算出来的量
    #   ② 汇总脚本自报（##METRICS##）：median_cv / replay_summary 这类脚本算完
    #      直接打给判定层的量，如 median_elapsed_ms、median_image_ms
    # 两种都合法。用「键名前缀」而不是「清单」来认第二种，是因为脚本键本来就
    # 由字段名拼出来（median_<field>），逐个登记会和脚本漂移。
    AUTO_PREFIX = ("median_", "worst_", "fastest_", "p99_ms_", "steps_per_s",
                   "task_per_s", "acked_per_", "acked_total", "single_median_ms",
                   "pair_max_ms", "pair_median_ms", "recovery_s_", "lost_total",
                   "corrupted_total", "iops", "bw_mib", "tps", "Copy", "Triad",
                   "working_set_gib", "openssl_mb_s", "crc32c_mb_s", "ec_mb_s",
                   "window_count", "arrival_rate_pct", "p50_ms", "p99_ms",
                   "clat_p99_ms", "clean_median_", "inc_median_",
                   # STOR-ALGO-01 的校验实现模式：吞吐差 20 倍时这条是唯一的解释项
                   "crc32c_hw_mode", "crc32c_mode_mixed",
                   # STOR-OBJ-01（warp）与 DB-MQ-01（kafka-perf）都由汇总脚本直接算中位/最差，
                   # 没有单独的契约文件，所以键名在这边登记。
                   "throughput_mb_s_", "segment_median_mb_s", "segment_slowest_mb_s",
                   "samples", "throughput_", "mb_s_", "lat_avg_ms_", "cv_",
                   # 以下由汇总脚本按字段名拼出来，逐个登记必然与脚本漂移：
                   #   events_per_s_*      CPU-BASE-01 sysbench 事件率（median/half 两档）
                   #   scale_ratio        CPU-BASE-01 两档线程的扩展比
                   #   checkpoints_passed_* CPU-RUNTIME-01 检查点（min_round/total）
                   #   tasks_per_s / runtimes_measured  CPU-RUNTIME-01 运行时任务率与可测数目
                   #   boolean_*          SBX-RUNTIME-01 布尔样例总数与不成立项数
                   #   duration_achieve_pct / ops_* / indexes_checked  REL-SOAK-01 本档达成率与负载计数
                   "events_per_s_", "scale_ratio", "checkpoints_passed_",
                   "tasks_per_s", "runtimes_measured", "boolean_",
                   "duration_achieve_pct", "ops_per_s", "ops_bad", "indexes_checked")
    bad = []
    for cid, rows in M.ROWS.items():
        spec = EC.CONTRACT.get(cid) or {}
        for r in rows:
            if r["k"] in spec:
                continue
            if r["k"].startswith(AUTO_PREFIX):
                continue
            bad.append("%s.%s" % (cid, r["k"]))
    check("键要么有契约、要么是汇总脚本自报", not bad, str(bad))
    # 单位要与契约一致（有契约的那些）；自报量的单位由脚本口径决定，
    # 这里只校验契约覆盖到的，避免把「mb_s 到底 MB 还是 Mb」这种问题漏过去。
    badu = []
    for cid, rows in M.ROWS.items():
        spec = EC.CONTRACT.get(cid) or {}
        for r in rows:
            u = (spec.get(r["k"]) or {}).get("unit")
            if u is not None and u != r["unit"]:
                badu.append("%s.%s 表=%s 契约=%s" % (cid, r["k"], r["unit"], u))
    check("有契约的键单位一致", not badu, str(badu))


# 门槛随档位变化的量：catalog 记完整档门槛，验证档由 tier_fit 下调。
# 这些量的绝对值行写「参考」，门槛体现在「本档达成率」那一行。
TIER_RELATIVE = {("REL-SOAK-01", "common_duration_s")}


TIER_RELATIVE_ACHIEVE = {("REL-SOAK-01", "duration_achieve_pct")}

# 门槛随档位变化的量：catalog 记完整档门槛，验证档由 tier_fit 下调。
# 这些量的绝对值行写「参考」，门槛体现在「本档达成率」那一行。
TIER_RELATIVE = {("REL-SOAK-01", "common_duration_s")}


def t_limits(cat):
    print("[3] 表里的门槛若来自门禁，必须同源")
    gate = {}
    adv = set()
    for c in cat["cases"]:
        for chk in (c.get("judge") or {}).get("checks") or []:
            if chk.get("mode") != "auto":
                continue
            gate[(c["id"], chk["k"])] = (chk["op"], chk["v"])
            if chk.get("advisory"):
                adv.add((c["id"], chk["k"]))
    bad = []
    for cid, rows in M.ROWS.items():
        for r in rows:
            g = gate.get((cid, r["k"]))
            if not g:
                # 绝大多数行是「读数」：没有门禁对应，limit 写「参考」。
                # 这是有意的——把读数写成判据正是这次要改的东西。
                if r["limit"] in ("参考", "档位声明值", "0"):
                    pass
                elif (cid, r["k"]) in TIER_RELATIVE_ACHIEVE:
                    # 分母是本档声明的时长，门槛是「跑满本档」= 100%，
                    # 不对应 catalog 里的绝对门槛，但依然是真门槛。
                    pass
                else:
                    bad.append("%s.%s 没有门禁却写了门槛「%s」" % (cid, r["k"], r["limit"]))
                continue
            if (cid, r["k"]) in adv:
                # 判据本身已标为「只记录」：表里写「参考」与之一致，
                # 不能要求它写 ≥95 这种门槛写法——那等于把读数又变回判据。
                if r["limit"] != "参考":
                    bad.append("%s.%s 是只记录判据，表里却写门槛「%s」"
                               % (cid, r["k"], r["limit"]))
                continue
            op, v = g
            want = {"lt": "< ", "le": "≤ ", "ge": "≥ ", "gt": "> ", "eq": ""}[op]
            want = want + (str(v) if not isinstance(v, bool) else ("成立" if v else "不成立"))
            if r["limit"] == "参考" and (cid, r["k"]) in TIER_RELATIVE:
                # 门槛随档位变的量：catalog 里记的是完整档门槛，验证档按
                # tier_fit 下调。绝对值这一行写「参考」，门槛落到同组的
                # 「本档达成率」行（分母是 duration.txt 声明的时长），
                # 这样两档都读作「跑满本档」，不会出现 0.35% 的假达成条。
                continue
            if r["limit"] != want:
                bad.append("%s.%s 表=%s 门禁=%s" % (cid, r["k"], r["limit"], want))
            if r["kind"] == "bool":
                pass
            elif r.get("lv") != v:
                bad.append("%s.%s 数值门槛 %s≠%s" % (cid, r["k"], r.get("lv"), v))
    check("有门禁的行门槛同源；读数行不得伪装成门槛", not bad, str(bad))
    # 带 lv 的行才能画达成条。这是能力限制，不是要求——「参考」行不该有 lv。
    stray = ["%s.%s" % (cid, r["k"]) for cid, rows in M.ROWS.items()
             for r in rows if r["limit"] == "参考" and isinstance(r.get("lv"), (int, float))]
    check("标了「参考」的行不带门槛值", not stray, str(stray))


def t_rows():
    print("[4] 缺数的行仍然出列")
    # 行数一律与 ROWS 现取的条数对照：这张表随用例补充而变长，
    # 写死 2 行会让「补了一行指标」变成测试失败。
    want = [r["k"] for r in M.ROWS["CPU-RUNTIME-01"]]
    rows = M.rows_for("CPU-RUNTIME-01", {"temp_peak_c": 68.5})
    check("行数与 ROWS 一致（%d 行）" % len(want), len(rows) == len(want), str(len(rows)))
    check("顺序与 ROWS 一致", [r["k"] for r in rows] == want, str([r["k"] for r in rows]))
    by = {r["k"]: r for r in rows}
    check("有值的行 missing=False", by["temp_peak_c"]["missing"] is False)
    # 只给了一个 temp 值，其余行都必须以 missing=True 出列、且 value 不写 0。
    miss = [k for k in want if k != "temp_peak_c"]
    check("其余行 missing=True", all(by[k]["missing"] is True for k in miss), str(miss))
    check("缺值不写 0", all(by[k]["value"] is None for k in miss),
          str([by[k]["value"] for k in miss]))

    # bool 行要保留原值 False，不能与「没取到」混成同一个 None。
    b = {r["k"]: r for r in M.rows_for("SBX-RUNTIME-01", {"pooled_p99_lt_fresh": False})}
    bb = b["pooled_p99_lt_fresh"]
    check("bool 行保留原值", bb["value"] is False and bb["missing"] is False, str(bb))

    # 没有任何契约的用例返回空表——用真正没登记的编号，不拿 CPU-BASE-01 当例子：
    # CPU-BASE-01 现在已经登记了 ROWS，拿它当「无契约」的例子会随补充而失效。
    check("没有契约的用例返回空表", M.rows_for("ZZ99", {"median": 1.0}) == [])
    check("未知编号不抛异常", M.rows_for("ZZ99", {}) == [])


def t_primary():
    print("[5] 关键指标取值")
    p = M.primary_of("REL-SOAK-01", {"common_duration_s": 90000, "temp_peak_c": 71.2})
    check("按 ROWS 顺序取第一个", p["key"] == "common_duration_s", str(p))
    check("带上指标名", p["name"] == "共同连续时长")
    pb = M.primary_of("VEC-LLM-01", {"mem_high_hit": False})
    check("bool 转文字", pb["text"] == "不成立", str(pb))
    check("一个数都没有返回 None", M.primary_of("VEC-SEARCH-01", {}) is None)


def t_coverage():
    print("[6] 覆盖率口径")
    # 「只数有契约的例」这句断言本身要随契约走：拿真正没登记的编号当对照，
    # 不要拿 CPU-BASE-01 这类已有 ROWS 的用例——它一旦补上指标，这条断言就会误报。
    cases = [{"id": "CPU-RUNTIME-01", "metrics": {"temp_peak_c": 70}},   # 有契约且有值
             {"id": "VEC-SEARCH-01", "metrics": {}},                    # 有契约但没值
             {"id": "ZZ99", "metrics": {"median": 1}}]         # 无契约，整例不计
    declared, got, missing = M.coverage(cases)
    check("只数有契约的例", declared == 2, str(declared))
    check("取到的例数", got == 1, str(got))
    check("未取到的编号", missing == ["VEC-SEARCH-01"], str(missing))


def t_charts():
    print("[7] 图表数据")
    empty = M.charts_for([{"cases": []}], ["r1"])
    check("全空时不出图", empty == [], str([c["id"] for c in empty]))

    p1 = {"cases": [{"id": "CPU-RUNTIME-01", "metrics": {"temp_peak_c": 68.0}},
                    {"id": "REL-SOAK-01", "metrics": {"temp_peak_c": 74.0,
                                               "common_duration_s": 43200}},
                    {"id": "DB-OLTP-01", "metrics": {"arrival_rate_pct": 96.2}},
                    {"id": "VEC-SEARCH-01", "metrics": {"recall_at10_pct": 97.0}},
                    {"id": "HPC-LINPACK-01", "metrics": {"hpcg_elapsed_s": 1900}},
                    {"id": "SBX-RUNTIME-01", "metrics": {"snapshot_diag_s": 12.5}}]}
    p2 = {"cases": [{"id": "CPU-RUNTIME-01", "metrics": {"temp_peak_c": 66.0}},
                    {"id": "REL-SOAK-01", "metrics": {"common_duration_s": 86400}},
                    {"id": "DB-OLTP-01", "metrics": {"arrival_rate_pct": 99.0}},
                    {"id": "VEC-SEARCH-01", "metrics": {"recall_at10_pct": 95.5}},
                    {"id": "HPC-LINPACK-01", "metrics": {"hpcg_elapsed_s": 3600}}]}
    ch = M.charts_for([p1, p2], ["r1", "r2"])
    ids = [c["id"] for c in ch]
    check("四张图都出来", ids == ["v3-temp", "v3-pct", "v3-hours", "v3-diag"], str(ids))
    temp = ch[0]
    check("温度两个系列", len(temp["series"]) == 2)
    check("温度值取自 metrics", temp["cats"][0]["values"] == [68.0, 74.0],
          str(temp["cats"][0]["values"]))
    pct = ch[1]
    check("百分比三系列、缺的留 None", pct["cats"][0]["values"] == [96.2, 97.0, None],
          str(pct["cats"][0]["values"]))
    hours = ch[2]
    check("归一化：1900/1800", hours["cats"][0]["values"][0] == round(1900 / 1800.0, 2),
          str(hours["cats"][0]["values"]))
    check("归一化：半天 stability=0.5", hours["cats"][0]["values"][1] == 0.5,
          str(hours["cats"][0]["values"]))
    check("第二来源归一化", hours["cats"][1]["values"][1] == 1.0,
          str(hours["cats"][1]["values"]))
    diag = ch[3]
    check("诊断图取最差一次（秒）", diag["cats"][0]["values"] == [12.5],
          str(diag["cats"][0]["values"]))
    only = M.charts_for([{"cases": [{"id": "CPU-RUNTIME-01", "metrics": {"temp_peak_c": 70}}]}], ["r1"])
    check("单来源缺项时只出有数据的那张", [c["id"] for c in only] == ["v3-temp"],
          str([c["id"] for c in only]))

    # DB-MQ-01 / STOR-OBJ-01 各出一张：这两例在补图之前一个图都没有，于是对比页明明有
    # 十几个维度却写着「各来源都没有量化指标」——文字与事实相反。
    p3 = {"cases": [{"id": "DB-MQ-01", "metrics": {"throughput_median": 40567.95,
                                               "lat_avg_ms_median": 126.38,
                                               "p99_ms_median": 153.0,
                                               "p99_ms_max": 202.0}},
                    {"id": "STOR-OBJ-01", "metrics": {"segment_median_mb_s": 5652.794,
                                               "throughput_mb_s_min": 909.554,
                                               "segment_slowest_mb_s": 74.456}}]}
    p4 = {"cases": [{"id": "DB-MQ-01", "metrics": {"throughput_median": 36429.87,
                                               "lat_avg_ms_median": 147.13,
                                               "p99_ms_median": 224.0,
                                               "p99_ms_max": 329.0}},
                    {"id": "STOR-OBJ-01", "metrics": {"segment_median_mb_s": 2421.152,
                                               "throughput_mb_s_min": 609.17,
                                               "segment_slowest_mb_s": 539.148}}]}
    ch2 = M.charts_for([p3, p4], ["r3", "r4"])
    mq = next(c for c in ch2 if c["id"] == "v3-mq-qps")
    check("DB-MQ-01 吞吐有图", mq["cats"][0]["values"] == [40567.95] and mq["unit"] == "条/秒",
          str(mq["cats"][0]["values"]))
    lat = next(c for c in ch2 if c["id"] == "v3-mq-lat")
    check("DB-MQ-01 延迟三系列（平均/P99中位/最差）",
          len(lat["series"]) == 3 and lat["cats"][1]["values"] == [147.13, 224.0, 329.0],
          str(lat["cats"][1]["values"]))
    bw = next(c for c in ch2 if c["id"] == "v3-st-bw")
    check("STOR-OBJ-01 吞吐三系列、同单位 MiB/s",
          len(bw["series"]) == 3 and bw["unit"] == "MiB/s", str(bw["unit"]))
    check("STOR-OBJ-01 最慢分段没有被平均掉", bw["cats"][0]["values"][-1] == 74.456,
          str(bw["cats"][0]["values"]))


def main():
    cat = load_catalog()
    t_declared(cat)
    t_keys_traceable(cat)
    t_limits(cat)
    t_rows()
    t_primary()
    t_coverage()
    t_charts()
    print()
    if FAILED:
        print("失败 %d 项：%s" % (len(FAILED), "；".join(FAILED)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
