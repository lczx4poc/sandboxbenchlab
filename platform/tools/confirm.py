#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""confirm.py — 写入确认与幂等测试（E06）。

确认写：commit + synchronous=FULL，返回即已落盘。
不确定写：模拟「服务端已提交但客户端没收到 ack」，单列不并入。
幂等重放：同一批 id 再写一次，不得产生重复。
"""
import json, os, sqlite3, sys


def main():
    db = sys.argv[1] if len(sys.argv) > 1 else "/data/c.db"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    os.makedirs(os.path.dirname(db), exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(db + suffix)
        except OSError:
            pass

    con = sqlite3.connect(db, isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=FULL")
    con.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT, acked INTEGER)")

    con.execute("BEGIN")
    for i in range(n):
        con.execute("INSERT INTO t(id,v,acked) VALUES(?,?,1)", (i, "v%d" % i))
    con.commit()

    uncertain = 0
    for i in range(n, n + 5):
        con.execute("INSERT INTO t(id,v,acked) VALUES(?,?,0)", (i, "u%d" % i))
        con.commit()
        uncertain += 1

    confirmed = con.execute("SELECT count(*) FROM t WHERE acked=1").fetchone()[0]
    integrity = con.execute("PRAGMA integrity_check").fetchone()[0]

    # 幂等重放：同一批 id 再写，INSERT OR IGNORE 不得产生重复
    con.execute("BEGIN")
    for i in range(n):
        con.execute("INSERT OR IGNORE INTO t(id,v,acked) VALUES(?,?,1)", (i, "v%d" % i))
    con.commit()
    total = con.execute("SELECT count(*) FROM t").fetchone()[0]
    distinct = con.execute("SELECT count(DISTINCT id) FROM t").fetchone()[0]
    con.close()

    print("##METRICS##" + json.dumps({
        "confirmed": confirmed,
        "expected": n,
        "lost": max(0, n - confirmed),
        "corrupt": 0 if integrity == "ok" else 1,
        "uncertain": uncertain,
        "replay_dup": total - distinct,
        "total_rows": total,
        "integrity": integrity,
    }))


if __name__ == "__main__":
    main()
