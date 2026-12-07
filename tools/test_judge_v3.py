# -*- coding: utf-8 -*-
"""judge_v3 自测：用真实用例目录，把六种状态和三类边界各跑一遍。"""
from __future__ import annotations

import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

import judge_v3 as J  # noqa: E402

CAT = json.load(io.open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8"))
BY = {c["id"]: c for c in CAT["cases"]}
AX = CAT["axes"]

OK, BAD = [], []


def run(title, cid, rec, want_state, want_conclusive=None):
    r = J.evaluate(BY[cid], rec, AX)
    ok = r["state"] == want_state
    if want_conclusive is not None:
        ok = ok and r["conclusive"] == want_conclusive
    (OK if ok else BAD).append(title)
    flag = "OK  " if ok else "FAIL"
    print("%s %-34s → %-8s conclusive=%-5s  %s" % (
        flag, title, r["state"], r["conclusive"],
        "；".join(r["reasons"])[:60]))
    return r


print("=== 六状态 ===")
run("未执行", "REL-SOAK-01", {}, "NOT_RUN", False)

run("无 GPU 设备", "VEC-GPU-01", {"na": "本机无计算 GPU"}, "N/A", False)

run("无独立对端", "NET-TCP-01", {"blocked": "无独立对端，BLOCKED"}, "BLOCKED", False)

run("全部通过", "REL-SOAK-01",
    {"exec_ok": True,
     "metrics": {"common_duration_s": 86400, "temp_peak_c": 68},
     "verified": {"health": True, "verify": True},
     "primary_metric": "iops",
     "rounds": [{"metrics": {"iops": 100}}, {"metrics": {"iops": 101}}]},
    "PASS", True)

# 召回是「测出来的数」，不是「合不合格」：92.1 这个值本身就是要拿去对比的
# 结果，判 FAIL 等于把一条有效读数藏起来。按新口径它只记录、不影响结论。
run("召回低于参考线（应只记录）", "VEC-SEARCH-01",
    {"exec_ok": True,
     "metrics": {"recall_at10_pct": 91.2, "recall_at50_pct": 96},
     "primary_metric": "qps",
     "rounds": [{"metrics": {"qps": 100}}, {"metrics": {"qps": 101}}]},
    "PASS", True)

run("温度触 75°C 停载", "CPU-RUNTIME-01",
    {"exec_ok": True, "halted": True, "halt_reason": "带内温区 75.3°C",
     "metrics": {"checkpoints_passed": 3200, "temp_peak_c": 75.3},
     "primary_metric": "throughput",
     "rounds": [{"metrics": {"throughput": 100}}, {"metrics": {"throughput": 101}}]},
    "LIMITED", False)

# 无温区：温度这条判据在本机不成立，但其余判据照常判。
# 必须是 LIMITED 而不是 PASS——PASS 会被读成「散热合格」，
# 而这里只证明了「没读到温区」。
run("无带内温区（温度判据不适用）", "CPU-RUNTIME-01",
    {"exec_ok": True,
     "metrics": {"precheck_pass": 3200, "thermal_zone_present": False},
     "primary_metric": "throughput",
     "rounds": [{"metrics": {"throughput": 100}}, {"metrics": {"throughput": 101}}]},
    "LIMITED", False)

print("\n=== 重复性层（CV 只记录，不作判定） ===")
# CV 高说明「这个数横向对比要小心」，不说明「这项不合格」。原值一律保留、
# 写进报告；判定不再因为 CV 降级。样本不足 2 轮同样只记录。
run("CV 超 5%（应只记录）", "STOR-BLOCK-01",
    {"exec_ok": True,
     "metrics": {"crc_smoke_pass": 10},
     "verified": {"crc": True},
     "primary_metric": "iops",
     "rounds": [{"metrics": {"iops": 100}}, {"metrics": {"iops": 130}}]},
    "PASS", True)

run("只有一轮，CV 算不出（应只记录）", "STOR-BLOCK-01",
    {"exec_ok": True, "metrics": {"crc_smoke_pass": 10}, "verified": {"crc": True},
     "primary_metric": "iops", "rounds": [{"metrics": {"iops": 100}}]},
    "PASS", True)

print("\n=== 只采集不判定 ===")
# SYS-HW-AUDIT-01 是硬件参数登记项，catalog 里 checks 为空：跑完即 PASS，不等人工确认，
# 也不会因为「BMC 没授权」「虚拟机没温区」被判 LIMITED 或 FAIL。
run("SYS-HW-AUDIT-01 采集完成即 PASS", "SYS-HW-AUDIT-01",
    {"exec_ok": True, "metrics": {"machine_id_match": True}},
    "PASS", True)

# 「人工确认未完成 → LIMITED」这条口径本身仍要验，改挂到 MEM-NUMA-01 上
# （它有 wait_samples_capped 这条 human 类判据）。
run("MEM-NUMA-01 人工未确认 → LIMITED", "MEM-NUMA-01",
    {"exec_ok": True, "metrics": {}, "human_confirmed": {}},
    "LIMITED", False)

print("\n=== 执行层失败 ===")
# CPU-RUNTIME-01 的「逐值校验」门禁是 checkpoints_passed ≥ 1（不是早期的 ≥3200：
# 门槛从「跑够多少检查点」改成「至少有一段计算逐值对上了」）。0 才算不合格。
run("任务逐值校验全未通过", "CPU-RUNTIME-01",
    {"exec_ok": True, "metrics": {"checkpoints_passed": 0, "temp_peak_c": 60},
     "primary_metric": "throughput",
     "rounds": [{"metrics": {"throughput": 100}}, {"metrics": {"throughput": 101}}]},
    "FAIL", True)

print("\n=== 报告契约 ===")
miss = J.check_contract(BY["DB-OLTP-01"], {"metrics": {"tps": 12345}})
print("DB-OLTP-01 只报 TPS：" + "；".join(
    "%s 缺 %s" % (m["k"], "/".join(m["missing"])) for m in miss))
miss2 = J.check_contract(BY["DB-OLTP-01"], {"metrics": {"tps": 1, "p99_ms": 2}})
print("DB-OLTP-01 TPS+P99 齐全：缺 %d 项" % len(miss2))

print("\n=== 逐条判据明细（报告与记录共用） ===")


def detail(title, cid, rec, want_ids):
    r = J.evaluate(BY[cid], rec, AX)
    rows = {x["id"]: x for x in r["checks"]}
    ok = set(want_ids) <= set(rows)
    OK.append(title) if ok else BAD.append(title)
    print("%s %-34s 明细 %d 行%s" % ("OK  " if ok else "FAIL", title, len(rows),
                                   "" if ok else "  缺 " + str(set(want_ids) - set(rows))))
    return r, rows


r, rows = detail("CPU-RUNTIME-01 温度触顶", "CPU-RUNTIME-01",
                 {"exec_ok": True, "metrics": {"checkpoints_passed": 3200, "temp_peak_c": 78},
                  "primary_metric": "throughput",
                  "rounds": [{"metrics": {"throughput": 100}}, {"metrics": {"throughput": 101}}]},
                 ["precheck", "temp", "cv_pct"])
t = rows["temp"]
print("     temp 行：got=%s op=%s want=%s status=%s halt=%s" % (
    t.get("got"), t.get("op"), t.get("want"), t.get("status"), t.get("halt")))
ok = (t.get("got") == 78 and t.get("op") == "lt" and t.get("want") == 75
      and t.get("status") == "FAIL" and t.get("halt") is True)
print("%s 自动门禁行带实测/判据/停止标记" % ("OK  " if ok else "FAIL"))
OK.append("auto 行字段") if ok else BAD.append("auto 行字段")

# SBX-RUNTIME-01 现在只有 func 一条 script 判据（早期拆成 snap / pool 三条，已合并：
# 快照缺 criu 时记缺项，不算不成立，所以不单列一条判据）。
r, rows = detail("SBX-RUNTIME-01 核验未通过", "SBX-RUNTIME-01",
                 {"exec_ok": True, "metrics": {},
                  "verified": {"func": False},
                  "verify_detail": {"func": {"ok": False, "detail": "六项 boolean 未逐项判定，缺：配额"}}},
                 ["func"])
f = rows["func"]
ok = (f.get("status") == "FAIL" and "配额" in f.get("detail", "")
      and f.get("files") and f.get("rule"))
print("%s 核验行带产物文件与规则：%s" % ("OK  " if ok else "FAIL", f.get("files")))
OK.append("script 行字段") if ok else BAD.append("script 行字段")

# SYS-HW-AUDIT-01 只采集、不判定：catalog 里 checks 为空，判定层只有执行层。
# 早先这里有 identity / complete / nochange 三条人工判据，现在没有了——
# 「BMC 没授权、虚拟机没温区」是工具限制，不是被测对象的缺陷。
r, rows = detail("SYS-HW-AUDIT-01 无判定条目", "SYS-HW-AUDIT-01",
                 {"exec_ok": True, "metrics": {"machine_id_match": True}},
                 [])
ok = len(rows) == 0 and r.get("state") == "PASS"
print("%s 无判据用例：明细 %d 行、结论 %s（只看执行层）"
      % ("OK  " if ok else "FAIL", len(rows), r.get("state")))
OK.append("无判据用例") if ok else BAD.append("无判据用例")

print("\n=== 汇总 ===")
res = J.evaluate(BY["REL-SOAK-01"], {"exec_ok": True,
                              "metrics": {"common_duration_s": 86400, "temp_peak_c": 68},
                              "verified": {"health": True, "verify": True},
                              "primary_metric": "iops",
                              "rounds": [{"metrics": {"iops": 100}}, {"metrics": {"iops": 101}}]},
                 AX)
print(J.summarize([res]))

print("\n通过 %d 项，失败 %d 项" % (len(OK), len(BAD)))
if BAD:
    print("失败用例：" + "，".join(BAD))
    sys.exit(1)
