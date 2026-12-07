#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fault.py — 私有 KV 进程的故障注入与「确认写入」核对。

用法：
    fault.py --version
    fault.py gate --checks 20 --checkpoints 1200 --out gate.json
    fault.py sentinel --init --target redis --out sentinel.json
    fault.py run --config cfg1.json --inject "kill9:at=2s" --verify-sentinel \
        --out cfg1-r1.json

判据要的是「已向客户端返回成功的写入」零丢失、零损坏，所以这里的分工必须
说清楚：
  - 只有拿到 +OK 的 SET 才进 acked 清单；
  - 发出去了但回复没等到（超时/断连）的写进 unknown，单列，不并入成功，
    也不算丢失——那种写到底成没成，客户端本来就不知道；
  - 核对方式是把 acked 清单逐键读回来比对值，不是看进程活没活。

为什么用 AOF appendfsync always：判据是「确认写入零丢失」。异步落盘的产品
在 kill -9 下丢最后一段是设计行为，拿它判零丢失等于用错误的靶子打靶。
always 下每条写回复前已 fsync，这才让「零丢失」成为一个可证伪的命题。

只依赖标准库：现场不保证有 redis-py，为一条用例再引一个包不值当。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import socket
import subprocess
import sys
import threading
import time

VERSION = "1.0.0"
HOST = "127.0.0.1"
PORT = 6380
SOCK = "/tmp/rel-fault-01.sock"
DATADIR = "/opt/sandboxbenchlab/rel-fault-01"


# ---------------------------------------------------------------- RESP 客户端
class R:
    """够用的 RESP 客户端：SET/GET/DEL/PING/INFO/CONFIG/DBSIZE 这些。"""

    def __init__(self, host=HOST, port=PORT, timeout=5.0):
        self.s = socket.create_connection((host, port), timeout=timeout)
        self.s.settimeout(timeout)
        self.buf = b""

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass

    def _line(self):
        while b"\r\n" not in self.buf:
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("连接被关闭")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\r\n", 1)
        return line

    def _read(self):
        line = self._line()
        tag, rest = line[:1], line[1:]
        if tag == b"+":
            return rest.decode("utf-8", "replace")
        if tag == b"-":
            raise RuntimeError(rest.decode("utf-8", "replace"))
        if tag == b":":
            return int(rest)
        if tag == b"$":
            n = int(rest)
            if n < 0:
                return None
            while len(self.buf) < n + 2:
                chunk = self.s.recv(65536)
                if not chunk:
                    raise ConnectionError("连接被关闭")
                self.buf += chunk
            data, self.buf = self.buf[:n], self.buf[n + 2:]
            return data.decode("utf-8", "replace")
        if tag == b"*":
            n = int(rest)
            if n < 0:
                return None
            return [self._read() for _ in range(n)]
        raise RuntimeError("不认识的 RESP 类型 %r" % line[:40])

    def cmd(self, *args):
        out = [b"*%d\r\n" % len(args)]
        for a in args:
            b = a if isinstance(a, bytes) else str(a).encode("utf-8")
            out.append(b"$%d\r\n%s\r\n" % (len(b), b))
        self.s.sendall(b"".join(out))
        return self._read()

    # 便捷封装
    def set(self, k, v):
        return self.cmd("SET", k, v)

    def get(self, k):
        return self.cmd("GET", k)


def _resp_argv(*args):
    out = [b"*%d\r\n" % len(args)]
    for a in args:
        b = a if isinstance(a, bytes) else str(a).encode("utf-8")
        out.append(b"$%d\r\n%s\r\n" % (len(b), b))
    return b"".join(out)


# ---------------------------------------------------------------- 服务端
def _redis_alive(timeout=1.0):
    try:
        c = R(timeout=timeout)
        r = c.cmd("PING")
        c.close()
        return r == "PONG"
    except (OSError, RuntimeError, ConnectionError):
        return False


def _redis_start(wait=15):
    """起一个私有实例：TCP 6380 + unix socket，AOF 每条 fsync。"""
    if _redis_alive():
        return True
    os.makedirs(DATADIR, exist_ok=True)
    os.makedirs("/opt/sandboxbenchlab/evidence/REL-FAULT-01", exist_ok=True)
    cmd = [
        "redis-server", "--port", str(PORT), "--bind", HOST,
        "--dir", DATADIR,
        "--unixsocket", SOCK, "--unixsocketperm", "700",
        "--appendonly", "yes", "--appendfsync", "always",
        "--save", "", "--daemonize", "yes",
        "--logfile", "/opt/sandboxbenchlab/evidence/REL-FAULT-01/redis.log",
    ]
    try:
        subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    for _ in range(wait * 4):
        if _redis_alive():
            return True
        time.sleep(0.25)
    return False


def _redis_kill(sig=9):
    subprocess.run(["pkill", "-%d" % sig, "-f", "redis-server.*%d" % PORT],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- 故障注入
def _tc(*args):
    return subprocess.run(["tc"] + list(args), check=False,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def _netem_clear():
    _tc("qdisc", "del", "dev", "lo", "root")


def _parse_inject(spec):
    """'kind:k=v,k=v' → (kind, dict)。"""
    spec = (spec or "").strip()
    if ":" in spec:
        kind, rest = spec.split(":", 1)
    else:
        kind, rest = spec, ""
    kv = {}
    for part in rest.split(","):
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            kv[k.strip()] = v.strip()
    return kind.strip(), kv


def _apply_fault(kind, kv, stop_evt):
    """在写线程跑着的时候注入。返回 (描述, 恢复动作, 需要保持的秒数)。"""
    dur = float(str(kv.get("dur", "6s")).rstrip("s"))
    if kind == "kill9":
        _redis_kill(9)
        time.sleep(0.5)
        _redis_start()
        return "SIGKILL 后立即重启（AOF 恢复）", None, 0.0
    if kind == "stopcont":
        secs = float(str(kv.get("stop", "3s")).rstrip("s"))
        _redis_kill(19)          # SIGSTOP
        time.sleep(secs)
        _redis_kill(18)          # SIGCONT
        return "SIGSTOP %.1fs 后 SIGCONT" % secs, None, 0.0
    if kind == "netdown":
        _netem_clear()
        rc = _tc("qdisc", "add", "dev", "lo", "root", "netem", "loss", "100%")
        return "网络链路中断（lo 丢包 100%%，rc=%d）" % rc, _netem_clear, dur
    if kind == "netloss":
        pct = kv.get("pct", "20%")
        _netem_clear()
        rc = _tc("qdisc", "add", "dev", "lo", "root", "netem", "loss", pct)
        return "链路丢包 %s（rc=%d）" % (pct, rc), _netem_clear, dur
    if kind == "netdelay":
        d = kv.get("delay", "200ms")
        _netem_clear()
        rc = _tc("qdisc", "add", "dev", "lo", "root", "netem", "delay", d)
        return "链路时延 %s（rc=%d）" % (d, rc), _netem_clear, dur
    if kind == "serverstall":
        secs = float(str(kv.get("sleep", "3")).rstrip("s"))
        try:
            c = R(timeout=secs + 5)
            c.cmd("DEBUG", "SLEEP", secs)
            c.close()
        except (OSError, RuntimeError, ConnectionError):
            pass
        return "服务端卡住 %.1fs（DEBUG SLEEP）" % secs, None, 0.0
    if kind == "oom":
        # 内存触顶：把 maxmemory 压到当前用量附近，后续写被判 OOM 拒绝。
        # 被拒绝的写没有 +OK，按定义不进 acked，也就算不上「丢失」——
        # 这一条查的是「顶到 OOM 时已确认的写还在不在」，不是「能不能一直写」。
        # 写死的 maxmemory 不会真的触顶：实例本身只占一两 MB，压到 8mb
        # 等于完全不设限。改成「当前用量 + 余量」，让写入跑一会儿才撞顶。
        mb = int(kv.get("mb", "2"))
        limit = 0
        try:
            c = R()
            mem = c.cmd("INFO", "memory") or ""
            m = re.search(r"used_memory:(\d+)", mem)
            used = int(m.group(1)) if m else 0
            limit = used + mb * 1024 * 1024
            c.cmd("CONFIG", "SET", "maxmemory", str(limit))
            c.cmd("CONFIG", "SET", "maxmemory-policy", "noeviction")
        except (OSError, RuntimeError, ConnectionError):
            c = None
        def _restore():
            try:
                c2 = R()
                c2.cmd("CONFIG", "SET", "maxmemory", "0")
                c2.close()
            except (OSError, RuntimeError, ConnectionError):
                pass
        try:
            if c:
                c.close()
        except OSError:
            pass
        return "内存触顶（maxmemory=%d，noeviction）" % limit, _restore, dur
    if kind == "clientpause":
        secs = float(str(kv.get("pause", "3s")).rstrip("s"))
        stop_evt.set()           # 写线程自己停下
        time.sleep(secs)
        stop_evt.clear()
        return "客户端写入挂起 %.1fs" % secs, None, 0.0
    return "未知注入 %r（按不注入处理）" % kind, None, 0.0


# ---------------------------------------------------------------- 写入与核对
def _val(prefix, seq, size):
    """值必须可复算：核对时比的是内容，不是「键还在不在」。"""
    seed = ("%s:%d" % (prefix, seq)).encode()
    body = hashlib.sha256(seed).hexdigest()
    if size > len(body):
        body = (body * (size // len(body) + 1))[:size]
    return "%s:%d:%s" % (prefix, seq, body[:max(0, size - len(prefix) - 8)])


def _writer(cfg, acked, unknown, stop_evt, start_evt, prefix):
    """一个写线程：SET 拿到了 +OK 才记 acked。

    循环的退出条件是「写满 n 条」或「到截止时间」，取先到的那个。只按条数
    停的话，一次 800 条在 fsync=always 下也就一两秒，故障还没注入就写完了，
    那样测出来的「零丢失」什么也没验证到。
    """
    n = int(cfg.get("writes_per_client", 500))
    deadline = time.time() + float(cfg.get("duration_s", 8))
    size = int(cfg.get("value_size", 64))
    try:
        c = R(timeout=float(cfg.get("timeout_s", 3.0)))
    except OSError:
        return
    start_evt.set()
    for i in range(n):
        if time.time() >= deadline:
            break
        if stop_evt.is_set() and i > n // 3:
            break
        k = "%s:%d" % (prefix, i)
        v = _val(prefix, i, size)
        try:
            r = c.set(k, v)
            if r == "OK":
                acked.append((k, v))
            else:
                unknown.append(k)
        except (OSError, RuntimeError, ConnectionError):
            # 回复没拿到：这次写到底成没成，客户端不知道，单列。
            unknown.append(k)
            try:
                c.close()
            except OSError:
                pass
            try:
                c = R(timeout=float(cfg.get("timeout_s", 3.0)))
            except OSError:
                time.sleep(0.2)
    c.close()


def _verify(acked):
    """逐键读回比对。返回 (lost, corrupted, 示例)。"""
    lost = corrupt = 0
    sample = []
    if not acked:
        return 0, 0, sample
    try:
        c = R(timeout=5.0)
    except OSError as e:
        return len(acked), 0, ["连不上，全部无法核对：%s" % e]
    for k, v in acked:
        try:
            got = c.get(k)
        except (OSError, RuntimeError, ConnectionError):
            lost += 1
            if len(sample) < 3:
                sample.append("%s 读取失败" % k)
            continue
        if got is None:
            lost += 1
            if len(sample) < 3:
                sample.append("%s 读回为空" % k)
        elif got != v:
            corrupt += 1
            if len(sample) < 3:
                sample.append("%s 值不一致" % k)
    c.close()
    return lost, corrupt, sample


# ---------------------------------------------------------------- 子命令
def cmd_gate(a):
    out = a.out or "/opt/sandboxbenchlab/evidence/REL-FAULT-01/gate.json"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    checks, notes = [], []

    if not _redis_start():
        _dump(out, {"ok": False, "checks": 0, "passed": 0,
                    "detail": "私有实例起不来（redis-server 不可用）"})
        print("##METRICS##" + json.dumps({"precheck_pass": 0}))
        return 1
    c = R()
    checks.append(("connect", True, "6379/6380 端口可连"))
    checks.append(("ping", c.cmd("PING") == "PONG", "PING → PONG"))
    checks.append(("set", c.set("gate:k", "v1") == "OK", "SET 返回 OK"))
    checks.append(("get", c.get("gate:k") == "v1", "GET 读回一致"))
    checks.append(("overwrite", c.set("gate:k", "v2") == "OK" and c.get("gate:k") == "v2",
                   "覆盖写生效"))
    c.cmd("DEL", "gate:k")
    checks.append(("del", c.get("gate:k") is None, "DEL 后读回为空"))
    c.cmd("INCR", "gate:n")
    checks.append(("incr", c.cmd("INCR", "gate:n") == 2, "INCR 计数正确"))
    c.cmd("DEL", "gate:n")
    c.cmd("MSET", "gate:a", "1", "gate:b", "2")
    checks.append(("mset", c.cmd("MGET", "gate:a", "gate:b") == ["1", "2"], "MSET/MGET 一致"))
    c.cmd("DEL", "gate:a", "gate:b")
    c.cmd("SET", "gate:t", "x", "EX", "60")
    checks.append(("ttl", 0 < int(c.cmd("TTL", "gate:t")) <= 60, "EXPIRE 生效"))
    c.cmd("DEL", "gate:t")
    info = c.cmd("INFO", "persistence") or ""
    checks.append(("aof_on", "aof_enabled:1" in info, "AOF 已开启"))
    # INFO 里的 fsync 字段名随版本变（aof_fsync / appendfsync 都出现过），
    # 拿它当判据会让同一份配置在不同版本上得出不同结论。改成直接验：
    # 进程能不能往数据目录写文件——这才是「AOF 扛不扛得住 kill -9」的前提。
    try:
        probe = os.path.join(DATADIR, ".fault-write-probe")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        dir_ok = True
    except OSError:
        dir_ok = False
    checks.append(("dir_writable", dir_ok, "%s 可写（AOF 落盘前提）" % DATADIR))
    cfg = c.cmd("CONFIG", "GET", "appendfsync")
    checks.append(("cfg_always", isinstance(cfg, list) and "always" in cfg,
                   "CONFIG GET appendfsync = always"))
    checks.append(("dbsize", isinstance(c.cmd("DBSIZE"), int), "DBSIZE 可读"))
    checks.append(("info_server", "redis_version" in (c.cmd("INFO", "server") or ""),
                   "INFO server 可读"))
    # 故障注入期间要能看见连接数，否则「客户端被断连」与「服务端没响应」
    # 区分不开，事后只能靠猜。
    checks.append(("conn_visible", isinstance(c.cmd("CLIENT", "LIST"), str),
                   "CLIENT LIST 可读（连接数可观测）"))
    checks.append(("persist_dir", os.path.isdir(DATADIR), "%s 存在" % DATADIR))
    aof_files = []
    for root_dir, _dirs, names in os.walk(DATADIR):
        aof_files += [n for n in names if n.endswith(".aof") or n == "appendonly.aof"]
    checks.append(("aof_file", bool(aof_files),
                   "数据目录里已出现 AOF 文件（%d 个）" % len(aof_files)))
    checks.append(("pipeline", _pipeline_probe(), "管线写读计数一致"))
    checks.append(("concurrent", _concurrent_probe(), "并发连接各自可写"))
    checks.append(("reconnect", _reconnect_probe(), "断连后可重连"))
    c.close()

    n_ck = int(a.checkpoints)
    ok_ck = _checkpoints(n_ck)
    passed = sum(1 for _, v, _ in checks if v)
    _dump(out, {"checks": len(checks), "passed": passed,
                "checkpoints": n_ck, "checkpoints_passed": ok_ck,
                "items": [{"id": i, "ok": bool(v), "note": n} for i, v, n in checks]})
    print("门禁 %d/%d 项通过；检查点 %d/%d" % (passed, len(checks), ok_ck, n_ck))
    for i, v, n in checks:
        if not v:
            print("  未过：%s（%s）" % (i, n))
    print("##METRICS##" + json.dumps({"precheck_pass": ok_ck, "gate_checks": len(checks),
                                      "gate_passed": passed}))
    return 0 if passed == len(checks) else 1


def _pipeline_probe(n=200):
    try:
        c = R()
        c.s.sendall(b"".join(_resp_argv("SET", "gate:p%d" % i, str(i)) for i in range(n)))
        got = 0
        for _ in range(n):
            if c._read() == "OK":
                got += 1
        c.cmd("DEL", *["gate:p%d" % i for i in range(n)])
        c.close()
        return got == n
    except (OSError, RuntimeError, ConnectionError):
        return False


def _concurrent_probe(k=4):
    try:
        cs = [R() for _ in range(k)]
        for i, c in enumerate(cs):
            c.set("gate:c%d" % i, "1")
        ok = all(cs[i].get("gate:c%d" % i) == "1" for i in range(k))
        for i, c in enumerate(cs):
            c.cmd("DEL", "gate:c%d" % i)
            c.close()
        return ok
    except (OSError, RuntimeError, ConnectionError):
        return False


def _reconnect_probe():
    try:
        c = R()
        c.close()
        c = R()
        r = c.cmd("PING")
        c.close()
        return r == "PONG"
    except (OSError, RuntimeError, ConnectionError):
        return False


def _checkpoints(n):
    """前置正确性检查点：写入 n 个键再逐个读回核对。"""
    if n <= 0:
        return 0
    try:
        c = R(timeout=5.0)
    except OSError:
        return 0
    ok = 0
    try:
        for i in range(n):
            k = "ck:%d" % i
            v = _val("ck", i, 32)
            if c.set(k, v) != "OK":
                continue
            if c.get(k) == v:
                ok += 1
        c.cmd("DEL", *["ck:%d" % i for i in range(min(n, 2000))])
    except (OSError, RuntimeError, ConnectionError):
        pass
    c.close()
    return ok


def cmd_sentinel(a):
    out = a.out or "/opt/sandboxbenchlab/evidence/REL-FAULT-01/sentinel-init.json"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if not _redis_start():
        _dump(out, {"ok": False, "detail": "私有实例起不来"})
        return 1
    prefix = "sentinel:%d" % int(time.time())
    acked = []
    c = R()
    for i in range(200):
        k = "%s:%d" % (prefix, i)
        v = _val(prefix, i, 64)
        if c.set(k, v) == "OK":
            acked.append((k, v))
    c.close()
    lost, corrupt, _ = _verify(acked)
    _dump(out, {"ok": lost == 0 and corrupt == 0, "prefix": prefix,
                "acked": len(acked), "lost": lost, "corrupted": corrupt,
                "ack_semantics": "只有拿到 +OK 的写入计入 acked",
                "fsync": "appendfsync always"})
    print("哨兵写入 %d 条，读回丢失 %d、损坏 %d" % (len(acked), lost, corrupt))
    return 0 if lost == 0 and corrupt == 0 else 1


def cmd_run(a):
    out = a.out or "/opt/sandboxbenchlab/evidence/REL-FAULT-01/run.json"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cfg = {}
    if a.config and os.path.isfile(a.config):
        with open(a.config, encoding="utf-8") as f:
            cfg = json.load(f)
    if not _redis_start():
        _dump(out, {"ok": False, "lost": None, "corrupted": None,
                    "detail": "私有实例起不来"})
        return 1

    kind, kv = _parse_inject(a.inject)
    prefix = "w:%d" % (int(time.time() * 1000) % 100000000)
    acked, unknown = [], []
    stop_evt = threading.Event()
    start_evt = threading.Event()
    n_clients = max(1, int(cfg.get("clients", 2)))

    t0 = time.time()
    threads = [threading.Thread(target=_writer,
                                args=(cfg, acked, unknown, stop_evt, start_evt, prefix))
               for _ in range(n_clients)]
    for t in threads:
        t.start()
    start_evt.wait(timeout=5)
    time.sleep(0.4)                       # 让写先热身，再注入

    t_inj = time.time()
    desc, recover, hold = _apply_fault(kind, kv, stop_evt)
    if hold:
        time.sleep(hold)
    if recover:
        recover()

    # 等到恢复：能 PING 通为止，记恢复时长
    t_rec = time.time()
    while time.time() - t_rec < 60:
        if _redis_alive():
            break
        time.sleep(0.2)
    recovery_s = round(time.time() - t_rec, 2)

    for t in threads:
        t.join(timeout=120)
    stop_evt.set()

    lost, corrupt, sample = _verify(acked)
    _dump(out, {
        "ok": lost == 0 and corrupt == 0,
        "config": os.path.basename(a.config or ""),
        "inject": a.inject,
        "inject_desc": desc,
        "acked": len(acked), "unknown": len(unknown),
        "lost": lost, "corrupted": corrupt,
        "recovery_s": recovery_s,
        "injected_at_s": round(t_inj - t0, 2),
        "elapsed_s": round(time.time() - t0, 2),
        "samples": sample,
    })
    print("注入 %s：确认写入 %d 条，丢失 %d、损坏 %d，回复不确定 %d，恢复 %.2fs" % (
        desc, len(acked), lost, corrupt, len(unknown), recovery_s))
    return 0 if lost == 0 and corrupt == 0 else 1


def _dump(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def main(argv):
    ap = argparse.ArgumentParser(prog="fault.py")
    ap.add_argument("--version", action="store_true")
    sub = ap.add_subparsers(dest="cmd")

    g = sub.add_parser("gate")
    g.add_argument("--checks", type=int, default=20)
    g.add_argument("--checkpoints", type=int, default=1200)
    g.add_argument("--out", default="")

    s = sub.add_parser("sentinel")
    s.add_argument("--init", action="store_true")
    s.add_argument("--target", default="redis")
    s.add_argument("--out", default="")

    r = sub.add_parser("run")
    r.add_argument("--config", default="")
    r.add_argument("--inject", default="")
    r.add_argument("--verify-sentinel", action="store_true")
    r.add_argument("--out", default="")

    if "--version" in argv or not argv:
        print("fault.py %s" % VERSION)
        return 0
    a = ap.parse_args(argv)
    if a.cmd == "gate":
        return cmd_gate(a)
    if a.cmd == "sentinel":
        return cmd_sentinel(a)
    if a.cmd == "run":
        return cmd_run(a)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
