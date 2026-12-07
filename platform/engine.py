#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""engine.py — 计划、运行、状态机、门禁、判定、证据、封存。

一条硬规则：停载后不允许「续跑当前 Run」。
只能新建 Run，旧 Run 保留为 aborted 且带完整现场。
"""
from __future__ import annotations

import datetime, json, os, queue, sqlite3, threading, time, traceback

import baseline_v3, device_profile, drivers, evidence, executor_v3, gate, judge as judge_mod
import judge_v3, os_fit, planner_v3, probe, record, report, shot, tier

GROUP_ORDER = ["A", "B", "C", "D", "E", "F", "G"]


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Engine(object):
    def __init__(self, root, catalog):
        self.root = os.path.abspath(root)
        self.catalog = catalog
        self.cases = dict((c["id"], c) for c in catalog["cases"])
        # 判定口径由 schema 决定：v3 的五层判定与 v2 的四层不能混用，
        # 混用的后果是同一份数据判出两种结论。
        self.is_v3 = str(catalog.get("schema") or "").startswith("sandboxbenchlab.case-catalog/v3")
        # 执行顺序的组序：v3 是目录里声明的 10 个组（HW/MM/IO…），v2 是 A–G。
        # 早先用 v2 的 A–G 索引 v3 的组名，全部落到兜底值，36 项实际按编号字母序排。
        if self.is_v3 and catalog.get("groups"):
            self.group_order = [g.get("id") for g in catalog["groups"] if g.get("id")]
        else:
            self.group_order = list(GROUP_ORDER)
        self.data = os.path.join(self.root, "data")
        self.ev_root = os.path.join(self.root, "evidence")
        os.makedirs(self.data, exist_ok=True)
        os.makedirs(self.ev_root, exist_ok=True)
        self.settings = self._load_settings()
        self.devices = self._load_devices()
        # 一条连接被 HTTP 线程与执行线程同时用，会在 SQLite 里撞出
        # "bad parameter or other API misuse"（页面上就是一次 500）。
        # 每个线程各开一条连接，读写交给 WAL + busy_timeout 排队。
        self._db_path = os.path.join(self.data, "platform.db")
        self._local = threading.local()
        self.lock = threading.RLock()
        self.subs = {}
        self.history = {}
        self.stop_flag = threading.Event()
        self.run_lock = threading.Lock()
        self.current_run = None
        self.worker = None
        self._init_db()
        self._recover()

    @property
    def db(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._db_path, check_same_thread=False, timeout=20)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=20000")
            self._local.conn = conn
        return conn

    # ------------------------------------------------------------ 存储
    def _init_db(self):
        with self.db:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS plan(
              id TEXT PRIMARY KEY, name TEXT, case_ids TEXT, overrides TEXT,
              warnings TEXT, created_at TEXT);
            CREATE TABLE IF NOT EXISTS run(
              id TEXT PRIMARY KEY, plan_id TEXT, state TEXT, profile TEXT,
              started_at TEXT, finished_at TEXT, dir TEXT, summary TEXT,
              env TEXT, note TEXT);
            CREATE TABLE IF NOT EXISTS case_run(
              run_id TEXT, case_id TEXT, state TEXT, verdict TEXT, reason TEXT,
              readiness TEXT, metrics TEXT, layers TEXT, seconds REAL, seq INTEGER,
              PRIMARY KEY(run_id, case_id));
            CREATE TABLE IF NOT EXISTS round(
              run_id TEXT, case_id TEXT, seq INTEGER, state TEXT, value REAL,
              cv REAL, samples INTEGER);
            CREATE TABLE IF NOT EXISTS gate(
              run_id TEXT PRIMARY KEY, summary TEXT, items TEXT);
            CREATE TABLE IF NOT EXISTS ledger(
              id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, kind TEXT,
              case_id TEXT, detail TEXT, ts TEXT);
            """)
            # 断点续跑的状态（待确认的步骤/门禁）存在 run 上，一列 JSON。
            # 旧库升级时补列，不重建表——重建会把已有的 Run 记录清空。
            cols = [r[1] for r in self.db.execute("PRAGMA table_info(run)").fetchall()]
            if "resume" not in cols:
                self.db.execute("ALTER TABLE run ADD COLUMN resume TEXT")

    def _load_settings(self):
        path = os.path.join(self.data, "settings.json")
        defaults = {
            # 空 = 自动：报告与对比用「主机名（设备描述）」。手工填了才压过自动值。
            "dut_name": "",
            "temp_warn": 75,
            "cv_limit": 5,
            "rounds": 5,
            # 仅兜底：正常路径用设备档案派生的 recipe_gib（物理内存一半）。
            # 只有在探测读不到物理内存时才回退到这个固定值。
            "mem_recipe_gib": 16,
            "gate_temp_seconds": 10,
            "fio_dir": "/var/tmp/sandboxbenchlab-fio",
            "image": "",
            "net_peer": "",
            "ctx_service": "",
            "profile_default": "prestudy",
            "device_id": "",
            # v2.1 档位：测试规模口径。full=物理机完整，verify=验证机/虚拟机，
            # custom=在验证档骨架上逐项改。换档只改规模，不改性能判据。
            "tier_id": "verify",
            "tier_custom": {},
        }
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    defaults.update(json.load(f))
            except Exception:  # noqa: BLE001
                pass
        return defaults

    def save_settings(self, patch):
        with self.lock:
            self.settings.update(patch or {})
            with open(os.path.join(self.data, "settings.json"), "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=1)
            return self.settings

    # ------------------------------------------------------------ 设备档案
    def _devices_path(self):
        return os.path.join(self.data, "devices.json")

    def _load_devices(self):
        blank = {"active": "", "items": []}
        path = self._devices_path()
        if not os.path.exists(path):
            return blank
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict):
                return blank
            d.setdefault("active", "")
            d.setdefault("items", [])
            return d
        except Exception:  # noqa: BLE001
            return blank

    def _save_devices(self):
        with open(self._devices_path(), "w", encoding="utf-8") as f:
            json.dump(self.devices, f, ensure_ascii=False, indent=1)

    def list_devices(self):
        items = [device_profile.summarize(d) for d in self.devices["items"]]
        return {"active": self.devices["active"],
                "active_id": self.settings.get("device_id") or self.devices["active"],
                "count": len(items), "items": items}

    def get_device(self, dev_id=None):
        want = dev_id or self.settings.get("device_id") or self.devices["active"]
        for d in self.devices["items"]:
            if d.get("id") == want:
                return d
        return self.devices["items"][0] if self.devices["items"] else None

    def probe_device(self, dev_id=None, name=None, kind=None):
        """探测本机并把快照写进设备档案。

        已有档案就更新快照，保留用户改过的名字/类型/手工覆盖。
        探测放在锁外，避免一次几秒的硬件读取把整个平台卡住。
        """
        env = probe.collect(self.settings)
        now = _now()
        with self.lock:
            dev = None
            for d in self.devices["items"]:
                if (dev_id and d.get("id") == dev_id) or (not dev_id and d.get("is_local")):
                    dev = d
                    break
            if dev is None:
                dev = {
                    "id": "dev-%s" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
                    "name": name or (env.get("hostname") or "本机 %s" % env.get("arch")),
                    "kind": kind or device_profile.kind_of(env),
                    "kind_locked": bool(kind),
                    "note": "", "is_local": True, "created_at": now, "overrides": {},
                }
                self.devices["items"].append(dev)
            if name:
                dev["name"] = name
            if kind:
                dev["kind"] = kind
                dev["kind_locked"] = True
            dev["env"] = env
            dev["derived"] = device_profile.derive(env, dev.get("overrides"))
            dev["probed_at"] = now
            if not self.devices["active"]:
                self.devices["active"] = dev["id"]
            self._save_devices()
            self.settings["device_id"] = dev["id"]
            with open(os.path.join(self.data, "settings.json"), "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=1)
        return device_profile.summarize(dev)

    def update_device(self, dev_id, patch):
        patch = patch or {}
        with self.lock:
            dev = self.get_device(dev_id)
            if not dev:
                raise KeyError("device not found")
            for k in ("name", "note"):
                if patch.get(k) is not None:
                    dev[k] = patch[k]
            if patch.get("kind"):
                dev["kind"] = patch["kind"]
                dev["kind_locked"] = True
            if isinstance(patch.get("overrides"), dict):
                dev["overrides"] = patch["overrides"]
            if dev.get("env"):
                # 手工覆盖改了派生量，立刻重算，让页面上的数值与调参依据一致
                dev["derived"] = device_profile.derive(dev["env"], dev.get("overrides"))
            if patch.get("activate"):
                self.devices["active"] = dev["id"]
                self.settings["device_id"] = dev["id"]
                with open(os.path.join(self.data, "settings.json"), "w", encoding="utf-8") as f:
                    json.dump(self.settings, f, ensure_ascii=False, indent=1)
            self._save_devices()
            out = device_profile.summarize(dev)
            out["overrides"] = dev.get("overrides") or {}
            out["active"] = self.devices["active"] == dev["id"]
            return out

    def device_for_run(self):
        """取本次 Run 用的设备档案；一台都没有时，当场探测建一条。"""
        dev = self.get_device()
        if not dev:
            self.probe_device()
            dev = self.get_device()
        return dev

    def effective_spec(self, env, dev=None):
        """本次运行的「有效规格」= 设备派生 ∩ 档位上限。

        返回 (derived, eff, view)：
          derived  纯设备物理量（用于文案、合理性校验）
          eff      档位有效规格（含 scale / strict / binding）
          view     两者合并后的视图，device_profile.tune_case 只认这个
        """
        env = env or {}
        derived = device_profile.derive(env, (dev or {}).get("overrides"))
        eff = tier.effective(self.settings.get("tier_id") or "verify", derived,
                             self.settings.get("tier_custom") or {})
        return derived, eff, tier.device_view(derived, eff)

    def device_detail(self, dev_id=None):
        dev = self.get_device(dev_id)
        if not dev:
            return None
        out = device_profile.summarize(dev)
        out["overrides"] = dev.get("overrides") or {}
        out["active"] = self.devices["active"] == dev.get("id")
        env = dev.get("env") or {}
        out["note"] = dev.get("note") or ""
        # 下次运行会用的设备标识，页面直接显示出来，省得跑完才发现名字不对
        out["dut_label"] = device_profile.dut_label(env, dev, self.settings)["label"]
        out["env_brief"] = dict((k, env.get(k)) for k in (
            "arch", "os", "kernel", "hostname", "vendor", "product", "cpu_model",
            "cpus", "cpus_logical", "cpus_physical", "cpus_smt", "cpus_quota",
            "mem_total_gib", "mem_avail_gib", "swap_total_gib", "numa_nodes",
            "is_vm", "env_class", "probed_at"))
        out["capabilities"] = env.get("capabilities") or {}
        out["derived"] = dev.get("derived") or {}
        out["params_preview"] = self._device_param_preview(dev, env)
        out["tier"] = tier.summary(dev.get("derived") or {}, self.settings.get("tier_id") or "verify",
                                   self.settings.get("tier_custom") or {})
        return out

    def _device_param_preview(self, dev, env=None):
        """把这套设备 + 当前档位会改成什么样，摆在页面上让人一眼看到。"""
        d = dev.get("derived") or {}
        if not d:
            return []
        # 预览必须走与真实运行同一条路径：设备派生 → 档位取 min → 两步调参。
        # 早先这里直接用 dev["derived"]，结果设置页显示 8 档、实跑只有 2 档。
        derived = dict(d)
        if env:
            derived = device_profile.derive(env, dev.get("overrides"))
        spec = tier.effective(self.settings.get("tier_id") or "verify", derived,
                              self.settings.get("tier_custom") or {})
        view = tier.device_view(derived, spec)
        rows = []
        # 原先固定写死 6 条 v2 编号（SB-A01…SB-D01），换到 v3 的 36 项后全部匹配不上，
        # 设备详情页的参数预览会变成空表。改成沿用例库顺序取前 8 条，编号体系再变也不用改这里。
        for cid in [c.get("id") for c in (self.catalog.get("cases") or [])][:8]:
            c = self.cases.get(cid)
            if not c:
                continue
            tuned = device_profile.tune_case(tier.scale_case(c, spec), view)
            base = c.get("params") or {}
            arg_from = base.get("arg")
            # 占位符（{{DURATION}} 这类）是给引擎看的，页面上显示「默认」更好读
            if isinstance(arg_from, str) and arg_from.startswith("{{"):
                arg_from = "默认"
            rows.append({
                "case": cid, "name": c.get("name"),
                "arg_from": arg_from, "arg_to": (tuned.get("params") or {}).get("arg"),
                "repeats_from": c.get("default_repeats"),
                "repeats_to": tuned.get("default_repeats"),
                "checks": [{"k": x.get("k"), "op": x.get("op"), "v": x.get("v"),
                            "msg": x.get("msg")}
                           for x in ((tuned.get("params") or {}).get("checks") or [])],
            })
        return rows

    def _recover(self):
        """崩溃后：跑到一半的 Run 一律标 aborted，保留现场，不续跑。

        `paused` 不在此列：它是**主动停下来等人**的稳定状态，线程退出了但现场完好，
        平台重启后仍然可以从断点确认继续。把它也标成 aborted 等于让人白等一场。
        """
        with self.db:
            self.db.execute("UPDATE run SET state='aborted', note='平台重启时该 Run 未完成，"
                            "按规则不续跑，现场保留' WHERE state IN ('queued','gating','running','stopping','auditing')")

    # ------------------------------------------------------------ 计划
    def create_plan(self, name, case_ids, overrides=None, env=None):
        ids = [c for c in case_ids if c in self.cases]
        warnings = []
        if self.is_v3:
            # v3 的「计划」警告看的是能不能落地，不是 v2 的组别完整性：
            # 跑不了的、清单没确认的、登记值没填的，开跑前就该说清楚。
            pv = planner_v3.build(ids, self.cases, env or {"capabilities": {}},
                                  baseline_check=self._baseline_gap,
                                  group_order=self.group_order)
            s = pv["summary"]
            if s["blocked"]:
                warnings.append("本机跑不了 %d 条：%s" % (
                    len(s["blocked"]), "、".join(x["id"] for x in s["blocked"])))
            if s["pending_matrix"]:
                warnings.append("%d 条配置清单未确认，开测前须导入并逐项确认" % len(s["pending_matrix"]))
            if s["pending_baseline"]:
                warnings.append("%d 条缺开测登记值：%s" % (
                    len(s["pending_baseline"]), "、".join(x["id"] for x in s["pending_baseline"])))
            if s["human_steps"]:
                warnings.append("本轮有 %d 处需人工确认，跑到该步会暂停等确认" % s["human_steps"])
            if s["long_hint"]:
                warnings.append("长时段用例 %d 条，需单独留窗口：%s" % (
                    len(s["long_hint"]), "、".join(x["id"] for x in s["long_hint"][:6])))
        else:
            groups = set(self.cases[c]["group"] for c in ids)
            if groups & set("CDG") and "A" not in groups:
                warnings.append("包含 C/D 组但未选 A 组：基础测试缺失，结论将判 LIMITED")
            if "F" in groups and len(groups) > 1:
                warnings.append("F 组为收口项，建议整轮执行后单独跑")
        pid = "p-%s" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        with self.db:
            self.db.execute("INSERT INTO plan(id,name,case_ids,overrides,warnings,created_at)"
                            " VALUES(?,?,?,?,?,?)",
                            (pid, name or "未命名计划", json.dumps(ids),
                             json.dumps(overrides or {}), json.dumps(warnings), _now()))
        return self.get_plan(pid)

    def plan_preview(self, case_ids, env=None):
        """开跑前的执行轮廓（不执行任何命令）。

        env 由调用方传当前缓存的环境快照；没传就现探测——预览里的
        「本机跑不了哪几条」必须来自真实能力，不能靠猜。
        """
        if env is None:
            env = probe.collect(self.settings)
        return planner_v3.build(case_ids, self.cases, env,
                                baseline_check=self._baseline_gap,
                                group_order=self.group_order)

    def _baseline_gap(self, cid):
        """只报必填项。登记表里注明「可选」的键缺失不算缺口，否则预览上
        每条都挂个红字，真正要登记的反而看不见。"""
        need = baseline_v3.REQUIRED.get(cid) or {}
        if not need:
            return ""
        cur = baseline_v3.load(self.ev_root, cid)
        missing = [k for k, desc in need.items()
                   if cur.get(k) in (None, "", [], {}) and "可选" not in str(desc)]
        return ("缺登记值：%s" % "、".join(missing)) if missing else ""

    def get_plan(self, pid):
        row = self.db.execute("SELECT * FROM plan WHERE id=?", (pid,)).fetchone()
        if not row:
            return None
        return {"id": row["id"], "name": row["name"],
                "case_ids": json.loads(row["case_ids"]),
                "overrides": json.loads(row["overrides"] or "{}"),
                "warnings": json.loads(row["warnings"] or "[]"),
                "created_at": row["created_at"]}

    def list_plans(self):
        rows = self.db.execute("SELECT id FROM plan ORDER BY created_at DESC LIMIT 50").fetchall()
        return [self.get_plan(r["id"]) for r in rows]

    # ------------------------------------------------------------ 运行
    def create_run(self, plan_id, profile=None, opt_in=False):
        plan = self.get_plan(plan_id)
        if not plan:
            raise KeyError("plan not found")
        rid = "r-%s" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        with self.db:
            self.db.execute("INSERT INTO run(id,plan_id,state,profile,started_at,dir,summary,env,note)"
                            " VALUES(?,?,?,?,?,?,?,?,?)",
                            (rid, plan_id, "queued", profile or self.settings["profile_default"],
                             _now(), "", "{}", "{}", ""))
        self.emit(rid, "state", {"state": "queued", "msg": "已入队"})
        t = threading.Thread(target=self._run_wrapper, args=(rid, plan, opt_in), daemon=True)
        t.start()
        return self.get_run(rid, brief=True)

    def _resume_wrapper(self, rid, plan, info):
        try:
            if not self.run_lock.acquire(blocking=False):
                self.emit(rid, "log", {"line": "排队中：上一轮仍在收尾，等它结束后自动继续"})
                self.run_lock.acquire()
            try:
                self._execute(rid, plan, bool(info.get("opt_in")), resume=info)
            finally:
                self.run_lock.release()
        except Exception as exc:  # noqa: BLE001
            detail = traceback.format_exc()
            self.emit(rid, "error", {"msg": str(exc), "detail": detail[-800:]})
            with self.db:
                self.db.execute("UPDATE run SET state='aborted', finished_at=?, note=? WHERE id=?",
                                (_now(), "续跑异常：%s" % exc, rid))
            self._close_subs(rid)

    def resume_run(self, rid, confirm=None, note=""):
        """给暂停中的本轮补上人工结论，从断点继续。

        confirm 的键随暂停类型不同：
          step  → {步骤号: True/False}；必须给出该步结论，缺了不接
          gate  → {检查项 id: True/False}；可以只确认一部分，剩下的仍算未确认
        """
        row = self.db.execute("SELECT * FROM run WHERE id=?", (rid,)).fetchone()
        if not row:
            raise KeyError("run not found")
        if row["state"] != "paused":
            raise ValueError("该轮不在等待人工确认（当前状态 %s）" % row["state"])
        info = json.loads(row["resume"] or "{}")
        confirm = dict(confirm or {})

        if info.get("kind") == "step":
            no = str((info.get("step") or {}).get("no") or "")
            hit = [v for k, v in confirm.items() if str(k) == no]
            if not hit:
                raise ValueError("缺少第 %s 步的结论（通过 / 不通过）" % no)
            info.setdefault("confirm", {})[no] = bool(hit[0])
            info.setdefault("notes", []).append({
                "step": no, "ok": bool(hit[0]), "note": note, "at": _now()})
        else:
            for k, v in confirm.items():
                info.setdefault("human_confirm", {})[k] = bool(v)
            info.setdefault("notes", []).append({
                "gate": sorted(str(k) for k in confirm), "note": note, "at": _now()})

        plan = self.get_plan(row["plan_id"])
        if not plan:
            raise KeyError("plan not found")
        with self.db:
            self.db.execute("UPDATE run SET state='queued', resume=? WHERE id=?",
                            (json.dumps(info, ensure_ascii=False), rid))
        self.emit(rid, "state", {"state": "queued", "msg": "已收到人工结论，准备从断点继续"})
        threading.Thread(target=self._resume_wrapper, args=(rid, plan, info),
                         daemon=True).start()
        return self.get_run(rid, brief=True)

    def _run_wrapper(self, rid, plan, opt_in):
        try:
            if not self.run_lock.acquire(blocking=False):
                # 上一轮还在收尾（报告/封存）时新 Run 会静默停在 queued，
                # 从页面上看就是「点了开始没反应」。这里明确说一句在等什么。
                self.emit(rid, "log", {"line": "排队中：上一轮仍在收尾，等它结束后自动开始"})
                self.run_lock.acquire()
            try:
                self._execute(rid, plan, opt_in)
            finally:
                self.run_lock.release()
        except Exception as exc:  # noqa: BLE001
            detail = traceback.format_exc()
            self.emit(rid, "error", {"msg": str(exc), "detail": detail[-800:]})
            with self.db:
                self.db.execute("UPDATE run SET state='aborted', finished_at=?, note=? WHERE id=?",
                                (_now(), "平台异常：%s" % exc, rid))
            self._close_subs(rid)

    def _execute(self, rid, plan, opt_in, resume=None):
        row = self.db.execute("SELECT profile,dir,env FROM run WHERE id=?", (rid,)).fetchone()
        profile = row["profile"] if row else "prestudy"
        self.current_run = rid
        self.stop_flag.clear()

        if resume:
            # 续跑沿用本轮的环境快照与门禁结论：重跑一次环境探测既慢，
            # 也会让「第 3 条用例之前的环境」和「之后的环境」变成两份不同的记录。
            run_dir = row["dir"] if row else ""
            if not run_dir or not os.path.isdir(run_dir):
                raise RuntimeError("断点续跑找不到本轮证据目录：%s" % (run_dir or "空"))
            store = evidence.Store(run_dir)
            env = json.loads((row["env"] if row else "") or "{}")
            try:
                with open(os.path.join(run_dir, "10-gate", "gate.json"), encoding="utf-8") as f:
                    g = json.load(f)
            except (OSError, ValueError):
                # 门禁文件丢了不影响续跑：后面不再用 g 判阻断，只用来出报告
                g = {"items": [], "pass": 0, "warn": 0, "fail": 0, "na": 0, "blocking": 0}
            with self.db:
                self.db.execute("UPDATE run SET state='running' WHERE id=?", (rid,))
            self.emit(rid, "state", {"state": "running", "msg": "从断点继续（沿用本轮环境快照与门禁结果）"})
            self.emit(rid, "log", {"line": "续跑：%s" % (
                "承接第 %s 步的人工结论" % ((resume.get("step") or {}).get("no"))
                if resume.get("kind") == "step" else
                "承接 %s 的门禁确认，重判后继续" % resume.get("case_id"))})
        else:
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            run_dir = os.path.join(self.ev_root, "r-%s" % stamp)
            store = evidence.Store(run_dir)
            with self.db:
                self.db.execute("UPDATE run SET state='gating', dir=? WHERE id=?", (run_dir, rid))
            self.emit(rid, "state", {"state": "gating", "msg": "环境探测与门禁"})

            env = probe.collect(self.settings)
            dev = self.device_for_run()
            derived, eff, view = self.effective_spec(env, dev)
            env["device"] = {
                "id": (dev or {}).get("id"),
                "name": (dev or {}).get("name"),
                "kind": (dev or {}).get("kind"),
                "kind_label": device_profile.KIND_LABEL.get((dev or {}).get("kind")),
                "derived": view,
                "tier": eff["tier"],
                "tier_name": eff["tier_name"],
                "strict": eff["strict"],
                "spec": eff,
                "fit": tier.fitness(derived, eff["tier"]),
            }
            # 设备标识在开跑时定一次，随环境快照落证据：报告、Word、附件包、对比都读它，
            # 之后改设置不会把已跑过的记录改名。
            env["dut"] = device_profile.dut_label(env, dev or {}, self.settings)
            store.put("00-pre/env.json", env)
            store.put("00-pre/tier.json", {"tier": eff["tier"], "name": eff["tier_name"],
                                           "scale": eff["scale"], "binding": eff["binding"],
                                           "require": tier.get(eff["tier"])["require"],
                                           "device": eff["device"],
                                           "fit": env["device"]["fit"]})
            store.put("00-pre/catalog.json", {"count": len(self.cases),
                                              "ids": [self.cases[c]["id"] for c in plan["case_ids"]]})
            with self.db:
                self.db.execute("UPDATE run SET env=? WHERE id=?", (json.dumps(env), rid))
            self.emit(rid, "gate", {"phase": "start", "cpus": env["cpus"], "env_class": env["env_class"]})
            self.emit(rid, "log", {"line": "档位 %s：单沙箱 %d 核/%dGiB，密度 %s 档，池化 %d 次，长测 %ds%s" % (
                eff["tier_name"], eff["scale"]["sb_cpus"], eff["scale"]["sb_mem_gib"],
                eff["scale"]["density_cap"], eff["scale"]["pool_n"], eff["scale"]["soak_s"],
                "" if eff["strict"] else "（非严格档：体检项不阻断）")})

            g = gate.run_gates(env, os.path.join(run_dir, "10-gate"), self.settings, profile,
                               tier=eff)
            store.put("10-gate/gate.json", g)
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO gate(run_id,summary,items) VALUES(?,?,?)",
                                (rid, json.dumps({k: g.get(k) for k in (
                                    "pass", "warn", "fail", "na", "profile", "tier",
                                    "tier_name", "strict", "downgraded")}),
                                 json.dumps(g["items"])))
            for item in g["items"]:
                self.emit(rid, "gate.item", item)
            if g["blocking"] > 0:
                self.emit(rid, "state", {"state": "aborted", "msg": "门禁未通过（%d 项 FAIL）" % g["blocking"]})
                with self.db:
                    self.db.execute("UPDATE run SET state='aborted', finished_at=?, note=? WHERE id=?",
                                    (_now(), "门禁未通过", rid))
                self._ledger(rid, "gate_fail", "", "门禁 %d 项 FAIL" % g["blocking"])
                self._finalize(rid, run_dir, store, plan, env, g, profile, aborted=True)
                return

            with self.db:
                self.db.execute("UPDATE run SET state='running' WHERE id=?", (rid,))
            self.emit(rid, "state", {"state": "running", "msg": "门禁通过或环境豁免，开始执行"})

        monitor_stop = threading.Event()
        mon = threading.Thread(target=self._monitor, args=(rid, monitor_stop), daemon=True)
        mon.start()

        ids = planner_v3.order_cases(plan["case_ids"], self.cases, self.group_order)
        total = len(ids)
        start_i = 0
        if resume:
            try:
                start_i = ids.index(resume.get("case_id"))
            except ValueError:
                start_i = 0
        paused = False
        for i, cid in enumerate(ids):
            if self.stop_flag.is_set():
                break
            if i < start_i:
                continue
            case = self.cases[cid]
            cur = resume if (resume and cid == resume.get("case_id")) else None

            # 门禁级确认：命令早就跑完了，只差人看一眼。不重跑，直接拿执行快照重判，
            # 否则「确认一下」要付出一条用例几小时的重跑代价。
            if cur and cur.get("kind") == "gate":
                self._regrade(rid, case, os.path.join(run_dir, "20-run", cid), cur, i, total)
                continue

            out = self._run_case(rid, case, store, env, plan, profile, opt_in,
                                 i, total, resume=cur)
            if out and out.get("paused"):
                paused = True
                break
        monitor_stop.set()

        if paused:
            # 不进入审计、不封存：现场还要动（插线、插盘、看屏幕），
            # 这时候生成报告等于把「还没人看过」写成结论。
            self.emit(rid, "state", {"state": "paused", "msg": "等待人工确认，确认后从断点继续"})
            return

        if self.stop_flag.is_set():
            # 停止时被杀的脚本没有机会执行自己的 podman rm，
            # 这里兜底清一遍，避免残留容器把下一轮门禁 G11 顶成 FAIL。
            try:
                removed, left, names = gate.cleanup_sandbox(env)
                if removed or left:
                    msg = "停止后清理：删除 %d 个残留沙箱%s" % (
                        removed, ("，仍有 %d 个未清掉（%s）" % (left, "、".join(names[:3]))) if left else "")
                    self.emit(rid, "log", {"line": msg})
                    store.put("15-cleanup/cleanup.json",
                              {"removed": removed, "left": left, "names": names})
                    self._ledger(rid, "cleanup", "", msg)
            except Exception as exc:  # noqa: BLE001
                self.emit(rid, "log", {"line": "停止后清理失败：%s" % exc})

        with self.db:
            state = "aborted" if self.stop_flag.is_set() else "auditing"
            self.db.execute("UPDATE run SET state=? WHERE id=?", (state, rid))
        self.emit(rid, "state", {"state": state, "msg": "停载" if self.stop_flag.is_set() else "进入审计"})
        self._finalize(rid, run_dir, store, plan, env, g, profile, aborted=self.stop_flag.is_set())

    def _run_case(self, rid, case, store, env, plan, profile, opt_in, idx, total, resume=None):
        cid = case["id"]
        caps = env["capabilities"]
        state, reasons, missing = probe.readiness(case, caps, env.get("assets"))
        seq = idx + 1
        self.emit(rid, "case.start", {"case": cid, "name": case["name"], "seq": seq,
                                      "total": total, "readiness": state,
                                      "reasons": probe.reason_text(caps, reasons, env.get("assets")),
                                      "resume": bool(resume)})
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO case_run(run_id,case_id,state,verdict,reason,"
                            "readiness,metrics,layers,seconds,seq) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (rid, cid, "running", "", "", state, "{}", "{}", 0, seq))

        if state == "BLOCKED":
            reason = (case.get("params") or {}).get("reason") or probe.reason_text(caps, missing, env.get("assets"))
            self._finish_case(rid, cid, "blocked", "BLOCKED", reason, state, {}, {}, 0.0)
            self._ledger(rid, "blocked", cid, reason)
            return
        if (case.get("params") or {}).get("opt_in") and not opt_in:
            self._finish_case(rid, cid, "not_run", "NOT_RUN", "长测项未勾选", state, {}, {}, 0.0)
            return

        # 两步调参，顺序不能反：
        #   1) tier.scale_case 按档位改「规模」（密度阶梯、并发数、长测时长、重复轮数）
        #   2) device_profile.tune_case 对齐「判据」（max_density、配方、余量门槛、逐档保持率）
        # 先有规模再有判据，否则判据会按旧规模展开，出现 arg 是 4 档、判据还在等 8 档。
        dev_env = env.get("device") or {}
        spec = dev_env.get("spec") or {}
        if not spec:
            _d, spec, view = self.effective_spec(env)
            dev_env["derived"] = view
        derived = dev_env.get("derived") or device_profile.derive(env)
        tuning = []
        case_s = tier.scale_case(case, spec, tuning)
        case_t = device_profile.tune_case(case_s, derived, tuning)
        # 3) os_fit 按本机发行版族（rhel/debian/suse）与架构改写「怎么装」：
        #    包管理器、包名、发行版专属路径。放在档位之后是必须的——验证档
        #    常把整行装包换成工具检查，先做发行版换算等于改一段马上要被替掉的命令。
        case_o, os_notes = os_fit.apply(case_t, env)
        if os_notes:
            self.emit(rid, "log", {"case": cid, "line": "按本机适配（%s）：%s" % (
                os_fit.family_text(env), "；".join(os_notes))})
        if tuning:
            if self.is_v3:
                # v3 的改动是「命令里的字面串」，一条就有几十个字符，逐条展开
                # 会把实时日志刷满。用 catalog 里的口径说明一句话说清本档改了什么。
                note = case_t.get("_fit_note") or "规模已按本档调整"
                self.emit(rid, "log", {"case": cid, "line": "按%s适配 %d 处：%s" % (
                    dev_env.get("tier_name") or "档位", len(tuning), note)})
            else:
                brief = "；".join("%s %s→%s" % (t["key"].split(".")[-1], t["from"], t["to"])
                                 for t in tuning)
                self.emit(rid, "log", {"case": cid, "line": "按%s适配 %d 处：%s" % (
                    dev_env.get("tier_name") or "档位", len(tuning), brief)})

        overrides = dict(plan.get("overrides") or {})
        case_dir = store.ensure("20-run", cid)
        soak_base, carried = self._soak_carry(cid, case, profile, case_dir)
        if carried:
            self.emit(rid, "log", {"case": cid,
                                   "line": "长测断点：继承 %s 已累计 %ds，本次从该进度续算" % (
                                       carried["from_run"], carried["elapsed_s"])})
        ctx = {
            "env": env, "evidence_root": store.root, "run_id": rid,
            # 已登记基线（baseline/<cid>.json）放在证据根下，与 run 目录平级；
            # evidence_root 是本次 run 目录，两者不能混用。
            "baseline_root": self.ev_root,
            "case_dir": case_dir, "profile": profile, "overrides": overrides,
            "rounds": case_t.get("default_repeats") or 1, "opt_in": opt_in,
            "soak_base_s": soak_base,
            "soak_required_s": judge_mod.required_s(judge_mod.resolve(case_t), profile) or 0,
            "stop": lambda: self.stop_flag.is_set(),
            "emit": lambda etype, payload: self.emit(rid, etype, payload),
            # 断点续跑：步骤确认累积在这份 resume 里，执行器据此跳过已跑步骤
            "resume": bool(resume and resume.get("kind") == "step"),
            "confirm": dict((resume or {}).get("confirm") or {}),
            "human_gate": dict((resume or {}).get("human_confirm") or {}),
        }
        t0 = time.time()
        try:
            result = drivers.run_case(case_o, ctx)
        except Exception as exc:  # noqa: BLE001
            result = {"exec_ok": False, "metrics": {}, "rounds": [],
                      "error": "驱动异常：%s" % exc}
        secs = round(time.time() - t0, 2)

        if result.get("interrupted"):
            # 被「停止本轮」打断的用例：进程是我们自己杀的，rc=-9 不是结论。
            # 记 NOT_RUN，不进 PASS/FAIL 统计，避免停止动作本身污染判定。
            self._finish_case(rid, cid, "not_run", "NOT_RUN",
                              "本轮被人工停止，该条未执行完，不参与判定",
                              state, {}, {}, secs)
            self._ledger(rid, "interrupted", cid, "停止时该条正在执行，未完成")
            self.emit(rid, "case.end", {"case": cid, "verdict": "NOT_RUN",
                                        "reason": "本轮被停止，未执行完", "seq": seq, "total": total})
            return

        params = drivers.resolve_params(case_t, env, overrides)
        checks = drivers.eval_checks(params.get("checks"), result.get("metrics") or {})
        # 软件类缺口（node/java/gcc）与硬件类缺口分开报：前者补装即可，不该降结论
        labs = [(x, probe.CAP_LABEL.get(x, x)) for x in reasons]
        result["degrade"] = [lab for _, lab in labs]
        result["degrade_hard"] = [lab for x, lab in labs if x not in probe.SOFT_CAPS]
        result["degrade_soft"] = [lab for x, lab in labs if x in probe.SOFT_CAPS]
        det = (self._decide_v3(case_t, result, state,
                               (env.get("device") or {}).get("tier")) if self.is_v3
               else drivers.decide(case_t, result, checks, state, profile))

        # 停在人工步骤：没有实测值可写，转 paused 等确认。
        # 这一步必须在写 metrics.json 之前——把「等人判断」写成一份指标记录，
        # 后面重判时分不清哪些数是真跑出来的、哪些是停之前跑了一半的。
        if self.is_v3 and det.get("pending_human"):
            ph = det["pending_human"]
            self._finish_case(rid, cid, "not_run", "NOT_RUN", det["reason"], state, {}, {}, secs)
            self.emit(rid, "case.end", {"case": cid, "verdict": "NOT_RUN",
                                        "reason": det["reason"], "seq": seq, "total": total})
            self._pause(rid, {"kind": "step", "case_id": cid, "index": idx, "step": ph,
                              "confirm": dict((resume or {}).get("confirm") or {}),
                              "human_confirm": dict((resume or {}).get("human_confirm") or {})},
                        opt_in)
            return {"paused": True}

        for r in result.get("rounds") or []:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO round(run_id,case_id,seq,state,value,cv,samples)"
                                " VALUES(?,?,?,?,?,?,?)",
                                (rid, cid, r.get("seq", 0), r.get("state", ""),
                                 r.get("value") or 0, (result.get("metrics") or {}).get("cv") or 0,
                                 len(r.get("samples") or [])))

        # 测试结果截图：趁证据目录还可写，把原始输出渲染成 PNG。
        # 截图放在用例目录下，跟着证据一起封存、一起进附件包；
        # 生成失败（缺 Pillow / 字体）只降级为文本摘录，不影响判定。
        shots = []
        if result.get("rounds") or result.get("exec_ok"):
            try:
                shots = shot.shots_for_case(case_dir, os.path.join(case_dir, "shots"), cid)
            except Exception as exc:  # noqa: BLE001
                self.emit(rid, "log", {"case": cid, "line": "截图生成失败（按文本记录）：%s" % exc})
                shots = []

        store.put("20-run/%s/metrics.json" % cid,
                  {"metrics": result.get("metrics"), "checks": checks, "verdict": det,
                   "rounds": result.get("rounds"), "error": result.get("error"),
                   "readiness": state, "params": params, "tuning": tuning,
                   "tier": dev_env.get("tier"), "tier_name": dev_env.get("tier_name"),
                   "device": (env.get("device") or {}).get("id"),
                   "verified": result.get("verified") or {},
                   "human_confirmed": result.get("human_confirmed") or {},
                   "exec_ok": result.get("exec_ok"), "halted": result.get("halted"),
                   "shots": shots})

        self._finish_case(rid, cid, "done", det["verdict"], det["reason"], state,
                          result.get("metrics") or {},
                          {**det.get("layers", {}), "limits": det.get("limits"),
                           "judge": det.get("judge"), "carried": carried or None}, secs)
        self.emit(rid, "case.end", {"case": cid, "verdict": det["verdict"],
                                    "reason": det["reason"], "seq": seq, "total": total})
        if det["verdict"] == "FAIL":
            self._ledger(rid, "fail", cid, det["reason"])

        # 门禁级人工确认：用例跑完了，但有些判据只能人看（许可、窗口期、对端、GPU 在位）。
        # 现场还热着的时候问，比三小时后再翻记录问靠谱——这也正是「现场在，
        # 结论才可信」的意思，而不是把没人看过的项默默算成 LIMITED 交出去。
        if self._pause_for_human_gates(rid, case, cid, idx, det, resume, opt_in):
            return {"paused": True}

    def _pause_for_human_gates(self, rid, case, cid, idx, det, resume, opt_in):
        if not self.is_v3 or det.get("verdict") not in ("PASS", "LIMITED"):
            return False
        checks = [c for c in (case.get("judge") or {}).get("checks") or []
                  if c.get("mode") == "human"]
        if not checks:
            return False
        done = dict((resume or {}).get("human_confirm") or {})
        waiting = [{"id": c["id"], "msg": c.get("msg") or "", "layer": c.get("layer")}
                   for c in checks if c["id"] not in done]
        if not waiting:
            return False
        self._pause(rid, {"kind": "gate", "case_id": cid, "index": idx,
                          "human": waiting, "human_confirm": done,
                          "confirm": dict((resume or {}).get("confirm") or {})}, opt_in)
        return True

    def _pause(self, rid, info, opt_in):
        """挂起本轮等人工确认。只改状态、不封存、不出报告。"""
        info["at"] = _now()
        info["opt_in"] = bool(opt_in)
        with self.db:
            self.db.execute("UPDATE run SET state='paused', resume=? WHERE id=?",
                            (json.dumps(info, ensure_ascii=False), rid))
        if info.get("kind") == "step":
            st = info.get("step") or {}
            detail = "第 %s 步需人工确认：%s" % (st.get("no"), st.get("act"))
        else:
            hs = info.get("human") or []
            detail = "%d 条门禁需人工确认：%s" % (len(hs), "、".join(x.get("id") or "" for x in hs))
        self._ledger(rid, "pause", info.get("case_id") or "", detail)
        self.emit(rid, "pause", {"kind": info.get("kind"), "case": info.get("case_id"),
                                 "step": info.get("step"), "human": info.get("human"),
                                 "msg": detail})

    def _regrade(self, rid, case, case_dir, resume, idx, total):
        """门禁级确认后重判：命令不再跑，只拿执行快照重算一次判定。"""
        cid = case["id"]
        seq = idx + 1
        rec = executor_v3.load_rec(case_dir)
        row = self.db.execute("SELECT readiness,seconds FROM case_run"
                              " WHERE run_id=? AND case_id=?", (rid, cid)).fetchone()
        readiness = (row["readiness"] if row else "READY") or "READY"
        secs = (row["seconds"] if row else 0) or 0
        if not rec:
            reason = "找不到该用例的执行快照，无法只凭人工确认重判；须重跑该条"
            self._finish_case(rid, cid, "not_run", "NOT_RUN", reason, readiness, {}, {}, secs)
            self.emit(rid, "case.end", {"case": cid, "verdict": "NOT_RUN",
                                        "reason": reason, "seq": seq, "total": total})
            return
        rec["human_confirmed"] = dict(resume.get("human_confirm") or {})
        det = self._decide_v3(case, rec, readiness)
        mp = os.path.join(case_dir, "metrics.json")
        try:
            with open(mp, encoding="utf-8") as f:
                m = json.load(f)
            m["verdict"] = det
            m["human_confirmed"] = rec["human_confirmed"]
            with open(mp, "w", encoding="utf-8") as f:
                json.dump(m, f, ensure_ascii=False, indent=1)
        except (OSError, ValueError):
            pass
        self._finish_case(rid, cid, "done", det["verdict"], det["reason"], readiness,
                          rec.get("metrics") or {},
                          {**det.get("layers", {}), "judge": det.get("judge")}, secs)
        self.emit(rid, "case.end", {"case": cid, "verdict": det["verdict"],
                                    "reason": det["reason"], "seq": seq, "total": total})
        self.emit(rid, "log", {"case": cid, "line": "门禁确认后重判：%s（%s）" % (
            det["verdict"], det["reason"][:120])})

    def _soak_carry(self, cid, case, profile, case_dir):
        """长测断点累计。

        规则：不续跑旧 Run（旧 Run 一律 aborted、现场封存），但允许新 Run
        继承此前会话已跑够的时长——否则 24h 类用例永远跑不完，中断一次就归零。
        继承时把来源写进 case_dir，报告里必须能看出「这个时长是几段拼起来的」。
        """
        cfg = judge_mod.resolve(case)
        if cfg.get("kind") != "soak":
            return 0, None
        need = judge_mod.required_s(cfg, profile)
        best = None
        try:
            names = sorted(os.listdir(self.ev_root))
        except OSError:
            return 0, None
        for name in names:
            p = os.path.join(self.ev_root, name, "20-run", cid, "checkpoint.json")
            if not os.path.exists(p):
                continue
            try:
                with open(p, encoding="utf-8") as f:
                    ck = json.load(f)
                el = float(ck.get("elapsed_s") or 0)
            except Exception:  # noqa: BLE001
                continue
            if el <= 0:
                continue
            # 上一轮已经跑满并出过结论的，重跑重新计时，不继承
            if ck.get("done") and need and el >= need:
                continue
            if best is None or el > best["elapsed_s"]:
                best = {"elapsed_s": el, "run_dir": name}
        if not best:
            return 0, None
        carried = {"from_run": best["run_dir"], "elapsed_s": int(best["elapsed_s"]),
                   "required_s": int(need or 0), "profile": profile}
        try:
            with open(os.path.join(case_dir, "checkpoint_carried.json"), "w", encoding="utf-8") as f:
                json.dump(carried, f, ensure_ascii=False, indent=1)
        except Exception:  # noqa: BLE001
            pass
        return int(best["elapsed_s"]), carried

    def _decide_v3(self, case, result, readiness, tier_id=None):
        """v3 判定：五层门禁 + 六状态，交给 judge_v3。

        有两种情况在进 judge 之前就要拦下，否则会被误判成 FAIL：
          - 停在人工步骤上：既不是失败也不是通过，记 NOT_RUN、不给结论；
          - 环境阻塞：BLOCKED，不拿「跑出来的空指标」去比阈值。
        """
        rec = dict(result or {})

        ph = rec.get("pending_human")
        if ph:
            return {"verdict": "NOT_RUN", "conclusive": False,
                    "reason": "等待人工确认（第 %s 步：%s）" % (ph.get("no"), ph.get("act")),
                    "checks": [], "metrics": rec.get("metrics") or {},
                    "layers": {}, "pending_human": ph}

        blocked = rec.get("blocked")
        if blocked:
            return {"verdict": "BLOCKED", "conclusive": False,
                    "reason": blocked, "checks": [], "metrics": {},
                    "layers": {}}

        axes = self.catalog.get("axes") or {}
        # 判据阈值按档位取：验证档每配置只有 3 次样本，CV 的估计本身就不稳，
        # 用完整档的 5% 去卡它，卡住的往往是样本量而不是设备。档位口径写在
        # catalog 的 axes.repeat_policy.by_tier 里，代码只负责选，不硬编码数字。
        pol = dict(axes.get("repeat_policy") or {})
        over = (pol.pop("by_tier", None) or {}).get(
            tier_id or ((getattr(self, "settings", None) or {}).get("tier_id")) or "verify")
        if over:
            pol.update(over)
        if pol:
            axes = dict(axes, repeat_policy=pol)
        det = judge_v3.evaluate(case, rec, axes)
        reasons = list(det.get("reasons") or [])
        pend = det.get("pending") or []
        if pend and not reasons:
            reasons.append("待确认 %d 项：%s" % (
                len(pend), "；".join((p.get("msg") or p.get("id") or "") for p in pend[:3])))
        return {"verdict": det["state"], "reason": "；".join(reasons),
                "checks": det.get("checks") or [],
                "metrics": rec.get("metrics") or {},
                "layers": det.get("layers") or {},
                "failed": det.get("failed") or [], "pending": pend,
                "conclusive": det.get("conclusive", True)}

    def _finish_case(self, rid, cid, st, verdict, reason, readiness, metrics, layers, secs):
        with self.db:
            self.db.execute("UPDATE case_run SET state=?,verdict=?,reason=?,readiness=?,"
                            "metrics=?,layers=?,seconds=? WHERE run_id=? AND case_id=?",
                            (st, verdict, reason, readiness, json.dumps(metrics, ensure_ascii=False),
                             json.dumps(layers, ensure_ascii=False), secs, rid, cid))

    def _monitor(self, rid, stop_evt):
        warn = float(self.settings.get("temp_warn", 75))
        while not stop_evt.is_set():
            peak = None
            for i in range(32):
                p = "/sys/class/thermal/thermal_zone%d/temp" % i
                try:
                    with open(p) as f:
                        v = int(f.read().strip()) / 1000.0
                    peak = v if peak is None else max(peak, v)
                except Exception:  # noqa: BLE001
                    continue
            try:
                with open("/proc/meminfo") as f:
                    mem = f.read()
                avail = 0
                for line in mem.splitlines():
                    if line.startswith("MemAvailable"):
                        avail = int(line.split()[1]) // 1048576
                        break
            except Exception:  # noqa: BLE001
                avail = 0
            self.emit(rid, "monitor", {"temp_c": peak, "mem_avail_gib": avail, "ts": _now()})
            if peak is not None and peak >= warn:
                self.stop_flag.set()
                self.emit(rid, "alert", {"msg": "温区 %.1f°C ≥ %.0f°C，触发停载" % (peak, warn)})
                self._ledger(rid, "stop", "", "温区 %.1f°C 停载" % peak)
                with self.db:
                    self.db.execute("UPDATE run SET state='stopping' WHERE id=?", (rid,))
                return
            stop_evt.wait(30)

    def _finalize(self, rid, run_dir, store, plan, env, g, profile, aborted):
        counts = {"PASS": 0, "LIMITED": 0, "FAIL": 0, "BLOCKED": 0, "NOT_RUN": 0}
        rows = self.db.execute("SELECT * FROM case_run WHERE run_id=? ORDER BY seq", (rid,)).fetchall()
        for r in rows:
            counts[r["verdict"] or "NOT_RUN"] = counts.get(r["verdict"] or "NOT_RUN", 0) + 1
        summary = {"counts": counts, "total": len(rows), "env_class": env["env_class"],
                   "sim": env.get("sim"), "gates": {k: g[k] for k in ("pass", "warn", "fail", "na")},
                   "aborted": bool(aborted)}
        # 结束时间必须比报告/记录先落库：两者都要把「结束」写进产物，
        # 若在生成之后才 UPDATE，自动生成的那份记录里结束时间恒为空，
        # 而后续 API 又会直接复用文件、不再重算——错一次就永久错。
        finished_at = _now()
        with self.db:
            self.db.execute("UPDATE run SET summary=?, finished_at=? WHERE id=?",
                            (json.dumps(summary), finished_at, rid))

        try:
            # v3 的结论结构与 v2 不同（五层门禁 / 六状态 / 组×用例），
            # 用同一套报告模板会把 36 项写成 50 条的样子。
            if self.is_v3:
                import report_v3
                html = report_v3.build(self, rid, run_dir)
            else:
                html = report.build(self, rid, run_dir)
            store.put("90-report/report.html", html)
        except Exception as exc:  # noqa: BLE001
            self.emit(rid, "error", {"msg": "报告生成失败：%s" % exc})
            html = None

        # 对比用的结构化摘要。要赶在证据冻结前落盘：对比页读的就是它，
        # 没有这份文件，跨机器的结果只能靠解析 HTML 来比。
        try:
            import runpack
            pack = runpack.export(self, rid, run_dir)
            store.put("90-report/00-run.json", runpack.dumps(pack))
        except Exception as exc:  # noqa: BLE001
            self.emit(rid, "error", {"msg": "对比摘要生成失败：%s" % exc})

        # 测试记录与附件包：报告讲结论，记录讲过程，两者都要在冻结前落盘。
        # 生成失败不影响本轮结论，但要在事件里说清楚，别让人以为没有需求。
        try:
            rec_html = record.build(self, rid, run_dir)
            store.put("90-report/record.html", rec_html)
            pkg = record.attachments(self, rid, run_dir,
                                     os.path.join(run_dir, "90-report", "附件包.zip"),
                                     record_html=rec_html, report_html=html)
            self.emit(rid, "info", {"msg": "测试记录已生成，附件包 %d 个用例 / %d 个文件 / %.1f MB"
                                    % (pkg["cases"], pkg["files"], pkg["bytes"] / 1048576.0)})
        except Exception as exc:  # noqa: BLE001
            self.emit(rid, "error", {"msg": "测试记录生成失败：%s" % exc})

        evidence.build_index(run_dir)
        frozen = evidence.freeze(run_dir)
        self.emit(rid, "state", {"state": "aborted" if aborted else "done",
                                 "msg": "证据已封存（只读=%s）" % ("是" if frozen else "否")})
        # resume 置空：本轮已结束，页面上不该再挂着「等待人工确认」。
        # 断点走过的痕迹留在 ledger 与各用例目录的 .progress.json 里。
        with self.db:
            self.db.execute("UPDATE run SET state=?, resume=NULL WHERE id=?",
                            ("aborted" if aborted else "done", rid))
        self.current_run = None
        self._close_subs(rid)

    def _ledger(self, rid, kind, case_id, detail):
        with self.db:
            self.db.execute("INSERT INTO ledger(run_id,kind,case_id,detail,ts) VALUES(?,?,?,?,?)",
                            (rid, kind, case_id, detail, _now()))

    def stop(self, rid):
        row = self.db.execute("SELECT * FROM run WHERE id=?", (rid,)).fetchone()
        if not row or row["state"] not in ("queued", "gating", "running", "paused"):
            return False
        if row["state"] == "paused":
            # 暂停时执行线程已经退出了，置 stop_flag 没人看，得直接把这一轮收掉
            return self._stop_paused(row)
        self.stop_flag.set()
        self._ledger(rid, "stop", "", "人工停止")
        self.emit(rid, "alert", {"msg": "收到人工停止请求，正在终止当前轮"})
        return True

    def _stop_paused(self, row):
        rid = row["id"]
        run_dir = row["dir"]
        env = json.loads(row["env"] or "{}")
        try:
            with open(os.path.join(run_dir, "10-gate", "gate.json"), encoding="utf-8") as f:
                g = json.load(f)
        except (OSError, ValueError, TypeError):
            g = {"items": [], "pass": 0, "warn": 0, "fail": 0, "na": 0, "blocking": 0}
        self._ledger(rid, "stop", (row["resume"] and json.loads(row["resume"] or "{}").get("case_id")) or "",
                     "在等待人工确认时停止，本轮作废")
        with self.db:
            self.db.execute("UPDATE run SET note=? WHERE id=?",
                            ("等待人工确认时被人工停止，本轮作废；现场保留", rid))
        self.emit(rid, "state", {"state": "aborted", "msg": "等待人工确认时被停止，本轮作废"})
        if run_dir and os.path.isdir(run_dir):
            self._finalize(rid, run_dir, evidence.Store(run_dir),
                           self.get_plan(row["plan_id"]) or {}, env, g,
                           row["profile"], aborted=True)
        else:
            with self.db:
                self.db.execute("UPDATE run SET state='aborted', finished_at=? WHERE id=?",
                                (_now(), rid))
        return True

    # ------------------------------------------------------------ 查询
    def get_run(self, rid, brief=False):
        row = self.db.execute("SELECT * FROM run WHERE id=?", (rid,)).fetchone()
        if not row:
            return None
        out = {"id": row["id"], "plan_id": row["plan_id"], "state": row["state"],
               "profile": row["profile"], "started_at": row["started_at"],
               "finished_at": row["finished_at"], "dir": row["dir"], "note": row["note"],
               "summary": json.loads(row["summary"] or "{}"),
               "env": json.loads(row["env"] or "{}")}
        # 断点状态：页面靠它渲染「等哪一步、等哪几条门禁」，列表也靠它显示暂停标记
        try:
            rs = json.loads(row["resume"] or "{}")
        except (ValueError, TypeError, IndexError):
            rs = {}
        if rs:
            out["resume"] = rs
            out["pending"] = {
                "kind": rs.get("kind"),
                "case_id": rs.get("case_id"),
                "case_name": (self.cases.get(rs.get("case_id"), {}) or {}).get("name", ""),
                "step": rs.get("step"),
                "human": rs.get("human") or [],
                "notes": rs.get("notes") or [],
                "at": rs.get("at"),
            }
        if row["dir"]:
            out["dir_name"] = os.path.basename(row["dir"])
        if brief:
            return out
        cases = []
        for r in self.db.execute("SELECT * FROM case_run WHERE run_id=? ORDER BY seq", (rid,)).fetchall():
            cases.append({"case_id": r["case_id"], "state": r["state"], "verdict": r["verdict"],
                          "reason": r["reason"], "readiness": r["readiness"],
                          "metrics": json.loads(r["metrics"] or "{}"),
                          "layers": json.loads(r["layers"] or "{}"),
                          "seconds": r["seconds"], "seq": r["seq"],
                          "name": self.cases.get(r["case_id"], {}).get("name", ""),
                          "group": self.cases.get(r["case_id"], {}).get("group", "")})
        out["cases"] = cases
        g = self.db.execute("SELECT * FROM gate WHERE run_id=?", (rid,)).fetchone()
        out["gate"] = {"summary": json.loads(g["summary"]) if g else {},
                       "items": json.loads(g["items"]) if g else []}
        out["ledger"] = [dict(x) for x in self.db.execute(
            "SELECT kind,case_id,detail,ts FROM ledger WHERE run_id=? ORDER BY id", (rid,)).fetchall()]
        done = len([c for c in cases if c["verdict"]])
        # 暂停时那条用例无论是「还没跑到」还是「跑完了等门禁确认」，
        # 都不是「已完成」。算进去会让进度条在机器停着等人时显示 100%。
        if out["state"] == "paused" and rs.get("case_id"):
            if any(c["case_id"] == rs["case_id"] for c in cases):
                done = max(0, done - 1)
        out["progress"] = {"done": done, "total": len(cases),
                           "pct": int(done * 100 / len(cases)) if cases else 0,
                           "paused": out["state"] == "paused"}
        return out

    def retry_ids(self, rid):
        """建议补测的用例清单（只算，不改任何结论）。

        为什么不做「在同一个 Run 里续跑失败项」：一轮 Run 的结论是封存过的证据
        算出来的，往里补跑会让同一份报告里的数据来自两个时间点，而报告上没有
        任何地方能标出这一点。补测一律新建 Run，两轮在对比页并排看。

        PASS 不列入：已经成立，重跑只会覆盖现有好结果。
        N/A 不列入：本机没有这个能力，补跑还是 N/A，列进来只是凑数。
        """
        run = self.get_run(rid)
        if not run:
            return None
        buckets = {"FAIL": [], "LIMITED": [], "BLOCKED": [], "NOT_RUN": []}
        for c in run.get("cases") or []:
            v = c.get("verdict")
            if v in buckets:
                buckets[v].append({"id": c["case_id"], "name": c.get("name") or "",
                                   "reason": (c.get("reason") or "")[:160]})
        order = ("FAIL", "LIMITED", "NOT_RUN", "BLOCKED")
        ids = [x["id"] for k in order for x in buckets[k]]
        why = {"FAIL": "有门禁明确不成立，修完再跑",
               "LIMITED": "结论不成立或重复性未达标，补齐后重跑",
               "NOT_RUN": "未执行或等人工确认",
               "BLOCKED": "缺依赖，先把条件补齐"}
        return {"run_id": rid, "ids": ids, "buckets": buckets,
                "counts": {k: len(v) for k, v in buckets.items()},
                "note": "补测须新建 Run：同一 Run 内不重跑覆盖。"
                        "N/A 项本机不具备能力，不在补测清单里。",
                "why": why, "total": len(ids)}

    def last_result(self, case_id):
        """该用例最近一次有判定的实测（跨 Run 取最新）。没有则返回 None。"""
        row = self.db.execute(
            "SELECT c.case_id, c.verdict, c.reason, c.readiness, c.metrics, c.layers,"
            " c.seconds, r.id AS run_id, r.started_at, r.profile, r.dir"
            " FROM case_run c JOIN run r ON r.id = c.run_id"
            " WHERE c.case_id = ? AND c.verdict IS NOT NULL"
            " ORDER BY r.started_at DESC LIMIT 1", (case_id,)).fetchone()
        if not row:
            return None
        return {"run_id": row["run_id"], "started_at": row["started_at"],
                "profile": row["profile"], "verdict": row["verdict"], "reason": row["reason"],
                "readiness": row["readiness"], "seconds": row["seconds"],
                "metrics": json.loads(row["metrics"] or "{}"),
                "layers": json.loads(row["layers"] or "{}"),
                "dir_name": os.path.basename(row["dir"]) if row["dir"] else None}

    def list_runs(self, limit=40):
        rows = self.db.execute("SELECT id FROM run ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            run = self.get_run(r["id"], brief=True)
            run["counts"] = (run.get("summary") or {}).get("counts", {})
            out.append(run)
        return out

    def ledger(self):
        rows = self.db.execute("SELECT * FROM ledger ORDER BY id DESC LIMIT 300").fetchall()
        return [dict(x) for x in rows]

    # ------------------------------------------------------------ 事件
    def emit(self, rid, etype, payload):
        ev = {"run_id": rid, "ts": _now(), "type": etype, "payload": payload}
        with self.lock:
            self.history.setdefault(rid, []).append(ev)
            if len(self.history[rid]) > 4000:
                del self.history[rid][:1000]
            for q in list(self.subs.get(rid, [])):
                try:
                    q.put_nowait(ev)
                except Exception:  # noqa: BLE001
                    pass
        run = self.db.execute("SELECT dir FROM run WHERE id=?", (rid,)).fetchone()
        if run and run["dir"]:
            path = os.path.join(run["dir"], "events.jsonl")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            except Exception:  # noqa: BLE001
                pass

    def subscribe(self, rid):
        q = queue.Queue(maxsize=500)
        with self.lock:
            self.subs.setdefault(rid, []).append(q)
        return q

    def unsubscribe(self, rid, q):
        with self.lock:
            if q in self.subs.get(rid, []):
                self.subs[rid].remove(q)

    def replay(self, rid):
        with self.lock:
            return list(self.history.get(rid, []))

    def _close_subs(self, rid):
        with self.lock:
            for q in self.subs.get(rid, []):
                try:
                    q.put_nowait({"type": "eof", "payload": {}})
                except Exception:  # noqa: BLE001
                    pass
