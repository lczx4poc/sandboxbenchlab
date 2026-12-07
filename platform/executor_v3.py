#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""executor_v3.py — v3 用例的步骤执行器（支持断点续跑）。

v3 的用例模型是「环境准备 + 有序步骤」：run.env 是一次性准备脚本，
run.items 是逐步的 cmd / chk / human / halt。执行器只负责三件事——
按序跑、把每一步的证据落盘、把指标抓出来交给 judge_v3；判定不在这一层做。

五条硬规则：
1. human 步骤没人确认就停在原地返回 pending，不跳过、不默认通过、不算 FAIL。
2. halt 步骤失败即保护性停止，后续步骤不再执行，现场保留（步骤记 skipped）。
3. 需要 root 而非 root 时直接 blocked，不尝试降级执行——以非 root 跑出来的
   数字和以 root 跑出来的不是同一个东西，混在一起没有可比性。
4. 缺解析器不等于通过：没抓到指标就如实留空，让判定层显示“缺数据”。
5. 续跑不重跑已完成的步骤：进度落 `.progress.json`，续跑只从断点往后走。
   保护性停止（halted）的用例不参与续跑——那是要保现场、修完重开一轮的事。
"""
from __future__ import annotations

import json
import os
import time

import drivers

PENDING = "pending"
PROGRESS = ".progress.json"
REC = ".rec.json"


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _is_root():
    """非 POSIX 平台返回 None 表示“未知”，此时不阻塞——Windows 上做 dry-run
    校验时不该因为拿不到 euid 就整条判 BLOCKED。"""
    if not hasattr(os, "geteuid"):
        return None
    try:
        return os.geteuid() == 0
    except Exception:  # noqa: BLE001
        return None


def _step_dir(evdir, no):
    return os.path.join(evdir, "s%s" % no)


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _emit_metrics(out):
    """收脚本自报的指标行：一行一个 JSON，前缀同 v2（drivers.EMIT_PREFIX）。

    v3 的多数步骤是「跑命令、留日志」，真正的数在日志里。解析契约（parsers_v3）
    只覆盖能结构化核对的那几项，其余量由脚本自己报出来——不靠事后猜正则。
    只收数值与布尔：指标表里混进字符串，排序、方向、图表会一起错。
    """
    got = {}
    for line in (out or "").splitlines():
        line = line.strip()
        if not line.startswith(drivers.EMIT_PREFIX):
            continue
        try:
            d = json.loads(line[len(drivers.EMIT_PREFIX):])
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        for k, v in d.items():
            if isinstance(v, bool):
                got[k] = v
            elif isinstance(v, (int, float)):
                got[k] = v
            elif isinstance(v, dict) and "value" in v:
                # {"value": 12.3, "unit": "ms"} 这种写法也认，单位随指标留档
                val = v.get("value")
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    got[k] = val
    return got


def _save(path, obj):
    """进度写失败不该把执行带崩：丢了进度最多是下次续跑从头再问，
    而抛异常会让一整轮 Run 变成 aborted。"""
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001
        pass


def read_progress(evdir):
    """给引擎/页面用：读某条用例的断点状态（不存在返回 None）。"""
    return _load(os.path.join(evdir, PROGRESS))


def run_case(case, ctx):
    """执行一条 v3 用例，返回判定层要的 rec。

    ctx:
        evdir       证据目录（必填）
        log         callable(level, msg)，level ∈ step/env/note
        stop        callable() -> bool，外部中止
        confirm     {步骤号: True/False}，人工确认；False 表示人判定不通过
        human_gate  {门禁 id: True/False}，判据层面的人工确认，原样透传
        resume      True 时读 .progress.json 从断点继续（默认 False = 从头跑）
        dry_run     True 时只记录命令不执行
        env_timeout 环境准备超时秒（默认 600）
        step_timeout 单步超时秒（默认 900）
        force_root  True 时跳过 root 检查（测试用）
    """
    cid = case.get("id")
    evdir = ctx["evdir"]
    log = ctx.get("log") or (lambda *a: None)
    stop = ctx.get("stop")
    dry = bool(ctx.get("dry_run"))
    env_timeout = int(ctx.get("env_timeout") or 600)
    step_timeout = int(ctx.get("step_timeout") or 900)
    ppath = os.path.join(evdir, PROGRESS)
    rpath = os.path.join(evdir, REC)

    # 用例命令里写死的证据路径是 /opt/sandboxbenchlab/evidence/<CID>——那是「真机上手工跑」
    # 的口径。平台跑时证据落在本次 Run 的目录里，这里只换 evidence 根，
    # 产物才进得了平台；/opt/sandboxbenchlab/bin、cases、fio 是安装的资产，不能动。
    _evroot = os.path.dirname(os.path.abspath(evdir)).replace("\\", "/")

    def _fix(cmd):
        return (cmd or "").replace("/opt/sandboxbenchlab/evidence", _evroot)

    run = case.get("run") or {}
    items = run.get("items") or []
    os.makedirs(evdir, exist_ok=True)

    # ---- 0. 断点：只有明确要求续跑、且上段不是保护性停止，才认这份进度
    prog = _load(ppath) if ctx.get("resume") else None
    if prog and (prog.get("case") != cid or prog.get("halted")
                 or prog.get("finished") and prog.get("pending") is None):
        prog = None
    if prog is None:
        prog = {"case": cid, "started_at": _now(), "env": None, "steps": [],
                "confirm": {}, "all_ok": True, "pending": None,
                "finished": False, "halted": False, "resumed": 0}
    else:
        prog["resumed"] = int(prog.get("resumed") or 0) + 1
        prog["pending"] = None
        log("env", "从断点续跑（第 %s 步之后）：已执行 %d 步不再重复" % (
            max([int(s.get("no")) for s in prog.get("steps") or [] if str(s.get("no")).isdigit()] or [0]),
            len(prog.get("steps") or [])))

    confirm = dict(prog.get("confirm") or {})
    confirm.update(ctx.get("confirm") or {})
    prog["confirm"] = confirm

    rec = {
        "case": cid,
        "exec_ok": False,
        "metrics": {},
        "rounds": [],
        "verified": {},
        "human_confirmed": dict(ctx.get("human_gate") or {}),
        "steps": [],
        "evidence": evdir,
        "started_at": prog.get("started_at") or _now(),
        "resumed": prog["resumed"],
    }
    done_nos = set(str(s.get("no")) for s in (prog.get("steps") or []))
    all_ok = bool(prog.get("all_ok", True))
    # 失败步骤要逐条记下来。只把 all_ok 置 False 而不给 error，判定层看到
    # 「exec_ok=False 且 error 为空」会当成「没执行」——一条命令语法错、
    # 退出码 2 的用例，对外就印成「未执行」，等于把失败藏了。
    bad_steps = []
    # 续跑时把上一段各步自报的指标带回来，不然只跑后半段就丢前半段的数
    emit_metrics = {}
    for s in (prog.get("steps") or []):
        emit_metrics.update(s.get("metrics") or {})

    # ---- 1. 依赖与权限（每次都要查：续跑时身份可能已经换了）
    dep = (run.get("depends") or "").strip()
    if dep:
        rec["depends"] = dep
    if not ctx.get("force_root"):
        need_root = "root" in (run.get("privilege") or "")
        is_root = _is_root()
        if need_root and is_root is False:
            rec["blocked"] = "本项需要 root，当前身份非 root"
            return rec

    # ---- 2. 环境准备（上段已完成就跳过，不重复装包、不重复建镜像）
    env_script = _fix((run.get("env") or "").strip())
    if prog.get("env"):
        rec["env"] = prog["env"]
        log("env", "环境准备已在上一段完成，跳过")
    elif env_script:
        edir = os.path.join(evdir, "env")
        if dry:
            os.makedirs(edir, exist_ok=True)
            with open(os.path.join(edir, "cmd.txt"), "w", encoding="utf-8") as f:
                f.write(env_script + "\n\n[dry-run] 未执行\n")
            rec["env"] = {"rc": 0, "dry_run": True, "seconds": 0.0}
            log("env", "[dry-run] 环境准备未执行，仅记录命令")
        else:
            log("env", "环境准备开始")
            rc, out, err, timed_out, stopped, secs = drivers._exec(
                ["bash", "-lc", env_script], edir, env_timeout,
                on_line=lambda name, line: log("env", line), stop=stop)
            rec["env"] = {"rc": rc, "seconds": secs,
                          "timed_out": timed_out, "stopped": stopped}
            if stopped:
                rec["error"] = "环境准备阶段被主动停止"
                return rec
            if timed_out:
                rec["error"] = "环境准备超时（%ds）" % env_timeout
                return rec
            if rc != 0:
                # 准备失败不继续跑：少装一个工具，后面每条命令都会失败，
                # 跑出来的是一堆“命令不存在”，不是被测机的能力数据。
                rec["error"] = "环境准备失败（rc=%s），见 env/stderr" % rc
                return rec
        prog["env"] = rec["env"]
        _save(ppath, prog)

    if not items:
        rec["error"] = "用例没有定义执行步骤"
        return rec

    # ---- 3. 逐步执行
    last_idx = -1
    for idx, it in enumerate(items):
        no = str(it.get("no") or (idx + 1))
        act = (it.get("act") or "").strip()
        cmd = _fix(it.get("cmd") or "")
        chk = (it.get("chk") or "").strip()

        if no in done_nos:
            last_idx = idx
            continue

        if stop and stop():
            rec["steps"] = _merge_pending(prog, None)
            rec["error"] = "第 %s 步前被主动停止" % no
            return rec

        row = {"no": no, "act": act, "chk": chk, "rc": None, "seconds": 0.0}

        # 人工步骤：没人给结论就停在这里（进度落盘，续跑从这里接上）
        if it.get("human"):
            verdict = confirm.get(no)
            if verdict is None:
                prog["pending"] = {"no": no, "act": act, "chk": chk}
                prog["all_ok"] = all_ok
                _save(ppath, prog)
                rec["steps"] = _merge_pending(prog, row)
                rec["pending_human"] = {"no": no, "act": act, "chk": chk,
                                        "reason": "该步需人工判断，确认后才继续"}
                log("step", "第 %s 步等待人工确认：%s" % (no, act))
                return rec
            if verdict is False:
                rec["steps"] = _merge_pending(prog, dict(row, rejected=True))
                rec["error"] = "第 %s 步人工判定不通过：%s" % (no, act)
                prog["finished"] = True
                prog["all_ok"] = False
                _save(ppath, prog)
                return rec
            prog["confirm"][no] = True

        sdir = _step_dir(evdir, no)
        if dry:
            os.makedirs(sdir, exist_ok=True)
            with open(os.path.join(sdir, "cmd.txt"), "w", encoding="utf-8") as f:
                f.write("%s\n\n[dry-run] 未执行\n" % cmd)
            row.update(rc=0, dry_run=True)
            prog["steps"].append(row)
            last_idx = idx
            prog["all_ok"] = all_ok
            _save(ppath, prog)
            log("step", "[dry-run] 第 %s 步：%s" % (no, act))
            continue

        log("step", "第 %s 步：%s" % (no, act))
        rc, out, err, timed_out, stopped, secs = drivers._exec(
            ["bash", "-lc", cmd], sdir, step_timeout,
            on_line=lambda name, line: log("step", line), stop=stop)
        row.update(rc=rc, seconds=round(secs, 2),
                   timed_out=timed_out, stopped=stopped)
        got = _emit_metrics(out)
        if got:
            emit_metrics.update(got)
            row["metrics"] = got
        prog["steps"].append(row)
        last_idx = idx
        prog["all_ok"] = all_ok
        _save(ppath, prog)

        if stopped:
            rec["steps"] = _merge_pending(prog, None)
            rec["error"] = "第 %s 步被主动停止" % no
            return rec
        if timed_out:
            all_ok = False
            row["error"] = "超时（%ds）" % step_timeout
            bad_steps.append("第 %s 步超时" % no)
            if it.get("halt"):
                rec["halted"] = True
                rec["halt_reason"] = "第 %s 步超时，按保护性停止处理" % no
                break
            continue
        if rc != 0:
            all_ok = False
            tail = ((err.decode("utf-8", "replace") if isinstance(err, (bytes, bytearray))
                     else (err or "")).strip().splitlines())
            bad_steps.append("第 %s 步 rc=%s%s" % (
                no, rc, ("（" + tail[-1][:120] + "）") if tail else ""))
            if it.get("halt"):
                # 保护性停止：不是“性能不达标”，是停在这里保现场。
                rec["halted"] = True
                rec["halt_reason"] = ("第 %s 步失败（rc=%s），按保护性停止处理，"
                                      "后续步骤未执行" % (no, rc))
                log("step", rec["halt_reason"])
                break

    rec["steps"] = _merge_pending(prog, None)
    # 被 halt 打断后剩下的步骤要标 skipped，否则报告里会像是“没跑到”而不是“没执行”
    if rec.get("halted"):
        for it in items[last_idx + 1:]:
            rec["steps"].append({"no": str(it.get("no")), "act": it.get("act") or "",
                                 "rc": None, "skipped": "保护性停止，未执行"})

    rec["exec_ok"] = bool(all_ok) and not rec.get("halted")
    # 失败要给判定层一个能读的原因；halted 有单独的 halt_reason，不重复盖
    if bad_steps and not rec.get("halted") and not rec.get("error"):
        rec["error"] = "%d 个步骤执行失败：%s" % (len(bad_steps),
                                              "；".join(bad_steps[:4]))
    rec["finished_at"] = _now()

    prog["finished"] = True
    prog["halted"] = bool(rec.get("halted"))
    prog["all_ok"] = bool(all_ok)
    _save(ppath, prog)

    # ---- 4. 指标提取（契约解析 + 脚本自报，两条来源合并）
    try:
        import parsers_v3
        got = parsers_v3.extract(case, evdir, rec["steps"]) or {}
        # 契约值优先：它是从产物算出来的，口径写在 evidence_contract 里；
        # 脚本自报只补契约没覆盖的键。合成一个 dict，不让后者悄悄盖掉前者。
        merged = dict(emit_metrics)
        merged.update(got.get("metrics") or {})
        got = dict(got)
        got["metrics"] = merged
        rec.update(got)
        if not (rec.get("metrics") or rec.get("rounds")):
            rec["parse_note"] = ("本项无量化指标可提：既没有解析契约，脚本也未报 "
                                 "##METRICS## 行；门禁类判据按无数据处理")
    except ImportError:
        rec["parse_note"] = "parsers_v3 未部署"
    except Exception as exc:  # noqa: BLE001
        # 解析失败不能把执行判成失败：命令确实跑完了，是提取环节的问题。
        rec["parse_note"] = "指标提取异常：%s" % exc

    # ---- 5. script 门禁核验
    # 只在「跑完了、没被保护性停止」时才核：halt 之后证据本就是残缺的，
    # 拿残缺证据去核会得出「六项 boolean 缺快照」这类结论——那不是设备不行，
    # 是我们主动停的。此时留 pending 更诚实。
    if rec.get("halted"):
        rec["verify_note"] = "触发保护性停止，证据不完整，未做核验"
    elif not rec.get("exec_ok"):
        rec["verify_note"] = "执行未全部成功，未做核验"
    elif dry:
        # 演练模式只记命令不执行，证据目录里若残留上一次的产物，核验会把它
        # 当成本次结果判成通过。所以演练一律不核验。
        rec["verify_note"] = "演练模式只记录命令，不做核验"
    else:
        try:
            import verifiers_v3
            import baseline_v3
            root = ctx.get("baseline_root")
            base = baseline_v3.load(root, cid) if root else {}
            vr = verifiers_v3.run_all(case, evdir, base)
            rec["verified"].update(vr.get("verified") or {})
            rec["verify_detail"] = vr.get("verify_detail") or {}
            if vr.get("verify_note"):
                rec["verify_note"] = "；".join(vr["verify_note"])
            log("note", verifiers_v3.summary(vr))
        except ImportError:
            rec["verify_note"] = "verifiers_v3 未部署，script 类门禁将显示为待核验"
        except Exception as exc:  # noqa: BLE001
            rec["verify_note"] = "核验异常：%s" % exc

    # 执行结果快照：门禁级人工确认发生在用例结束之后，届时不能再跑一遍命令，
    # 只能拿这份记录重新判一次。步骤明细不进快照（体积大且已有 sNN/ 目录）。
    _save(rpath, {k: rec.get(k) for k in (
        "case", "exec_ok", "metrics", "rounds", "verified", "human_confirmed",
        "error", "halted", "halt_reason", "blocked", "na", "parse_note",
        "verify_note", "verify_detail", "depends", "started_at", "finished_at",
        "resumed")})
    return rec


def _merge_pending(prog, row):
    """已完成的步骤按原样带回；pending/rejected 行只用于本次展示，不写进进度，
    否则下一次续跑会把它当成「已跑过」而悄悄跳过一个人工判断点。"""
    out = [dict(x) for x in (prog.get("steps") or [])]
    if row:
        out.append(dict(row))
    return out


def load_rec(evdir):
    """读回上一次执行的结果快照（门禁确认后重判用）。"""
    return _load(os.path.join(evdir, REC))
