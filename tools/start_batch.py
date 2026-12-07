#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""start_batch.py — 只起跑不等待：建 Plan、起 Run、打印 run id 就退出。

与被测机的 SSH 会话断开不影响跑批：真正执行的是 sandboxbenchlab 服务进程，
这里只是发一个 HTTP 请求。长跑批（STOR-BLOCK-01 十几分钟、REL-SOAK-01 24 小时）必须这样起，
否则本地终端一断，run_batch.py 的轮询没了，看起来像「跑丢了」。

用法：
    python3 start_batch.py --cases STOR-BLOCK-01,APP-MEDIA-01 --probe
    python3 start_batch.py --ready            # 只跑 READY 的全部
"""
import argparse
import json
import time
import urllib.request

BASE = "http://127.0.0.1:8000"


def _req(path, data=None, timeout=120):
    if data is None:
        return json.load(urllib.request.urlopen(BASE + path, timeout=timeout))
    req = urllib.request.Request(BASE + path, data=json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="")
    ap.add_argument("--ready", action="store_true", help="取 catalog 里全部 READY 的用例")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--name", default="")
    ap.add_argument("--thread-free", action="store_true",
                    help="起跑前等一等，确认没有别的 run 在跑")
    args = ap.parse_args()

    if args.ready:
        cat = _req("/api/catalog", timeout=120)
        ids = [c["id"] for c in cat["cases"] if c.get("readiness") == "READY"]
    else:
        ids = [x.strip() for x in args.cases.split(",") if x.strip()]

    if args.probe:
        st = _req("/api/probe", {}, timeout=300)
        ready = [c["id"] for c in st.get("cases", []) if c.get("readiness") == "READY"]
        print("[probe] READY %d：%s" % (len(ready), " ".join(ready)), flush=True)
        if args.ready:
            ids = ready

    if args.thread_free:
        for _ in range(120):
            runs = _req("/api/runs", timeout=60)
            runs = runs if isinstance(runs, list) else (runs.get("runs") or [])
            busy = [r for r in runs if r.get("state") in ("running", "queued")]
            if not busy:
                break
            print("[wait] %s 还在跑，等 10 秒" % busy[0]["id"], flush=True)
            time.sleep(10)

    name = args.name or ("batch-" + time.strftime("%Y%m%d-%H%M%S"))
    plan = _req("/api/plans", {"name": name, "case_ids": ids, "overrides": {}})
    print("[plan] %s cases=%d %s" % (plan["id"], len(plan.get("case_ids") or []),
                                     plan.get("case_ids")), flush=True)
    run = _req("/api/runs", {"plan_id": plan["id"], "opt_in": False})
    print("[run] %s" % run["id"], flush=True)


if __name__ == "__main__":
    main()
