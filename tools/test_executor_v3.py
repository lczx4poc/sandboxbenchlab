#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_executor_v3.py — v3 执行器、解析器、判定的联调自测。

覆盖的不是“代码能跑”，而是几个容易判错的口径：
  - 停在人工步骤上，不能算失败，也不能算通过；
  - 保护性停止（halt）之后，剩下的步骤必须标“未执行”，不能显示成“没跑通”；
  - 环境准备失败就停，不能继续跑出一堆“命令不存在”当成设备数据；
  - 解析器取不到数据时返回缺数据，不能拿 0 或默认值顶上；
  - 缺数据进判定层应显示 LIMITED 且不给结论，不能判 PASS。

运行：python tools/test_executor_v3.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))

import executor_v3  # noqa: E402
import judge_v3  # noqa: E402
import parsers_v3  # noqa: E402

OK, BAD = [], []


def check(name, cond, detail=""):
    (OK if cond else BAD).append(name)
    print("  %s %-46s %s" % ("[OK]" if cond else "[XX]", name, detail))


def has_bash():
    try:
        r = subprocess.run(["bash", "-lc", "echo ok"], capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


BASH = has_bash()


def mkcase(items, env="", depends="", privilege="普通用户"):
    return {"id": "T01", "name": "自测用例", "run": {
        "env": env, "items": items, "depends": depends, "privilege": privilege,
        "art": [], "abort": "", "duration": "",
    }}


def step(no, cmd, act="步骤", human=False, halt=False):
    return {"no": str(no), "act": act, "cmd": cmd, "chk": "", "human": human, "halt": halt}


def run(case, **kw):
    d = tempfile.mkdtemp(prefix="ev3-")
    ctx = {"evdir": d, "log": lambda *a: None, "force_root": True}
    ctx.update(kw)
    try:
        return executor_v3.run_case(case, ctx), d
    finally:
        pass


# ---------------------------------------------------------------- 1. dry-run
def t_dry_run():
    print("\n[1] dry-run：只记录命令，不执行")
    case = mkcase([step(1, "rm -rf /tmp/should-not-run", "危险命令")])
    rec, d = run(case, dry_run=True)
    check("dry-run 不判失败", rec.get("exec_ok") is True, "exec_ok=%s" % rec.get("exec_ok"))
    check("dry-run 记录步骤", len(rec["steps"]) == 1)
    cmd_file = os.path.join(d, "s1", "cmd.txt")
    check("命令落到 s1/cmd.txt", os.path.exists(cmd_file))
    if os.path.exists(cmd_file):
        txt = open(cmd_file, encoding="utf-8").read()
        check("cmd.txt 标注未执行", "[dry-run]" in txt)
    shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 2. 人工步骤
def t_human():
    print("\n[2] 人工步骤：没人确认就停下，不算失败也不是通过")
    case = mkcase([step(1, "true", "采集"), step(2, "true", "人工判读", human=True),
                   step(3, "true", "后续")])
    rec, d = run(case, dry_run=True)
    ph = rec.get("pending_human") or {}
    check("返回 pending_human", ph.get("no") == "2", "no=%s" % ph.get("no"))
    check("未继续执行第 3 步", len(rec["steps"]) == 2, "steps=%d" % len(rec["steps"]))
    check("不停在失败态", not rec.get("error"))
    det = judge_v3.evaluate({"id": "T01", "judge": {}}, rec, {})
    check("判定为 NOT_RUN 而非 FAIL", det["state"] == "NOT_RUN", det["state"])
    check("不给结论", det.get("conclusive") is False)

    rec2, d2 = run(case, dry_run=True, confirm={"2": True})
    check("确认后继续跑完", len(rec2["steps"]) == 3, "steps=%d" % len(rec2["steps"]))
    check("确认后无 pending", not rec2.get("pending_human"))

    rec3, d3 = run(case, dry_run=True, confirm={"2": False})
    check("人工否决即停", "人工判定不通过" in (rec3.get("error") or ""), rec3.get("error"))
    shutil.rmtree(d, ignore_errors=True)
    shutil.rmtree(d2, ignore_errors=True)
    shutil.rmtree(d3, ignore_errors=True)


# ---------------------------------------------------------------- 3. 保护性停止
def t_halt():
    print("\n[3] 保护性停止：halt 步骤失败后，后续步骤标「未执行」")
    if not BASH:
        print("  -- 无 bash，跳过真执行部分")
        return
    case = mkcase([step(1, "true"), step(2, "exit 9", "触顶", halt=True), step(3, "true")])
    rec, d = run(case)
    check("标记 halted", rec.get("halted") is True)
    check("halt_reason 说明原因", "保护性停止" in (rec.get("halt_reason") or ""),
          rec.get("halt_reason"))
    skipped = [s for s in rec["steps"] if s.get("skipped")]
    check("后续步骤标 skipped", len(skipped) == 1, "skipped=%d" % len(skipped))
    check("未把跳过的步骤当失败", rec["steps"][-1].get("rc") is None)
    det = judge_v3.evaluate({"id": "T01", "judge": {}}, rec, {})
    check("判定 LIMITED 而非 FAIL", det["state"] == "LIMITED", det["state"])
    shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 4. 环境准备失败
def t_env_fail():
    print("\n[4] 环境准备失败：立即停止，不继续跑")
    if not BASH:
        print("  -- 无 bash，跳过")
        return
    case = mkcase([step(1, "true")], env="exit 5")
    rec, d = run(case)
    check("env 失败即返回", "环境准备失败" in (rec.get("error") or ""), rec.get("error"))
    check("未执行任何步骤", len(rec["steps"]) == 0)
    shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 5. 权限
def t_privilege():
    print("\n[5] 需要 root 但当前不是 root：BLOCKED，不降级执行")
    case = mkcase([step(1, "true")], privilege="root；不得触碰系统盘")
    d = tempfile.mkdtemp(prefix="ev3-")
    rec = executor_v3.run_case(case, {"evdir": d, "log": lambda *a: None})
    if os.name != "posix":
        check("非 POSIX 平台不因缺 euid 阻塞", not rec.get("blocked"))
    else:
        check("非 root 直接 BLOCKED", "root" in (rec.get("blocked") or ""), rec.get("blocked"))
    shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 6. 解析器
def t_parsers():
    print("\n[6] 解析器：各 kind 的取值")
    d = tempfile.mkdtemp(prefix="ev3p-")

    # 温度：毫摄氏度与摄氏度混写
    open(os.path.join(d, "temp.log"), "w", encoding="utf-8").write(
        "1754035200 52000\n1754035205 74500\n1754035210 75000\nSTOP 75C at 12:00:10\n")
    m, _ = parsers_v3.READERS["thermal_pairs"](d, {"file": "temp.log"}, [], "temp_peak_c")
    check("温度取全程峰值", m == 75.0, "got=%s" % m)

    open(os.path.join(d, "health.log"), "w", encoding="utf-8").write(
        "1754035200 temp=52000 ecc=0\n1754035260 temp=68000 ecc=0\n")
    m, _ = parsers_v3.READERS["thermal_kv"](d, {"file": "health.log"}, [], "temp_peak_c")
    check("health.log 取峰值", m == 68.0, "got=%s" % m)

    # 检查点
    json.dump({"checkpoints_total": 3200, "checkpoints_passed": 3199},
              open(os.path.join(d, "node-32-t1.json"), "w", encoding="utf-8"))
    m, _ = parsers_v3.READERS["checkpoints"](d, {"file": "node-32-t*.json"}, [], "precheck_pass")
    check("检查点取最少通过数", m == 3199, "got=%s" % m)

    # 快照：exit=124 按 30 秒计
    open(os.path.join(d, "snapshot.txt"), "w", encoding="utf-8").write(
        "checkpoint i=1 exit=0 elapsed_ms=1200\nrestore i=1 exit=124 elapsed_ms=30000\n")
    m, _ = parsers_v3.READERS["snapshot_elapsed"](d, {"file": "snapshot.txt"}, [],
                                                  "snapshot_diag_s")
    check("快照取最差一次", m == 30.0, "got=%s" % m)

    # 配对 P99
    json.dump({"p99": 10.0}, open(os.path.join(d, "pair-pool-01.json"), "w", encoding="utf-8"))
    json.dump({"p99": 12.0}, open(os.path.join(d, "pair-fresh-01.json"), "w", encoding="utf-8"))
    m, _ = parsers_v3.READERS["paired_p99"](d, {}, [], "pooled_p99_lt_fresh")
    check("池化低于新进程判 True", m is True, "got=%s" % m)
    # 反向：池化反而比新进程慢（15 > 12），应判不成立
    json.dump({"p99": 15.0}, open(os.path.join(d, "pair-pool-01.json"), "w", encoding="utf-8"))
    m, _ = parsers_v3.READERS["paired_p99"](d, {}, [], "pooled_p99_lt_fresh")
    check("池化慢于新进程判 False", m is False, "got=%s" % m)

    # 召回
    json.dump({"recall_at10": 0.97, "recall_at50": 0.955},
              open(os.path.join(d, "q01-r1.json"), "w", encoding="utf-8"))
    json.dump({"recall_at10": 0.93, "recall_at50": 0.99},
              open(os.path.join(d, "q02-r1.json"), "w", encoding="utf-8"))
    m, _ = parsers_v3.READERS["recall_json"](d, {"file": "q*-r*.json"}, [], "recall_at10_pct")
    check("召回取最小值", m == 93.0, "got=%s" % m)

    # HPCG 时长
    open(os.path.join(d, "hpcg-1.out"), "w", encoding="utf-8").write(
        "Final Summary::HPCG result is VALID\nTotal Time= 1801.5\n")
    open(os.path.join(d, "hpcg-2.out"), "w", encoding="utf-8").write("Total Time= 1750.0\n")
    m, _ = parsers_v3.READERS["hpcg_time"](d, {"file": "hpcg-*.out"}, [], "hpcg_elapsed_s")
    check("HPCG 时长取最短", m == 1750.0, "got=%s" % m)

    # cgroup high
    open(os.path.join(d, "memory-events.txt"), "w", encoding="utf-8").write(
        "low 0\nhigh 3\nmax 0\noom 0\n")
    m, _ = parsers_v3.READERS["cgroup_high"](d, {"file": "memory-events.txt"}, [], "mem_high_hit")
    check("high>0 判触顶", m is True, "got=%s" % m)

    # epoch 差
    open(os.path.join(d, "start.epoch"), "w", encoding="utf-8").write("1754035200\n")
    open(os.path.join(d, "end.epoch"), "w", encoding="utf-8").write("1754121600\n")
    m, _ = parsers_v3.READERS["epoch_delta"](d, {"file": "start.epoch、end.epoch"}, [],
                                             "common_duration_s")
    check("共同连续时长=86400", m == 86400.0, "got=%s" % m)

    # 缺产物：必须给 None，不能给 0
    m, note = parsers_v3.READERS["hpcg_time"](d, {"file": "nothere-*.out"}, [], "hpcg_elapsed_s")
    check("缺产物返回 None 而非 0", m is None, "got=%s note=%s" % (m, note))

    shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 7. 端到端判定
def t_end_to_end():
    print("\n[7] 端到端：证据 → 指标 → 判定")
    d = tempfile.mkdtemp(prefix="ev3e-")
    case = {
        "id": "REL-SOAK-01", "judge": {
            "layers": [{"id": "exec", "name": "执行层"}, {"id": "value", "name": "数值层"}],
            "checks": [{"id": "dur", "k": "common_duration_s", "op": "ge", "v": 86400,
                        "layer": "value", "mode": "auto", "msg": "共同连续时长不足 86,400 秒"}],
        },
        "run": {"items": [], "env": "", "privilege": ""},
    }
    open(os.path.join(d, "start.epoch"), "w").write("1754035200\n")
    open(os.path.join(d, "end.epoch"), "w").write("1754035200\n")
    got = parsers_v3.extract(case, d, [])
    check("extract 产出 common_duration_s", got["metrics"].get("common_duration_s") == 0.0,
          str(got["metrics"]))

    rec = {"exec_ok": True, "metrics": got["metrics"]}
    det = judge_v3.evaluate(case, rec, {})
    check("时长为 0 判 FAIL", det["state"] == "FAIL", det["state"])

    open(os.path.join(d, "end.epoch"), "w").write("1754121601\n")
    got = parsers_v3.extract(case, d, [])
    rec = {"exec_ok": True, "metrics": got["metrics"]}
    det = judge_v3.evaluate(case, rec, {})
    check("满 86401 秒判 PASS", det["state"] == "PASS", det["state"])
    shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 8. 缺数据
def t_verifier_chain():
    print("\n[10] script 门禁接线：证据 → 核验器 → 判定")
    if not BASH:
        print("  跳过（无 bash）")
        return
    # 用 CPU-BUILD-01 的 artifact 核验器：它是「比对产物 SHA256」这条链路的真实实现，
    # 有 ok / na / no 三种结局，能完整验「证据 → 核验器 → 判定」这条接线。
    # 早先这里借 SYS-HW-AUDIT-01 的 identity 核验器，但 SYS-HW-AUDIT-01 已改为只采集不判定。
    root = tempfile.mkdtemp(prefix="evbch-")
    evdir = os.path.join(root, "20-run", "CPU-BUILD-01")
    os.makedirs(evdir)

    def write_sha(lines):
        with open(os.path.join(evdir, "artifacts.sha256"), "w", encoding="utf-8") as f:
            f.write("".join(lines))

    case = {
        "id": "CPU-BUILD-01",
        "judge": {"layers": [{"id": "quality", "name": "质量层"}],
                  "checks": [{"id": "artifact", "k": "artifacts_identical", "op": "eq", "v": True,
                              "layer": "quality", "mode": "script",
                              "msg": "构建产物不一致且未附功能等价依据"}]},
        "run": {"env": "", "privilege": "普通用户",
                "items": [{"no": "1", "act": "确认证据目录", "cmd": "true", "chk": ""}]},
    }
    ctx = {"evdir": evdir, "baseline_root": root, "log": lambda *a: None}

    a = "a" * 64
    b = "b" * 64
    write_sha(["%s  zstd-j1-r1.bin\n" % a, "%s  zstd-j352-r1.bin\n" % a])
    rec = executor_v3.run_case(case, ctx)
    check("执行器写入 verified", rec.get("verified", {}).get("artifact") is True,
          str(rec.get("verified")))
    det = judge_v3.evaluate(case, rec, {})
    check("核验通过 → 整体 PASS", det["state"] == "PASS", det["state"])

    # 产物不一致且无等价说明：核验判不通过
    write_sha(["%s  zstd-j1-r1.bin\n" % a, "%s  zstd-j352-r1.bin\n" % b])
    rec = executor_v3.run_case(case, ctx)
    check("核验不通过写 verified=False", rec.get("verified", {}).get("artifact") is False,
          str(rec.get("verified")))
    det = judge_v3.evaluate(case, rec, {})
    check("核验不通过 → FAIL", det["state"] == "FAIL", det["state"])
    check("失败原因带出产物不一致",
          any("不一致" in (x.get("msg") or "") for x in det["failed"]), str(det["failed"]))

    # 缺证据（清单不足 2 份）：不给结论
    write_sha(["%s  only-one.bin\n" % a])
    rec = executor_v3.run_case(case, ctx)
    check("缺证据不进 verified", "artifact" not in rec.get("verified", {}),
          str(rec.get("verified")))
    check("缺证据写 verify_note", bool(rec.get("verify_note")), rec.get("verify_note", ""))
    det = judge_v3.evaluate(case, rec, {})
    check("缺证据 → LIMITED 且不给结论",
          det["state"] == "LIMITED" and det.get("conclusive") is False, det["state"])

    # 演练模式不核验（避免读到残留产物判成通过）
    rec = executor_v3.run_case(case, dict(ctx, dry_run=True))
    check("演练模式不核验", "artifact" not in rec.get("verified", {}),
          rec.get("verify_note", ""))
    shutil.rmtree(root, ignore_errors=True)


def t_missing_data():
    print("\n[8] 缺数据：显示待确认，不给结论，也不判 PASS")
    case = {
        "id": "HPC-LINPACK-01", "judge": {
            "layers": [{"id": "value", "name": "数值层"}],
            "checks": [{"id": "dur", "k": "hpcg_elapsed_s", "op": "ge", "v": 1800,
                        "layer": "value", "mode": "auto", "msg": "HPCG 观测不足 1800 秒"}],
        },
    }
    det = judge_v3.evaluate(case, {"exec_ok": True, "metrics": {}}, {})
    check("缺指标不判 PASS", det["state"] != "PASS", det["state"])
    check("记入 pending", any(p.get("id") == "dur" for p in det["pending"]))
    check("不给结论", det.get("conclusive") is False)


# ---------------------------------------------------------------- 9. 引擎分支
def t_engine_decide():
    print("\n[9] 引擎的 v3 判定分支（不建库、不写 data）")
    import engine as engine_mod
    with open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8") as f:
        cat = json.load(f)
    e = object.__new__(engine_mod.Engine)  # 跳过 __init__，避免动 data/platform.db
    e.catalog = cat
    e.is_v3 = True
    case = cat["cases"][0]

    det = e._decide_v3(case, {"exec_ok": True, "metrics": {}}, "READY")
    check("正常返回判定", "verdict" in det, det.get("verdict"))
    det2 = e._decide_v3(case, {"pending_human": {"no": "2", "act": "人工判读"}}, "READY")
    check("等人工判 NOT_RUN", det2["verdict"] == "NOT_RUN", det2["verdict"])
    check("等人工不给结论", det2.get("conclusive") is False)
    det3 = e._decide_v3(case, {"blocked": "缺独立网络对端"}, "READY")
    check("阻塞判 BLOCKED", det3["verdict"] == "BLOCKED", det3["verdict"])
    check("引擎按 schema 认 v3", e.is_v3 is True)


def t_resume():
    print("\n[10] 断点续跑：人工确认后从断点接上，已完成步骤不重跑")
    if not BASH:
        check("跳过（无 bash）", True)
        return
    d = tempfile.mkdtemp(prefix="ev3-")
    cnt = os.path.join(d, "count.txt").replace(os.sep, "/")
    envc = os.path.join(d, "envcount.txt").replace(os.sep, "/")
    case = mkcase([
        step(1, "echo x >> %s" % cnt, "采集"),
        step(2, "echo y >> %s" % cnt, "人工判读", human=True),
        step(3, "echo z >> %s" % cnt, "后续"),
    ], env="echo e >> %s" % envc)

    ctx = {"evdir": d, "log": lambda *a: None, "force_root": True}
    rec1 = executor_v3.run_case(case, ctx)
    lines = lambda p: open(p, encoding="utf-8").read().split() if os.path.exists(p) else []
    check("首段停在人工步骤", (rec1.get("pending_human") or {}).get("no") == "2",
          str(rec1.get("pending_human")))
    check("首段只执行到第 1 步", lines(cnt) == ["x"], str(lines(cnt)))
    prog = executor_v3.read_progress(d) or {}
    check("进度落盘且标 pending", (prog.get("pending") or {}).get("no") == "2", str(prog.get("pending")))
    check("进度里已完成只有第 1 步", [s["no"] for s in prog.get("steps") or []] == ["1"],
          str([s.get("no") for s in prog.get("steps") or []]))
    check("pending 行不写进进度（否则会被当成已跑过）",
          all(not s.get("pending") for s in prog.get("steps") or []))

    # 再续跑一次但不确认：应当仍在第 2 步，且第 1 步不会再执行
    rec2 = executor_v3.run_case(case, dict(ctx, resume=True))
    check("未确认仍停在同一步", (rec2.get("pending_human") or {}).get("no") == "2")
    check("未确认时第 1 步不重跑", lines(cnt) == ["x"], str(lines(cnt)))

    # 确认后继续：第 2、3 步执行，第 1 步不重复
    rec3 = executor_v3.run_case(case, dict(ctx, resume=True, confirm={"2": True}))
    check("确认后跑完", rec3.get("exec_ok") is True, "exec_ok=%s" % rec3.get("exec_ok"))
    check("第 1 步没有重复执行", lines(cnt) == ["x", "y", "z"], str(lines(cnt)))
    check("环境准备没有重复执行", lines(envc) == ["e"], str(lines(envc)))
    check("步骤记录不重复", [s["no"] for s in rec3["steps"]] == ["1", "2", "3"],
          str([s.get("no") for s in rec3["steps"]]))
    check("续跑次数入记录", rec3.get("resumed") == 2, "resumed=%s" % rec3.get("resumed"))
    rec_snap = executor_v3.load_rec(d) or {}
    check("结果快照落盘供门禁确认后重判", rec_snap.get("exec_ok") is True and "metrics" in rec_snap)

    # 人工判不通过：是真实结论，不是「继续等」
    d2 = tempfile.mkdtemp(prefix="ev3-")
    case2 = mkcase([step(1, "true", "采集"),
                    step(2, "true", "人工判读", human=True),
                    step(3, "true", "后续")])
    ctx2 = {"evdir": d2, "log": lambda *a: None, "force_root": True}
    executor_v3.run_case(case2, ctx2)
    rec4 = executor_v3.run_case(case2, dict(ctx2, resume=True, confirm={"2": False}))
    check("人工判不通过 → 失败原因", "人工判定不通过" in (rec4.get("error") or ""), rec4.get("error"))
    check("人工判不通过 → 停在该步", [s["no"] for s in rec4["steps"]] == ["1", "2"],
          str([s.get("no") for s in rec4["steps"]]))

    # 保护性停止不参与续跑
    d3 = tempfile.mkdtemp(prefix="ev3-")
    hn = os.path.join(d3, "halt.txt").replace(os.sep, "/")
    case3 = mkcase([step(1, "echo h >> %s; exit 3" % hn, "采集", halt=True),
                    step(2, "echo never >> %s" % hn, "后续")])
    ctx3 = {"evdir": d3, "log": lambda *a: None, "force_root": True}
    rec5 = executor_v3.run_case(case3, ctx3)
    check("halt 生效", rec5.get("halted") is True)
    p3 = executor_v3.read_progress(d3) or {}
    check("halt 的进度标 halted", p3.get("halted") is True)
    executor_v3.run_case(case3, dict(ctx3, resume=True))
    check("halted 的用例续跑会被忽略、从头执行（第 1 步跑两次）",
          lines(hn) == ["h", "h"], str(lines(hn)))

    for x in (d, d2, d3):
        shutil.rmtree(x, ignore_errors=True)


def t_emit_metrics():
    print("\n[10b] 脚本自报指标（##METRICS##）与契约解析的合并")
    if not BASH:
        check("跳过（无 bash）", True)
        return
    d = tempfile.mkdtemp(prefix="ev3-")
    case = mkcase([
        step(1, 'echo "##METRICS## {\\"cpu_events_per_s\\": 1234.5, \\"threads\\": 176}"', "自报吞吐"),
        step(2, 'echo "##METRICS## {\\"ok\\": true, \\"name\\": \\"x\\", \\"lat\\": {\\"value\\": 2.5, \\"unit\\": \\"ms\\"}}"', "自报布尔与对象"),
        step(3, "true", "无指标"),
    ])
    rec = executor_v3.run_case(case, {"evdir": d, "log": lambda *a: None, "force_root": True})
    m = rec.get("metrics") or {}
    check("数值入指标", m.get("cpu_events_per_s") == 1234.5, str(m))
    check("整数原样保留", m.get("threads") == 176, str(m))
    check("布尔保留为布尔", m.get("ok") is True, str(m))
    check("字符串值被丢弃（指标表只放数）", "name" not in m, str(m))
    check("对象写法取 value", m.get("lat") == 2.5, str(m))
    check("只有报了指标的步骤才有 metrics 字段",
          [bool(s.get("metrics")) for s in rec["steps"]] == [True, True, False],
          str([s.get("metrics") for s in rec["steps"]]))

    # 契约值优先：同一个键两边都有数时，以从产物算出来的为准
    d2 = tempfile.mkdtemp(prefix="ev3-")
    case2 = mkcase([step(1, 'echo "##METRICS## {\\"temp_peak_c\\": 60.0}"', "自报峰温")])
    import parsers_v3
    orig = parsers_v3.extract
    try:
        def fake_extract(case, evdir, steps=None):
            # 只对这条用例生效，续跑那条仍走真空实现，免得把两个用例混在一起看
            if evdir == d2:
                return {"metrics": {"temp_peak_c": 68.0}, "contract": True}
            return {"metrics": {}, "contract": True}
        parsers_v3.extract = fake_extract
        rec2 = executor_v3.run_case(case2, {"evdir": d2, "log": lambda *a: None,
                                           "force_root": True})
        check("契约值覆盖自报值", (rec2.get("metrics") or {}).get("temp_peak_c") == 68.0,
              str(rec2.get("metrics")))

        # 续跑：前半段自报的数要带回来
        d3 = tempfile.mkdtemp(prefix="ev3-")
        case3 = mkcase([step(1, 'echo "##METRICS## {\\"a\\": 1}"', "采集"),
                        step(2, "true", "人工", human=True),
                        step(3, 'echo "##METRICS## {\\"b\\": 2}"', "采集")])
        ctx3 = {"evdir": d3, "log": lambda *a: None, "force_root": True}
        executor_v3.run_case(case3, ctx3)
        rec3 = executor_v3.run_case(case3, dict(ctx3, resume=True, confirm={"2": True}))
        m3 = rec3.get("metrics") or {}
        check("续跑保留前半段指标", m3.get("a") == 1 and m3.get("b") == 2, str(m3))
    finally:
        parsers_v3.extract = orig
        for x in (d, d2, d3):
            shutil.rmtree(x, ignore_errors=True)


def t_step_fail_reason():
    """非 halt 的步骤失败，必须给出「哪一步、rc 多少」，不能落成「未执行」。

    现场踩过：MEM-ALLOC-01 第 2 步少一个引号，rc=2，平台对外印的是「未执行」。
    失败被显示成没跑，比显示成 FAIL 更糟——没法追。
    """
    print("- 步骤失败要有原因（不是「未执行」）")
    case = mkcase([step(1, "true", "好的一步"),
                   step(2, "echo boom >&2; exit 2", "会失败的一步"),
                   step(3, "true", "最后一步")])
    rec, d = run(case)
    shutil.rmtree(d, ignore_errors=True)
    check("失败步骤使 exec_ok=False", rec.get("exec_ok") is False, str(rec.get("exec_ok")))
    err = rec.get("error") or ""
    check("error 写明第 2 步", "第 2 步" in err, err[:80])
    check("error 带退出码", "rc=2" in err, err[:80])
    j = judge_v3.evaluate(case, rec)
    check("判定是 FAIL 而不是 NOT_RUN", j["state"] == "FAIL", j["state"])
    check("结论里带失败原因", "第 2 步" in (j["reasons"] or [""])[0],
          (j["reasons"] or [""])[0][:80])


def main():
    print("=" * 62)
    print("v3 执行器 / 解析器 / 判定 联调自测")
    print("bash 可用：%s" % BASH)
    print("=" * 62)
    t_dry_run()
    t_human()
    t_halt()
    t_env_fail()
    t_privilege()
    t_parsers()
    t_end_to_end()
    t_verifier_chain()
    t_missing_data()
    t_resume()
    t_emit_metrics()
    t_engine_decide()
    t_step_fail_reason()
    print("\n" + "=" * 62)
    print("通过 %d，失败 %d" % (len(OK), len(BAD)))
    if BAD:
        for b in BAD:
            print("  失败：%s" % b)
    return 0 if not BAD else 1


if __name__ == "__main__":
    sys.exit(main())
