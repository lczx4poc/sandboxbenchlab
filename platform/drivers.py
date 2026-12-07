#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""drivers.py — 用例驱动。

设计：驱动只负责「怎么测」，判定统一在引擎里做。
每个 shell 驱动对应 platform/scripts/ 下一个可单独执行的脚本，
脚本把结果以 ##METRICS##{json} 打到 stdout，因此任何一条用例
都可以脱离平台、照着 cmd.txt 手工复现——这是证据可信的前提。
"""
from __future__ import annotations

import json, os, re, shutil, signal, statistics, subprocess, sys, threading, time

import judge as judge_mod

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "scripts")
EMIT_PREFIX = "##METRICS##"


# ---------------------------------------------------------------- 统计
def median(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def mean(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def stdev(vals):
    vals = [v for v in vals if v is not None]
    return statistics.stdev(vals) if len(vals) > 1 else 0.0


def cv_pct(vals):
    m = mean(vals)
    if not m:
        return None
    return stdev(vals) / m * 100.0


def pct(vals, p):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    k = (len(vals) - 1) * (p / 100.0)
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def summarize_vals(vals):
    return {
        "n": len(vals),
        "min": min(vals) if vals else None,
        "p50": pct(vals, 50),
        "p95": pct(vals, 95),
        "p99": pct(vals, 99),
        "max": max(vals) if vals else None,
        "mean": mean(vals),
        "cv_pct": cv_pct(vals),
    }


# ---------------------------------------------------------------- 参数
def _scale(env):
    """本轮的档位有效规格。取不到时按验证档兜底，绝不返回空——
    占位符替换失败会让命令行变成 `pool ` 这种，脚本按默认值跑，
    表面上没报错，实际规模与档位不符。"""
    spec = ((env or {}).get("device") or {}).get("spec") or {}
    return (spec.get("scale") or {})


def resolve_params(case, env, overrides):
    params = json.loads(json.dumps(case.get("params") or {}))
    params.update(overrides or {})
    sc = _scale(env)
    # 核数口径（v2.3.1 明确）：{{CPUS}} = 逻辑核（含 SMT，受 cgroup 限额）。
    # 之所以默认取逻辑核：用例里 `--cpus=N --threads=N` 的语义是「跑满整机」，
    # 逻辑核才能让 8 核 16 线程与 16 物理核两类机器都真正压满。物理核另给
    # {{CPUS_PHYSICAL}}，需要按核心数而非线程数计算的判据用它。
    _cpu_logical = str(max(1, int(env.get("cpus_logical") or env.get("cpus") or 1)))
    _cpu_physical = str(max(1, int(env.get("cpus_physical") or env.get("cpus") or 1)))
    subs = {
        "{{IMAGE}}": env.get("image") or "",
        "{{CPUS}}": _cpu_logical,
        "{{CPUS_LOGICAL}}": _cpu_logical,
        "{{CPUS_PHYSICAL}}": _cpu_physical,
        "{{MEM_GIB}}": str(int(env.get("mem_total_gib") or 1)),
        "{{FIO_DIR}}": (env.get("settings") or {}).get("fio_dir") or "/var/tmp/sandboxbenchlab-fio",
        "{{DURATION}}": str(int(overrides.get("duration") or 300)),
        "{{SCRIPTS}}": SCRIPTS,
        # 档位规模占位符（v2.1）：同一条用例在不同档位下取不同取样次数
        "{{POOL_N}}": str(int(sc.get("pool_n") or 6)),
        "{{COLD_N}}": str(int(sc.get("cold_n") or 6)),
        "{{FIO_QD}}": str(int(sc.get("fio_qd") or 32)),
        "{{SB_CPUS}}": str(max(1, int(sc.get("sb_cpus") or 2))),
        "{{LIFECYCLE_N}}": str(int(sc.get("lifecycle_n") or 6)),
    }
    def walk(node):
        if isinstance(node, str):
            for k, v in subs.items():
                node = node.replace(k, v)
            return node
        if isinstance(node, list):
            return [walk(x) for x in node]
        if isinstance(node, dict):
            return dict((k, walk(v)) for k, v in node.items())
        return node
    return walk(params)


# ---------------------------------------------------------------- 进程执行
def _exec(argv, cwd, timeout, on_line=None, stop=None, env_extra=None):
    """执行命令，stdout/stderr 落文件并实时回调。
    返回 (rc, out, err, timed_out, stopped, seconds)。
    stopped 表示进程是被本轮「停止」主动杀掉的，不是自己跑完的——
    这种情况下 rc 通常是 -9，绝不能当成用例失败来判定。"""
    os.makedirs(cwd, exist_ok=True)
    cmd_txt = " ".join(_quote(a) for a in argv)
    with open(os.path.join(cwd, "cmd.txt"), "w", encoding="utf-8") as f:
        f.write(cmd_txt + "\n\ntimeout=%ss\ncwd=%s\n" % (timeout, cwd))
    env = dict(os.environ)
    env.update(env_extra or {})
    t0 = time.time()
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=env, start_new_session=(os.name == "posix"))
    except Exception as exc:  # noqa: BLE001
        msg = "spawn failed: %s" % exc
        with open(os.path.join(cwd, "stderr"), "w", encoding="utf-8") as f:
            f.write(msg)
        return 127, "", msg, False, False, 0.0

    out_chunks, err_chunks = [], []

    def reader(stream, chunks, name):
        with open(os.path.join(cwd, name), "w", encoding="utf-8", errors="replace") as f:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace")
                chunks.append(line)
                f.write(line)
                f.flush()
                if on_line:
                    on_line(name, line.rstrip("\n"))
            stream.close()

    th1 = threading.Thread(target=reader, args=(proc.stdout, out_chunks, "stdout"))
    th2 = threading.Thread(target=reader, args=(proc.stderr, err_chunks, "stderr"))
    th1.daemon = th2.daemon = True
    th1.start(); th2.start()

    timed_out = False
    stopped = False
    while proc.poll() is None:
        if time.time() - t0 > timeout:
            timed_out = True
            _kill_tree(proc)
            break
        if stop and stop():
            stopped = True
            _kill_tree(proc)
            break
        time.sleep(0.15)
    try:
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        _kill_tree(proc)
    th1.join(timeout=5); th2.join(timeout=5)
    # 退出码本身也可能是被我们自己杀出来的 -9，这里以 stopped 标记为准
    return proc.returncode, "".join(out_chunks), "".join(err_chunks), timed_out, stopped, time.time() - t0


def _kill_tree(proc):
    """先 SIGTERM 再 SIGKILL。
    直接 -9 会让脚本的 `trap ... EXIT` 完全没机会执行，
    它们建的沙箱容器就留在机器上了（下一轮门禁 G11 因此报 FAIL）。"""
    def _send(sig):
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(proc.pid), sig)
            else:
                proc.send_signal(sig) if sig != 9 else proc.kill()
            return True
        except Exception:  # noqa: BLE001
            return False

    if _send(signal.SIGTERM):
        deadline = time.time() + 3.0
        while time.time() < deadline and proc.poll() is None:
            time.sleep(0.1)
    if proc.poll() is None:
        _send(signal.SIGKILL)
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass


def _quote(s):
    return '"%s"' % s if " " in s else s


def parse_metrics_line(out):
    metrics = {}
    for line in out.splitlines():
        if line.startswith(EMIT_PREFIX):
            try:
                metrics.update(json.loads(line[len(EMIT_PREFIX):]))
            except ValueError:
                continue
    return metrics


def _auto_step_timeout(case):
    """按步骤命令里能算出来的耗时给单步上限，避免长用例被默认 900s 一刀切。

    默认 900s 是按「几步就完」的用例定的。但 STOR-OBJ-01 是
    `for c in 4 配置 × for r in 5 次 × --duration 60s` 再加上每轮的预置与
    清桶 ≈ 2200s；STOR-CTX-01 / VEC-SEARCH-01 / HPC-LINPACK-01 更长。这些用例撞 900s 会被判
    「第 N 步超时」，那不是用例没跑通，是执行器给的时间不够。

    估算规则（只认命令里写死的数，不去猜）：
      配置数 × 重复数 × 单次时长，再乘 2 的余量；没有循环就退回 900。
    上限 6 小时，防止把「--duration 86400」这类完整档原值当成要等一天。
    """
    import re
    worst = 900
    for it in ((case.get("run") or {}).get("items") or []):
        cmd = str(it.get("cmd") or it.get("sh") or "")
        cfgs = re.search(r"seq\s+-w\s+1\s+(\d+)", cmd)
        reps = re.search(r"for\s+r\s+in\s+([\d\s]+);\s*do", cmd)
        durs = re.findall(r"--duration\s+(\d+)s", cmd)
        if cfgs and durs:
            n_cfg = int(cfgs.group(1))
            n_rep = len(reps.group(1).split()) if reps else 1
            worst = max(worst, n_cfg * n_rep * max(int(d) for d in durs) * 2)
    return min(worst, 6 * 3600)


# ---------------------------------------------------------------- 驱动
def run_case(case, ctx):
    driver = case.get("driver")
    if driver == "bench":
        return _run_bench(case, ctx)
    if driver == "shell":
        return _run_shell(case, ctx)
    if driver == "manual":
        return _run_manual(case, ctx)
    if driver == "steps":
        # v3 用例是「环境准备 + 有序步骤」模型，交给独立执行器；
        # 这里只做上下文适配，不把 v2 的 bench/shell 语义往里套。
        import executor_v3
        emit = ctx.get("emit")

        def _log(level, msg):
            if emit:
                emit("log", {"case": case.get("id"), "line": msg})

        return executor_v3.run_case(case, {
            "evdir": ctx.get("case_dir"),
            # 基线在 <证据根>/baseline/<cid>.json，与本次 run 目录平级。
            # 传 run 目录（evidence/r-xxx）会永远找不到基线，MEM-BANDWIDTH-01 之类
            # 依赖已登记基线哈希的核验就永远停在「未登记」。优先取引擎显式
            # 给出的 baseline_root，回退到证据根。
            "baseline_root": ctx.get("baseline_root") or os.path.dirname(
                str(ctx.get("evidence_root") or ".")),
            "log": _log,
            "stop": ctx.get("stop"),
            "confirm": ctx.get("confirm") or {},
            "human_gate": ctx.get("human_gate") or {},
            "resume": bool(ctx.get("resume")),
            "dry_run": bool(ctx.get("dry_run")),
            # 单步超时。默认 900s 是按「几步就完」的用例定的，但 STOR-OBJ-01 是
            # 4 配置 × 5 次 × (60s 压测 + 20s 预置 + 30s 清桶) ≈ 2200s，
            # STOR-CTX-01/VEC-SEARCH-01/HPC-LINPACK-01 更长，一律会撞 900s 被判「第 N 步超时」——
            # 这不是用例没跑通，是执行器给的时间不够。catalog 里可用
            # step_timeout 显式声明；没声明就按步骤数放宽，别让默认值
            # 把长用例一律打成 FAIL。
            "step_timeout": int(case.get("step_timeout")
                                or ctx.get("step_timeout")
                                or _auto_step_timeout(case)),
        })
    return _run_placeholder(case, ctx)


def _base_ctx(case, ctx):
    env = ctx["env"]
    params = resolve_params(case, env, ctx.get("overrides") or {})
    case_dir = os.path.join(ctx["case_dir"])
    os.makedirs(case_dir, exist_ok=True)
    env_extra = {
        "IMAGE": env.get("image") or "",
        "CPUS": str(max(1, int(env.get("cpus") or 1))),
        "MEM_GIB": str(int(env.get("mem_total_gib") or 1)),
        "FIO_DIR": (env.get("settings") or {}).get("fio_dir") or "/var/tmp/sandboxbenchlab-fio",
        "DURATION": str(int(params.get("arg") or 300)) if str(params.get("arg", "")).isdigit() else "300",
        "EVIDENCE_DIR": ctx["evidence_root"],
        "CASE_DIR": case_dir,
        "RUN_ID": ctx.get("run_id") or "",
        "CASE_ID": case["id"],
        "PROFILE": ctx.get("profile") or "prestudy",
        # 长测断点：此前会话累计的时长，以及本次要求的时长（原样回传给判定层）
        "SOAK_BASE_S": str(int(ctx.get("soak_base_s") or 0)),
        "SOAK_REQUIRED_S": str(int(ctx.get("soak_required_s") or 0)),
        "LANG": "C",
    }
    return params, case_dir, env_extra


def _run_shell(case, ctx):
    params, case_dir, env_extra = _base_ctx(case, ctx)
    script = params.get("script")
    mode = params.get("mode") or "main"
    path = os.path.join(SCRIPTS, script or "")
    if not script or not os.path.exists(path):
        return {"exec_ok": False, "metrics": {}, "rounds": [],
                "error": "脚本不存在：%s" % script}
    argv = ["bash", path, mode]
    if params.get("arg") not in (None, ""):
        # arg 允许带空格，按空格拆成多个位置参数（如 "5 16 10 3"）
        argv.extend(str(params["arg"]).split())
    timeout = int(params.get("timeout") or (86400 if params.get("long") else 900))

    def on_line(stream, line):
        if stream == "stdout" and line.strip() and not line.startswith(EMIT_PREFIX):
            ctx["emit"]("log", {"case": case["id"], "line": line[:400]})

    rc, out, err, timed_out, stopped, secs = _exec(argv, case_dir, timeout, on_line,
                                                  ctx.get("stop"), env_extra)
    metrics = parse_metrics_line(out)
    if stopped:
        # 本轮被人工停止：进程是我们自己 SIGKILL 的，rc 必为 -9。
        # 这不是用例的结论，标成 interrupted 交给引擎记 NOT_RUN。
        return {"exec_ok": False, "interrupted": True, "metrics": metrics, "rounds": [],
                "error": "本轮被停止，该条未执行完", "seconds": round(secs, 3)}
    # 脚本用 fail() 报错时 rc 仍是 0、metrics 里只有 error。
    # 这类情况必须按执行失败处理，否则判据只会显示「指标缺失」，
    # 真实原因（缺工具 / 取数失败）就被吞掉了。
    script_error = metrics.get("error") if isinstance(metrics, dict) else None
    if script_error:
        metrics["error_msg"] = script_error
        ok = False
    else:
        ok = rc == 0 and not timed_out and bool(metrics)
    if not ok and not script_error:
        tail = _last_line(err)
        script_error = "超时" if timed_out else ("退出码 %s%s" % (rc, ("：" + tail) if tail else ""))
    return {
        "exec_ok": ok,
        "metrics": metrics,
        "rounds": [{"seq": 1, "state": "aborted" if timed_out else ("done" if ok else "failed"),
                    "metrics": metrics, "seconds": round(secs, 3), "rc": rc}],
        "error": None if ok else script_error,
        "seconds": round(secs, 3),
    }


def _run_bench(case, ctx):
    params, case_dir, env_extra = _base_ctx(case, ctx)
    rounds = max(1, int(ctx.get("rounds") or case.get("default_repeats") or 5))
    if params.get("opt_in") and not ctx.get("opt_in"):
        return {"exec_ok": False, "skipped": True, "metrics": {}, "rounds": [],
                "error": "长测项需显式勾选"}
    per_timeout = int(params.get("timeout") or 900)
    metric_name = params.get("metric") or "value"
    round_rows, all_vals, base_vals_all = [], [], []
    errors = []

    for i in range(1, rounds + 1):
        if ctx.get("stop") and ctx["stop"]():
            break
        rdir = os.path.join(case_dir, "r%d" % i)
        obj = {"seq": i, "state": "running", "metrics": {}}
        ctx["emit"]("progress", {"case": case["id"], "round": i, "total": rounds,
                                 "pct": int((i - 1) * 100 / rounds)})
        rc, out, err, timed_out, stopped, secs = _exec(
            ["bash", "-lc", params["cmd"]], rdir, per_timeout,
            lambda s, l: ctx["emit"]("log", {"case": case["id"], "line": l[:400]}) if l.strip() else None,
            ctx.get("stop"), env_extra)
        if stopped:
            return {"exec_ok": False, "interrupted": True, "metrics": {},
                    "rounds": round_rows, "error": "本轮被停止，该条未执行完"}
        vals = _parse_vals(out)
        obj["samples"] = vals
        obj["value"] = median(vals)
        obj["seconds"] = round(secs, 3)
        obj["rc"] = rc
        if timed_out:
            obj["state"] = "aborted"
            errors.append("第 %d 轮超时" % i)
        elif rc != 0 or not vals:
            obj["state"] = "failed"
            # 把 stderr 最后一个有内容的行带上，避免所有失败都长成「无有效样本」
            tail = _last_line(err)
            errors.append("第 %d 轮无有效样本（rc=%s）%s" % (
                i, rc, ("：" + tail) if tail else ""))
        else:
            obj["state"] = "done"
            all_vals.extend(vals)

        if params.get("baseline_cmd"):
            bdir = os.path.join(case_dir, "r%d-baseline" % i)
            brc, bout, _berr, bto, bstopped, bsecs = _exec(
                ["bash", "-lc", params["baseline_cmd"]], bdir, per_timeout, None,
                ctx.get("stop"), env_extra)
            if bstopped:
                return {"exec_ok": False, "interrupted": True, "metrics": {},
                        "rounds": round_rows, "error": "本轮被停止，该条未执行完"}
            bvals = _parse_vals(bout)
            obj["baseline"] = median(bvals)
            obj["baseline_seconds"] = round(bsecs, 3)
            if bvals:
                base_vals_all.extend(bvals)
        round_rows.append(obj)

    round_values = [r["value"] for r in round_rows if r.get("value") is not None]
    metrics = {
        "metric": metric_name,
        "unit": params.get("unit") or "",
        "median": median(round_values),
        "cv": cv_pct(round_values),
        "rounds": len([r for r in round_rows if r["state"] == "done"]),
        "samples": len(all_vals),
    }
    metrics.update(summarize_vals(all_vals))
    metrics["value"] = metrics.get("median")
    if base_vals_all:
        base_med = median(base_vals_all)
        metrics["baseline_median"] = base_med
        # 沙箱侧一条样本都没有时 median 是 None，不能拿它做除法——
        # 曾经因此把「镜像缺 sysbench」报成「驱动异常：NoneType / float」。
        if base_med and metrics.get("median") is not None:
            metrics["retention_pct"] = metrics["median"] / base_med * 100.0
            metrics["retention"] = metrics["median"] / base_med
        metrics["baseline_cv"] = cv_pct([r.get("baseline") for r in round_rows if r.get("baseline")])

    ok = bool(round_values) and not errors
    return {"exec_ok": ok, "metrics": metrics, "rounds": round_rows,
            "error": "；".join(errors) if errors else None,
            "seconds": round(sum(r.get("seconds") or 0 for r in round_rows), 3)}


def _parse_vals(out):
    vals = []
    for line in out.splitlines():
        line = line.strip()
        if not line.upper().startswith("VAL"):
            continue
        for tok in re.split(r"[\s,;]+", line[3:].strip()):
            try:
                vals.append(float(tok))
            except ValueError:
                continue
    return vals


def _run_manual(case, ctx):
    return {"exec_ok": True, "metrics": {"items": len(case["params"].get("checklist") or [])},
            "rounds": [], "manual": True,
            "error": None, "note": "人工评审项，待确认"}


def _run_placeholder(case, ctx):
    return {"exec_ok": False, "blocked": True, "metrics": {}, "rounds": [],
            "error": (case["params"] or {}).get("reason") or "环境不具备"}


# ---------------------------------------------------------------- 判定
OPS = {
    "ge": lambda a, b: a >= b, "le": lambda a, b: a <= b,
    "gt": lambda a, b: a > b, "lt": lambda a, b: a < b,
    "eq": lambda a, b: abs(a - b) < 1e-9, "ne": lambda a, b: abs(a - b) >= 1e-9,
}


def eval_checks(checks, metrics):
    rows = []
    fatal = (metrics or {}).get("error")
    for c in checks or []:
        key, op, want = c.get("k"), c.get("op"), c.get("v")
        got = metrics.get(key)
        row = {"k": key, "op": op, "want": want, "got": got,
               "layer": c.get("layer", "L2"), "msg": c.get("msg", ""),
               "assumed": bool(c.get("assumed"))}
        if fatal:
            # 执行阶段就失败了，指标压根没产生。
            # 记成「未执行」而不是「指标缺失」，否则会被误读成判据写错了。
            row["status"] = "NA"
            row["na_kind"] = "skipped"
            row["why"] = "未执行：%s" % fatal
        elif got is None:
            row["status"] = "NA" if c.get("skip_if_missing") else "FAIL"
            row["why"] = "指标缺失（本环境无法判定）" if c.get("skip_if_missing") else "指标缺失"
        else:
            try:
                row["status"] = "PASS" if OPS[op](float(got), float(want)) else "FAIL"
            except Exception:  # noqa: BLE001
                row["status"] = "FAIL"
                row["why"] = "比较失败"
        rows.append(row)
    return rows


def layers_involved(checks, metrics):
    """这条用例实际产生了判据的层。

    decide() 返回的 layers 恒有 L1–L4 四个键，没判据的层也是 PASS——那是默认值，
    不是结论。记录与报告只该显示真正判过的层，否则纯功能用例也挂着 L3/L4 通过，
    读的人会以为重复性与业务质量被验证过。
    """
    inv = {"L1"}
    for ck in checks or []:
        if ck.get("na_kind") == "skipped":
            continue
        inv.add(ck.get("layer") or "L2")
    if (metrics or {}).get("cv") is not None:
        inv.add("L3")
    return inv


def decide(case, result, checks, env_state, profile="prestudy"):
    """两层合成：judge 给判定口径，checks 给逐项证据，四层用于定位失败位置。

    判定口径（judge.kind）决定「通过」的含义：性能看 CV、隔离看真假、
    生命周期看通过率、长测看时长与负面事实。任一层失败不被其他层掩盖。
    """
    metrics = result.get("metrics") or {}
    rows = checks
    layers = {
        "L1": "PASS" if result.get("exec_ok") else "FAIL",
        "L2": "PASS", "L3": "PASS", "L4": "PASS",
    }
    limits, fails = [], []
    fails_by_layer = {}
    for r in rows:
        if r["status"] == "FAIL":
            layers[r["layer"]] = "FAIL"
            txt = "%s：%s（实测 %s，要求 %s %s）" % (
                r["k"], r["msg"] or "未达标", _fmt(r["got"]), r["op"], _fmt(r["want"]))
            fails.append(txt)
            fails_by_layer.setdefault(r["layer"], []).append(txt)
        elif r["status"] == "NA":
            if r.get("na_kind") != "skipped":
                limits.append("%s 本环境无法判定" % r["k"])
        elif r.get("assumed") and r["status"] == "PASS":
            limits.append("%s 使用假设阈值（尚无实测锚定）" % r["k"])

    cv = metrics.get("cv")
    if cv is not None and cv > float((judge_mod.resolve(case).get("cv_limit") or 5)):
        layers["L3"] = "FAIL"

    j = judge_mod.judge(case, metrics, rows, result.get("rounds"),
                        bool(result.get("exec_ok")), result.get("error"), profile)

    if result.get("manual"):
        verdict, reason = "NOT_RUN", "人工评审项，等待确认"
    elif result.get("skipped"):
        verdict, reason = "NOT_RUN", result.get("error") or "未执行"
    else:
        verdict, reason = j["verdict"], j["reason"]
        # 分层不掩盖：judge 只看主指标（性能阈值/通过率），执行、正确性、
        # 业务质量层的问题必须反映到结论上，否则 L3 亮红、总体仍报 PASS。
        # L1 执行 / L2 正确性 / L4 业务质量失败 = 真的没过；L3 只代表重复性
        # 不稳，按方案降 LIMITED（数值可用但须注明波动），不直接判死。
        if verdict == "PASS":
            hard = [L for L in ("L1", "L2", "L4") if layers.get(L) == "FAIL"]
            soft = [L for L in ("L3",) if layers.get(L) == "FAIL"]
            hard_txt = "；".join(sum((fails_by_layer.get(L) or [] for L in hard), []))[:300]
            soft_txt = "；".join((fails_by_layer.get("L3") or []))[:200]
            if hard:
                verdict = "FAIL"
                reason = "%s 层不达标：%s" % ("、".join(hard), hard_txt or "见逐项判据")
            elif soft:
                verdict = "LIMITED"
                reason = "主指标达标，但重复性未过判据（%s）" % (soft_txt or "CV 超限")
        # 环境降级分两类：硬件/外部条件（改不了）才降结论；
        # 纯软件缺失（镜像里没装 node/java/javac）走补装路径，交给用例自己的判据说话。
        hard_deg = result.get("degrade_hard")
        if hard_deg is None:
            hard_deg = result.get("degrade") or []
        soft_deg = result.get("degrade_soft") or []
        if verdict == "PASS" and env_state == "DEGRADED" and hard_deg:
            verdict = "LIMITED"
            reason = "环境降级：%s；数值仅在本环境成立" % "、".join(hard_deg)
        elif verdict == "PASS" and limits:
            verdict = "LIMITED"
            reason = "；".join(limits)
        if soft_deg:
            limits.append("软件环境缺口：%s（补装后可复测，不据此降级）" % "、".join(soft_deg))

    return {"verdict": verdict, "reason": reason, "layers": layers, "limits": limits,
            "judge": {"kind": j["kind"], "rule": j["rule"],
                      "cv": j.get("cv"), "median": j.get("median")},
            "checks_fail": fails}


def _last_line(text):
    """取 stderr 里最后一行有内容的文本，用于把真实原因带进判定理由。"""
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line and not line.startswith(EMIT_PREFIX):
            return line[:200]
    return ""


def _fmt(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return ("%.4g" % v) if abs(v) < 100000 else ("%.0f" % v)
    return str(v)
