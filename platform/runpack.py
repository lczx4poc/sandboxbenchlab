#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""runpack.py — 把一轮 Run 收成机器可读的 00-run.json，并反向读回来。

为什么要有这个文件：横向对比要跨机器、跨平台版本做。附件包里如果只有 HTML 和
原始证据，对比功能就得去解析 HTML——那是拿版式当接口，记录改一次版式对比就哑了。
所以在附件包里放一份结构化摘要，对比只认它。

老附件包没有这个文件，也不该逼用户重新导出：退回去读包内每个用例目录下的
metrics.json（同样是结构化文件），只有设备与档位信息才从记录封面取。
两条路径产出的都是同一个 schema，对比层不区分来源。

schema 版本写死为 SCHEMA。读到不认识的版本直接报错、不猜——
宁可让人重新导出，也不要拿错位的字段算出一个假差异。
"""
from __future__ import annotations

import json
import os
import re
import zipfile

SCHEMA = "sandboxbenchlab-run-compare/2"
# v1 只带一个指标，v2 带全部量化指标。老包不逼人重新导出，
# 读到 v1 时按「只有一个指标」处理，图表退化成单系列。
ACCEPT_SCHEMA = (SCHEMA, "sandboxbenchlab-run-compare/1")

VERDICTS = ("PASS", "LIMITED", "FAIL", "BLOCKED", "NOT_RUN", "NA")


# ------------------------------------------------------------------ 组装

def _version():
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _env_brief(env):
    """只留对比会用到的环境字段。全量 env 有几十项，进包是噪声。"""
    env = env or {}
    cg = env.get("cgroup") or {}
    rt = env.get("runtime") or {}
    return {
        "arch": env.get("arch"),
        "os": env.get("os"),
        "kernel": env.get("kernel"),
        "hostname": env.get("hostname"),
        "vendor": env.get("vendor"),
        "product": env.get("product"),
        "cpu_model": env.get("cpu_model"),
        "cpus": env.get("cpus"),
        "cpus_physical": env.get("cpus_physical"),
        "cpus_logical": env.get("cpus_logical"),
        "cpus_smt": env.get("cpus_smt"),
        "mem_total_gib": env.get("mem_total_gib"),
        "swap_total_gib": env.get("swap_total_gib"),
        "numa_nodes": env.get("numa_nodes"),
        "runtime": {"name": rt.get("name"), "version": rt.get("version")} if rt else {},
        "image": env.get("image"),
        "cgroup_v2": cg.get("v2"),
        "kvm": env.get("kvm"),
        "netem": env.get("netem"),
        "env_class": env.get("env_class"),
        "sim": env.get("sim"),
    }


def _seed_metrics(run_dir, cid):
    """单例的 checks 与参数只在 metrics.json 里，DB 只存了纯指标。"""
    p = os.path.join(run_dir, "20-run", cid, "metrics.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _tier_of(run_dir, env, strict=None):
    """档位以运行时落盘的 00-pre/tier.json 为准，取不到再从 env 兜底。"""
    p = os.path.join(run_dir, "00-pre", "tier.json")
    try:
        with open(p, encoding="utf-8") as f:
            t = json.load(f) or {}
        return {"id": t.get("tier"), "name": t.get("name"),
                "strict": strict if strict is not None else (t.get("tier") == "full"),
                "scale": t.get("scale") or {}, "binding": t.get("binding") or {}}
    except (OSError, ValueError):
        spec = ((env or {}).get("device") or {}).get("spec") or {}
        return {"id": spec.get("tier"), "name": spec.get("tier_name"),
                "strict": strict if strict is not None else bool(spec.get("strict")),
                "scale": spec.get("scale") or {},
                "binding": spec.get("binding") or {}}


def is_v3_id(cid):
    """v3 编号是两位组码 + 两位序号（CPU-RUNTIME-01 / REL-SOAK-01），v2 是 SB-C03 这种带连字符的。"""
    return bool(re.match(r"^[A-Z]{2}\d{2}$", (cid or "").strip()))


def _numeric(m):
    """只留数值型指标。字符串参数（requested="2,4"、sbx_mem="8g"）进对比表是噪声，
    布尔值也不是量，留着只会让「指标明细」越看越糊。"""
    out = {}
    for k, v in (m or {}).items():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        out[k] = v
    return out


def _norm_case(case, seed, seconds=None):
    m = (seed.get("metrics") or case.get("metrics") or {}) or {}
    metric = None
    if m:
        name = m.get("metric") or ""
        val = m.get("value")
        if val is None:
            val = m.get("median")
        if val is None:
            for k in ("retention_pct", "p50", "mean"):
                if m.get(k) is not None:
                    val = m.get(k)
                    break
        unit_v3 = ""
        if not name and is_v3_id(case.get("case_id")):
            import metrics_v3
            prim = metrics_v3.primary_of(case.get("case_id"), m) or {}
            name = prim.get("name") or ""
            unit_v3 = prim.get("unit") or ""
            if val is None:
                val = prim.get("value")
        metric = {"name": name,
                  "unit": m.get("unit") or unit_v3,
                  "value": val,
                  "median": m.get("median"),
                  "retention_pct": m.get("retention_pct"),
                  "cv_pct": m.get("cv_pct"),
                  "p95": m.get("p95"),
                  "p99": m.get("p99"),
                  "samples": m.get("samples") or m.get("n") or m.get("rounds")}
    # v2 的 checks 是驱动生成的扁平列表；v3 的逐条判据在 verdict.checks 里
    # （带 id / mode / detail），两者键名一致，可以直接并成一种形态。
    checks = []
    for ck in (seed.get("checks") or ((seed.get("verdict") or {}).get("checks") or [])):
        checks.append({"id": ck.get("id") or ck.get("k"), "k": ck.get("k"),
                       "op": ck.get("op"), "want": ck.get("want"),
                       "got": ck.get("got"), "status": ck.get("status"),
                       "layer": ck.get("layer"), "mode": ck.get("mode")})
    return {
        "id": case["case_id"],
        "name": case.get("name") or "",
        "group": case.get("group") or "",
        "verdict": case.get("verdict") or "NOT_RUN",
        "reason": case.get("reason") or "",
        "readiness": case.get("readiness") or "",
        "seconds": seconds if seconds is not None else case.get("seconds"),
        "metric": metric,
        # v2：全部数值型指标。对比报告要「具体」，就得把 G01 的裸机/沙箱两侧、
        # C09 的各密度档、G02 的吞吐阶梯都带上，而不是只挑一个代表值。
        "metrics": _numeric(m),
        "checks": checks,
    }


def export(engine, rid, run_dir):
    """一轮 Run → 对比用的结构化摘要。"""
    run = engine.get_run(rid)
    if not run:
        raise RuntimeError("run not found: %s" % rid)
    env = run.get("env") or {}
    gate = run.get("gate") or {}
    gs = gate.get("summary") or {}
    cases = []
    for c in (run.get("cases") or []):
        if not c.get("verdict"):
            continue
        cases.append(_norm_case(c, _seed_metrics(run_dir, c["case_id"])))

    counts = {}
    for c in cases:
        counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1

    dev = env.get("device") or {}
    settings = getattr(engine, "settings", {}) or {}
    # 新 run 的开跑快照里已有 dut.label（主机名（描述）），老 run 没有，
    # 按原口径回退——老包重导出不会突然换名字。
    dut = env.get("dut") or {}
    cat = getattr(engine, "catalog", {}) or {}
    return {
        "schema": SCHEMA,
        # 对比页靠它选指标口径：v2 与 v3 的指标键没有同义项，混用会互相冒充
        "case_set": ("v3" if str(cat.get("schema") or "").startswith(
            "sandboxbenchlab.case-catalog/v3") else "v2"),
        "platform_version": _version(),
        "run_id": rid,
        "plan_id": run.get("plan_id"),
        "profile": run.get("profile"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "device": {"name": dut.get("label") or settings.get("dut_name")
                           or dev.get("name") or env.get("hostname"),
                   "host": dut.get("host") or env.get("hostname"),
                   "desc": dut.get("desc") or "",
                   "kind": dev.get("kind"), "kind_label": dev.get("kind_label"),
                   "id": dev.get("id")},
        "env": _env_brief(env),
        "tier": _tier_of(run_dir, env, gs.get("strict")),
        "gate": {"pass": gs.get("pass"), "warn": gs.get("warn"),
                 "fail": gs.get("fail"), "na": gs.get("na"),
                 "items": [{"code": i.get("code"), "name": i.get("name") or i.get("title"),
                            "status": i.get("status"), "got": i.get("got"),
                            "note": i.get("note") or i.get("why")}
                           for i in (gate.get("items") or [])]},
        "counts": counts,
        "total": len(cases),
        "cases": cases,
    }


def dumps(pack):
    return json.dumps(pack, ensure_ascii=False, indent=1)


# ------------------------------------------------------------------ 读回

def _check_schema(pack, where):
    ver = pack.get("schema")
    if ver not in ACCEPT_SCHEMA:
        raise RuntimeError("%s 的结构化数据版本是 %r，本平台只认 %s；"
                           "请在新版平台上重新导出附件包"
                           % (where, ver, " / ".join(ACCEPT_SCHEMA)))
    # v1 没有 metrics 字典，但它的 metric 里其实还留着 median/p95/p99/retention_pct。
    # 能捡回来的都捡回来——旧包也能出图，只是少几根柱，而不是整张空表。
    for c in pack.get("cases") or []:
        if isinstance(c.get("metrics"), dict) and c["metrics"]:
            continue
        m = c.get("metric") or {}
        rec = {}
        for k in ("median", "p95", "p99", "retention_pct", "cv_pct"):
            v = m.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                rec[k] = v
        name = m.get("name") or ""
        v = m.get("value")
        if name and isinstance(v, (int, float)) and not isinstance(v, bool):
            rec.setdefault(name, v)
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            rec.setdefault("median", v)
        c["metrics"] = rec
    return pack


def read_zip(path, label=None):
    """附件包 → 摘要。优先 00-run.json，老包回退到包内 metrics.json。"""
    label = label or os.path.basename(path)
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        jn = [n for n in names if n.endswith("00-run.json")]
        if jn:
            pack = _check_schema(json.loads(zf.read(jn[0]).decode("utf-8")), label)
            # 包里存的是摘要本身，来源信息在导出时不该写死；读的时候补上，
            # 对比页才能区分「本平台 Run」与「别的机器导出的包」
            pack["source"] = {"kind": "package", "label": label, "legacy": False}
            return pack
        return _check_schema(_from_old_pack(zf, label), label)


def _from_old_pack(zf, label):
    """老附件包：没有 00-run.json 时，从每例 metrics.json 重建。

    这条路径不解析记录表格——表格是给人看的，改动自由；metrics.json 是机器写的，
    字段含义稳定。设备和档位只出现在封面文字里，用正则取那几行。
    """
    pack = {"schema": SCHEMA, "platform_version": "", "run_id": "",
            "plan_id": "", "profile": "", "started_at": "", "finished_at": "",
            "device": {}, "env": {}, "tier": {}, "gate": {},
            "counts": {}, "total": 0, "cases": [],
            "source": {"kind": "package", "label": label, "legacy": True}}

    html = ""
    for n in zf.namelist():
        if n.endswith("00-测试记录.html"):
            html = zf.read(n).decode("utf-8", "replace")
            break
    if html:
        pack.update(_cover_from_html(html))

    pat = re.compile(r"^([A-Za-z]{2,4}-[A-Z]\d{2})_(.+?)/metrics\.json$")
    for n in sorted(zf.namelist()):
        m = pat.match(n)
        if not m:
            continue
        cid, folder_name = m.group(1), m.group(2)
        try:
            seed = json.loads(zf.read(n).decode("utf-8"))
        except ValueError:
            continue
        mm = seed.get("metrics") or {}
        pack["cases"].append({
            "id": cid, "name": folder_name.replace("_", " "),
            "group": cid.split("-")[-1][:1],
            "verdict": seed.get("verdict") or "NOT_RUN",
            "reason": "",
            "readiness": seed.get("readiness") or "",
            "seconds": None,
            "metric": {"name": mm.get("metric") or "",
                       "unit": mm.get("unit") or "",
                       "value": mm.get("value") if mm.get("value") is not None else mm.get("median"),
                       "median": mm.get("median"),
                       "retention_pct": mm.get("retention_pct"),
                       "cv_pct": mm.get("cv_pct"),
                       "p95": mm.get("p95"), "p99": mm.get("p99"),
                       "samples": mm.get("samples") or mm.get("n")},
            "metrics": _numeric(mm),
            "checks": [{"k": c.get("k"), "op": c.get("op"), "want": c.get("want"),
                        "got": c.get("got"), "status": c.get("status"),
                        "layer": c.get("layer")} for c in (seed.get("checks") or [])],
        })
        if seed.get("tier_name") and not (pack["tier"] or {}).get("name"):
            pack["tier"] = {"id": seed.get("tier"), "name": seed.get("tier_name"),
                            "scale": {}, "binding": {}}
    counts = {}
    for c in pack["cases"]:
        counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1
    pack["counts"] = counts
    pack["total"] = len(pack["cases"])
    if not pack["cases"]:
        raise RuntimeError("%s 里没有找到任何用例的 metrics.json，无法对比" % label)
    return pack


_META_RE = {
    "run_id": r"记录编号\s*<b>([^<]+)</b>",
    "device": r"被测设备\s*<b>([^<]+)</b>",
    "tier": r"测试档位\s*<b>([^<]+)</b>",
    "span": r"开始\s*<b>([^<]*)</b>\s*·\s*结束\s*<b>([^<]*)</b>",
    "spec": r"设备规格\s*<b>([^<]+)</b>",
}


def _cover_from_html(html):
    head = html[:20000]
    out = {"device": {}, "env": {}, "tier": {}}
    m = re.search(_META_RE["run_id"], head)
    if m:
        out["run_id"] = m.group(1).strip()
    m = re.search(_META_RE["device"], head)
    if m:
        out["device"] = {"name": m.group(1).strip()}
    m = re.search(_META_RE["tier"], head)
    if m:
        out["tier"] = {"name": m.group(1).strip()}
    m = re.search(_META_RE["span"], head)
    if m:
        out["started_at"], out["finished_at"] = m.group(1).strip(), m.group(2).strip()
    m = re.search(_META_RE["spec"], head)
    if m:
        spec = m.group(1)
        out["env"]["spec_text"] = spec
        cm = re.search(r"(\d+)\s*物理核", spec)
        if cm:
            out["env"]["cpus_physical"] = int(cm.group(1))
        cm = re.search(r"(\d+)\s*逻辑核", spec)
        if cm:
            out["env"]["cpus_logical"] = int(cm.group(1))
        mm = re.search(r"内存\s*([\d.]+)\s*GiB", spec)
        if mm:
            out["env"]["mem_total_gib"] = float(mm.group(1))
    om = re.search(r"架构\s*/\s*系统</th>\s*<td[^>]*>([^<]+)</td>", head)
    if not om:
        om = re.search(r"<h1>测试记录</h1>.*?系统\s*<b>([^<]+)</b>", head, re.S)
    return out


def read_dir(path):
    """证据目录（本平台已跑完、还没打包的那种）。"""
    jp = os.path.join(path, "90-report", "00-run.json")
    if os.path.exists(jp):
        with open(jp, encoding="utf-8") as f:
            return _check_schema(json.load(f), path)
    raise RuntimeError("%s 下没有 90-report/00-run.json" % path)
