#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verifiers_v3.py — 23 条 script 门禁的核验器。

为什么需要这一层：36 项里有 23 条门禁不是「比一个数」，而是「核对一件事」——
10 项 CRC 是否全过、HPL 是否 20/20 残差合格、两路计数是否一致、分片视图是否
相同。这些结论必须由代码读产物得出，人眼看一遍不算证据。

三种返回值，含义严格区分：
    True   核对做了，且通过
    False  核对做了，且不通过（附具体是哪一个不合格）
    None   核对做不了——缺产物、缺登记值、缺容差声明。此时门禁保持 pending，
           判定层给 LIMITED 而不是 PASS。宁可出不了结论，也不给假通过。

硬规则：
1. 缺数据绝不返回 True。没有任何一个核验器在「读不到」时算通过。
2. 不猜。字段名对不上就报「缺 X 字段」，不去模糊匹配形近的键。
3. 失败必须指名。返回 False 时 detail 里写清哪一份产物、哪一组、差多少。
4. 只读。核验器不改证据、不补跑、不重算；不合格就是不合格。
"""
from __future__ import annotations

import glob
import json
import os
import re

# ---------------------------------------------------------------- 结果构造
def ok(detail, **data):
    return {"ok": True, "detail": detail, "data": data}


def no(detail, **data):
    return {"ok": False, "detail": detail, "data": data}


def na(detail, **data):
    return {"ok": None, "detail": detail, "data": data}


# ---------------------------------------------------------------- 读写
def _text(path):
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _json(path):
    if not path:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _csv(text):
    """极简 CSV：返回 (header, rows of dict)。带引号的逗号不处理——本项目的
    核验表都是数值列，不含带逗号文本。"""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return [], []
    header = [h.strip() for h in lines[0].split(",")]
    rows = []
    for ln in lines[1:]:
        cells = [c.strip() for c in ln.split(",")]
        rows.append(dict(zip(header, cells)))
    return header, rows


class Ctx(object):
    """一次核验的上下文。证据可能落在两个地方，两处都找：

    - 平台执行时的 case_dir（step 输出）
    - 手跑时命令写死的 /opt/sandboxbenchlab/evidence/<CASE>（可用 SANDBOXBENCHLAB_EVIDENCE 覆盖）

    同一个项目里两种方式都存在，核验器不去要求人改命令，而是两处都读。
    """

    def __init__(self, case_id, check, evdir, baseline):
        self.case_id = case_id
        self.check = check
        self.evdir = evdir
        self.baseline = baseline or {}

    def base(self, key, default=None):
        v = self.baseline.get(key, default)
        return default if v in (None, "", [], {}) else v

    def roots(self):
        base = os.environ.get("SANDBOXBENCHLAB_EVIDENCE") or "/opt/sandboxbenchlab/evidence"
        out, seen = [], set()
        for r in (self.evdir, os.path.join(base, self.case_id)):
            if not r:
                continue
            r = os.path.abspath(r)
            if r not in seen and os.path.isdir(r):
                seen.add(r)
                out.append(r)
        return out

    def files(self, pattern):
        hits = []
        for r in self.roots():
            for pat in str(pattern).split("、"):
                pat = pat.strip()
                if not pat:
                    continue
                hits += glob.glob(os.path.join(r, "**", pat), recursive=True)
        return sorted(set(hits))

    def first(self, pattern):
        hits = self.files(pattern)
        return hits[0] if hits else None

    def text(self, pattern):
        return _text(self.first(pattern))

    def jload(self, pattern):
        return _json(self.first(pattern))


# ---------------------------------------------------------------- 通用片段
def _gate(path):
    """读门禁产物：兼容 {passed,total} 与 {items:[{ok}]} 两种写法。"""
    d = _json(path)
    if not isinstance(d, dict):
        return None
    passed, total = d.get("passed"), d.get("total")
    items = d.get("items")
    if isinstance(items, list):
        total = total if total is not None else len(items)
        if passed is None:
            passed = sum(1 for x in items if isinstance(x, dict) and x.get("ok"))
        failed = [x.get("id") or x.get("name") or "?" for x in items
                  if isinstance(x, dict) and not x.get("ok")]
    else:
        failed = list(d.get("failed") or [])
    if passed is None or total is None:
        return None
    return {"passed": int(passed), "total": int(total), "failed": failed}


def _grouped_count(paths):
    """按文件名前缀归组，用于「每组须 N 份」类判据。"""
    g = {}
    for p in paths:
        g.setdefault(os.path.basename(p), []).append(p)
    return g


# ================================================================ SYS-HW-AUDIT-01
# 本项只采集、不判定：catalog 里 SYS-HW-AUDIT-01 的 checks 为空。
# 以前这里挂过 identity / complete / nochange 三条判据，把「BMC 未授权、
# 虚拟机无温区、容器里读不到 dmidecode」这类工具限制当成了被测对象的缺陷。
# 现在结论只由执行层决定（命令跑完、产物落盘），故不注册核验器。


# ================================================================ CPU-BUILD-01
def v_cp03_artifact(c):
    """构建产物是否逐字节一致；不一致时看有没有功能等价说明。"""
    txt = c.text("artifacts.sha256")
    if not txt.strip():
        return na("缺 artifacts.sha256（第 5 步未执行或未落盘）")
    entries = []
    for line in txt.splitlines():
        m = re.match(r"^([0-9a-f]{64})\s+\*?(.+)$", line.strip())
        if m:
            entries.append((m.group(1), os.path.basename(m.group(2))))
    if len(entries) < 2:
        return na("产物清单不足 2 份，无法比较（实得 %d）" % len(entries))
    groups = {}
    for h, n in entries:
        groups.setdefault(h, []).append(n)
    if len(groups) == 1:
        return ok("%d 份产物逐字节一致（同一 SHA256）" % len(entries), files=len(entries))
    note = c.base("equivalence_note") or c.text("equivalence-note.txt").strip()
    brief = "；".join("%s×%d" % (h[:12], len(v)) for h, v in groups.items())
    if note:
        return ok("产物分 %d 组不同（%s），已附功能等价依据：%s" % (
            len(groups), brief, str(note)[:80]), groups=len(groups))
    return no("产物不一致且未附功能等价依据：%s" % brief, groups=len(groups))


# ================================================================ MEM-BANDWIDTH-01
def v_mm01_source(c):
    txt = c.text("stream-src.sha256")
    m = re.search(r"\b([0-9a-f]{64})\b", txt or "")
    if not m:
        return na("缺 stream-src.sha256（源码哈希未留存）")
    got = m.group(1)
    ref = c.base("stream_src_sha256")
    if not ref:
        return na("未登记 STREAM 源码基线哈希")
    if got != str(ref).strip():
        return no("源码哈希与登记值不符：实测 %s… 登记 %s…" % (got[:12], str(ref)[:12]))
    flags = c.base("stream_cflags")
    if flags:
        body = c.text("stream-cflags.txt")
        if not body.strip():
            return na("已登记编译选项但未留存 stream-cflags.txt")
        if str(flags).strip() not in body:
            return no("编译选项与登记值不符（登记 %s）" % str(flags)[:60])
    return ok("源码哈希与登记值一致%s" % ("，编译选项一致" if flags else ""), sha256=got)


def v_mm01_ws(c):
    """工作集是否固定、且运行中不浮动。

    期望值取自判据自身的 v（完整档 24GiB、验证档 2GiB）：写死 24 的话，
    验证档永远判「非 24GiB」，这个档位就没有可用的结论——而它存在的意义
    正是先在虚拟机上跑出一轮可比的数据。
    """
    want = float((c.check or {}).get("v") or 24)
    logs = c.files("stream-L*-r*.log") or c.files("stream*.log")
    if not logs:
        return na("缺 STREAM 运行日志，无法核对工作集")
    totals, seen_files = {}, 0
    for p in logs:
        t = _text(p)
        m = re.search(r"Total memory required\.?\s*=\s*([\d.]+)\s*MiB", t, re.I)
        if not m:
            continue
        seen_files += 1
        totals[m.group(1)] = totals.get(m.group(1), 0) + 1
    if not totals:
        return na("日志里没有「Total memory required」行，无法核对工作集")
    vals = sorted({round(_num(k) or 0, 1) for k in totals})
    if len(vals) > 1:
        return no("工作集在运行中浮动：出现 %s MiB 共 %d 种规模，未固定为 %.0fGiB" % (
            "、".join("%.0f" % v for v in vals), len(vals), want), totals=vals)
    gib = vals[0] / 1024.0
    if abs(gib - want) <= max(0.5, want * 0.02):
        return ok("工作集固定 %.1f GiB（%d 份日志一致）" % (gib, seen_files), gib=round(gib, 2))
    return no("工作集 %.1f GiB，非固定的 %.0f GiB" % (gib, want), gib=round(gib, 2))


# ================================================================ MEM-LATENCY-01
def v_mm02_window(c):
    """窗口边界与任务分配是否可复现、且写进证据。

    判据原文没变：可复现 + 已写入证据。变的是「怎么核」——
    探针在 plan.json 里写了 window_span（首末窗口相对偏移）、
    plan_sha256（任务表+窗口边界的整体哈希）、每个样本的 plan_sha256。
    核验器据此判三件事：
      1. 所有样本引用的 plan_sha256 一致（同一次运行内没换过窗口边界）
      2. 窗口边界在 plan 里是绝对偏移而非相对计时（可重复生成、逐值相同）
      3. 任务表规模与 plan 一致（没说一套跑一套）
    """
    plans = c.files("plan.json")
    if not plans:
        return na("缺 plan.json（窗口与任务表没有落盘，无从判可复现）")
    plan = _json(plans[0])
    if not isinstance(plan, dict):
        return na("plan.json 不可解析")
    sha = plan.get("plan_sha256")
    if not sha:
        return no("plan.json 缺 plan_sha256：窗口边界与任务分配没有可复现的指纹")
    ws = plan.get("windows") or []
    if not ws:
        return no("plan.json 里没有 windows：窗口边界未写入证据")
    if "start_off_s" not in ws[0]:
        return no("窗口只给了编号没给边界偏移（缺 start_off_s），无法判断边界是否固定")
    offs = [w.get("start_off_s") for w in ws]
    if any(o is None for o in offs):
        return no("有窗口缺边界偏移，窗口表不完整")
    # 边界必须严格递增且步长一致：这是「窗口可重复」的可核验形态
    steps = [round(offs[i + 1] - offs[i], 3) for i in range(len(offs) - 1)]
    if steps and len(set(steps)) > 1:
        return no("窗口步长不一致（%s），边界不是固定切分" % "、".join(map(str, sorted(set(steps))[:4])))

    samples = c.files("mlp*-g*-r*.json")
    if samples:
        shas, missing = set(), 0
        for p in samples:
            d = _json(p) or {}
            s = d.get("plan_sha256")
            if not s:
                missing += 1
            else:
                shas.add(s)
        if missing:
            return na("%d 份样本缺 plan_sha256，无法核对是否同一次窗口切分" % missing)
        if len(shas) > 1:
            return no("样本引用了 %d 个不同的 plan_sha256，运行中换过窗口边界" % len(shas))
        if sha not in shas:
            return no("样本引用的窗口指纹与 plan.json 不一致（plan %s… 样本 %s…）" % (
                str(sha)[:12], str(sorted(shas)[0])[:12]))
    tasks = plan.get("tasks") or []
    return ok("窗口边界固定（%d 个、步长 %.1fs）、任务 %d 个、指纹 %s…，%d 份样本引用一致" % (
        len(ws), steps[0] if steps else 0, len(tasks), str(sha)[:12], len(samples)),
        windows=len(ws), tasks=len(tasks), plan_sha256=sha)


def v_mm02_interf(c):
    """受同期管理面 IO 影响的窗口是否已标注（标注而非删除）。

    判据原文没变。核验器看的是探针写进每份样本的 interference 字段：
      annotation=annotated → 有采样源、有受影响的窗口、已标注   → 通过
      annotation=clean     → 有采样源、覆盖范围内无干扰         → 通过
      annotation=no_source → 没有 iostat/pidstat，压根没采到    → 不通过
                             （不能把「没采」当成「没干扰」）
    另外查一件事：受影响窗口必须全部出现在 affected_windows 里，
    而不是「有干扰但没标」。这里不要求人再确认——样本本身就是证据。
    """
    samples = c.files("mlp*-g*-r*.json")
    if not samples:
        return na("缺 MLP 采样产物，无法核对干扰标注")
    counts = {"annotated": 0, "clean": 0, "no_source": 0, "missing": 0}
    affected_total, bad = 0, []
    for p in samples:
        d = _json(p) or {}
        it = d.get("interference") or {}
        ann = it.get("annotation")
        if not ann:
            counts["missing"] += 1
            bad.append(os.path.basename(p))
            continue
        counts[ann] = counts.get(ann, 0) + 1
        if ann == "annotated":
            affected_total += len(it.get("affected_windows") or [])
        elif ann == "no_source":
            bad.append(os.path.basename(p))
    if counts["missing"]:
        return no("%d 份样本没有 interference 字段，干扰未标注（如 %s）" % (
            counts["missing"], "、".join(bad[:3])), counts=counts)
    if counts["no_source"]:
        return no("%d 份样本缺干扰采样源（iostat/pidstat 未采），无法说明是否受影响" % (
            counts["no_source"]), counts=counts)
    return ok("%d 份样本干扰已标注：受影响窗口 %d 个（已标注未删除），其余 clean" % (
        len(samples), affected_total), counts=counts, affected=affected_total)


# ================================================================ MEM-ALLOC-01
def _thp_state(txt):
    m = re.search(r"\[\s*(always|madvise|never)\s*\]", txt or "")
    return m.group(1) if m else None


def v_mm04_page(c):
    """页大小与透明大页状态是否记录，且中途未切换。"""
    txt = c.text("pagesize.txt")
    if not txt.strip():
        return na("缺 pagesize.txt")
    page = re.search(r"^\s*(\d{3,6})\s*$", txt, re.M)
    thp = _thp_state(txt)
    huge = "HugePages_Total" in txt
    missing = [n for n, got in (("页大小", bool(page)), ("THP 状态", bool(thp)),
                                ("HugePages 信息", huge)) if not got]
    if missing:
        return no("未记录：%s" % "、".join(missing))
    ref = c.base("thp_state")
    if ref and thp != str(ref).strip():
        return no("THP 状态由开测值 %s 变为 %s，中途切换过" % (ref, thp))
    return ok("页大小 %s 字节、THP %s、HugePages 均已记录" % (page.group(1), thp),
              page_size=int(page.group(1)), thp=thp)


# ================================================================ STOR-BLOCK-01
def v_io01_crc(c):
    """CRC32C 冒烟是否全过。任一份报错、校验错、无读写即不通过。

    期望份数取自判据自身的 v（验证档 3 项、完整档 10 项），不写死 10：
    写死的话验证档永远「不足 10 项」，这个档位就判不出任何东西——
    而验证档存在的意义正是先在虚拟机上得出一轮结论。
    """
    want = int((c.check or {}).get("v") or 10)
    files = c.files("smoke-*.json")
    if not files:
        return na("缺 smoke-*.json（CRC 冒烟未落盘）")
    if len(files) < want:
        return na("冒烟产物仅 %d 份，不足 %d 项" % (len(files), want), files=len(files))
    bad = []
    for p in files:
        d = _json(p) or {}
        job = (d.get("jobs") or [{}])[0] if isinstance(d, dict) else {}
        err = job.get("error", d.get("error", 0)) if isinstance(d, dict) else 0
        verr = job.get("verify_errors")
        if verr is None:
            verr = d.get("verify_errors", 0) if isinstance(d, dict) else 0
        io = 0
        for k in ("read", "write"):
            io += int((job.get(k) or {}).get("io_bytes") or 0)
        name = os.path.basename(p)
        if err:
            bad.append("%s 报错 %s" % (name, err))
        elif verr:
            bad.append("%s 校验错 %s 处" % (name, verr))
        elif not io:
            bad.append("%s 无读写字节（未真正落盘）" % name)
    if bad:
        return no("CRC 冒烟未全过：%s" % "；".join(bad[:5]), failed=len(bad))
    return ok("%d 项 CRC32C 冒烟全部通过" % len(files), files=len(files))


# ================================================================ SBX-TRAJ-01
def v_ag01_trace(c):
    """轨迹逐步执行结果是否与期望一致。"""
    files = c.files("cfg*-r*.json")
    if not files:
        return na("缺 cfg*-r*.json 回放产物")
    lack, mismatch = [], []
    total = matched = 0
    for p in files:
        d = _json(p) or {}
        st, sm = d.get("steps_total"), d.get("steps_matched")
        name = os.path.basename(p)
        if st is None or sm is None:
            lack.append(name)
            continue
        total += int(st)
        matched += int(sm)
        for x in (d.get("mismatches") or [])[:3]:
            mismatch.append("%s:%s" % (name, x.get("step") if isinstance(x, dict) else x))
    if lack:
        return na("%d 份产物缺 steps_total/steps_matched 字段（如 %s），无法核对" % (
            len(lack), lack[0]))
    if mismatch:
        return no("逐步结果与期望不一致：%s" % "；".join(mismatch[:4]), mismatches=len(mismatch))
    if matched < total:
        return no("逐步匹配 %d/%d，存在不一致（产物未列出具体步）" % (matched, total))
    return ok("%d 份产物共 %d 步，全部与期望一致" % (len(files), total), steps=total)


# ================================================================ SBX-RUNTIME-01
AG02_CATS = [("lifecycle", "生命周期"), ("isolation", "隔离矩阵"), ("filesystem", "文件系统"),
             ("quota", "配额"), ("network", "网络"), ("snapshot", "快照")]


def v_ag02_func(c):
    """五类 boolean 是否逐项判定且全部成立；快照只在 criu 可用时才要求。

    快照为什么单独处理：它不是 cfg 跑出来的 boolean，而是另一个步骤写下的
    退出码。缺 criu 时那一步会显式写 exit=127（未执行），这属于「本机没有该
    能力」的缺项，不是「沙箱功能不成立」——把 127 当成 false 会让没装 criu
    的机器整条判 FAIL，等于拿环境缺件去否定被测对象。
    """
    files = c.files("cfg*-r*.json")
    stat = {k: {"n": 0, "false": 0} for k, _ in AG02_CATS}
    for p in files:
        d = _json(p) or {}
        b = d.get("booleans") or d.get("checks") or {}
        if not isinstance(b, dict):
            continue
        for k, _ in AG02_CATS:
            # snapshot_elapsed_s 是秒数不是布尔，走快照分支，不在这里计数
            if k in b and isinstance(b[k], bool):
                stat[k]["n"] += 1
                if not b[k]:
                    stat[k]["false"] += 1
    # 快照分支：snapshot.txt 的退出码，127 表示缺 criu、本项未执行
    snap_skipped = False
    if stat["snapshot"]["n"] == 0:
        codes = [int(x) for x in re.findall(r"exit=(\d+)", c.text("snapshot.txt"))]
        real = [x for x in codes if x != 127]
        if real:
            stat["snapshot"]["n"] = len(real)
            stat["snapshot"]["false"] = sum(1 for x in real if x != 0)
        elif codes:
            snap_skipped = True   # 全是 127：缺 criu，记缺项
    required = [k for k, _ in AG02_CATS if not (k == "snapshot" and snap_skipped)]
    if not any(stat[k]["n"] for k in required):
        return na("cfg*-r*.json 里没有 booleans 字段，functional 五类无从判定")
    missing = [zh for k, zh in AG02_CATS if k in required and stat[k]["n"] == 0]
    if missing:
        return no("boolean 未逐项判定，缺：%s" % "、".join(missing))
    bad = ["%s（%d/%d 为假）" % (zh, stat[k]["false"], stat[k]["n"])
           for k, zh in AG02_CATS if stat[k]["false"]]
    if bad:
        return no("boolean 不成立：%s" % "；".join(bad))
    total = sum(stat[k]["n"] for k in required)
    note = "；快照缺 criu 未执行，记缺项" if snap_skipped else ""
    return ok("%d 个 boolean 样本全部为真（%d 类）%s" % (total, len(required), note),
              samples={k: v["n"] for k, v in stat.items() if stat[k]["n"]})


# ================================================================ SBX-CODETASK-01
AG03_ALIAS = {
    "passed": ("passed", "pass", "通过"),
    "mismatch": ("mismatch", "expected_mismatch", "预期不匹配"),
    "identity": ("identity_unverified", "identity", "身份未验证"),
    "error": ("error", "exec_error", "执行错误"),
}


def v_ag03_cls(c):
    """100 项是否全部分类披露，四类之和是否等于 100。"""
    d = c.jload("classify.json")
    if not isinstance(d, dict):
        return na("缺 classify.json")
    counts = d.get("counts")
    if not isinstance(counts, dict) or not counts:
        return na("classify.json 里没有 counts")
    got, missing = {}, []
    for k, names in AG03_ALIAS.items():
        v = next((counts[n] for n in names if n in counts), None)
        if v is None:
            missing.append(k)
        else:
            got[k] = int(v)
    if missing:
        return no("四类未全部分类披露，缺：%s" % "、".join(missing), counts=counts)
    total = sum(counts.values())
    if total != 100:
        return no("四类计数之和 %d ≠ 100，统计口径有漏" % total, sum=total)
    return ok("100 项全部分类：通过 %d / 不匹配 %d / 身份未验证 %d / 执行错误 %d" % (
        got["passed"], got["mismatch"], got["identity"], got["error"]), counts=got)


# ================================================================ SBX-RL-01
def v_rl01_reward(c):
    """逐步轨迹、判定与 reward 是否逐值核对一致（160 组）。"""
    d = c.jload("qualify.json")
    if not isinstance(d, dict):
        return na("缺 qualify.json")
    mism = d.get("mismatches") or []
    if mism:
        first = mism[0]
        return no("逐值核对不一致 %d 处，首处：%s" % (
            len(mism), first.get("id") if isinstance(first, dict) else first),
            mismatches=len(mism))
    gt = d.get("groups_total") or d.get("outputs_total") or d.get("outputs")
    gm = d.get("groups_matched") or d.get("matched")
    if gt is None or gm is None:
        groups = d.get("groups") or d.get("items") or []
        if not groups:
            return na("qualify.json 缺逐组核对结果（groups / groups_matched）")
        gt = len(groups)
        gm = sum(1 for g in groups
                 if isinstance(g, dict)
                 and g.get("trace_match") is not False
                 and g.get("reward_match") is not False)
    gt, gm = int(gt), int(gm)
    if gm < gt:
        return no("%d/%d 组一致，其余存在轨迹或 reward 不一致" % (gm, gt), groups=gt)
    if gt < 160:
        return na("仅核对 %d 组，方案要求 160 组输出" % gt, groups=gt)
    return ok("%d 组轨迹、判定与 reward 逐值一致" % gt, groups=gt)


# ================================================================ DB-OLTP-01
def _kv(text, key):
    m = re.search(r"\b%s=(\d+)\b" % re.escape(key), text or "")
    return int(m.group(1)) if m else None


def v_db02_gate(c):
    """3 次准备 + 20 次冒烟 + 20 个 SQL 样本是否全过。"""
    prep, smoke, samp = c.text("prep.txt"), c.text("smoke.txt"), c.text("samples.txt")
    lack = [n for n, t in (("prep.txt", prep), ("smoke.txt", smoke),
                           ("samples.txt", samp)) if not t.strip()]
    if lack:
        return na("缺门禁记录：%s（第 2/3 步未按格式落盘）" % "、".join(lack))
    pt, pf = _kv(prep, "prep_total"), _kv(prep, "prep_fail")
    st_, sf = _kv(smoke, "smoke_total"), _kv(smoke, "smoke_fail")
    qt, qf = _kv(samp, "samples_total"), _kv(samp, "samples_mismatch")
    if None in (pt, pf, st_, sf, qt, qf):
        return na("门禁记录缺汇总行（需 prep_total/prep_fail、smoke_total/smoke_fail、"
                  "samples_total/samples_mismatch）")
    bad = []
    if pt < 3:
        return na("准备次数仅 %d 次，不足 3 次" % pt)
    if st_ < 20:
        return na("冒烟次数仅 %d 次，不足 20 次" % st_)
    if qt < 20:
        return na("SQL 样本仅 %d 条，不足 20 条" % qt)
    if pf:
        bad.append("准备失败 %d 次" % pf)
    if sf:
        bad.append("冒烟失败 %d 次" % sf)
    if qf:
        bad.append("样本不一致 %d 条" % qf)
    if bad:
        return no("门禁未全过：%s" % "；".join(bad), prep=pt, smoke=st_, samples=qt)
    return ok("3 次准备 + 20 次冒烟 + %d 条 SQL 样本全部通过" % qt, samples=qt)


# ================================================================ DB-KV-01
def v_kv01_count(c):
    """HDR 样本数与 JSON 计数是否一致；不一致的配置直接拒绝成绩。"""
    csv_text = c.text("count-check.csv")
    if csv_text.strip():
        header, rows = _csv(csv_text)
        if not rows:
            return na("count-check.csv 只有表头，没有逐配置结果")
        low = {h.lower(): h for h in header}
        col_json = next((low[h] for h in low if "json" in h), None)
        col_hdr = next((low[h] for h in low if "hdr" in h), None)
        col_flag = next((low[h] for h in low if h in ("match", "ok", "reject", "result")), None)
        rejected = []
        if col_flag:
            for r in rows:
                v = str(r.get(col_flag, "")).strip().lower()
                if v in ("0", "false", "no", "reject", "rejected", "mismatch"):
                    rejected.append(r.get("config") or r.get(header[0]) or "?")
        elif col_json and col_hdr:
            for r in rows:
                a, b = _num(r.get(col_json)), _num(r.get(col_hdr))
                if a is None or b is None or a != b:
                    rejected.append(r.get("config") or r.get(header[0]) or "?")
        else:
            return na("count-check.csv 里找不到成对的 json/hdr 计数列（表头：%s）" % ",".join(header))
        if rejected:
            return no("%d 个配置两路计数不一致，成绩须拒绝：%s" % (
                len(rejected), "、".join(rejected[:6])), rejected=len(rejected))
        return ok("%d 个配置 HDR 与 JSON 计数一致" % len(rows), configs=len(rows))

    # 没有汇总表时，直接读 JSON 与 HDR 头
    jsons = c.files("c*-r*.json")
    if not jsons:
        return na("缺 count-check.csv，也没有 c*-r*.json 可自行核对")
    pairs, rejected, missing = 0, [], []
    for p in jsons:
        d = _json(p) or {}
        cnt = None
        totals = ((d.get("ALL STATS") or {}).get("Totals") or {}) if isinstance(d, dict) else {}
        if isinstance(totals, dict):
            cnt = totals.get("Count")
        if cnt is None:
            continue
        base = os.path.splitext(p)[0]
        hdr = c.files("%s*.hdr.txt" % os.path.basename(base)) or c.files("%s*hdr*.txt" % os.path.basename(base))
        if not hdr:
            missing.append(os.path.basename(p))
            continue
        m = re.search(r"Total count:\s*(\d+)", _text(hdr[0]))
        if not m:
            missing.append(os.path.basename(p))
            continue
        pairs += 1
        if int(m.group(1)) != int(cnt):
            rejected.append(os.path.basename(p))
    if rejected:
        return no("%d 个配置 HDR 与 JSON 计数不一致：%s" % (
            len(rejected), "、".join(rejected[:6])), rejected=len(rejected))
    if missing:
        return na("%d 份配置缺 HDR 产物，无法两路核对（如 %s）" % (len(missing), missing[0]))
    if pairs < 1:
        return na("没有一份配置同时产出 JSON 与 HDR")
    return ok("%d 份配置两路计数一致" % pairs, configs=pairs)


# ================================================================ VEC-EMBED-01
def v_ai01_mrr(c):
    """MRR / nDCG 相对 FP32 基线的跌幅是否在开测前设定的容差内。"""
    txt = c.text("quality.csv")
    if not txt.strip():
        return na("缺 quality.csv（第 4 步未执行或未落盘）")
    header, rows = _csv(txt)
    if not rows:
        return na("quality.csv 只有表头")
    low = {h.lower(): h for h in header}
    c_metric = next((low[h] for h in low if "metric" in h or h in ("name", "指标")), None)
    c_fp32 = next((low[h] for h in low if "fp32" in h or "base" in h), None)
    c_quant = next((low[h] for h in low if "quant" in h or "int8" in h), None)
    c_delta = next((low[h] for h in low if "delta" in h or "drop" in h or "diff" in h), None)
    if not c_metric or (not c_delta and not (c_fp32 and c_quant)):
        return na("quality.csv 列不全（需 metric + fp32/quant 或 delta；表头：%s）" % ",".join(header))
    tol = {"mrr": c.base("mrr_tol"), "ndcg": c.base("ndcg_tol")}
    if not tol["mrr"] or not tol["ndcg"]:
        return na("容差未在开测前设定（baseline 缺 mrr_tol / ndcg_tol），无法判定质量是否失败")
    judged, bad = {}, []
    for r in rows:
        name = str(r.get(c_metric, "")).lower()
        key = "mrr" if "mrr" in name else ("ndcg" if "ndcg" in name else None)
        if key is None:
            continue
        if c_delta:
            dv = _num(str(r.get(c_delta, "")).replace("%", ""))
            rel = abs(dv) / 100.0 if dv is not None and abs(dv) > 1 else dv
        else:
            f, q = _num(r.get(c_fp32)), _num(r.get(c_quant))
            rel = None if not f or q is None else (f - q) / f
        if rel is None:
            return na("%s 的跌幅无法计算（fp32/quant 值缺失或为 0）" % key)
        judged[key] = rel
        if rel > float(tol[key]) + 1e-9:
            bad.append("%s 跌幅 %.2f%% > 容差 %.2f%%" % (key.upper(), rel * 100, float(tol[key]) * 100))
    if not judged:
        return na("quality.csv 里没有 mrr / ndcg 行")
    if bad:
        return no("质量低于容差：%s" % "；".join(bad), drop=judged)
    return ok("MRR 与 nDCG 跌幅均在容差内：%s" % "，".join(
        "%s %.2f%%≤%.2f%%" % (k.upper(), v * 100, float(tol[k]) * 100)
        for k, v in judged.items()), drop=judged)


# ================================================================ STOR-ALGO-01
def v_st01_correct(c):
    """算法输出是否与参考值一致（25 项门禁即逐项比对结果）。"""
    g = _gate(c.first("gate.json"))
    if g is None:
        return na("缺 gate.json（25 项算法输出比对未落盘）")
    if g["total"] < 25:
        return na("门禁项仅 %d 项，方案要求 25 项" % g["total"])
    if g["failed"] or g["passed"] < g["total"]:
        return no("算法输出与参考值不一致：%d/%d 通过%s" % (
            g["passed"], g["total"],
            "（不合格项：%s）" % "、".join(str(x) for x in g["failed"][:5]) if g["failed"] else ""))
    return ok("25 项算法输出与参考值逐项一致", total=g["total"])


# ================================================================ STOR-CTX-01
def v_ct01_consist(c):
    """双分片数据一致性核验。"""
    d = c.jload("consistency.json")
    if not isinstance(d, dict):
        return na("缺 consistency.json（第 4 步未执行或未落盘）")
    # ct_verify.py 用的字段是 consistent / mismatch_count / mismatch；
    # 这里三种写法都认，但以 consistent 为准——它是「全部键都核过且都对」的汇总布尔。
    mism = d.get("mismatch") or d.get("mismatched_keys") or d.get("mismatches") or []
    if d.get("consistent") is False or d.get("ok") is False or mism:
        first = mism[0] if mism else "?"
        return no("双分片视图不一致 %d 处，首处键：%s" % (len(mism), first), mismatches=len(mism))
    checked = d.get("keys") or d.get("keys_checked") or d.get("checked")
    if checked is None:
        return na("consistency.json 缺核验键数（keys_checked）")
    if int(checked) <= 0:
        return na("核验键数为 0，等于没核")
    return ok("%d 个键在两分片上视图一致" % int(checked), keys=int(checked))


# ================================================================ HPC-LINPACK-01
def v_hp01_src(c):
    txt = c.text("hpl-src.sha256")
    m = re.search(r"\b([0-9a-f]{64})\b", txt or "")
    if not m:
        return na("缺 hpl-src.sha256（源码哈希未留存）")
    got = m.group(1)
    ref = c.base("hpl_src_sha256")
    if not ref:
        return na("未登记 HPL 源码基线哈希")
    if got != str(ref).strip():
        return no("HPL 源码哈希与登记值不符：实测 %s… 登记 %s…" % (got[:12], str(ref)[:12]))
    need = c.base("hpl_make_required") or []
    miss = [t for t in need if str(t) not in txt]
    if miss:
        return no("Make.ARCH 里缺少登记项：%s" % "、".join(str(x) for x in miss))
    return ok("源码哈希一致%s" % ("，编译项 %s 齐全" % "、".join(map(str, need)) if need else ""),
              sha256=got)


def v_hp01_res(c):
    """HPL 残差是否 20/20 合格；少样本既不算过也不算不过。"""
    files = c.files("hpl-*.out")
    if not files:
        return na("缺 hpl-*.out")
    groups, maxres = {}, None
    for p in files:
        t = _text(p)
        name = os.path.basename(p)
        mm = re.match(r"hpl-([A-Za-z0-9]+)-(\d+)-(\d+)\.out$", name)
        key = "%s-N%s" % (mm.group(1), mm.group(2)) if mm else name
        if "PASSED" in t:
            res = True
        elif "FAILED" in t:
            res = False
        else:
            continue  # 没跑完或编译失败：不计样本，也不当通过
        groups.setdefault(key, []).append(res)
        for v in re.findall(r"=\s*([\d.]+(?:[eE][-+]?\d+)?)\s*\.+\s*(?:PASSED|FAILED)", t):
            x = _num(v)
            if x is not None:
                maxres = x if maxres is None else max(maxres, x)
    if not groups:
        return na("没有一份 hpl 输出含 PASSED/FAILED 残差行")
    fails = [(k, v.count(False)) for k, v in groups.items() if v.count(False)]
    if fails:
        return no("残差未全部合格：%s" % "；".join("%s 有 %d 份 FAILED" % (k, n) for k, n in fails[:4]),
                  groups=len(groups))
    short = [(k, len(v)) for k, v in groups.items() if len(v) < 20]
    if short:
        return na("样本不足 20/20：%s" % "；".join("%s 仅 %d 份" % (k, n) for k, n in short[:4]),
                  groups=len(groups))
    return ok("%d 组各 20 份残差 PASSED%s" % (
        len(groups), "，最大值 %.3g" % maxres if maxres is not None else ""), groups=len(groups))


# ================================================================ APP-GRAPH-01
def v_gr01_correct(c):
    """资格图的算法结果是否有证书或逐值核对。

    三种证据按强度依次使用：参考哈希 > 证书标记 > 运行状态行。
    只有前两种能判「结果正确」；第三种只能说明「跑完了」，不足以判通过。
    """
    status = c.text("qual-status.txt")
    refs = c.base("graph_qual_refs") or {}
    if refs and status.strip():
        bad, seen = [], set()
        for line in status.splitlines():
            m = re.match(r"\s*(\w+)\s+g(\d+)\s+rc=(\d+)\s+sha=([0-9a-f]+)", line)
            if not m:
                continue
            algo, g, rc, sha = m.group(1), m.group(2), int(m.group(3)), m.group(4)
            key = "%s-g%s" % (algo, g)
            seen.add(key)
            if rc != 0:
                bad.append("%s 执行失败 rc=%d" % (key, rc))
            elif key in refs and not str(refs[key]).startswith(sha[:12]):
                bad.append("%s 输出与参考不符（实测 %s… 参考 %s…）" % (
                    key, sha[:12], str(refs[key])[:12]))
        if bad:
            return no("资格图结果核对不一致：%s" % "；".join(bad[:5]), failed=len(bad))
        if not set(refs) <= seen:
            return na("参考哈希 %d 项，运行记录只对上 %d 项" % (
                len(refs), len(set(refs) & seen)), refs=len(refs))
        return ok("%d 项资格图输出与参考哈希一致" % len(refs), refs=len(refs))

    certs = c.files("cert-*.json") + c.files("verify-*.json")
    if certs:
        bad, lack = [], 0
        for p in certs:
            d = _json(p) or {}
            v = d.get("verified")
            if v is None:
                lack += 1
            elif not v:
                bad.append(os.path.basename(p))
        if bad:
            return no("证书核对不通过：%s" % "、".join(bad[:5]), failed=len(bad))
        if lack:
            return na("%d 份证书缺 verified 字段" % lack)
        return ok("%d 份证书核对通过" % len(certs), certs=len(certs))

    markers = c.files("qual-*.txt")
    if markers:
        okn, badn = 0, []
        for p in markers:
            t = _text(p)
            if re.search(r"MISMATCH|FAIL", t, re.I):
                badn.append(os.path.basename(p))
            elif re.search(r"\b(PASSED|VERIFIED|CORRECT)\b", t):
                okn += 1
        if badn:
            return no("资格图结果标记不一致：%s" % "、".join(badn[:5]), failed=len(badn))
        if okn:
            return ok("%d 份资格图输出带通过标记" % okn, marked=okn)
    if status.strip():
        fails = re.findall(r"^\s*(\w+)\s+g(\d+)\s+rc=(?!0)(\d+)", status, re.M)
        if fails:
            return no("资格图执行失败 %d 项，结果正确性无从谈起（如 %s-g%s rc=%s）" % (
                len(fails), fails[0][0], fails[0][1], fails[0][2]), failed=len(fails))
        return na("资格图跑完了但没有任何证书或参考哈希，"
                  "只能说明执行成功，不能说明结果正确")

    return na("缺资格图核验证据（qual-status.txt / cert-*.json / 带标记的 qual-*.txt）")


# ================================================================ APP-FIN-01
def v_fn01_value(c):
    """ETL / 回测 / MC 输出是否逐值核验一致（60 组）。"""
    files = c.files("qual-*.json")
    if not files:
        return na("缺 qual-*.json（资格输出未落盘）")
    bad, unknown = [], 0
    for p in files:
        d = _json(p) or {}
        v = d.get("verified") if isinstance(d, dict) else None
        if v is None and isinstance(d, dict) and "mismatch" in d:
            v = (d.get("mismatch") == 0)
        if v is None:
            unknown += 1
        elif not v:
            bad.append(os.path.basename(p))
    if bad:
        return no("%d 份输出逐值不一致：%s" % (len(bad), "、".join(bad[:5])), failed=len(bad))
    if unknown:
        return na("%d 份输出缺 verified 字段，核验结论无从确认" % unknown)
    if len(files) < 60:
        return na("仅 %d 份核验输出，方案要求 60 组" % len(files), files=len(files))
    return ok("%d 组输出逐值核验一致" % len(files), files=len(files))


# ================================================================ APP-EDA-01
def v_ed01_fir(c):
    """整数 FIR 输出是否逐值验证一致。"""
    files = c.files("qual-out-g*-*.txt")
    if not files:
        return na("缺 qual-out-g*-*.txt（FIR 输出核验未落盘）")
    bad, unmarked = [], []
    for p in files:
        t = _text(p)
        if re.search(r"MISMATCH", t, re.I):
            bad.append(os.path.basename(p))
        elif not re.search(r"\b(MATCH|OK|PASS(ED)?)\b", t, re.I):
            unmarked.append(os.path.basename(p))
    if bad:
        return no("%d 份 FIR 输出与参考不一致：%s" % (len(bad), "、".join(bad[:5])), failed=len(bad))
    if unmarked:
        return na("%d 份输出没有任何比对标记（如 %s）" % (len(unmarked), unmarked[0]))
    if len(files) < 60:
        return na("仅 %d 份核验输出，方案要求 60 组" % len(files), files=len(files))
    return ok("%d 组 FIR 输出逐值一致" % len(files), files=len(files))


# ================================================================ REL-SOAK-01
def v_re01_health(c):
    """长测期间是否出现新增 ECC、SSD 关键告警或内核崩溃。"""
    h = c.text("health.log")
    if not h.strip():
        return na("缺 health.log（全程健康记录未留存）")
    ecc = [int(x) for x in re.findall(r"ecc=(\d+)", h)]
    if not ecc:
        return na("health.log 里没有 ecc= 字段，无法判断 ECC 是否增长")
    new_ecc = max(ecc) - ecc[0]
    dm = c.text("dmesg-tail.log")
    crash = re.findall(r"(Kernel panic|Oops|BUG:|general protection fault|watchdog: BUG)", dm, re.I)
    smart = c.text("smart-after.txt")
    crit = re.findall(r"Critical Warning:\s*0x0*[1-9a-f]", smart, re.I)
    problems = []
    if new_ecc > 0:
        problems.append("新增 ECC %d 条（首末差）" % new_ecc)
    if crash:
        problems.append("内核异常：%s" % crash[0])
    if crit:
        problems.append("SSD 关键告警：%s" % crit[0])
    if problems:
        return no("健康项不通过：%s" % "；".join(problems), ecc_delta=new_ecc)
    return ok("全程 %d 条健康记录，无新增 ECC、无内核崩溃、无 SSD 关键告警" % len(ecc),
              records=len(ecc))


def v_re01_verify(c):
    """结束时的数据校验与索引逐个核验。"""
    d = c.jload("verify.json")
    if not isinstance(d, dict):
        return na("缺 verify.json（结束校验未落盘）")
    mism = d.get("mismatches") or d.get("mismatched") or []
    idx_fail = d.get("indexes_failed")
    idx_all = d.get("indexes_checked") or d.get("indexes_total")
    if d.get("ok") is False or mism or (idx_fail or 0) > 0:
        bits = []
        if mism:
            bits.append("数据不一致 %d 处" % len(mism))
        if idx_fail:
            bits.append("索引核验失败 %d 个" % idx_fail)
        if not bits:
            bits.append("校验总体结论为不通过")
        return no("结束校验不通过：%s" % "；".join(bits))
    if idx_all is None:
        return na("verify.json 缺索引核验数（indexes_checked）")
    if int(idx_all) <= 0:
        return na("索引核验数为 0，等于没核")
    return ok("数据校验一致，%d 个索引逐个核验通过" % int(idx_all), indexes=int(idx_all))


# ================================================================ REL-FAULT-01
def v_re02_loss(c):
    """确认写入是否零丢失、零损坏。"""
    files = c.files("cfg*-r*.json")
    if not files:
        return na("缺 cfg*-r*.json（故障注入结果未落盘）")
    lost = corrupt = unknown = 0
    samples = 0
    for p in files:
        d = _json(p) or {}
        l, cr = d.get("lost"), d.get("corrupted")
        if l is None and cr is None:
            unknown += 1
            continue
        samples += 1
        lost += int(l or 0)
        corrupt += int(cr or 0)
    if lost or corrupt:
        return no("确认写入出现丢失或损坏：丢失 %d、损坏 %d" % (lost, corrupt),
                  lost=lost, corrupted=corrupt)
    if unknown:
        return na("%d 份产物缺 lost/corrupted 字段" % unknown)
    if samples < 40:
        return na("仅 %d 组故障注入结果，方案要求 40 组" % samples, samples=samples)
    return ok("%d 组故障注入，确认写入零丢失零损坏" % samples, samples=samples)


def v_mm04_n(c):
    """每组批样本量是否如实报出、且同一配置各次一致。

    判据原文没改（「每组批样本量如实报出；样本不足即标为不可用」），
    改的是「谁来判」：allocbench 每份产物顶层有 batch、records[] 里每条也有
    batch，批样本量本来就在产物里，人对着 18 份 JSON 逐个数不如脚本比一遍。

    判三件事：
      1. 顶层 batch 与 records[].batch 一致——不一致说明产物自相矛盾；
      2. 同一配置各次 batch 相同——中途改批样本量等于换了测量条件，
         前后两组数不可比，混在一起算 CV 没有意义；
      3. 同一配置样本数 ≥2 才进结论；<2 次的配置标为不可用，不算通过
         （这正是判据里「样本不足即标为不可用」那句）。
    """
    files = c.files("alloc-c*-r*.json")
    if not files:
        return na("缺 alloc-c*-r*.json（分配采样未落盘）")
    per_cfg = {}
    bad_inner, bad_consist = [], []
    for p in files:
        d = _json(p) or {}
        top = d.get("batch")
        recs = d.get("records") or []
        if not recs or top in (None, 0):
            bad_inner.append("%s 未报出 batch" % os.path.basename(p))
            continue
        inner = set(str(r.get("batch")) for r in recs)
        if inner != {str(top)}:
            bad_inner.append("%s 顶层 batch=%s 与 records 里 %s 不一致" % (
                os.path.basename(p), top, "/".join(sorted(inner))))
        cfg = str(d.get("config") or "")
        per_cfg.setdefault(cfg, []).append(int(top))
    if bad_inner:
        return no("批样本量未如实报出：%s" % "；".join(bad_inner[:3]))
    for cfg, batches in sorted(per_cfg.items()):
        if len(set(batches)) > 1:
            bad_consist.append("配置 %s 各次 batch 不同（%s）" % (
                cfg, "、".join(str(x) for x in batches)))
    if bad_consist:
        return no("；".join(bad_consist[:3]))
    unusable = sorted(k for k, v in per_cfg.items() if len(v) < 2)
    usable = [k for k, v in per_cfg.items() if len(v) >= 2]
    if not usable:
        return no("全部 %d 个配置都只有 1 次采样，按判据「样本不足即标为不可用」"
                  % len(per_cfg))
    msg = "%d 个配置批样本量已如实报出（batch=%s），%d 个配置各 ≥2 次" % (
        len(per_cfg), sorted(set(x for v in per_cfg.values() for x in v)), len(usable))
    if unusable:
        msg += "；%d 个配置样本不足 2 次、已标为不可用：%s" % (
            len(unusable), "、".join(unusable[:6]))
    return ok(msg, configs=len(per_cfg), usable=len(usable), unusable=len(unusable))

# ---------------------------------------------------------------- 注册表
VERIFIERS = {
    ("CPU-BUILD-01", "artifact"): v_cp03_artifact,
    ("MEM-BANDWIDTH-01", "source"): v_mm01_source,
    ("MEM-BANDWIDTH-01", "ws"): v_mm01_ws,
    ("MEM-LATENCY-01", "window"): v_mm02_window,
    ("MEM-LATENCY-01", "interf"): v_mm02_interf,
    ("MEM-ALLOC-01", "page"): v_mm04_page,
    ("MEM-ALLOC-01", "n"): v_mm04_n,
    ("STOR-BLOCK-01", "crc"): v_io01_crc,
    ("SBX-TRAJ-01", "trace"): v_ag01_trace,
    ("SBX-RUNTIME-01", "func"): v_ag02_func,
    ("SBX-CODETASK-01", "cls"): v_ag03_cls,
    ("SBX-RL-01", "reward"): v_rl01_reward,
    ("DB-OLTP-01", "gate"): v_db02_gate,
    ("DB-KV-01", "count"): v_kv01_count,
    ("VEC-EMBED-01", "mrr"): v_ai01_mrr,
    ("STOR-ALGO-01", "correct"): v_st01_correct,
    ("STOR-CTX-01", "consist"): v_ct01_consist,
    ("HPC-LINPACK-01", "src"): v_hp01_src,
    ("HPC-LINPACK-01", "res"): v_hp01_res,
    ("APP-GRAPH-01", "correct"): v_gr01_correct,
    ("APP-FIN-01", "value"): v_fn01_value,
    ("APP-EDA-01", "fir"): v_ed01_fir,
    ("REL-SOAK-01", "health"): v_re01_health,
    ("REL-SOAK-01", "verify"): v_re01_verify,
    ("REL-FAULT-01", "loss"): v_re02_loss,
}


def get(case_id, check_id):
    return VERIFIERS.get((case_id, check_id))


def missing(checks, case_id):
    """用例里声明为 script 但没有核验器的门禁 id。"""
    return [c["id"] for c in (checks or [])
            if c.get("mode") == "script" and (case_id, c["id"]) not in VERIFIERS]


# ---------------------------------------------------------------- 对外接口
def run_all(case, evdir, baseline=None):
    """跑一条用例的全部 script 核验。

    返回 {verified: {id: bool}, verify_detail: {id: {...}}, verify_note: [str]}。
    只有得出明确结论的才进 verified；拿不到数据的进 verify_note，
    判定层据此保持 pending，不判 PASS 也不判 FAIL。
    """
    cid = (case or {}).get("id")
    checks = [c for c in ((case or {}).get("judge") or {}).get("checks") or []
              if c.get("mode") == "script"]
    out = {"verified": {}, "verify_detail": {}, "verify_note": []}
    if not checks:
        return out

    for chk in checks:
        fn = get(cid, chk["id"])
        if not fn:
            out["verify_note"].append("%s：无核验器，需补实现" % chk["id"])
            continue
        ctx = Ctx(cid, chk, evdir, baseline)
        try:
            res = fn(ctx)
        except Exception as exc:  # noqa: BLE001
            # 核验器自身出错绝不等于通过，也不把用例判失败：留 pending 并写明
            res = na("核验器异常：%s: %s" % (type(exc).__name__, exc))
        detail = {"ok": res.get("ok"), "detail": res.get("detail") or "",
                  "data": res.get("data") or {}}
        out["verify_detail"][chk["id"]] = detail
        if res.get("ok") is None:
            out["verify_note"].append("%s：%s" % (chk["id"], detail["detail"]))
        else:
            out["verified"][chk["id"]] = bool(res["ok"])
    return out


def summary(out):
    """一句话概括，用于日志。"""
    v = (out or {}).get("verified") or {}
    passed = sum(1 for x in v.values() if x)
    failed = sum(1 for x in v.values() if not x)
    pend = len((out or {}).get("verify_note") or [])
    bits = []
    if passed:
        bits.append("通过 %d" % passed)
    if failed:
        bits.append("不通过 %d" % failed)
    if pend:
        bits.append("待核 %d" % pend)
    return "核验：" + ("，".join(bits) if bits else "无")
