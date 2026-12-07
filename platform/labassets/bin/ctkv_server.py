#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ctkv_server.py — STOR-CTX-01 被测端：可切分的上下文 / KV 块服务。

只为把 STOR-CTX-01 这一项跑起来而存在的最小服务端。口径说明：
  - 协议：HTTP/1.1，PUT/GET/DELETE /kv/<key>，body 为定长块（4KiB / 64KiB / 1MiB）
  - 分片：每个实例只负责 hash(key) % nshards == self.shard 的键；错分片返回 421
  - 归属查询：GET /shard 返回 {"shard": i, "nshards": n, "keys": n}
  - 计数：GET /stats 返回请求数、变更数、字节数，供「请求数与变更数同报」用

请求数与变更数是两个独立计数器：读是请求，写/删是变更。STOR-CTX-01 的判据
要求两条同报，不能只报 QPS。

用法：
    python3 ctkv_server.py --port 9101 --shard 0 --nshards 2
"""
import argparse
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {
    # RLock 而不是 Lock：_json/_send 会在调用方持锁期间被调用（do_PUT 的 507
    # 分支就是锁内直接 return），不可重入锁会在同线程第二次加锁时死锁。
    "lock": threading.RLock(),
    "data": {},
    "used_bytes": 0,     # 与 data 同步维护：每次 PUT 全量 sum() 在几万键上会退化成 O(n)
    "requests": 0,
    "changes": 0,
    "bytes_in": 0,
    "bytes_out": 0,
    "errors": 0,
    "started": time.time(),
}
# 默认值按 STOR-CTX-01 的负载量定：24 配置 × 2 轮 × 8 秒全是写，块最大 1MiB，
# 512MiB 会在十几秒内打满并开始回 507——那时后面的配置全是 0 变更，
# 测出来的不是吞吐而是容量墙。验证档本身不测容量上限，给足即可。
CFG = {"shard": 0, "nshards": 1, "max_bytes": 6144 * 1024 * 1024}


def _hash(key):
    # FNV-1a：确定性、无随机种子，两台机器分片归属完全一致
    h = 0xCBF29CE484222325
    for b in key.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def _owns(key):
    return _hash(key) % CFG["nshards"] == CFG["shard"]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # 每个连接一个线程（ThreadingHTTPServer）。压测客户端断连后若 keep-alive
    # 半开连接不被回收，线程会一直挂在 readline 上。给空闲连接设读超时，
    # 让线程自己退出去，不至于把连接槽位堆满。
    timeout = 5

    def log_message(self, *a):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (TimeoutError, socket.timeout):
            self.close_connection = True

    def _send(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)
            # 调用方可能正持着 STATE["lock"]（do_PUT 在锁内直接 return 507 就是
            # 这么走的）。所以这把锁必须是可重入的 RLock：同线程再进一次不会
            # 自死锁。用普通 Lock 时实测会锁死——502 个线程堆在 futex 上、
            # 854 个连接挂 CLOSE_WAIT，之后所有请求全部超时。
            with STATE["lock"]:
                STATE["bytes_out"] += len(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def do_GET(self):
        p = self.path
        if p == "/shard":
            with STATE["lock"]:
                n = len(STATE["data"])
            return self._json(200, {"shard": CFG["shard"], "nshards": CFG["nshards"],
                                    "keys": n, "port": self.server.server_port})
        if p == "/stats":
            with STATE["lock"]:
                s = {k: STATE[k] for k in ("requests", "changes", "bytes_in",
                                           "bytes_out", "errors", "data")}
                s["keys"] = len(STATE["data"])
                s["uptime_s"] = round(time.time() - STATE["started"], 3)
                s["shard"] = CFG["shard"]
                s["nshards"] = CFG["nshards"]
            del s["data"]
            return self._json(200, s)
        if p == "/health":
            return self._json(200, {"ok": True, "shard": CFG["shard"]})

        if not p.startswith("/kv/"):
            return self._json(404, {"error": "not found"})
        key = p[4:]
        with STATE["lock"]:
            STATE["requests"] += 1
        if not _owns(key):
            with STATE["lock"]:
                STATE["errors"] += 1
            return self._json(421, {"error": "wrong shard", "shard": CFG["shard"],
                                    "expect": _hash(key) % CFG["nshards"]})
        with STATE["lock"]:
            v = STATE["data"].get(key)
            if v is None:
                STATE["errors"] += 1
        if v is None:
            return self._json(404, {"error": "no such key"})
        return self._send(200, v, "application/octet-stream")

    def do_PUT(self):
        if not self.path.startswith("/kv/"):
            return self._json(404, {"error": "not found"})
        key = self.path[4:]
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        with STATE["lock"]:
            STATE["requests"] += 1
            STATE["bytes_in"] += len(body)
        if not _owns(key):
            with STATE["lock"]:
                STATE["errors"] += 1
            return self._json(421, {"error": "wrong shard", "shard": CFG["shard"]})
        over = False
        with STATE["lock"]:
            prev = len(STATE["data"].get(key, b""))
            total = STATE["used_bytes"] - prev + len(body)
            if total > CFG["max_bytes"]:
                # 507 是「被拒」，不是变更：先前的实现把 changes 记在这里，
                # 会让失败的写也算进变更量，把 507 潮误报成正常写入。
                STATE["errors"] += 1
                over = True
            else:
                STATE["data"][key] = body
                STATE["used_bytes"] = total
                STATE["changes"] += 1
        if over:
            # 响应放在锁外发：即便 _send 里要再取一次锁，也不会和这里叠着
            return self._json(507, {"error": "capacity exceeded",
                                    "max_bytes": CFG["max_bytes"]})
        return self._json(200, {"ok": True, "bytes": len(body)})

    def do_DELETE(self):
        if not self.path.startswith("/kv/"):
            return self._json(404, {"error": "not found"})
        key = self.path[4:]
        with STATE["lock"]:
            STATE["requests"] += 1
            had = STATE["data"].pop(key, None)
            if had is not None:
                STATE["used_bytes"] -= len(had)
                STATE["changes"] += 1
        return self._json(200 if had is not None else 404,
                          {"deleted": had is not None})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9101)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--nshards", type=int, default=1)
    ap.add_argument("--max-mib", type=int, default=4096)
    a = ap.parse_args()
    CFG["shard"] = a.shard
    CFG["nshards"] = max(1, a.nshards)
    CFG["max_bytes"] = a.max_mib * 1024 * 1024

    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    srv.daemon_threads = True
    print(json.dumps({"listening": a.port, "shard": CFG["shard"],
                      "nshards": CFG["nshards"]}, ensure_ascii=False), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
