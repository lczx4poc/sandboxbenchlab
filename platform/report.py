#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""report.py — 生成单文件 HTML 报告。

一条硬要求：任何「通过」的数字旁边都能看到原始证据路径与判定层；
任何「没条件测」都必须显示为 BLOCKED 而不是消失。
"""
from __future__ import annotations

import html, json, os, re, urllib.parse

import drivers

CSS = """
:root{--ink:#14181f;--ink2:#3d4653;--ink3:#6b7684;--line:#e2e6ec;--bg:#f6f7f9;
--brand:#126b4f;--warn:#a8620a;--danger:#b42318;--info:#1f4f8f}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.7 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:32px 28px 90px}
h1{font-size:26px;margin:0 0 6px;letter-spacing:-.3px}
h2{font-size:18px;margin:38px 0 10px}
h3{font-size:14px;margin:20px 0 8px;color:var(--ink2)}
.sub{color:var(--ink3);font-size:13px}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin:12px 0}
table{border-collapse:collapse;width:100%;font-size:12.5px;background:#fff;border:1px solid var(--line);border-radius:8px;overflow:hidden}
th{background:#f4f6f9;text-align:left;font-weight:600;font-size:11.5px;color:var(--ink2);padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:7px 10px;border-bottom:1px solid #eef1f5;vertical-align:top}
tr:last-child td{border-bottom:none}
.mono{font-family:Consolas,Menlo,monospace;font-size:11.5px}
.b{display:inline-block;padding:1px 7px;border-radius:4px;font-size:10.5px;font-weight:700;font-family:Consolas,monospace}
.PASS{background:#e8f4ef;color:#126b4f}.LIMITED{background:#fdf3e3;color:#a8620a}
.FAIL{background:#fdeceb;color:#b42318}.BLOCKED{background:#eef1f5;color:#6b7684}
.NOT_RUN{background:#eef1f5;color:#6b7684}.NA{background:#eef1f5;color:#6b7684}
.WARN{background:#fdf3e3;color:#a8620a}
.facts{display:grid;grid-template-columns:repeat(5,1fr);gap:1px;background:var(--line);border:1px solid var(--line);border-radius:8px;overflow:hidden;margin:16px 0}
.facts div{background:#fff;padding:10px 13px}
.facts .l{font-size:11px;color:var(--ink3)}
.facts .v{font-size:14px;font-weight:600}
.banner{border-left:3px solid var(--warn);background:#fdf3e3;border-radius:0 8px 8px 0;padding:11px 14px;font-size:12.5px;margin:14px 0}
.banner.info{border-color:var(--info);background:#eaf1fa}
.banner.danger{border-color:var(--danger);background:#fdeceb}
details{border:1px solid var(--line);border-radius:8px;background:#fff;margin:8px 0}
summary{cursor:pointer;padding:9px 13px;font-size:12.5px;font-weight:600;list-style:none;background:#f9fbfa}
summary::-webkit-details-marker{display:none}
details .bd{padding:4px 14px 12px}
ul{margin:6px 0;padding-left:20px}li{margin:3px 0}
.foot{margin-top:40px;color:var(--ink3);font-size:11.5px;border-top:1px solid var(--line);padding-top:14px}
.ev{margin-top:10px;border-top:1px dashed var(--line);padding-top:8px}
.evh{font-size:12px;font-weight:600;color:var(--ink2);margin-bottom:4px}
.evf{border:1px solid #eceff3;border-radius:6px;background:#fcfdfd;margin:4px 0}
.evf summary{padding:5px 10px;font-size:11.5px;font-weight:500;background:#f7f9fa}
.evf .bd{padding:0 8px 8px}
.evf pre{margin:0;background:#fff;border:1px solid #eef1f5;border-radius:4px;padding:8px 10px;
max-height:320px;overflow:auto;font:11px/1.55 Consolas,Menlo,monospace;white-space:pre-wrap;word-break:break-all}
.evlink{font-size:11px;font-weight:400;color:var(--info);text-decoration:none;margin-left:8px}
.evlink:hover{text-decoration:underline}
.evempty{color:var(--ink3);font-size:11.5px}
"""


def _e(x):
    return html.escape("" if x is None else str(x))


def _badge(v):
    return '<span class="b %s">%s</span>' % (_e(v or "-"), _e(v or "-"))


def _fmt(x):
    if x is None:
        return "-"
    if isinstance(x, float):
        # %.4g 会把 374748.2 写成 3.747e+05，看报告时很难读
        return ("%.6g" % x)
    return str(x)


def _cpu_desc(env):
    """核数口径说明。写清物理核与逻辑核，避免"16 核"到底指什么靠猜。

    旧报告只写一个数字，开了超线程的 8 核机器与真 16 核机器在纸上完全一样，
    而 CPU 类指标（C03/C04）的线程数正是按逻辑核取的，两者不可直接比。
    """
    phys = env.get("cpus_physical") or env.get("cpus")
    logi = env.get("cpus_logical") or env.get("cpus")
    smt = env.get("cpus_smt")
    quota = env.get("cpus_quota")
    txt = "物理核 %s" % _fmt(phys)
    if smt is None:
        txt += "；逻辑核 %s" % _fmt(logi)
    elif smt:
        txt += " · 逻辑核 %s（超线程已开启）" % _fmt(logi)
    else:
        txt += " · 逻辑核 %s（超线程关闭）" % _fmt(logi)
    if quota:
        txt += " · cgroup 限额 %s 核" % _fmt(quota)
    txt += "　｜　CPU 类用例按逻辑核设定线程数"
    return txt


def build(engine, rid, run_dir):
    run = engine.get_run(rid)
    env = run.get("env") or {}
    cases = run.get("cases") or []
    g = run.get("gate") or {"summary": {}, "items": []}
    counts = (run.get("summary") or {}).get("counts") or {}
    sim = env.get("sim")
    env_class = env.get("env_class") or "-"

    rows = []
    tune_total = 0
    for c in cases:
        cid = c["case_id"]
        det = _load_case_detail(run_dir, cid)
        checks = (det or {}).get("checks") or []
        tune_total += len((det or {}).get("tuning") or [])
        m = c.get("metrics") or {}
        layers = c.get("layers") or {}
        cc = (engine.cases.get(cid) or {})
        key = _key_metric(cid, m, cc)
        jd = (layers.get("judge") or {})
        carried = layers.get("carried") or {}
        # 兼容性：只标记不下结论，跨架构对比前必须先看一眼这条
        compat = cc.get("compat") or "both"
        compat_cell = ("<span class='b WARN'>%s</span>" % _e(cc.get("compat_label") or compat)
                       if compat != "both" else "<span class=sub>一致</span>")
        # 分段计时必须写在明面上，否则读报告的人会以为一口气跑满了时长
        carry_txt = ("<b>〔分段计时：继承 %s 的 %ss〕</b>" % (
            _e(carried.get("from_run")), _e(carried.get("elapsed_s")))) if carried else ""
        rows.append(
            "<tr><td class=mono>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s%s</td>"
            "<td class=mono>%s</td><td>%s</td></tr>" % (
                _e(cid), _e(c.get("name")), _e(c.get("readiness")), compat_cell,
                _e(JUDGE_SHORT.get(jd.get("kind"), jd.get("kind") or "—")),
                _badge(c.get("verdict")), carry_txt, _e(c.get("reason"))[:220],
                _e(key), _e(_layers(layers, checks, m))))

    detail_blocks = []
    for c in cases:
        cid = c["case_id"]
        det = _load_case_detail(run_dir, cid) or {}
        checks = det.get("checks") or []
        if not checks:
            continue
        cc = engine.cases.get(cid) or {}
        trs = "".join(
            "<tr><td>%s</td><td>%s</td><td class=mono>%s</td><td class=mono>%s %s</td><td>%s</td><td>%s</td></tr>" % (
                _metric_label(k.get("k"), cc), _e(k.get("layer")), _e(_fmt(k.get("got"))),
                _e(k.get("op")), _e(_fmt(k.get("want"))), _badge(k.get("status")),
                # PASS 行不该显示"不满足时会怎么说"，只给未执行/缺失的原因
                _e(k.get("why") or (k.get("msg") if k.get("status") != "PASS" else "") or ""))
            for k in checks)
        jd = ((det.get("verdict") or {}).get("judge") or {})
        judge_line = ""
        if jd.get("kind"):
            judge_line = "<p class=sub>判定口径：<b>%s</b> — %s</p>" % (
                _e(JUDGE_SHORT.get(jd.get("kind"), jd.get("kind"))), _e(jd.get("rule") or ""))
        tuning = det.get("tuning") or []
        tune_line = ""
        if tuning:
            tune_line = "<p class=sub>按设备配置修正 %d 处：%s</p>" % (
                len(tuning), "；".join("%s %s→%s" % (_e(t.get("key")), _e(t.get("from")),
                                                     _e(t.get("to"))) for t in tuning))
        detail_blocks.append(
            "<details><summary>%s · %s%s — %s</summary><div class=bd>%s%s"
            "<table><thead><tr><th>指标</th><th>层</th><th>实测</th><th>判据</th><th>结果</th><th>说明</th></tr></thead>"
            "<tbody>%s</tbody></table>%s%s%s"
            "</div></details>" % (
                _e(cid), _e(c.get("name")),
                ("　<font color=#7a828c>[%s]</font>" % _e(JUDGE_SHORT.get(jd.get("kind"), jd.get("kind")))) if jd.get("kind") else "",
                _badge(c.get("verdict")), judge_line, tune_line, trs,
                _metric_legend(cc, checks), _method_line(c.get("metrics")),
                _evidence_block(run_dir, rid, cid)))

    gate_trs = "".join(
        "<tr><td class=mono>%s</td><td>%s</td><td>%s</td><td class=mono>%s</td><td>%s</td></tr>" % (
            _e(i.get("code")), _e(i.get("name")), _badge(i.get("status")),
            _e(i.get("value")), _e(i.get("detail")))
        for i in (g.get("items") or []))

    ledger = run.get("ledger") or []
    led_trs = "".join("<tr><td class=mono>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        _e(l.get("ts")), _e(l.get("kind")), _e(l.get("case_id")), _e(l.get("detail"))) for l in ledger)

    blocked = [c for c in cases if c.get("verdict") == "BLOCKED"]
    limited = [c for c in cases if c.get("verdict") == "LIMITED"]
    failed = [c for c in cases if c.get("verdict") == "FAIL"]
    assumed = [k for c in cases for k in ((_load_case_detail(run_dir, c["case_id"]) or {}).get("checks") or [])
               if k.get("assumed")]
    dev = env.get("device") or {}
    # 被测对象的名字与记录/对比同源（开跑时定下的「主机名（描述）」）；
    # 老 run 没有 dut 快照就退回设备档案名，不回头改已生成的报告。
    dev_name = (env.get("dut") or {}).get("label") or dev.get("name") or "未建档"
    dev_txt = "%s · %s" % (dev_name, dev.get("kind_label") or "-")
    # 档位（v2.1）：报告必须写清「这轮是按多大跑的」，否则同一台机器的两份报告
    # 一份 20 次池化、一份 6 次池化，数字放一起没法比，还看不出差异从哪来。
    spec = dev.get("spec") or {}
    tsc = spec.get("scale") or {}
    tier_name = dev.get("tier_name") or spec.get("tier_name") or "-"
    tier_strict = "严格（体检项可阻断）" if dev.get("strict") else "通用（体检项只披露，不阻断）"
    tier_txt = "%s · %s" % (tier_name, tier_strict)
    if tsc:
        tier_txt += ("　单沙箱 %s 核 / %s GiB　密度 %s 档（%s）　池化 %s 次　长测 %s　重复上限 %s 轮" % (
            tsc.get("sb_cpus"), tsc.get("sb_mem_gib"), tsc.get("density_cap"),
            "/".join(str(x) for x in (tsc.get("ladder") or [])),
            tsc.get("pool_n"), _dur(tsc.get("soak_s")), tsc.get("repeats_cap")))
    device_bound = [k for k, v in (spec.get("binding") or {}).items() if v == "device"]
    if device_bound:
        tier_txt += "　受本机限制取更小值的项：%s" % "、".join(device_bound)
    all_ids = [c["case_id"] for c in cases]
    nrisk = len([i for i in all_ids if (engine.cases.get(i) or {}).get("compat") == "risk"])
    narm = len([i for i in all_ids if (engine.cases.get(i) or {}).get("compat") == "aarch64"])
    nspecial = len([i for i in all_ids if not (engine.cases.get(i) or {}).get("universal")])

    banner = ""
    if sim:
        banner = ("<div class='banner'><b>本报告的执行环境不是 目标机（%s）。</b>"
                  "所有数值仅用于验证平台流程与驱动可用性，不构成 目标机的性能、稳定性或验收结论。"
                  "结论口径见文末「口径声明」。</div>" % _e(env_class))

    idx_path = os.path.join(run_dir, "index.json")
    idx_n = 0
    if os.path.exists(idx_path):
        try:
            with open(idx_path, encoding="utf-8") as f:
                idx_n = json.load(f).get("count", 0)
        except Exception:  # noqa: BLE001
            idx_n = 0
    if not idx_n:
        # 报告在 build_index 之前生成，此时 index.json 还不存在。
        # 不自己数一遍的话，报告里会永远写「索引文件 0 个」。
        for dirpath, _dirs, files in os.walk(run_dir):
            if os.path.basename(dirpath) == "90-report" or os.sep + "90-report" + os.sep in dirpath:
                continue
            idx_n += len(files)

    body = """
<html><head><meta charset="utf-8"><title>sandbox 沙箱测试报告 · %(rid)s</title><style>%(css)s</style></head><body>
<div class="wrap">
<h1>sandbox 沙箱能力与性能 · 测试报告</h1>
<p class="sub">Run %(rid)s · Plan %(pid)s · %(start)s 起 · profile=%(profile)s</p>
%(banner)s
<div class="facts">
 <div><div class="l">PASS</div><div class="v">%(npass)s</div></div>
 <div><div class="l">LIMITED</div><div class="v">%(nlim)s</div></div>
 <div><div class="l">FAIL</div><div class="v">%(nfail)s</div></div>
 <div><div class="l">BLOCKED</div><div class="v">%(nblk)s</div></div>
 <div><div class="l">NOT_RUN</div><div class="v">%(nnr)s</div></div>
</div>
<div class="banner info">这四类结果<b>不相加</b>。方案明确禁止把不同判定的项目合成一个「总通过率」，
因此本报告只给分层结论，不给总分。</div>

<h2>一、环境与被测对象</h2>
<table><tbody>
<tr><th style="width:150px">架构 / 系统</th><td class="mono">%(arch)s · %(os)s · 内核 %(kernel)s</td></tr>
<tr><th>处理器</th><td class="mono">%(cpu)s<br>%(cpudesc)s</td></tr>
<tr><th>内存 / swap</th><td class="mono">%(mem)s GiB / %(swap)s GiB</td></tr>
<tr><th>虚拟化</th><td class="mono">%(vendor)s %(product)s；/dev/kvm=%(kvm)s；温区数=%(tzs)s</td></tr>
<tr><th>cgroup</th><td class="mono">v2=%(cg)s controllers=%(ctors)s</td></tr>
<tr><th>容器运行时</th><td class="mono">%(rt)s</td></tr>
<tr><th>基础镜像</th><td class="mono">%(img)s</td></tr>
<tr><th>测试设备</th><td class="mono">%(dev)s</td></tr>
<tr><th>测试档位</th><td class="mono">%(tier)s</td></tr>
<tr><th>环境判定</th><td class="mono">%(eclass)s　sim=%(sim)s</td></tr>
</tbody></table>

<h2>二、开跑前环境体检（20 项）</h2>
<p class="sub">PASS %(gpass)s · WARN %(gwarn)s · FAIL %(gfail)s · NA %(gna)s。
NA 表示「本环境不具备判定条件」，不是通过。本档为 %(tierstrict)s：
%(gatescope)s</p>
<table><thead><tr><th>编号</th><th>门禁</th><th>结果</th><th>实测</th><th>说明</th></tr></thead>
<tbody>%(gates)s</tbody></table>

<h2>三、用例判定</h2>
<p class="sub">L1 执行 / L2 正确性 / L3 重复性 / L4 业务质量；任一层失败不被其他层掩盖。
「层」列只列该用例实际产生判据的层，未列出的表示本用例不涉及，不是通过。
「兼容」列标出 x86 与 aarch64 之间的已知差异，<b>只标记不修正</b>：「口径不同」的项不能跨设备直接比数，「需 aarch64 侧另做」的项要先补对应实现。</p>
<table><thead><tr><th>用例</th><th>名称</th><th>环境</th><th>兼容</th><th>判定口径</th><th>判定</th><th>理由</th><th>关键指标</th><th>层</th></tr></thead>
<tbody>%(rows)s</tbody></table>

<h2>四、逐项判据与证据</h2>
%(details)s

<h2>五、受限与阻断台账</h2>
<h3>FAIL（%(nfail)s）</h3>
%(fail_list)s
<h3>LIMITED（%(nlim)s）</h3>
%(lim_list)s
<h3>BLOCKED（%(nblk)s）</h3>
%(blk_list)s
<h3>动作台账</h3>
<table><thead><tr><th>时间</th><th>类型</th><th>用例</th><th>说明</th></tr></thead><tbody>%(ledger)s</tbody></table>

<h2>六、证据与索引</h2>
<p class="sub">证据根目录 <span class="mono">%(dir)s</span> · 证据文件 %(idx)s 个（不含本报告） · 
<span class="mono">index.json + index.sha256</span> 可离线复算。封存后只读，补测另建 Run。</p>

<h2>七、口径声明</h2>
<ul>
<li>本报告执行环境为 <b>%(eclass)s</b>，与 目标机（aarch64 / Ubuntu / 176C352T）不同，数字不可外推。</li>
<li>「带内温区」是监测点，不等于厂商校准的 CPU 结温。</li>
<li>假设阈值（尚无实测锚定）共 %(nassumed)s 处，已在逐项判据中标注。</li>
<li>本 Run 依据设备档案（%(devname)s）与档位（%(tiername)s）适配了 %(ntuned)s 处物理量与规模参数（密度档位 / 内存配方 / 磁盘余量门槛 / 取样次数 / 长测时长 / 重复轮数），每处改动都在对应用例的证据 tuning 字段里可查；<b>性能阈值未随设备或档位改动</b>，跨设备对比时两端的判据方向一致。</li>
<li>档位标注为「通用」时，体检项的 FAIL 已降为 WARN，表示「环境有缺陷但本平台不据此拒绝执行」，相关限制在第三节的用例判定与第五节台账中逐条体现；只有「物理机完整档」会因体检 FAIL 阻断整轮。</li>
<li>通用集（41 条）指只依赖容器运行时 / cgroup v2 / sysbench / fio 的用例，换到 x86 或 aarch64 的任一台 Linux 上都能执行。%(nspecial_txt)s</li>
<li>兼容性标记：口径不同 %(nrisk)s 条、需 aarch64 侧另做 %(narm)s 条，<b>仅标记未修正</b>，跨设备对比前须逐条确认。</li>
<li>执行成功不等于质量通过；L4 业务质量失败单列，不由 L1 覆盖。</li>
<li>失败原值保留，未重跑覆盖；重测须新建 Run。</li>
</ul>
<div class="foot">由 sandboxbenchlab 测试平台自动生成 · 报告仅描述本次 Run 的实测与判定，不代表整机验收结论。</div>
</div></body></html>
""" % {
        "css": CSS, "rid": _e(rid), "pid": _e(run.get("plan_id")),
        "start": _e(run.get("started_at")), "profile": _e(run.get("profile")),
        "banner": banner,
        "npass": counts.get("PASS", 0), "nlim": counts.get("LIMITED", 0),
        "nfail": counts.get("FAIL", 0), "nblk": counts.get("BLOCKED", 0),
        "nnr": counts.get("NOT_RUN", 0),
        "arch": _e(env.get("arch")), "os": _e(env.get("os")), "kernel": _e(env.get("kernel")),
        "cpu": _e(env.get("cpu_model")), "cpus": _e(env.get("cpus")),
        "cpudesc": _e(_cpu_desc(env)),
        "mem": _e(env.get("mem_total_gib")), "swap": _e(env.get("swap_total_gib")),
        "vendor": _e(env.get("vendor")), "product": _e(env.get("product")),
        "kvm": _e(env.get("kvm")), "tzs": len(env.get("thermal") or []),
        "cg": _e((env.get("cgroup") or {}).get("v2")),
        "ctors": _e(",".join((env.get("cgroup") or {}).get("controllers") or [])),
        "rt": _e(((env.get("runtime") or {}).get("version") or "none")),
        "img": _e(env.get("image")), "eclass": _e(env_class), "sim": _e(sim),
        "gpass": g["summary"].get("pass", 0), "gwarn": g["summary"].get("warn", 0),
        "gfail": g["summary"].get("fail", 0), "gna": g["summary"].get("na", 0),
        "gates": gate_trs, "rows": "".join(rows),
        "details": "".join(detail_blocks) or "<p class=sub>本 Run 无逐项判据记录。</p>",
        "fail_list": _list(failed), "lim_list": _list(limited), "blk_list": _list(blocked, blocked=True),
        "ledger": led_trs or "<tr><td colspan=4 class=sub>无</td></tr>",
        "dir": _e(os.path.basename(run_dir)), "idx": idx_n, "nassumed": len(assumed),
        "dev": _e(dev_txt), "devname": _e(dev.get("name") or "未建档"),
        "tier": _e(tier_txt), "tierstrict": _e(tier_strict), "tiername": _e(tier_name),
        "gatescope": ("任一 FAIL 阻断整轮。" if dev.get("strict") else
                      "FAIL 已降为 WARN，不阻断本轮，问题在用例判定与台账中体现。"),
        "ntuned": tune_total, "nrisk": nrisk, "narm": narm,
        "nspecial_txt": (
            "本次 Run 选用的用例全部属于通用集，换机器可复现。" if not nspecial else
            "本次 Run 中另有 %d 条不属于通用集，需要嵌套虚拟化、独立网络对端、数据库工具链"
            "或带内传感器，报告中以 BLOCKED 显式列出缺什么。" % nspecial),
    }
    return body


def _dur(s):
    """秒数转人话。报告里写「86400 秒」没人愿意换算。"""
    try:
        v = float(s or 0)
    except (TypeError, ValueError):
        return "-"
    if v >= 86400:
        return "%g 天" % (v / 86400.0)
    if v >= 3600:
        return "%g 小时" % (v / 3600.0)
    if v >= 60:
        return "%g 分钟" % (v / 60.0)
    return "%g 秒" % v


def _list(items, blocked=False):
    if not items:
        return "<p class=sub>无</p>"
    out = ["<ul>"]
    for c in items:
        note = c.get("reason") or ""
        out.append("<li><span class=mono>%s</span> %s — %s</li>" % (
            _e(c["case_id"]), _e(c.get("name")), _e(note)))
    out.append("</ul>")
    return "".join(out)


JUDGE_SHORT = {
    "stability": "稳定性/CV",
    "passrate": "通过率",
    "boolean": "真假",
    "threshold": "阈值",
    "soak": "长时任务",
}


def _layers(layers, checks=None, metrics=None):
    # 只列本用例真正产生判据的层：decide() 里没判据的层默认 PASS，
    # 全部铺出来会让纯功能用例看上去验证过重复性与业务质量。
    inv = drivers.layers_involved(checks, metrics)
    return " ".join("%s:%s" % (k, v) for k, v in sorted((layers or {}).items())
                    if k.startswith("L") and k in inv)


def _method_line(metrics):
    """性能类用例的测法必须写在台面上：同一个「内存带宽」，triad 和
    sysbench 缓存命中能差三倍，不注明方法的数字没法用。"""
    if not isinstance(metrics, dict):
        return ""
    m = metrics.get("method")
    if not m:
        return ""
    bits = ["<b>%s</b>" % _e(m)]
    if metrics.get("working_set_mib"):
        bits.append("工作集 %s MiB" % _fmt(metrics["working_set_mib"]))
    if metrics.get("threads"):
        bits.append("%s 线程" % _fmt(metrics["threads"]))
    if metrics.get("kernel_detail"):
        bits.append("<span class=mono>%s</span>" % _e(metrics["kernel_detail"]))
    if m == "sysbench-cache":
        bits.append("<b>注意：sysbench memory 测的是缓存命中，只能横向自比，不能当带宽</b>")
    return "<p class=sub>测量方法：%s</p>" % " · ".join(bits)


# 运行时才展开的指标（catalog 里没有静态定义），报告层自带字典
EXTRA_METRIC_DOC = {
    "keep_sane_ok": {"name": "保持率合理", "unit": "1=合理",
                     "how": "各档保持率落在 0–105%；超出说明基线偏低或该档测量有误，数据作废"},
    "keep_mono_ok": {"name": "保持率单调", "unit": "1=单调",
                     "how": "密度升高时保持率不应回升超过 5 个百分点"},
    "keep_max_pct": {"name": "最高保持率", "unit": "%",
                     "how": "各密度档保持率的最大值，用于快速判断是否越界"},
}


def _metric_doc_of(key, case):
    """取某指标的中文名/单位/算法；keep_N_pct 这类动态键现场补。"""
    doc = ((case or {}).get("metric_doc") or {}).get(key) or {}
    if doc:
        return doc
    if key in EXTRA_METRIC_DOC:
        return EXTRA_METRIC_DOC[key]
    mm = re.match(r"^keep_(\d+)_pct$", key or "")
    if mm:
        return {"name": "%s 档保持率" % mm.group(1), "unit": "%",
                "how": "%s 个沙箱并发时的吞吐 ÷ 1 个沙箱时 × 100" % mm.group(1)}
    return {}


def _metric_label(key, case):
    """详情表「指标」列：中文名在前，内部代号退到后面作提示。"""
    doc = _metric_doc_of(key, case)
    if not doc.get("name"):
        return "<span class=mono>%s</span>" % _e(key)
    tip = "%s · %s" % (key, doc.get("how") or "")
    if doc.get("unit"):
        tip += " · 单位 %s" % doc["unit"]
    return ("<span title=\"%s\">%s <span class=sub>%s</span></span>"
            % (_e(tip), _e(doc["name"]), _e(key)))


def _metric_legend(case, checks):
    """把本条用到的指标摊成一张小字典——hover 在打印版里看不到，表格才靠得住。"""
    keys = []
    for c in checks or []:
        k = c.get("k")
        if k and k not in keys:
            keys.append(k)
    rows = []
    for k in keys:
        d = _metric_doc_of(k, case)
        if d.get("name"):
            rows.append((k, d))
    if not rows:
        return ""
    trs = "".join(
        "<tr><td class=mono>%s</td><td>%s</td><td class=mono>%s</td><td class=sub>%s</td></tr>" % (
            _e(k), _e(d.get("name") or ""), _e(d.get("unit") or "-"), _e(d.get("how") or ""))
        for k, d in rows)
    return ("<details class=evf style='margin-top:8px'><summary>指标说明（%d 项）"
            "<span class=sub> · 代号 / 中文名 / 单位 / 算法</span></summary><div class=bd>"
            "<table><thead><tr><th>代号</th><th>指标</th><th>单位</th><th>怎么算</th></tr></thead>"
            "<tbody>%s</tbody></table></div></details>" % (len(rows), trs))


def _key_metric(cid, m, case=None):
    """主表「关键指标」列。

    排序原则：先给比值（读者真正要的结论），再给绝对值；密度类把各档一次列全；
    最后才落到用例显式指定的键。绝不 fallback 到「随便取一个数字」——那正是
    上一版出现 zones=0 这种无意义单元格的原因。
    """
    case = case or {}
    # G 组：两边各多少、差多少，单给一个保持率看不出量级
    if cid == "SB-G02":
        return "95%% 达成 %.1f%% · 延迟 ×%.1f" % (
            m.get("achieve_95_pct") or 0, m.get("latency_boom") or 0)
    if m.get("tps_host") is not None:
        return "裸机 %s / 沙箱 %s tps（%s%%）" % (
            _fmt(m.get("tps_host")), _fmt(m.get("tps_sbx")), _fmt(m.get("retention_pct")))
    if m.get("rps_host") is not None:
        return "裸机 %s / 沙箱 %s req/s（%s%%）" % (
            _fmt(m.get("rps_host")), _fmt(m.get("rps_sbx")), _fmt(m.get("retention_pct")))

    # 密度保持率：各档全列，只挑一档会漏掉不达标的那一档
    keeps = []
    for k, v in m.items():
        mm = re.match(r"^keep_(\d+)_pct$", k)
        if mm and isinstance(v, (int, float)):
            keeps.append((int(mm.group(1)), v))
    if keeps:
        keeps.sort()
        return "　".join("%d档 %s%%" % (n, _fmt(v)) for n, v in keeps)

    # 沙箱 vs 基线：比值放前面，绝对值放括号里
    if m.get("retention_pct") is not None:
        cur, base = m.get("median"), m.get("baseline_median")
        unit = m.get("unit") or ""
        if cur is not None and base is not None:
            return "保持 %s%%（%s vs 基线 %s %s）" % (
                _fmt(round(float(m["retention_pct"]), 1)), _fmt(cur), _fmt(base), unit)
        return "保持 %s%%" % _fmt(m.get("retention_pct"))

    # 绝对值白名单
    for k in ("median", "value", "miB_per_sec", "max_density", "created",
              "stacks_ok", "fields", "duration_s"):
        if m.get(k) is not None:
            return _metric_cell(k, m.get(k), case, m)

    # 用例显式指定的指标键（catalog 的 key_metric）
    want = case.get("key_metric")
    if want and m.get(want) is not None:
        return _metric_cell(want, m.get(want), case, m)

    return "-"


def _metric_cell(key, val, case, metrics=None):
    """主表单元格：数值带单位；0/1 型指标直接说人话，别让读者去猜 1 是哪一边。"""
    doc = _metric_doc_of(key, case)
    unit = doc.get("unit") or ""
    name = doc.get("name") or key
    if unit.startswith("1=") and isinstance(val, (int, float)):
        return "%s %s" % ("✓" if float(val) else "✗", name)
    # 字典里写「见列」的（median 之类），单位随用例走，从 metrics.unit 取
    if not unit or unit.startswith("见"):
        unit = ((metrics or {}).get("unit") or "")
    if unit:
        return "%s %s" % (_fmt(val), unit)
    return _fmt(val)


def _load_case_detail(run_dir, cid):
    path = os.path.join(run_dir, "20-run", cid, "metrics.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 原始证据
EV_MAX_FILES = 8          # 每条用例最多内联几个文件，避免报告膨胀
EV_MAX_BYTES = 65536      # 单个文件超过这个大小的只给链接
EV_MAX_LINES = 50         # 内联最多显示多少行
EV_BUDGET = 90000         # 每条用例内联内容的总字节预算，超出后只给链接


def _read_head(path, max_lines=EV_MAX_LINES):
    """读文本文件前若干行；二进制返回 None。"""
    try:
        with open(path, "rb") as f:
            raw = f.read(EV_MAX_BYTES)
    except Exception:  # noqa: BLE001
        return None, False
    if b"\x00" in raw[:4096]:
        return None, False
    txt = raw.decode("utf-8", "replace")
    lines = txt.splitlines()
    return "\n".join(lines[:max_lines]), len(lines) > max_lines


def _evidence_block(run_dir, rid, cid):
    """把该用例的原始输出摊在报告里：可点链接 + 页面内直接展开。

    内联有预算（文件数/大小/行数），报告体积可控；metrics.json 不内联，
    因为判据表已覆盖，但同样给链接方便核对原始数字。
    """
    base = os.path.join(run_dir, "20-run", cid)
    if not os.path.isdir(base):
        return "<div class=ev><span class=evempty>本用例无独立证据目录</span></div>"
    items = []
    for root, _dirs, files in os.walk(base):
        for fn in files:
            full = os.path.join(root, fn)
            rel_in_case = os.path.relpath(full, base).replace(os.sep, "/")
            try:
                size = os.path.getsize(full)
            except OSError:
                size = 0
            items.append((rel_in_case, full, size))
    if not items:
        return "<div class=ev><span class=evempty>本用例无证据文件</span></div>"

    def rank(it):
        name = it[0].lower()
        for i, key in enumerate(("cmd.txt", "stdout", "stderr")):
            if name == key or name.endswith("/" + key):
                return (i, it[0])
        return (3, it[0])

    items.sort(key=rank)
    total = sum(i[2] for i in items)
    blocks, inlined, budget = [], 0, EV_BUDGET
    for rel_in_case, full, size in items:
        rel = "20-run/%s/%s" % (cid, rel_in_case)
        href = "/api/file?id=%s&path=%s" % (urllib.parse.quote(rid),
                                            urllib.parse.quote(rel))
        size_txt = ("%.1f KB" % (size / 1024.0)) if size >= 1024 else ("%d B" % size)
        body = None
        if (inlined < EV_MAX_FILES and size <= EV_MAX_BYTES and budget > 0
                and not rel_in_case.lower().endswith(".json")):
            body, cut = _read_head(full)
            if body is not None:
                inlined += 1
                budget -= len(body.encode("utf-8"))
        if body is None:
            blocks.append(
                "<div class=evf style='padding:5px 10px'><span class=mono>%s</span>"
                "<span class=sub> · %s</span><a class=evlink href=\"%s\" target=_blank>"
                "打开</a></div>" % (_e(rel_in_case), size_txt, href))
        else:
            note = ("<span class=sub>（仅前 %d 行）</span>" % EV_MAX_LINES) if cut else ""
            blocks.append(
                "<details class=evf><summary><span class=mono>%s</span>"
                "<span class=sub> · %s %s</span><a class=evlink href=\"%s\" target=_blank>"
                "单独打开</a></summary><div class=bd><pre>%s</pre></div></details>"
                % (_e(rel_in_case), size_txt, note, href,
                   _e(body) if body.strip() else "<span class=evempty>（空输出）</span>"))
    head = ("<div class=evh>原始证据 %d 个文件 · %.1f KB · 目录 "
            "<span class=mono>20-run/%s/</span><span class=sub>（点标题展开，或点右侧在新页打开）</span>"
            % (len(items), total / 1024.0, _e(cid)))
    return head + "".join(blocks) + "</div>"
