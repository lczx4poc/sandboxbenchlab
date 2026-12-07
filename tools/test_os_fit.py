#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""os_fit / 发行版适配的自测（开发用，不进发布路径）。

验证五件事：
  1. 同一份用例，在 rhel / debian / suse 三种机器上给出三种装包命令，包名按族换算；
  2. debian 一侧与方案原文逐字相同——适配不能把基准写法改了；
  3. 重复适配结果不变（幂等），避免「续跑两次命令变形」；
  4. 未识别发行版、声明过期（字面串找不到）都要留下痕迹，不静默；
  5. catalog 里凡是 env 有装包动作的用例，都必须有两侧包名声明，不能漏。
"""
from __future__ import annotations

import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "platform"))
sys.path.insert(0, HERE)

import os_fit  # noqa: E402
import probe  # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print("  ok   %s" % name)
    else:
        BAD += 1
        print("  FAIL %s %s" % (name, detail))


ENV = {
    "rhel": {"os_family": "rhel", "pkg_mgr": "dnf", "arch": "x86_64"},
    "debian": {"os_family": "debian", "pkg_mgr": "apt-get", "arch": "x86_64"},
    "suse": {"os_family": "suse", "pkg_mgr": "zypper", "arch": "x86_64"},
    "unknown": {"os_family": "unknown", "pkg_mgr": "", "arch": "x86_64"},
    "arm": {"os_family": "rhel", "pkg_mgr": "dnf", "arch": "aarch64"},
}


def case(env_text, fit=None, items=None, cid="T01"):
    return {"id": cid, "name": "自测用例", "run": {"env": env_text, "items": items or []},
            "env_fit": fit or {}}


FIT = {"pkg": {"debian": ["build-essential", "postgresql-client"],
               "rhel": ["gcc", "gcc-c++", "make", "postgresql", "postgresql-server"]}}


def test_families():
    print("按发行版族改写装包命令")
    c = case("apt-get install -y build-essential postgresql-client\nfio --version", FIT)
    o, notes = os_fit.apply(c, ENV["rhel"])
    e = o["run"]["env"]
    chk("rhel 用 dnf", e.startswith("dnf install -y gcc gcc-c++ make postgresql postgresql-server"), e)
    chk("rhel 不残留 apt-get", "apt-get" not in e, e)
    chk("rhel 不改后续行", "fio --version" in e, e)
    chk("rhel 有适配说明", any("装包改 dnf" in n for n in notes), notes)

    o2, _ = os_fit.apply(c, ENV["debian"])
    chk("debian 与原文逐字相同", o2["run"]["env"] == c["run"]["env"], o2["run"]["env"])

    o3, notes3 = os_fit.apply(c, ENV["suse"])
    chk("未声明 suse 包名时保留原文",
        o3["run"]["env"].startswith("apt-get install -y"), o3["run"]["env"])
    fit_suse = {"pkg": {"debian": ["git"], "rhel": ["git"], "suse": ["git"]}}
    o3b, _ = os_fit.apply(case("apt-get install -y git\nmake -v", fit_suse), ENV["suse"])
    chk("声明了 suse 时用 zypper",
        o3b["run"]["env"].startswith("zypper --non-interactive install git"), o3b["run"]["env"])

    o4, notes4 = os_fit.apply(c, ENV["unknown"])
    chk("未识别族保留原文", o4["run"]["env"].startswith("apt-get install -y"), o4["run"]["env"])
    chk("未识别族留说明", any("未识别" in n for n in notes4), notes4)


def test_idempotent():
    print("重复适配不变形")
    c = case("apt-get install -y build-essential\nfio --version", FIT)
    once, _ = os_fit.apply(c, ENV["rhel"])
    twice, _ = os_fit.apply(once, ENV["rhel"])
    chk("rhel 两次结果一致", once["run"]["env"] == twice["run"]["env"],
        twice["run"]["env"])
    # 换族再适配：debian 不动装包行，所以已改成 dnf 的文本会原样留着。
    # 这是刻意为之——执行链每条用例都从 catalog 原文起算（见 engine._run_case），
    # 不存在「拿 rhel 改过的文本去 debian 上跑」的路径；这里只要求不叠加、不重复。
    cross, _ = os_fit.apply(once, ENV["debian"])
    chk("换族不叠加装包行", cross["run"]["env"] == once["run"]["env"], cross["run"]["env"])


def test_subs():
    print("发行版专属字面串")
    fit = {"subs": {"rhel": [("/usr/lib/postgresql/18/bin/postgres", "/usr/bin/postgres")]}}
    c = case("apt-get install -y postgresql-client\n/usr/lib/postgresql/18/bin/postgres --version", fit,
             items=[{"no": "1", "cmd": "/usr/lib/postgresql/18/bin/postgres -D /tmp"}])
    o, notes = os_fit.apply(c, ENV["rhel"])
    chk("env 里路径已换", "/usr/bin/postgres --version" in o["run"]["env"], o["run"]["env"])
    chk("命令里路径已换", "/usr/bin/postgres -D /tmp" == o["run"]["items"][0]["cmd"],
        o["run"]["items"][0]["cmd"])
    o2, _ = os_fit.apply(c, ENV["debian"])
    chk("debian 不动该路径", "/usr/lib/postgresql/18/bin/postgres --version" in o2["run"]["env"],
        o2["run"]["env"])

    # 声明过期：字面串在原文里找不到
    stale = {"subs": {"rhel": [("这个串不存在", "x")]}}
    o3, _ = os_fit.apply(case("apt-get install -y git", stale), ENV["rhel"])
    chk("未命中的替换被记录", o3.get("_os_fit_missed") == ["这个串不存在"], o3.get("_os_fit_missed"))


def test_arch():
    print("架构段（目标真机预留）")
    fit = {"arch": {"aarch64": [("-march=x86-64-v3", "-march=armv8.2-a+simd")]}}
    c = case("gcc -march=x86-64-v3 -o t t.c\n./t", fit,
             items=[{"no": "1", "cmd": "gcc -march=x86-64-v3 -o t t.c"}])
    o, notes = os_fit.apply(c, ENV["arm"])
    chk("aarch64 换上 arm 参数", "-march=armv8.2-a+simd" in o["run"]["env"], o["run"]["env"])
    chk("aarch64 命令同步", "-march=armv8.2-a+simd" in o["run"]["items"][0]["cmd"],
        o["run"]["items"][0]["cmd"])
    chk("aarch64 有说明", any("aarch64" in n for n in notes), notes)
    o2, _ = os_fit.apply(c, ENV["rhel"])
    chk("x86 不动架构参数", "-march=x86-64-v3" in o2["run"]["env"], o2["run"]["env"])


def test_os_detect():
    print("发行版族识别")
    saved = probe._os_release
    which_saved = probe.shutil.which
    try:
        probe._os_release = lambda: {"ID": "rocky", "ID_LIKE": "rhel centos fedora"}
        chk("rocky → rhel", probe.os_family() == "rhel", probe.os_family())
        probe._os_release = lambda: {"ID": "ubuntu", "ID_LIKE": "debian"}
        chk("ubuntu → debian", probe.os_family() == "debian", probe.os_family())
        probe._os_release = lambda: {"ID": "opensuse-leap", "ID_LIKE": "suse opensuse"}
        chk("opensuse → suse", probe.os_family() == "suse", probe.os_family())
        probe._os_release = lambda: {}
        probe.shutil.which = lambda n: "/usr/bin/dnf" if n == "dnf" else None
        chk("无 os-release 时按包管理器兜底", probe.os_family() == "rhel", probe.os_family())
        probe.shutil.which = lambda n: None
        chk("都没有 → unknown", probe.os_family() == "unknown", probe.os_family())
    finally:
        probe._os_release = saved
        probe.shutil.which = which_saved


def test_catalog():
    print("catalog 覆盖：有装包的用例都声明了两种包名")
    with io.open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8") as f:
        cat = json.load(f)
    n_install = 0
    for c in cat["cases"]:
        env = (c.get("run") or {}).get("env") or ""
        deb = [p for p in _apt(env)]
        if not deb:
            continue
        n_install += 1
        fit = (c.get("env_fit") or {}).get("pkg") or {}
        chk("%s 有 env_fit.pkg" % c["id"], bool(fit.get("debian") and fit.get("rhel")),
            list(fit))
        if fit.get("debian"):
            chk("%s debian 侧等于原文包名" % c["id"], fit["debian"] == deb, (fit["debian"], deb))
    chk("有装包动作的用例数 > 0", n_install > 0, n_install)
    print("    （%d 条用例带装包动作）" % n_install)


def _apt(env_text):
    import fit_os
    return fit_os.apt_pkgs(env_text)


def test_order_with_tier():
    print("顺序契约：档位先改规模，发行版再改装法")
    import tier
    eff = {"tier": "verify", "tier_name": "验证档", "scale": {}}
    with io.open(os.path.join(ROOT, "catalog", "cases_v3.json"), encoding="utf-8") as f:
        cat = json.load(f)
    case = {c["id"]: c for c in cat["cases"]}

    # MEM-ALLOC-01 的验证档把「装包」整行换成了工具检查。若适配层跑在档位之前，
    # 这一行会被改成 dnf install 再被档位覆盖，或者反过来把 dnf 留在验证档里。
    scaled = tier.scale_case(case["MEM-ALLOC-01"], eff, [])
    o, _ = os_fit.apply(scaled, ENV["rhel"])
    env = o["run"]["env"]
    chk("验证档「不装包」不被适配层覆盖", "验证档不装包" in env, env)
    chk("验证档里不出现 dnf install", "dnf install" not in env, env)

    # STOR-BLOCK-01 的验证档没动装包行，适配层就该把它换成 dnf
    scaled2 = tier.scale_case(case["STOR-BLOCK-01"], eff, [])
    o2, notes2 = os_fit.apply(scaled2, ENV["rhel"])
    chk("STOR-BLOCK-01 验证档改用 dnf", o2["run"]["env"].startswith("dnf install -y fio"), o2["run"]["env"])
    chk("STOR-BLOCK-01 有适配说明", any("装包改 dnf" in n for n in notes2), notes2)
    # 规模仍是验证档口径（1GiB），不能被适配层带回原文
    cmds = "\n".join(it["cmd"] for it in o2["run"]["items"])
    chk("规模仍是验证档 1GiB", "--size=1G" in cmds and "--size=128G" not in cmds, cmds[:120])


def main():
    print("os_fit 自测（发行版适配）")
    test_families()
    test_idempotent()
    test_subs()
    test_arch()
    test_os_detect()
    test_catalog()
    test_order_with_tier()
    print("\n通过 %d，失败 %d" % (OK, BAD))
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
