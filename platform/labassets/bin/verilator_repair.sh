#!/bin/sh
# verilator_repair.sh — 补上发行版包漏装的 Verilator 运行时文件。
#
# 现场问题：RHEL 9.2 的 verilator 5.022 包（EPEL）只装了几个可执行文件，
# $VERILATOR_ROOT/include 整个目录没有。命令能跑、--version 正常，但一到
# `--build` 就先报 `Cannot find verilated_std.sv`，绕过去再报
# `No rule to make target .../verilated.mk`——这两个文件都在 include/ 里。
#
# 这不是设备能力问题，是包装残缺。补法是从上游同版本源码包里取 include/，
# 原样放回去：include/ 里全是头文件、运行库 .cpp 和 .mk，不涉及编译，
# 版本号必须与已装的可执行文件一致，否则生成的 C++ 与运行库对不上。
#
# 补不上不算失败：probe 的 _verilator_complete() 会继续判「无 verilator」，
# APP-EDA-01 判 BLOCKED，而不是跑到第 2 步才炸。
set -u

if ! command -v verilator >/dev/null 2>&1; then
    echo "本机没有 verilator，跳过"
    exit 0
fi

ROOT="$(verilator --getenv VERILATOR_ROOT 2>/dev/null || true)"
[ -n "$ROOT" ] || ROOT=/usr/share/verilator
INC="$ROOT/include"

if [ -f "$INC/verilated.mk" ] && [ -f "$INC/verilated_std.sv" ]; then
    echo "verilator 运行时文件齐全（$INC）"
    exit 0
fi

RAW="$(verilator --version 2>/dev/null | awk '{print $2}')"
# 发行版会在版本号后面挂后缀（fedora-5.022 之类），只取前两段数字
VER="$(echo "$RAW" | grep -Eo '^[0-9]+\.[0-9]+' || true)"
if [ -z "$VER" ]; then
    echo "取不到 verilator 版本号（$RAW），不补"
    exit 0
fi

echo "verilator $VER 缺 $INC 下的运行时文件，从上游源码包补"
mkdir -p /opt/sandboxbenchlab/build || exit 0
cd /opt/sandboxbenchlab/build || exit 0
TGZ="verilator-$VER.tar.gz"
ok=0
for url in \
    "https://github.com/verilator/verilator/archive/refs/tags/v$VER.tar.gz" \
    "https://github.com/verilator/verilator/archive/v$VER.tar.gz"
do
    if curl -fsSL -m 120 -o "$TGZ" "$url"; then ok=1; break; fi
done
if [ "$ok" != "1" ]; then
    echo "下载失败：verilator v$VER 源码包"
    rm -f "$TGZ"
    exit 0
fi

rm -rf "verilator-$VER"
if tar -xzf "$TGZ" -C /opt/sandboxbenchlab/build 2>/dev/null && [ -d "/opt/sandboxbenchlab/build/verilator-$VER/include" ]; then
    mkdir -p "$INC"
    cp -a "/opt/sandboxbenchlab/build/verilator-$VER/include/." "$INC/" && \
        echo "已补 $(ls "$INC" | wc -l) 个文件到 $INC"
    # verilator 5 起 include/ 里还引用了 vltstd/（SystemVerilog 标准包）
    if [ -d "/opt/sandboxbenchlab/build/verilator-$VER/include/vltstd" ]; then
        echo "含 vltstd：$(ls "$INC/vltstd" | wc -l) 个文件"
    fi
else
    echo "解包失败或源码包里没有 include/"
fi
rm -rf "verilator-$VER" "$TGZ"

# 上游的 GitHub 源码归档里没有 verilated.mk，只有 verilated.mk.in——那份是给
# autoconf 做替换用的，而 /usr/share/verilator 里同样只有 .in。发行版漏装的
# 正是「configure 之后生成的那两份」。这里按 .in 自己生成：占位符一共 17 个，
# 全是编译器名、标准版本与链接库，没有路径推导，照着常见的 gcc 取值填即可。
if [ ! -f "$INC/verilated.mk" ] && [ -f "$INC/verilated.mk.in" ]; then
    echo "从 verilated.mk.in 生成 verilated.mk"
    sed -e 's|@AR@|ar|g' \
        -e 's|@CXX@|g++|g' \
        -e 's|@OBJCACHE@||g' \
        -e 's|@PERL@|/usr/bin/perl|g' \
        -e 's|@PYTHON3@|/usr/bin/python3|g' \
        -e 's|@CFG_WITH_CCWARN@|0|g' \
        -e 's|@CFG_WITH_LONGTESTS@|0|g' \
        -e 's|@CFG_CXXFLAGS_PROFILE@||g' \
        -e 's|@CFG_CXXFLAGS_STD@|-std=c++14|g' \
        -e 's|@CFG_CXXFLAGS_STD_NEWEST@|-std=c++17|g' \
        -e 's|@CFG_CXXFLAGS_NO_UNUSED@|-Wno-unused|g' \
        -e 's|@CFG_CXXFLAGS_WEXTRA@||g' \
        -e 's|@CFG_CXXFLAGS_COROUTINES@|-fcoroutines|g' \
        -e 's|@CFG_CXXFLAGS_PCH_I@|-I|g' \
        -e 's|@CFG_GCH_IF_CLANG@||g' \
        -e 's|@CFG_LDFLAGS_VERILATED@|-pthread|g' \
        -e 's|@CFG_LDLIBS_THREADS@|-lpthread|g' \
        "$INC/verilated.mk.in" > "$INC/verilated.mk"
fi

if [ ! -f "$INC/verilated_config.h" ] && [ -f "$INC/verilated_config.h.in" ]; then
    echo "从 verilated_config.h.in 生成 verilated_config.h"
    sed -e 's|@PACKAGE_NAME@|verilator|g' \
        -e "s|@PACKAGE_VERSION@|$VER|g" \
        -e "s|@VERILATOR_VERSION_INTEGER@|$(echo "$VER" | awk -F. '{printf "%d%03d%03d", $1, $2, $3}')|g" \
        "$INC/verilated_config.h.in" > "$INC/verilated_config.h"
fi

if [ -f "$INC/verilated.mk" ]; then
    echo "修复完成：$INC/verilated.mk 已就位"
else
    echo "修复未完成：$INC/verilated.mk 仍缺失"
fi
