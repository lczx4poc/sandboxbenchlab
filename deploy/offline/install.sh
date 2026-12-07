#!/usr/bin/env bash
# ============================================================================
# install.sh — 离线发行包的一键安装（在目标物理机上执行）
#
#   tar --zstd -xf sandboxbenchlab-platform-*.tar.zst -C /opt
#   cd /opt/sandboxbenchlab-*  &&  bash install.sh
#
#   bash install.sh --dest /opt/sandboxbenchlab       # 平台装到这里
#   bash install.sh --port 8000 --unit sandboxbenchlab
#   bash install.sh --skip-deps                 # 只装平台，不碰系统包
#   bash install.sh --skip-images               # 不 load 镜像（容器用例将 BLOCKED）
#   bash install.sh --skip-assets               # 不铺实验资产（资产现场自备时用）
#   bash install.sh --refresh-assets            # 覆盖 /opt/sandboxbenchlab 下现场改过的资产
#
# 顺序：系统依赖 → pip 轮子 → 容器镜像 → 单文件二进制 → 平台代码
#       → 实验资产 → 数据库/内核模块/systemd（交给平台自带的 deploy/install.sh）
# 每一步失败都不打断后面的步骤：缺什么最后统一列出来，能跑的先跑起来。
#
# 不碰网络：系统包只从包内本地仓库装，pip 只从包内轮子装。
# ============================================================================
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEST=/opt/sandboxbenchlab
PORT=8000
UNIT=sandboxbenchlab
WITH_DEPS=1
WITH_IMAGES=1
WITH_ASSETS=1
REFRESH_ASSETS=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dest) DEST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --unit) UNIT="$2"; shift 2 ;;
    --skip-deps) WITH_DEPS=0; shift ;;
    --skip-images) WITH_IMAGES=0; shift ;;
    --skip-assets) WITH_ASSETS=0; shift ;;
    --refresh-assets) REFRESH_ASSETS=1; shift ;;
    -h|--help) sed -n '2,21p' "$0"; exit 0 ;;
    *) echo "未知参数：$1"; exit 2 ;;
  esac
done

log(){ printf '\033[32m[install]\033[0m %s\n' "$*"; }
warn(){ printf '\033[33m[warn]\033[0m %s\n' "$*"; }
die(){ printf '\033[31m[error]\033[0m %s\n' "$*"; exit 1; }
step(){ printf '\n\033[36m== %s ==\033[0m\n' "$*"; }

[ "$(id -u)" = "0" ] || die "需要 root：sudo bash install.sh"
[ -f "$HERE/platform/server.py" ] || die "包不完整：$HERE/platform/server.py 不存在"
[ -x "$HERE/deploy/install.sh" ] || [ -f "$HERE/deploy/install.sh" ] || die "包不完整：缺 deploy/install.sh"

MISS=()
ARCH=$(uname -m)

# ---------- 机型与包名核对 ----------
BUILT_FLAVOR=rhel
if [ -f "$HERE/bin/build-env.txt" ]; then
  . "$HERE/bin/build-env.txt"
  case "${OS_ID:-}" in
    rhel|centos|rocky|almalinux|fedora|ol|scientific) BUILT_FLAVOR=rhel ;;
    ubuntu|debian|linuxmint|pop) BUILT_FLAVOR=ubuntu ;;
  esac
fi

if command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
  NOW_FLAVOR=rhel
elif command -v apt-get >/dev/null 2>&1; then
  NOW_FLAVOR=ubuntu
else
  NOW_FLAVOR=unknown
fi

log "包：$(basename "$HERE")"
log "本机：$ARCH  $(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME")  包管理器族：$NOW_FLAVOR"
if [ "$NOW_FLAVOR" != "$BUILT_FLAVOR" ]; then
  warn "这个包是在 $BUILT_FLAVOR 系上打的，本机是 $NOW_FLAVOR 系 —— 系统包那部分对不上，已跳过"
  warn "请改用 …-${NOW_FLAVOR}-x86_64.tar.zst"
  WITH_DEPS=0
fi
[ "$ARCH" = "x86_64" ] || warn "包内二进制（ffmpeg/weed/warp/镜像）只对 x86_64 有效"

[ -f "$HERE/COMPONENTS.txt" ] && { echo; cat "$HERE/COMPONENTS.txt"; echo; }

RUNLOG=/var/log/sandboxbenchlab-offline-install.log
exec > >(tee -a "$RUNLOG") 2>&1
log "安装日志：$RUNLOG"

# 包清单：由打包脚本写入，装的时候不再手抄一份，避免两边清单漂移
PKGLIST="$HERE/pkgs/pkglist.txt"
read_pkgs(){
  if [ -f "$PKGLIST" ]; then
    grep -v '^[[:space:]]*#' "$PKGLIST" | grep -v '^[[:space:]]*$' | tr '\n' ' '
  fi
}

# ---------------------------------------------------------------- 1 系统依赖
install_deps_rpm(){
  local dir="$HERE/pkgs/rpm"
  if [ ! -d "$dir" ] || [ -z "$(ls -A "$dir" 2>/dev/null)" ]; then
    warn "包里没有 rpm，跳过系统依赖"; return 1
  fi

  local PKGS; PKGS=$(read_pkgs)
  if [ -z "$PKGS" ]; then
    # 包清单缺失（老包）时退化成「本地仓库里所有包都试一遍」
    warn "缺 pkgs/pkglist.txt，改为整仓库安装"
    PKGS="*"
  fi

  if [ -d "$dir/repodata" ]; then
    log "用本地 repodata 安装（--disablerepo='*'，不会访问网络）"
    if dnf -y --disablerepo='*' --repofrompath="sandboxbenchlablocal,file://$dir" \
         --setopt=install_weak_deps=False --nogpgcheck --skip-broken \
         install $PKGS 2>&1 | tail -25; then
      log "系统依赖安装完成"
      return 0
    fi
    warn "本地仓库安装有失败项，改用 rpm -Uvh 兜底"
  fi

  # 兜底：不加 --nodeps / --force。rpm 在一次事务里自己会排依赖顺序；
  # 加了 nodeps 就可能把 glibc 这种关键包装成半截，机器直接起不来。
  log "用 rpm -Uvh 整批安装（不加 nodeps，rpm 自己排顺序）"
  rpm -Uvh --replacepkgs --oldpackage "$dir"/*.rpm >/tmp/sandboxbenchlab-rpm.log 2>&1
  local rc=$?
  if [ "$rc" = "0" ]; then
    log "系统依赖安装完成"
  else
    warn "rpm -Uvh 返回 $rc，详见 /tmp/sandboxbenchlab-rpm.log"
    MISS+=("部分 rpm")
  fi
  return "$rc"
}

install_deps_deb(){
  local dir="$HERE/pkgs/deb"
  if [ ! -d "$dir" ] || [ -z "$(ls -A "$dir" 2>/dev/null)" ]; then
    warn "包里没有 deb，跳过系统依赖"; return 1
  fi

  local PKGS; PKGS=$(read_pkgs)
  [ -n "$PKGS" ] || PKGS=""

  if [ -f "$dir/Packages" ]; then
    local list=/etc/apt/sources.list.d/sandboxbenchlab-offline.list
    echo "deb [trusted=yes] file://$dir ./" > "$list"
    log "本地 apt 源：$list（只认这一个源，不访问网络）"
    local -a APT
    APT=(-o Dir::Etc::sourcelist="$list" -o Dir::Etc::sourceparts="-"
         -o APT::Get::List-Cleanup="0" -o Acquire::AllowInsecureRepositories=true)
    DEBIAN_FRONTEND=noninteractive apt-get "${APT[@]}" update >/dev/null 2>&1
    if DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends "${APT[@]}" \
         install $PKGS 2>&1 | tail -25; then
      rm -f "$list"
      log "系统依赖安装完成"
      return 0
    fi
    warn "本地源安装有失败项，改用 dpkg -i 兜底"
    rm -f "$list"
  fi

  log "用 dpkg -i 整批安装（依赖不保证有顺序，装两轮）"
  dpkg -i "$dir"/*.deb >/tmp/sandboxbenchlab-deb.log 2>&1
  dpkg --configure -a >/dev/null 2>&1
  dpkg -i "$dir"/*.deb >>/tmp/sandboxbenchlab-deb.log 2>&1
  warn "dpkg -i 结束，缺依赖见 /tmp/sandboxbenchlab-deb.log"
  MISS+=("部分 deb")
  return 0
}

if [ "$WITH_DEPS" = "1" ]; then
  step "系统依赖"
  if [ "$NOW_FLAVOR" = "rhel" ]; then
    install_deps_rpm || warn "系统依赖有缺项"
  else
    install_deps_deb || warn "系统依赖有缺项"
  fi
  # Debian 系的 initdb/postgres 不在 PATH，平台自带 install.sh 也会补，这里先补一次
  if [ "$NOW_FLAVOR" = "ubuntu" ]; then
    pgbin=$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | head -1)
    if [ -n "$pgbin" ]; then
      for f in "$pgbin"/*; do ln -sf "$f" "/usr/local/bin/$(basename "$f")" 2>/dev/null; done
      hash -r 2>/dev/null || true
      log "PostgreSQL 工具已补到 /usr/local/bin"
    fi
  fi
else
  warn "按参数跳过系统依赖"
fi

# ---------------------------------------------------------------- 2 pip 轮子
# 装到平台自己的目录 /opt/sandboxbenchlab/vendor，再用 .pth 挂到解释器的搜索路径上。
# 为什么不直接 pip install 进系统 site-packages：RHEL 上 packaging / six 这些
# 是 rpm 装的，没有 RECORD 文件，pip 想升级就会「Cannot uninstall ...」把整批
# 安装掀翻——我们只要 numpy/faiss/ray 这些用例要用的包，没有理由去动系统包。
step "Python 轮子"
VENDOR="$DEST/vendor"
if [ -d "$HERE/wheels" ] && [ -n "$(ls -A "$HERE/wheels" 2>/dev/null)" ]; then
  if ! python3 -m pip --version >/dev/null 2>&1; then
    warn "本机没有 pip（需系统包 python3-pip），轮子装不了"; MISS+=("pip")
  else
    mkdir -p "$VENDOR"
    WHEELS_OK=0
    # --no-deps 逐个装：每个轮子各管各的，任何一个失败都不牵连别的。
    # 依赖由我们自己保证（都在 wheels/ 里，且这几个包的核心依赖是 numpy）。
    for pkg in numpy pandas pillow python-docx faiss-cpu onnxruntime ray; do
      whl=$(ls -1 "$HERE/wheels"/${pkg//-/_}*.whl "$HERE/wheels"/${pkg}*.whl 2>/dev/null | head -1)
      [ -n "$whl" ] || { warn "wheels/ 里没有 $pkg 的轮子"; continue; }
      python3 -m pip install -q --no-index --no-deps --target "$VENDOR" \
        --upgrade "$whl" 2>/dev/null \
        || python3 -m pip install -q --no-index --no-deps --target "$VENDOR" \
             --upgrade --break-system-packages "$whl" 2>&1 | tail -2
    done
    # 依赖补充：把 wheels/ 里其余的轮子也铺进去（--target 不管重复，先到先得）
    python3 -m pip install -q --no-index --no-deps --target "$VENDOR" \
      --upgrade $(ls -1 "$HERE/wheels"/*.whl) 2>/dev/null || true

    # .pth 挂载：所有用到这个 python3 的场景（含 systemd 里的平台进程）都能 import 到
    SP=$(python3 -c "import sysconfig;print(sysconfig.get_paths()['purelib'])" 2>/dev/null)
    if [ -n "$SP" ] && [ -d "$SP" ]; then
      echo "$VENDOR" > "$SP/sandboxbenchlab-vendor.pth"
      log "已挂载 $VENDOR 到 $SP/sandboxbenchlab-vendor.pth"
    else
      warn "找不到 python 的 site-packages，改用 PYTHONPATH（systemd 里也要设）"
      echo "export PYTHONPATH=$VENDOR:\${PYTHONPATH:-}" > /etc/profile.d/sandboxbenchlab-vendor.sh
    fi

    for m in numpy PIL docx faiss onnxruntime ray; do
      if python3 -c "import $m" >/dev/null 2>&1; then
        WHEELS_OK=$((WHEELS_OK+1))
      else
        warn "装完仍 import 不到：$m"
      fi
    done
    if [ "$WHEELS_OK" -ge 4 ]; then log "轮子可用（$WHEELS_OK/6 个核心模块可 import）"
    else MISS+=("pip 轮子"); fi
  fi
else
  warn "包里没有 wheels/：FA01/APP-ORCH-01/APP-MEDIA-01/APP-FIN-01 可能缺 python 包"
  MISS+=("pip 轮子")
fi

# ---------------------------------------------------------------- 3 容器镜像
step "容器镜像"
if [ "$WITH_IMAGES" = "1" ] && [ -d "$HERE/images" ] && [ -n "$(ls -A "$HERE/images" 2>/dev/null)" ]; then
  RT=""
  command -v podman >/dev/null 2>&1 && RT=podman
  [ -z "$RT" ] && command -v docker >/dev/null 2>&1 && RT=docker
  if [ -z "$RT" ]; then
    warn "本机没有 podman/docker，镜像 load 不了（容器类用例将 BLOCKED）"; MISS+=("容器运行时")
  else
    for f in "$HERE"/images/*.tar; do
      [ -f "$f" ] || continue
      tag=$(tar -xOf "$f" manifest.json 2>/dev/null \
            | python3 -c "import json,sys;m=json.load(sys.stdin);print(m[0]['RepoTags'][0])" 2>/dev/null)
      if [ -z "$tag" ]; then warn "读不出 $(basename "$f") 的镜像标签"; MISS+=("镜像 $(basename "$f")"); continue; fi
      if "$RT" image inspect "$tag" >/dev/null 2>&1; then
        log "已存在，跳过：$tag"; continue
      fi
      log "load $(basename "$f") → $tag（$(du -h "$f" | awk '{print $1}')）"
      if "$RT" load -i "$f" 2>&1 | tail -3; then
        :
      else
        warn "load 失败：$(basename "$f")"; MISS+=("镜像 $tag")
      fi
    done
    "$RT" images 2>/dev/null | grep -i 'sandboxbenchlab-sbx' || warn "load 完没看到 sandboxbenchlab-sbx 镜像"
  fi
else
  warn "包里没有镜像或已按参数跳过：容器类用例（SBX-RUNTIME-01/DB-OLTP-01 等）将 BLOCKED"
fi

# ---------------------------------------------------------------- 4 单文件二进制
step "单文件二进制"

# ffmpeg：APP-MEDIA-01 要 libx264，发行版的 ffmpeg-free 常常没有；包里带静态构建。
if [ -x "$HERE/bin/ffmpeg-static" ]; then
  install -m 755 "$HERE/bin/ffmpeg-static" /usr/local/bin/ffmpeg-static
  if command -v ffmpeg >/dev/null 2>&1 && ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libx264; then
    log "系统 ffmpeg 已带 libx264，保留系统版；静态版留在 /usr/local/bin/ffmpeg-static"
  else
    ln -sf /usr/local/bin/ffmpeg-static /usr/local/bin/ffmpeg
    hash -r 2>/dev/null || true
    log "系统 ffmpeg 缺 libx264，已把静态版接到 /usr/local/bin/ffmpeg"
  fi
  ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libx264 \
    || warn "ffmpeg 仍不支持 libx264：APP-MEDIA-01 的视频素材会生成失败"
fi

for b in weed warp; do
  [ -x "$HERE/bin/$b" ] || continue
  install -m 755 "$HERE/bin/$b" "/usr/local/bin/$b"
  log "$b → /usr/local/bin/$b"
done

# verilator include/ 不全时用随包源码补（Debian 的 4.038 缺 verilated_std.sv）
if command -v verilator >/dev/null 2>&1; then
  VROOT=$(verilator --getenv VERILATOR_ROOT 2>/dev/null); VROOT=${VROOT:-/usr/share/verilator}
  VV=$(cat "$HERE/bin/verilator.version" 2>/dev/null)
  need_inc=0
  [ -f "$VROOT/include/verilated_std.sv" ] || need_inc=1
  [ -f "$VROOT/include/verilated.mk" ] || need_inc=1
  if [ "$need_inc" = "1" ] && [ -n "$VV" ] && [ -f "$HERE/bin/verilator-$VV.tar.gz" ]; then
    log "verilator $VV 缺 include/ 运行时文件，用随包源码补"
    tmp=$(mktemp -d)
    if tar -xzf "$HERE/bin/verilator-$VV.tar.gz" -C "$tmp" 2>/dev/null \
       && [ -d "$tmp/verilator-$VV/include" ]; then
      mkdir -p "$VROOT/include"
      cp -a "$tmp/verilator-$VV/include/." "$VROOT/include/" 2>/dev/null
      # 上游归档只有 .in，按 .in 生成 .mk / .h（与平台 verilator_repair.sh 同口径）
      if [ ! -f "$VROOT/include/verilated.mk" ] && [ -f "$VROOT/include/verilated.mk.in" ]; then
        sed -e 's|@AR@|ar|g' -e 's|@CXX@|g++|g' -e 's|@OBJCACHE@||g' \
            -e 's|@PERL@|/usr/bin/perl|g' -e 's|@PYTHON3@|/usr/bin/python3|g' \
            -e 's|@CFG_WITH_CCWARN@|0|g' -e 's|@CFG_WITH_LONGTESTS@|0|g' \
            -e 's|@CFG_CXXFLAGS_PROFILE@||g' -e 's|@CFG_CXXFLAGS_STD@|-std=c++14|g' \
            -e 's|@CFG_CXXFLAGS_STD_NEWEST@|-std=c++17|g' \
            -e 's|@CFG_CXXFLAGS_NO_UNUSED@|-Wno-unused|g' \
            -e 's|@CFG_CXXFLAGS_WEXTRA@||g' -e 's|@CFG_CXXFLAGS_COROUTINES@|-fcoroutines|g' \
            -e 's|@CFG_CXXFLAGS_PCH_I@|-I|g' -e 's|@CFG_GCH_IF_CLANG@||g' \
            -e 's|@CFG_LDFLAGS_VERILATED@|-pthread|g' -e 's|@CFG_LDLIBS_THREADS@|-lpthread|g' \
            "$VROOT/include/verilated.mk.in" > "$VROOT/include/verilated.mk"
      fi
      log "verilator include/ 已补：$(ls "$VROOT/include" | wc -l) 个文件"
      [ -f "$VROOT/include/verilated.mk" ] || warn "verilated.mk 仍未生成：APP-EDA-01 构建会失败"
    else
      warn "verilator 源码解包失败"
    fi
    rm -rf "$tmp"
  elif [ "$need_inc" = "1" ]; then
    warn "verilator include/ 不全且包里没有对应源码包：APP-EDA-01 构建会失败"
  else
    log "verilator include/ 已齐全"
  fi
fi

# ---------------------------------------------------------------- 5 平台代码
step "平台代码 → $DEST"
mkdir -p "$DEST"
if [ -d "$DEST/platform" ] && [ -f "$DEST/data/settings.json" ]; then
  log "已有平台在 $DEST：保留 data/ 与 evidence/，只覆盖代码"
fi
for d in platform web catalog tools deploy docs; do
  [ -e "$HERE/$d" ] || continue
  rm -rf "$DEST/$d.new"
  cp -a "$HERE/$d" "$DEST/$d.new" || die "复制 $d 失败"
  rm -rf "$DEST/$d"
  mv "$DEST/$d.new" "$DEST/$d"
done
for f in README.md VERSION start.sh; do
  [ -f "$HERE/$f" ] && cp -a "$HERE/$f" "$DEST/$f"
done
# 注意：不把离线安装脚本拷成 $DEST/install.sh。$DEST 下要有的是平台自带的
# 那个入口（转给 deploy/install.sh），离线包根上的 install.sh 依赖 pkgs/、
# images/，拷过去以后在 $DEST 里重跑会找不到包。
find "$DEST" -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null
mkdir -p "$DEST"/{data,evidence,catalog,web,platform,tools}
log "代码就位：$(find "$DEST/platform" -name '*.py' | wc -l) 个 py 文件"

# HPL / HPCG 的路径兼容软链：用例第 2 步 cd 到 bench/hpl-2.3，第 5 步直接
# ./xhpl / ./xhpcg，而编译产物实际在 bin/Linux_SANDBOXBENCHLAB/ 与 bin/ 下。补两条软链，
# 让「开箱就能跑」成立——这不是改测试条件，只是把产物摆到用例会去看的位置。
for pair in "/opt/sandboxbenchlab/bench/hpl-2.3/xhpl:/opt/sandboxbenchlab/bench/hpl-2.3/bin/Linux_SANDBOXBENCHLAB/xhpl" \
            "/opt/sandboxbenchlab/bench/hpl-2.3/xhpcg:/opt/sandboxbenchlab/bench/hpcg-3.1/bin/xhpcg" \
            "/opt/sandboxbenchlab/bench/hpcg-3.1/xhpcg:/opt/sandboxbenchlab/bench/hpcg-3.1/bin/xhpcg"; do
  lnk=${pair%%:*}; tgt=${pair#*:}
  [ -f "$tgt" ] || continue
  [ -e "$lnk" ] || ln -sf "$tgt" "$lnk" 2>/dev/null
done

# ---------------------------------------------------------------- 6 平台自带部署
step "数据库 / 内核模块 / systemd（交给平台自带部署脚本）"
# --no-packages：系统包上一步已装过，这里不让它再碰网络
if bash "$DEST/deploy/install.sh" --appdir "$DEST" --port "$PORT" --unit "$UNIT" --no-packages; then
  log "平台部署完成"
else
  warn "平台部署脚本返回非 0，看 /var/log/sandboxbenchlab.log"
  MISS+=("平台部署（部分）")
fi

# ---------------------------------------------------------------- 7 实验资产
step "实验资产 → /opt/sandboxbenchlab"
if [ "$WITH_ASSETS" = "0" ]; then
  warn "按参数跳过实验资产（用例要读 /opt/sandboxbenchlab 下的文件，缺了会显示 BLOCKED）"
elif [ -d "$HERE/assets/opt_sandboxbenchlab" ]; then
  python3 - "$HERE/assets/opt_sandboxbenchlab" "$REFRESH_ASSETS" <<'PY'
import hashlib, io, json, os, shutil, sys
src, force = sys.argv[1], sys.argv[2] == "1"
STATE = "/opt/sandboxbenchlab/.offline-assets.sha256"


def sha(p):
    try:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for c in iter(lambda: f.read(1 << 20), b""):
                h.update(c)
        return h.hexdigest()
    except OSError:
        return ""


rec = {}
if os.path.exists(STATE):
    try:
        rec = json.load(io.open(STATE, encoding="utf-8"))
    except (OSError, ValueError):
        rec = {}
new = {}
st = {"new": 0, "same": 0, "kept": 0, "upd": 0, "fail": 0}

for root, dirs, files in os.walk(src):
    rel = os.path.relpath(root, src)
    dst = "/opt/sandboxbenchlab" if rel == "." else os.path.join("/opt/sandboxbenchlab", rel)
    os.makedirs(dst, exist_ok=True)
    for fn in files:
        sp = os.path.join(root, fn)
        tp = os.path.join(dst, fn)
        hs = sha(sp)
        if not os.path.exists(tp):
            try:
                shutil.copy2(sp, tp)
                new[tp] = hs
                st["new"] += 1
            except OSError as e:
                print("  [败] %s：%s" % (tp, e))
                st["fail"] += 1
            continue
        hc = sha(tp)
        if hc == hs:
            new[tp] = hs
            st["same"] += 1
        elif force or rec.get(tp) == hc:
            try:
                shutil.copy2(sp, tp)
                new[tp] = hs
                st["upd"] += 1
            except OSError as e:
                print("  [败] %s：%s" % (tp, e))
                st["fail"] += 1
                new[tp] = hc
        else:
            new[tp] = hc
            st["kept"] += 1

try:
    json.dump(new, io.open(STATE, "w", encoding="utf-8"), ensure_ascii=False, sort_keys=True)
except OSError:
    pass
print("  资产：新增 %d，更新 %d，未变 %d，保留现场版 %d，失败 %d"
      % (st["new"], st["upd"], st["same"], st["kept"], st["fail"]))
PY
else
  warn "包里没有 assets/opt_sandboxbenchlab"
fi

# 用例会直接 cd 进去的目录，空目录也必须有
for d in bin cases data logs evidence fio pg rel-fault-01 s3 build bench bench/gapbs \
         bench/kafka/data bench/kafka/zk bench/kafka/logs; do
  mkdir -p "/opt/sandboxbenchlab/$d"
done

# ---------------------------------------------------------------- 8 完成
step "完成"
systemctl restart "$UNIT" >/dev/null 2>&1 || true
sleep 2

HEALTH=""
for i in 1 2 3 4 5; do
  HEALTH=$(curl -s -m 3 "http://127.0.0.1:$PORT/api/health" 2>/dev/null)
  [ -n "$HEALTH" ] && break
  sleep 1
done

if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
  firewall-cmd --add-port="$PORT"/tcp --permanent >/dev/null 2>&1 && firewall-cmd --reload >/dev/null 2>&1 \
    && log "firewalld 已放通 $PORT/tcp"
fi

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
if [ -n "$HEALTH" ]; then
  log "健康检查通过：$HEALTH"
  log "控制台： http://${IP:-127.0.0.1}:$PORT"
else
  warn "健康检查没通过。排查：systemctl status $UNIT ; tail -50 /var/log/sandboxbenchlab.log"
  MISS+=("平台健康检查")
fi

if [ -s "$HERE/pkgs/MISSING.txt" ]; then
  warn "打包时就没下到的包：$(tr '\n' ' ' < "$HERE/pkgs/MISSING.txt")"
fi
if [ ${#MISS[@]} -gt 0 ]; then
  warn "本次安装的缺项："
  printf '   - %s\n' "${MISS[@]}"
  warn "缺项对应的用例会显示 BLOCKED，不影响其他用例；补齐后重跑本脚本即可"
fi

echo
echo "  下一步：浏览器打开控制台 →「环境」页点「重新探测」→ 选用例 → 新建 Plan"
echo "  自检：bash $HERE/check.sh"
echo
