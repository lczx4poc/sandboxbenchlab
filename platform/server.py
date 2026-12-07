#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""server.py — 零依赖 HTTP 服务：REST + SSE + 静态资源 + 证据下载。

只用标准库，理由很实际：目标测试机大概率没有外网、没有 pip 源，
装不上框架的项目等于不能交付。
"""
from __future__ import annotations

import argparse, json, mimetypes, os, re, shutil, socket, sys, tempfile, threading, time, urllib.parse, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import engine as engine_mod  # noqa: E402
import evidence as evidence_mod  # noqa: E402
import casedoc as casedoc_mod  # noqa: E402
import device_profile as device_mod  # noqa: E402
import drivers as drivers_mod  # noqa: E402
import probe as probe_mod  # noqa: E402
import planner_v3  # noqa: E402
import tier_fit  # noqa: E402
import os_fit  # noqa: E402
import tier as tier_mod  # noqa: E402

ROOT = os.path.dirname(HERE)
WEB = os.path.join(ROOT, "web")
# v3.0 起唯一用例源是 36 项（catalog/cases_v3.json）。
# v2 的 50 条（SB-A01~SB-G03）已归档至 archive/legacy/，平台不再加载。
CATALOG_PATH = os.path.join(ROOT, "catalog", "cases_v3.json")

# 「长时段」在页面上的分界：≥24 小时才算要占掉一整天（REL-SOAK-01 24h、DB-OLTP-01 30h、HPC-LINPACK-01 30h）。
# 6 小时那条线是「需留窗口」的提示线，不是排除线，两者不要混用。
_LONG_WINDOW_HOURS = 24.0


def platform_version():
    """版本号只有 VERSION 一个来源：首页、健康检查、附件包都读它。"""
    try:
        with open(os.path.join(ROOT, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""

ENV_CACHE = {"env": None, "ts": 0}
ENV_LOCK = threading.Lock()


def load_catalog():
    with open(CATALOG_PATH, encoding="utf-8") as f:
        return json.load(f)


def _zip_schema(path):
    """读包内 00-run.json 的 schema 版本。"""
    try:
        with zipfile.ZipFile(path) as zf:
            for n in zf.namelist():
                if n.endswith("00-run.json"):
                    return (json.loads(zf.read(n).decode("utf-8")) or {}).get("schema") or ""
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _zip_current(path):
    """包里的结构化摘要是不是当前版本。

    只看「有没有 00-run.json」不够：v1 的包每例只带一个指标，对比出不了图，
    复用旧文件就等于把「数据不全」固化下来。版本落后就重做。
    """
    try:
        import runpack as runpack_mod
        return _zip_schema(path) == runpack_mod.SCHEMA
    except Exception:  # noqa: BLE001
        return False


COMPARE_DIR = None


def compare_dir():
    global COMPARE_DIR
    if COMPARE_DIR is None:
        COMPARE_DIR = os.path.join(ROOT, "data", "compares")
    os.makedirs(COMPARE_DIR, exist_ok=True)
    return COMPARE_DIR


# 联网探测出来的能力。这类结果受当时网络状况影响，一次超时不该被锁 10 分钟。
# 实测遇到 git ls-remote 偶发 8 秒内不回，CPU-BUILD-01 就被记成 BLOCKED，
# 而且这个假结论跟着整份 env 缓存 600 秒，十条用例一起等。
NET_CAPS = ("net_src",)


def current_env(engine, force=False):
    with ENV_LOCK:
        stale = (force or ENV_CACHE["env"] is None
                 or time.time() - ENV_CACHE["ts"] > 600)
        if not stale:
            # 缓存里的联网能力若是 False，按过期处理重探一次：这类 False
            # 更可能是「那一次超时」而不是「这台机器永远连不上」。
            caps = (ENV_CACHE["env"] or {}).get("capabilities") or {}
            if any(caps.get(k) is False for k in NET_CAPS):
                stale = True
        if stale:
            ENV_CACHE["env"] = probe_mod.collect(engine.settings)
            ENV_CACHE["ts"] = time.time()
        return ENV_CACHE["env"]


def tiers_payload(engine):
    """档位配置页要的全部信息：三档定义、当前选择、本机适配、可调字段说明。"""
    env = current_env(engine)
    derived = device_mod.derive(env, (engine.get_device() or {}).get("overrides"))
    cur = engine.settings.get("tier_id") or "verify"
    items = []
    for tid in tier_mod.TIER_ORDER:
        it = tier_mod.summary(derived, tid, engine.settings.get("tier_custom") or {})
        it["selected"] = (tid == cur)
        items.append(it)
    return {
        "current": cur,
        "custom": engine.settings.get("tier_custom") or {},
        "items": items,
        "fields": [{"k": k, "label": v[0], "min": v[1], "max": v[2],
                    "unit": v[3], "why": v[4]}
                   for k, v in tier_mod.SCALE_FIELDS.items()],
        "device": {"cpus": derived.get("cpus"),
                   "cpus_physical": derived.get("cpus_physical"),
                   "cpus_smt": derived.get("cpus_smt"),
                   "mem_gib": derived.get("mem_gib"),
                   "best_disk_gib": derived.get("best_disk_gib"),
                   "kind": derived.get("kind"), "arch": derived.get("arch")},
    }


def _env_ctx(engine, env):
    """当前档位 + 本机设备的有效规格与合并视图。

    返回 (env_with_device, derived, spec, view)。env 上补了 device 段，
    这样 drivers.resolve_params 的档位占位符（{{POOL_N}} 等）才有值。
    列表、详情、预览、实跑都走这一处，避免「页面上显示一套、实跑用另一套」。
    """
    derived = device_mod.derive(env, (engine.get_device() or {}).get("overrides"))
    spec = tier_mod.effective(engine.settings.get("tier_id") or "verify", derived,
                              engine.settings.get("tier_custom") or {})
    view = tier_mod.device_view(derived, spec)
    e = dict(env)
    e["device"] = {"derived": view, "spec": spec, "tier": spec["tier"],
                   "tier_name": spec["tier_name"], "strict": spec["strict"]}
    return e, derived, spec, view


ARG_LABEL = {
    "SB-B01": ("轮次", ""),
    "SB-B12": ("大对象", " GiB"),
    "SB-E06": ("确认条数", ""),
    "SB-D01": ("长测", " 秒"),
    "SB-D02": ("长测", " 秒"),
    "SB-B08": ("密度", " 档"),
    "SB-C09": ("密度", " 档"),
}


def _adapt_brief(base, tuned):
    """把「这条用例在本档被改成了什么」压成一句给表格看的话。

    用中文语义标签而不是内部键名：表格里出现 density/max_density 这种词，
    读的人还得回头查这是什么东西。
    """
    bits = []
    bp = base.get("params") or {}
    tp = tuned.get("params") or {}
    cid = base.get("id") or ""
    if bp.get("arg") != tp.get("arg") and tp.get("arg") is not None:
        lab, unit = ARG_LABEL.get(cid, ("参数", ""))
        old = str(bp.get("arg"))
        if old.startswith("{{"):
            bits.append("%s →%s%s" % (lab, tp.get("arg"), unit))
        else:
            bits.append("%s %s→%s%s" % (lab, old, tp.get("arg"), unit))
    if base.get("default_repeats") != tuned.get("default_repeats"):
        bits.append("重复 %s→%s 轮" % (base.get("default_repeats"), tuned.get("default_repeats")))
    for key, lab in (("max_density", "密度上限"), ("root_avail_gib", "盘余量"),
                     ("mem_recipe_gib", "配方")):
        bv = next((c.get("v") for c in (bp.get("checks") or []) if c.get("k") == key), None)
        tv = next((c.get("v") for c in (tp.get("checks") or []) if c.get("k") == key), None)
        if bv is not None and tv is not None and bv != tv:
            bits.append("%s %s→%s" % (lab, bv, tv))
    return "；".join(bits)


def catalog_with_state(engine, env):
    cat = load_catalog()
    caps = env.get("capabilities") or {}
    _e, derived, spec, view = _env_ctx(engine, env)
    out = []
    for c in cat["cases"]:
        state, reasons, missing = probe_mod.readiness(c, caps, env.get("assets"))
        # 展示的就是「本档实跑会用到的参数」，不是 catalog 里的原始值。
        tuned = device_mod.tune_case(tier_mod.scale_case(c, spec), view)
        item = dict(tuned)
        item["readiness"] = state
        if c.get("driver") == "steps":
            # v3 的 readiness 由 catalog 的 requires 决定（fio、nvme、net_peer…），
            # 缺能力时必须把「缺什么」写在第一句——只说「须确认 4 项」，
            # 人会去翻确认清单，而真正卡住的是这台机器没装 fio 之类。
            nc = len(c.get("confirm") or [])
            mx = c.get("matrix") or {}
            # 只有「本来有清单、还没确认」的项才提示导入；没有清单的项（如 SYS-HW-AUDIT-01）
            # 说这句会让人去找一份不存在的清单。
            pend = bool(mx.get("items")) and not mx.get("confirmed")
            bits = []
            _why = probe_mod.shelve_why(c)
            if _why:
                bits.append("搁置：" + _why)
                item["shelved"] = True
            elif state == "BLOCKED" and missing:
                bits.append("本机缺：" + probe_mod.reason_text(caps, missing, env.get("assets")))
            bits.append("开测前须确认 %d 项" % nc)
            if pend:
                bits.append("配置清单待导入")
            try:
                import baseline_v3
                ev_root = getattr(engine, "ev_root", None)
                if ev_root and baseline_v3.REQUIRED.get(c["id"]):
                    text = baseline_v3.summary(ev_root, c["id"])
                    if "缺" in text:
                        bits.append(text)
            except Exception:  # noqa: BLE001
                pass
            item["reason"] = "，".join(bits)
        else:
            item["reason"] = probe_mod.reason_text(caps, reasons, env.get("assets"))
        item["blocked_by"] = missing
        item["long"] = bool((c.get("params") or {}).get("long"))
        # v3 的时长写在 run.duration（REL-SOAK-01 24/72 小时、DB-OLTP-01 约 30 小时），不在 params 里。
        # 两个口径分开：long_hint 是「需留窗口」（≥6 小时，与开跑预览同一个数），
        # long 是「真的要占掉一整天」（≥24 小时），推荐计划只排除后者——
        # 把 6 小时的门槛拿来排除，36 项里 26 项都会被踢出去，推荐就失去意义了。
        _h = planner_v3.duration_hours((c.get("run") or {}).get("duration"))
        item["long_hint"] = bool(item["long"] or (_h is not None and _h >= planner_v3._LONG_HOURS))
        if not item["long"] and _h is not None and _h >= _LONG_WINDOW_HOURS:
            item["long"] = True
        item["duration"] = str((c.get("run") or {}).get("duration") or "")
        item["opt_in"] = bool((c.get("params") or {}).get("opt_in"))
        item["universal"] = bool(c.get("universal"))
        item["universal_note"] = c.get("universal_note") or ""
        # v3 的规模写在命令里，适配说明来自 catalog 的 tier_fit 声明；
        # v2 走 params 对比。两套别混着算，v3 没有 params，对比出来永远是空的。
        item["adapt"] = tier_fit.brief(c, spec) or _adapt_brief(c, tuned)
        item["base_params"] = c.get("params") or {}
        out.append(item)
    counts = {"READY": 0, "DEGRADED": 0, "BLOCKED": 0}
    for c in out:
        counts[c["readiness"]] = counts.get(c["readiness"], 0) + 1
    return {"schema": cat["schema"], "count": len(out), "groups": cat["groups"],
            "counts": counts,
            "universal_count": len([c for c in out if c["universal"]]),
            "universal_ready": len([c for c in out if c["universal"] and c["readiness"] != "BLOCKED"]),
            "tier": {"id": spec["tier"], "name": spec["tier_name"],
                     "strict": spec["strict"],
                     "fit": tier_mod.fitness(derived, spec["tier"]),
                     "scale": spec["scale"], "binding": spec["binding"]},
            "cases": out}


def case_detail(engine, case_id):
    """单条用例的「具体做了什么」：说明 + 实际命令 + 判据 + 脚本源码 + 最近实测。"""
    cat = load_catalog()
    case = None
    for c in cat["cases"]:
        if c["id"] == case_id:
            case = c
            break
    if not case:
        return None
    env, derived, spec, view = _env_ctx(engine, current_env(engine))
    caps = env.get("capabilities") or {}
    state, reasons, missing = probe_mod.readiness(case, caps, env.get("assets"))
    # 详情页展示的必须是「本档实跑会用的命令与判据」
    tuned = device_mod.tune_case(tier_mod.scale_case(case, spec), view)
    # 再按本机发行版改写环境准备：页面上要看到的是这台机器能跑的写法，
    # 而不是方案原文的 apt-get。改的是 tuned（本档口径）而不是 case，
    # 这样「验证档不装包」这类档位决定不会被适配层覆盖掉。
    tuned, env_notes = os_fit.apply(tuned, env)
    env_fit_note = (case.get("env_fit") or {})
    env_prep = {
        "raw": (case.get("run") or {}).get("env") or "",
        "adapted": (tuned.get("run") or {}).get("env") or "",
        "notes": env_notes,
        "family": env.get("os_family") or "unknown",
        "family_text": os_fit.family_text(env),
        "packages": env_fit_note.get("note") or "",
        "env_note": env_fit_note.get("env_note") or "",
    }
    params = drivers_mod.resolve_params(tuned, env, {})
    doc = casedoc_mod.describe(tuned)
    p = tuned.get("params") or {}
    driver = case.get("driver")

    # ---- 实际执行命令
    command = baseline = None
    if driver == "shell":
        script = params.get("script")
        argv = ["bash", os.path.join(drivers_mod.SCRIPTS, script or ""),
                str(params.get("mode") or "main")]
        if params.get("arg") not in (None, ""):
            argv.append(str(params.get("arg")))
        command = " ".join(argv)
        timeout = int(p.get("timeout") or (86400 if p.get("long") else 900))
    elif driver == "bench":
        command = params.get("cmd")
        baseline = params.get("baseline_cmd")
        timeout = int(p.get("timeout") or 900)
    else:
        timeout = None

    envvars = {
        "IMAGE": env.get("image") or "",
        "CPUS": str(max(1, int(env.get("cpus_logical") or env.get("cpus") or 1))),
        "CPUS_PHYSICAL": str(max(1, int(env.get("cpus_physical") or env.get("cpus") or 1))),
        "MEM_GIB": str(int(env.get("mem_total_gib") or 1)),
        "FIO_DIR": (env.get("settings") or {}).get("fio_dir") or "/var/tmp/sandboxbenchlab-fio",
        "DURATION": str(int(params.get("arg") or 300)) if str(params.get("arg", "")).isdigit() else "300",
        "CASE_DIR": "evidence/<run>/20-run/%s" % case["id"],
        "EVIDENCE_DIR": "evidence/<run>",
        "PROFILE": "prestudy",
        "LANG": "C",
    }

    checks = []
    if driver == "steps":
        # v3 的判据在 case["judge"]["checks"]，不在 params 里；此前这里只读 params，
        # 详情页的判据表对 v3 恒为空，显示成「补齐环境前不产生判据」——其实是没读到。
        # 同样取 tuned：验证档把 crc_smoke_pass 从 10 缩到 3，
        # 读 case 会显示「≥10」，和档位适配列自相矛盾。
        for c in ((tuned.get("judge") or {}).get("checks") or []):
            checks.append({
                "k": c.get("k"), "op": c.get("op"),
                "op_text": casedoc_mod.OP_TEXT.get(c.get("op"), c.get("op")),
                "want": c.get("v"), "layer": c.get("layer") or "-",
                "layer_text": c.get("layer") or "",
                "msg": c.get("msg", ""), "assumed": False,
                "skip_if_missing": False,
                "mode": c.get("mode") or "auto",
            })
    for c in (params.get("checks") or []):
        checks.append({
            "k": c.get("k"), "op": c.get("op"),
            "op_text": casedoc_mod.OP_TEXT.get(c.get("op"), c.get("op")),
            "want": c.get("v"), "layer": c.get("layer", "L2"),
            "layer_text": casedoc_mod.LAYER_TEXT.get(c.get("layer", "L2"), ""),
            "msg": c.get("msg", ""), "assumed": bool(c.get("assumed")),
            "skip_if_missing": bool(c.get("skip_if_missing")),
        })

    scripts = []
    for name in [doc.get("script"), "_lib.sh" if doc.get("script") else None]:
        if not name or name in [s["name"] for s in scripts]:
            continue
        path = os.path.join(drivers_mod.SCRIPTS, name)
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            scripts.append({"name": name, "purpose": casedoc_mod.SCRIPT_DOC.get(name, ""),
                            "lines": len(f.read().splitlines())})
        with open(path, encoding="utf-8") as f:
            scripts[-1]["content"] = f.read()

    rounds = int(p.get("rounds") or tuned.get("default_repeats")
                 or (tuned.get("repeat") or {}).get("n") or 1)
    # v3 用例没有 layer/stage（改用 class 描述类别），也不能由 v2 引擎执行。
    layer = case.get("layer") or case.get("class") or "-"
    ready = {"state": state, "reason": probe_mod.reason_text(caps, reasons, env.get("assets")),
             "blocked_by": missing,
             # 缺的具体路径：页面上「本机缺 SBX-TRAJ-01 回放器」这句话，用户还得自己去
             # 猜是哪个文件。asset_paths 把要补的路径直接列出来，照着补就行。
             "asset_paths": probe_mod.missing_paths(caps, missing, env.get("assets")),
             "caps": dict((k, bool(caps.get(k))) for k in
                          (case.get("requires") or []) + (case.get("degrade") or []))}
    if driver == "steps":
        nc = len(case.get("confirm") or [])
        why = probe_mod.shelve_why(case)
        bits = []
        if why:
            bits.append("搁置：" + why)
        elif state == "BLOCKED" and missing:
            bits.append("本机缺：" + probe_mod.reason_text(caps, missing, env.get("assets")))
        bits.append("开测前须确认 %d 项" % nc)
        ready["reason"] = "，".join(bits)
    return {
        "id": case["id"], "name": case["name"], "group": case["group"],
        "priority": case.get("priority") or "-", "layer": layer, "stage": case.get("stage"),
        "note": case.get("note") or case.get("goal") or "", "tools": case.get("tools") or [],
        "source": case.get("source") or "",
        "universal": bool(case.get("universal")),
        "universal_note": case.get("universal_note") or "",
        "compat": case.get("compat"), "compat_label": case.get("compat_label"),
        "compat_note": case.get("compat_note"),
        "tier": {"id": spec["tier"], "name": spec["tier_name"],
                 "strict": spec["strict"],
                 "scale": spec["scale"], "binding": spec["binding"],
                 "adapt": tier_fit.brief(case, spec) or _adapt_brief(case, tuned)},
        "driver": driver, "driver_text": {
            "shell": "单次执行脚本，一次测量",
            "bench": "重复多轮取中位，带离散度判定",
            "manual": "人工评审，不执行命令",
            "steps": "环境准备 + 有序步骤，逐步采集（v3 模型）",
            "placeholder": "环境不具备，只登记缺口",
        }.get(driver, driver),
        "readiness": ready,
        "doc": doc,
        "env_prep": env_prep,
        # v3 的逐步操作：详情页靠它把「这条到底要做什么、哪几步要人动手」摊开。
        # 取 tuned 而不是 case：档位适配列写着「预写 1GiB、单次 20 秒」，
        # 详情却给 128GiB / 300 秒，开跑时人会以为平台没按档位缩。
        "steps": [{"no": str(it.get("no") or i + 1), "act": it.get("act") or "",
                   "cmd": it.get("cmd") or "", "chk": it.get("chk") or "",
                   "human": bool(it.get("human")), "halt": bool(it.get("halt"))}
                  for i, it in enumerate((tuned.get("run") or {}).get("items") or [])],
        "exec": {"command": command, "baseline_command": baseline, "timeout_s": timeout,
                 "rounds": rounds, "long": bool(p.get("long")), "opt_in": bool(p.get("opt_in")),
                 "env": envvars, "scripts": scripts},
        "judge": {"checks": checks, "rules": casedoc_mod.EXTRA_RULES,
                  "kind": doc["judge"]["kind"], "label": doc["judge"]["label"],
                  "rule": doc["judge"]["rule"], "order": doc["judge"].get("order"),
                  "required_acceptance_s": doc["judge"].get("required_acceptance_s"),
                  "required_prestudy_s": doc["judge"].get("required_prestudy_s")},
        "evidence_layout": (["r1/cmd.txt", "r1/stdout", "r1/stderr", "r1/metrics 汇总"]
                            if driver == "bench" else
                            ["cmd.txt", "stdout", "stderr"] if driver == "shell" else
                            ["s<NN>/cmd.txt", "s<NN>/stdout", "s<NN>/stderr", "matrix/", "health.log"]
                            if driver == "steps" else []),
        "last": engine.last_result(case_id),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "sandboxbenchlab/0.2"
    engine = None

    # ---------------------------------------------------------- 基础
    def log_message(self, fmt, *args):
        if self.path.startswith("/api/runs") and "events" in self.path:
            return
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:  # noqa: BLE001
            pass

    def _json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    # ---------------------------------------------------------- GET
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/" or path == "/index.html":
                return self._static("index.html")
            if path == "/favicon.ico":
                # 浏览器每次都会要它。返回空图标比让它 404 好：日志里那行 404
                # 会让人以为服务有毛病，实际与功能无关。
                return self._send(200, b"", "image/x-icon")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/health":
                return self._send(200, {"ok": True, "service": "sandboxbenchlab",
                                        "name": "sandboxbenchlab 测试平台",
                                        "version": platform_version()})
            if path == "/api/catalog":
                env = current_env(self.engine)
                return self._send(200, catalog_with_state(self.engine, env))
            m = re.match(r"^/api/cases/export\.(docx|xlsx)$", path)
            if m:
                return self._cases_export(m.group(1), qs)
            m = re.match(r"^/api/cases/([A-Za-z0-9_-]+)$", path)
            if m:
                d = case_detail(self.engine, m.group(1))
                if not d:
                    return self._send(404, {"error": "case not found"})
                return self._send(200, d)
            if path == "/api/env":
                env = current_env(self.engine, force=qs.get("force", ["0"])[0] == "1")
                return self._send(200, env)
            if path == "/api/plans":
                return self._send(200, self.engine.list_plans())
            m = re.match(r"^/api/runs/([^/]+)/retry$", path)
            if m:
                res = self.engine.retry_ids(m.group(1))
                if res is None:
                    return self._send(404, {"error": "run not found"})
                return self._send(200, res)
            m = re.match(r"^/api/runs/([^/]+)/pending$", path)
            if m:
                run = self.engine.get_run(m.group(1))
                if not run:
                    return self._send(404, {"error": "run not found"})
                return self._send(200, {"id": run["id"], "state": run["state"],
                                        "pending": run.get("pending")})
            if path == "/api/runs":
                return self._send(200, self.engine.list_runs())
            if path == "/api/ledger":
                return self._send(200, self.engine.ledger())
            if path == "/api/settings":
                return self._send(200, self.engine.settings)
            if path == "/api/tiers":
                return self._send(200, tiers_payload(self.engine))
            if path == "/api/devices":
                return self._send(200, self.engine.list_devices())
            m = re.match(r"^/api/devices/([^/]+)$", path)
            if m:
                dev = self.engine.get_device(m.group(1))
                if not dev:
                    return self._send(404, {"error": "device not found"})
                return self._send(200, self.engine.device_detail(dev["id"]))
            m = re.match(r"^/api/runs/([^/]+)/events$", path)
            if m:
                return self._sse(m.group(1))
            m = re.match(r"^/api/runs/([^/]+)/report$", path)
            if m:
                return self._report(m.group(1))
            m = re.match(r"^/api/runs/([^/]+)/record$", path)
            if m:
                return self._record(m.group(1))
            m = re.match(r"^/api/runs/([^/]+)/record-package$", path)
            if m:
                return self._record_package(m.group(1))
            m = re.match(r"^/api/runs/([^/]+)/record\.docx$", path)
            if m:
                return self._record_docx(m.group(1))
            m = re.match(r"^/api/runs/([^/]+)/record\.pdf$", path)
            if m:
                return self._record_pdf(m.group(1))
            if path == "/api/compares":
                return self._send(200, self._compare_list())
            m = re.match(r"^/api/compare/([A-Za-z0-9-]+)/report$", path)
            if m:
                return self._compare_report(m.group(1))
            m = re.match(r"^/api/compare/([A-Za-z0-9-]+)$", path)
            if m:
                return self._compare_get(m.group(1))
            m = re.match(r"^/api/runs/([^/]+)/evidence$", path)
            if m:
                return self._evidence(m.group(1))
            m = re.match(r"^/api/runs/([^/]+)/package$", path)
            if m:
                return self._package(m.group(1))
            m = re.match(r"^/api/runs/([^/]+)$", path)
            if m:
                run = self.engine.get_run(m.group(1))
                if not run:
                    return self._send(404, {"error": "run not found"})
                return self._send(200, run)
            if path == "/api/file":
                return self._file(qs)
            return self._send(404, {"error": "not found"})
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            return self._send(500, {"error": str(exc)})

    # ---------------------------------------------------------- POST
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._json_body()
        try:
            if path == "/api/plans":
                plan = self.engine.create_plan(body.get("name"), body.get("case_ids") or [],
                                               body.get("overrides") or {},
                                               env=current_env(self.engine))
                return self._send(200, plan)
            if path == "/api/plans/preview":
                ids = body.get("case_ids") or []
                if not ids:
                    return self._send(400, {"error": "没有选用例"})
                pv = self.engine.plan_preview(ids, env=current_env(self.engine))
                if not pv["cases"]:
                    # 一个都对不上就别给「0 步命令、可以开跑」的假预览——
                    # 那会让人以为这轮没什么要做的。
                    return self._send(400, {"error": "所选用例不在当前用例库中（%s）" % "、".join(ids[:5])})
                if body.get("with_text"):
                    import planner_v3
                    pv["text"] = planner_v3.text(pv)
                return self._send(200, pv)
            m = re.match(r"^/api/runs/([^/]+)/resume$", path)
            if m:
                run = self.engine.resume_run(m.group(1), body.get("confirm") or {},
                                             body.get("note") or "")
                return self._send(200, run)
            if path == "/api/runs":
                run = self.engine.create_run(body.get("plan_id"), body.get("profile"),
                                             bool(body.get("opt_in")))
                return self._send(200, run)
            if path == "/api/settings":
                return self._send(200, self.engine.save_settings(body))
            if path == "/api/compare/upload":
                return self._compare_upload(body)
            if path == "/api/compare":
                return self._compare_build(body)
            if path == "/api/devices":
                # 带上 probe=true 表示「探测本机并建档/刷新」；否则只更新名称与类型
                if body.get("probe"):
                    return self._send(200, self.engine.probe_device(
                        dev_id=body.get("id"), name=body.get("name"), kind=body.get("kind")))
                dev = self.engine.get_device(body.get("id"))
                if not dev:
                    return self._send(400, {"error": "尚无设备档案，请先探测本机"})
                return self._send(200, self.engine.update_device(dev["id"], body))
            m = re.match(r"^/api/devices/([^/]+)/probe$", path)
            if m:
                return self._send(200, self.engine.probe_device(dev_id=m.group(1),
                                                                name=body.get("name"),
                                                                kind=body.get("kind")))
            m = re.match(r"^/api/devices/([^/]+)$", path)
            if m:
                return self._send(200, self.engine.update_device(m.group(1), body))
            if path == "/api/probe":
                env = current_env(self.engine, force=True)
                return self._send(200, catalog_with_state(self.engine, env))
            m = re.match(r"^/api/runs/([^/]+)/stop$", path)
            if m:
                ok = self.engine.stop(m.group(1))
                return self._send(200, {"stopped": ok})
            return self._send(404, {"error": "not found"})
        except KeyError as exc:
            return self._send(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            return self._send(500, {"error": str(exc)})

    # ---------------------------------------------------------- 静态
    def _static(self, rel):
        rel = rel.replace("..", "")
        full = os.path.join(WEB, rel)
        if not os.path.exists(full) or os.path.isdir(full):
            return self._send(404, "not found", "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            data = f.read()
        return self._send(200, data, ctype)

    # ---------------------------------------------------------- SSE
    def _sse(self, rid):
        run = self.engine.get_run(rid, brief=True)
        if not run:
            return self._send(404, {"error": "run not found"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        q = self.engine.subscribe(rid)
        try:
            for ev in self.engine.replay(rid):
                self._sse_write(ev)
            last = time.time()
            while True:
                try:
                    ev = q.get(timeout=15)
                except Exception:  # noqa: BLE001
                    if time.time() - last > 120:
                        break
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                if ev.get("type") == "eof":
                    self._sse_write({"type": "end", "payload": {}})
                    break
                self._sse_write(ev)
                last = time.time()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.engine.unsubscribe(rid, q)

    def _sse_write(self, ev):
        payload = json.dumps(ev, ensure_ascii=False)
        self.wfile.write(("data: %s\n\n" % payload).encode("utf-8"))
        self.wfile.flush()

    # ---------------------------------------------------------- 报告/证据
    def _paused_guard(self, rid):
        """等待人工确认期间不出报告与记录。

        页面上的按钮已经禁用，但直接拼 URL 仍然能到这儿。暂停时生成的记录
        会把「还没确认的项」印成最终结果，一旦被转发出去就收不回来了。
        """
        run = self.engine.get_run(rid, brief=True)
        if run and run.get("state") == "paused":
            return self._send(409, {"error": "本轮在等待人工确认，结束后才能生成报告与记录"})
        return None

    def _report(self, rid):
        blocked = self._paused_guard(rid)
        if blocked is not None:
            return blocked
        run = self.engine.get_run(rid, brief=True)
        if not run or not run.get("dir"):
            return self._send(404, {"error": "run has no evidence dir"})
        path = os.path.join(run["dir"], "90-report", "report.html")
        if not os.path.exists(path):
            # 引擎收尾时没落盘（生成失败、或本轮被中止）就在这里现做一份。
            # 直接 404 会让人以为报告功能坏了，其实数据都在。
            try:
                if getattr(self.engine, "is_v3", False):
                    import report_v3 as mod
                else:
                    import report as mod
                html = mod.build(self.engine, rid, run["dir"])
            except Exception as exc:  # noqa: BLE001
                return self._send(500, {"error": "报告生成失败：%s" % exc})
            try:
                if os.access(os.path.dirname(path), os.W_OK):
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(html)
            except OSError:
                pass
            return self._send(200, html, "text/html; charset=utf-8")
        with open(path, "rb") as f:
            return self._send(200, f.read(), "text/html; charset=utf-8")

    def _record(self, rid):
        """测试记录（按用例逐条展开过程）。未生成时现场做一份，不写只读证据目录。"""
        blocked = self._paused_guard(rid)
        if blocked is not None:
            return blocked
        run = self.engine.get_run(rid, brief=True)
        if not run or not run.get("dir"):
            return self._send(404, {"error": "run has no evidence dir"})
        path = os.path.join(run["dir"], "90-report", "record.html")
        if os.path.exists(path):
            with open(path, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        try:
            import record as record_mod
            html = record_mod.build(self.engine, rid, run["dir"])
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": "测试记录生成失败：%s" % exc})
        # 目录可写就顺手落盘（引擎收尾时已写过，这里只补「被清理过」的情况），
        # 写不进去不影响返回——证据目录冻结是正常状态，不该为此报错。
        try:
            if os.access(os.path.dirname(path), os.W_OK):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(html)
        except OSError:
            pass
        return self._send(200, html, "text/html; charset=utf-8")

    def _record_package(self, rid):
        blocked = self._paused_guard(rid)
        if blocked is not None:
            return blocked
        """附件包：报告 + 记录 + 结构化摘要，加每例一个文件夹（原始证据 + 脚本副本）。

        证据目录在收尾时会被冻结成只读，所以按需生成的包写到 data/packages/。
        """
        run = self.engine.get_run(rid, brief=True)
        if not run or not run.get("dir"):
            return self._send(404, {"error": "no evidence"})
        path = os.path.join(run["dir"], "90-report", "附件包.zip")
        cached = os.path.join(ROOT, "data", "packages", "%s-测试记录附件包.zip" % rid)
        # 旧包里没有报告与 00-run.json。包内容升级后不能继续复用旧文件，
        # 否则用户下载到的还是「只有记录和证据」的老包，对比也读不出结构化数据。
        # 重做过的包留在 data/packages/ 复用——证据目录只读，塞不回去。
        if os.path.exists(path) and _zip_current(path):
            pass
        elif os.path.exists(cached) and _zip_current(cached):
            path = cached
        else:
            out_dir = os.path.join(ROOT, "data", "packages")
            os.makedirs(out_dir, exist_ok=True)
            path = os.path.join(out_dir, "%s-测试记录附件包.zip" % rid)
            try:
                import record as record_mod
                rec_html = None
                hp = os.path.join(run["dir"], "90-report", "record.html")
                if os.path.exists(hp):
                    with open(hp, encoding="utf-8") as f:
                        rec_html = f.read()
                if not rec_html:
                    # 缺记录就现做一份，保证「包 = 记录 + 证据」始终成立
                    rec_html = record_mod.build(self.engine, rid, run["dir"])
                rep_html = None
                rp = os.path.join(run["dir"], "90-report", "report.html")
                if os.path.exists(rp):
                    with open(rp, encoding="utf-8") as f:
                        rep_html = f.read()
                record_mod.attachments(self.engine, rid, run["dir"], path,
                                       record_html=rec_html, report_html=rep_html)
            except Exception as exc:  # noqa: BLE001
                return self._send(500, {"error": "附件包生成失败：%s" % exc})
        with open(path, "rb") as f:
            data = f.read()
        # 中文文件名用 RFC 5987 编码，同时给 ASCII 兜底
        fname = "%s-测试记录附件包.zip" % rid
        disp = "attachment; filename=\"%s-atta.zip\"; filename*=UTF-8''%s" % (
            rid, urllib.parse.quote(fname))
        return self._send(200, data, "application/zip",
                          {"Content-Disposition": disp})

    def _record_docx(self, rid):
        blocked = self._paused_guard(rid)
        if blocked is not None:
            return blocked
        """测试记录（Word 版）：与 record.html 同一份内容，现场生成。

        证据目录收尾后会冻结成只读，所以写 data/packages/；每次请求都重生成，
        不复用旧文件——导出逻辑改了以后，旧 docx 会一直是老版式。
        """
        run = self.engine.get_run(rid, brief=True)
        if not run or not run.get("dir"):
            return self._send(404, {"error": "run has no evidence dir"})
        out_dir = os.path.join(ROOT, "data", "packages")
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, "%s-测试记录.docx" % rid)
        try:
            import wordrec
            wordrec.build(self.engine, rid, run["dir"], path)
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": "Word 导出失败：%s" % exc})
        with open(path, "rb") as f:
            data = f.read()
        fname = "%s-测试记录.docx" % rid
        disp = "attachment; filename=\"%s-record.docx\"; filename*=UTF-8''%s" % (
            rid, urllib.parse.quote(fname))
        return self._send(
            200, data,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            {"Content-Disposition": disp})

    def _record_pdf(self, rid):
        blocked = self._paused_guard(rid)
        if blocked is not None:
            return blocked
        """测试记录（PDF 版）：由同一份 .docx 无头转出，版式与 Word 版逐页一致。

        中间文件写在私有临时目录，转完再 os.replace 落到 data/packages/——
        多个窗口同时点「PDF 版」时不会互相踩，也不会有人下载到半个文件。
        """
        run = self.engine.get_run(rid, brief=True)
        if not run or not run.get("dir"):
            return self._send(404, {"error": "run has no evidence dir"})
        out_dir = os.path.join(ROOT, "data", "packages")
        os.makedirs(out_dir, exist_ok=True)
        pdf_path = os.path.join(out_dir, "%s-测试记录.pdf" % rid)

        work = tempfile.mkdtemp(prefix="sandboxbenchlab-pdf-")
        try:
            import wordrec
            docx_path = os.path.join(work, "%s-测试记录.docx" % rid)
            wordrec.build(self.engine, rid, run["dir"], docx_path)
            made = wordrec.to_pdf(docx_path, os.path.join(work, "%s-测试记录.pdf" % rid))
            shutil.move(made, pdf_path)
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": "PDF 导出失败：%s" % exc})
        finally:
            shutil.rmtree(work, ignore_errors=True)

        with open(pdf_path, "rb") as f:
            data = f.read()
        fname = "%s-测试记录.pdf" % rid
        disp = "attachment; filename=\"%s-record.pdf\"; filename*=UTF-8''%s" % (
            rid, urllib.parse.quote(fname))
        return self._send(200, data, "application/pdf",
                          {"Content-Disposition": disp})

    # ---------------------------------------------------------- 用例清单导出

    def _cases_export(self, fmt, qs):
        """用例库导成 Word / Excel：两种格式取同一份 caselist，措辞不分叉。

        ids 为空表示导出全部；给了就只导这些编号，顺序仍按用例库。
        文件写在私有临时目录里现生成，不落 data/packages——用例清单随手可重导，
        留在磁盘上只会变成一份没人知道是否过期的副本。
        """
        import caselist
        ids = [x.strip() for x in (qs.get("ids", [""])[0] or "").split(",") if x.strip()]
        try:
            env = current_env(self.engine)
            state = catalog_with_state(self.engine, env)
            # 用当前设备标识（hostname + 档案描述），不是 label_from_env——
            # 那个是「从 run 快照还原」的口径，会把历史默认名  当有效值。
            dev = self.engine.get_device()
            meta = {
                "platform": "sandboxbenchlab 测试平台",
                "version": platform_version(),
                "generated_at": time.strftime("%Y-%m-%d %H:%M"),
                "device": device_mod.dut_label(
                    env, dev or {}, getattr(self.engine, "settings", {}) or {})["label"] or "-",
                "tier": (state.get("tier") or {}).get("name") or "-",
            }
            doc = caselist.build(state["cases"], ids, meta)
            if not doc["total"]:
                return self._send(400, {"error": "没有匹配的用例"})
            work = tempfile.mkdtemp(prefix="sandboxbenchlab-cases-")
            try:
                if fmt == "xlsx":
                    import caselist_xlsx
                    path = os.path.join(work, "cases.xlsx")
                    caselist_xlsx.build(doc, path)
                    ctype = ("application/vnd.openxmlformats-officedocument."
                             "spreadsheetml.sheet")
                else:
                    import caselist_docx
                    path = os.path.join(work, "cases.docx")
                    caselist_docx.build(doc, path)
                    ctype = ("application/vnd.openxmlformats-officedocument."
                             "wordprocessingml.document")
                with open(path, "rb") as f:
                    blob = f.read()
            finally:
                shutil.rmtree(work, ignore_errors=True)
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": "导出失败：%s" % exc})

        fname = "测试用例-v%s-%d条.%s" % (meta["version"] or "-", doc["total"], fmt)
        disp = "attachment; filename=\"cases.%s\"; filename*=UTF-8''%s" % (
            fmt, urllib.parse.quote(fname))
        return self._send(200, blob, ctype, {"Content-Disposition": disp})

    # ---------------------------------------------------------- 对比

    def _pack_meta(self, pack, label=""):
        """对比页只先要摘要，不要 50 条用例的明细。"""
        tier = pack.get("tier") or {}
        return {"label": label or (pack.get("device") or {}).get("name") or "",
                "run_id": pack.get("run_id") or "",
                "device": (pack.get("device") or {}).get("name") or "",
                "started_at": pack.get("started_at") or "",
                "finished_at": pack.get("finished_at") or "",
                "tier": tier.get("name") or "",
                "counts": pack.get("counts") or {},
                "total": pack.get("total") or 0,
                "legacy": bool((pack.get("source") or {}).get("legacy")),
                "os": (pack.get("env") or {}).get("os") or ""}

    def _compare_upload(self, body):
        """接收一个附件包（base64），解析成摘要暂存。

        没有走 multipart：这个服务刻意只用标准库，multipart 解析器要自己写，
        而浏览器侧读成 base64 只是一行 FileReader。1.2 MB 的包编码后 1.6 MB，
        内网直传没有压力。
        """
        import base64
        import uuid
        name = (body.get("name") or "附件包.zip").strip()
        raw_b64 = body.get("data") or ""
        if not raw_b64:
            return self._send(400, {"error": "没有收到文件内容"})
        try:
            raw = base64.b64decode(raw_b64, validate=False)
        except Exception:  # noqa: BLE001
            return self._send(400, {"error": "文件内容不是合法的 base64"})
        if len(raw) > 200 * 1024 * 1024:
            return self._send(400, {"error": "附件包超过 200MB，请先精简后再传"})

        d = os.path.join(compare_dir(), "import")
        os.makedirs(d, exist_ok=True)
        token = uuid.uuid4().hex[:12]
        p = os.path.join(d, token + ".zip")
        with open(p, "wb") as f:
            f.write(raw)
        try:
            import runpack
            pack = runpack.read_zip(p, name)
        except Exception as exc:  # noqa: BLE001
            try:
                os.remove(p)
            except OSError:
                pass
            return self._send(400, {"error": "解析失败：%s" % exc})
        meta = self._pack_meta(pack, name)
        meta["token"] = token
        meta["name"] = name
        return self._send(200, meta)

    def _compare_build(self, body):
        """生成一次对比：读各来源 → 计算 → 落盘 json/html。"""
        items = body.get("items") or []
        if len(items) < 2:
            return self._send(400, {"error": "至少选两份测试结果才能对比"})
        if len(items) > 8:
            return self._send(400, {"error": "一次最多对比 8 份，列宽再多就看不清了"})
        try:
            import compare as compare_mod
            import runpack
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": "对比模块加载失败：%s" % exc})

        packs, labels = [], []
        for it in items:
            kind = it.get("kind")
            label = (it.get("label") or "").strip()
            try:
                if kind == "run":
                    rid = it.get("id") or ""
                    run = self.engine.get_run(rid, brief=True)
                    if not run or not run.get("dir"):
                        return self._send(400, {"error": "Run %s 没有证据目录" % rid})
                    packs.append(runpack.export(self.engine, rid, run["dir"]))
                elif kind == "package":
                    token = it.get("token") or ""
                    if not re.match(r"^[a-f0-9]{6,32}$", token):
                        return self._send(400, {"error": "来源标识不合法"})
                    p = os.path.join(compare_dir(), "import", token + ".zip")
                    if not os.path.exists(p):
                        return self._send(400, {"error": "附件包已过期，请重新上传"})
                    packs.append(runpack.read_zip(p, it.get("name") or token))
                else:
                    return self._send(400, {"error": "不支持来源类型：%s" % kind})
            except Exception as exc:  # noqa: BLE001
                return self._send(400, {"error": "读取来源失败：%s" % exc})
            labels.append(label)

        data = compare_mod.compute(packs, labels)
        out = compare_mod.save(data, compare_dir())
        data["id"] = out["id"]
        return self._send(200, data)

    def _compare_get(self, cid):
        p = os.path.join(compare_dir(), "%s.json" % cid)
        if not os.path.exists(p):
            return self._send(404, {"error": "对比结果不存在"})
        with open(p, encoding="utf-8") as f:
            return self._send(200, f.read(), "application/json; charset=utf-8")

    def _compare_report(self, cid):
        p = os.path.join(compare_dir(), "%s.html" % cid)
        if not os.path.exists(p):
            return self._send(404, {"error": "对比报告不存在"})
        with open(p, "rb") as f:
            data = f.read()
        dl = "1" if (self.path.find("download=1") > 0) else ""
        extra = {}
        if dl:
            fname = "对比报告-%s.html" % cid
            extra["Content-Disposition"] = "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
                cid, urllib.parse.quote(fname))
        return self._send(200, data, "text/html; charset=utf-8", extra)

    def _compare_list(self):
        d = compare_dir()
        files = []
        for n in os.listdir(d):
            if n.endswith(".json"):
                p = os.path.join(d, n)
                files.append((os.path.getmtime(p), n[:-5]))
        files.sort(reverse=True)
        out = []
        for _mt, cid in files[:30]:
            try:
                with open(os.path.join(d, cid + ".json"), encoding="utf-8") as f:
                    data = json.load(f)
                out.append({"id": cid, "generated_at": data.get("generated_at"),
                            "summary": data.get("summary"),
                            "labels": [it.get("label") for it in (data.get("items") or [])]})
            except Exception:  # noqa: BLE001
                continue
        return out

    def _evidence(self, rid):
        run = self.engine.get_run(rid, brief=True)
        if not run or not run.get("dir"):
            return self._send(404, {"error": "no evidence"})
        store = evidence_mod.Store(run["dir"])
        idx = os.path.join(run["dir"], "index.json")
        items = store.tree()
        digest = None
        if os.path.exists(os.path.join(run["dir"], "index.sha256")):
            with open(os.path.join(run["dir"], "index.sha256"), encoding="utf-8") as f:
                digest = f.read().strip()
        return self._send(200, {"root": os.path.basename(run["dir"]), "indexed": os.path.exists(idx),
                                "index_sha256": digest, "count": len(items), "files": items})

    def _package(self, rid):
        run = self.engine.get_run(rid, brief=True)
        if not run or not run.get("dir"):
            return self._send(404, {"error": "no evidence"})
        out_dir = os.path.join(ROOT, "data", "packages")
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, "%s.zip" % rid)
        evidence_mod.zip_dir(run["dir"], out)
        with open(out, "rb") as f:
            data = f.read()
        return self._send(200, data, "application/zip",
                          {"Content-Disposition": 'attachment; filename="%s.zip"' % rid})

    def _file(self, qs):
        rid = (qs.get("id") or [""])[0]
        rel = (qs.get("path") or [""])[0]
        run = self.engine.get_run(rid, brief=True)
        if not run or not run.get("dir"):
            return self._send(404, {"error": "no evidence"})
        # 防目录穿越：realpath 之后必须仍在证据根之内（软链接也一并挡住）
        root = os.path.realpath(run["dir"])
        full = os.path.realpath(os.path.join(root, rel.lstrip("/")))
        if not (full == root or full.startswith(root + os.sep)):
            return self._send(403, {"error": "path outside evidence"})
        if not os.path.exists(full) or os.path.isdir(full):
            return self._send(404, {"error": "file not found"})
        ctype = mimetypes.guess_type(full)[0] or "text/plain; charset=utf-8"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            return self._send(200, f.read(), ctype)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="0.0.0.0")
    args = ap.parse_args()
    engine = engine_mod.Engine(ROOT, load_catalog())
    Handler.engine = engine
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    print("sandbox Test Platform on http://%s:%d  (root=%s)" % (args.host, args.port, ROOT))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
