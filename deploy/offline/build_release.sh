#!/usr/bin/env bash
# ============================================================================
# build_release.sh — 在现场机上打「离线发行包」（拷到别的物理机也能直接跑）
#
#   在 RHEL 系机器上执行 → 出 …-rhel-x86_64.tar.zst
#   在 Debian 系机器上执行 → 出 …-ubuntu-x86_64.tar.zst
#
# 包内容：
#   platform/ web/ catalog/ tools/ deploy/ docs/  平台本体（与 /opt/sandboxbenchlab 一致）
#   assets/opt_sandboxbenchlab/                              /opt/sandboxbenchlab 实验资产快照（不含运行期数据）
#   pkgs/                                          系统依赖（rpm 带 repodata / deb 带 Packages）
#   wheels/                                        pip 离线轮子
#   images/                                        容器基础镜像与数据库镜像（docker-archive）
#   bin/                                           单文件二进制 + verilator 源码包
#   install.sh / check.sh                          目标机一键安装与自检
#
# 口径：
#   * 只装「跑通需要的东西」。evidence/ logs/ fio/ pg/ rel-fault-01/ s3/ kafka 数据 一律不进包——
#     那是目标机自己要重新产生的；打进去等于把上一台的读数当成新机器的事实。
#   * 单个包下载失败不中断整轮，记进 pkgs/MISSING.txt，装的时候逐条提示。
#   * 体积不做优化，zstd 压一遍即可。
#
# 用法：
#   bash deploy/offline/build_release.sh
#   bash deploy/offline/build_release.sh --skip-images     # 调试时跳过镜像
#   bash deploy/offline/build_release.sh --out /data --keep-stage
#   bash deploy/offline/build_release.sh --reuse-pkgs /root/old/stage/x/pkgs
#       （包名修正后重打时用：沿用上一次已经下好的系统包，不重新拉一遍）
# ============================================================================
set -uo pipefail

SRC=${SRC:-/opt/sandboxbenchlab}
ASSET_HOME=${ASSET_HOME:-/opt/sandboxbenchlab}
OUTROOT=${OUTROOT:-/root/sandboxbenchlab-release}
FLAVOR=""
WITH_PKGS=1
WITH_WHEELS=1
WITH_IMAGES=1
WITH_ASSETS=1
KEEP_STAGE=0
REUSE_PKGS=""
ZSTD_LEVEL=${ZSTD_LEVEL:-9}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUTROOT="$2"; shift 2 ;;
    --flavor) FLAVOR="$2"; shift 2 ;;
    --src) SRC="$2"; shift 2 ;;
    --home) ASSET_HOME="$2"; shift 2 ;;
    --skip-pkgs) WITH_PKGS=0; shift ;;
    --skip-wheels) WITH_WHEELS=0; shift ;;
    --skip-images) WITH_IMAGES=0; shift ;;
    --skip-assets) WITH_ASSETS=0; shift ;;
    --reuse-pkgs) REUSE_PKGS="$2"; shift 2 ;;
    --keep-stage) KEEP_STAGE=1; shift ;;
    --level) ZSTD_LEVEL="$2"; shift 2 ;;
    -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
    *) echo "未知参数：$1"; exit 2 ;;
  esac
done

log(){ printf '\033[32m[build]\033[0m %s\n' "$*"; }
warn(){ printf '\033[33m[warn]\033[0m %s\n' "$*"; }
die(){ printf '\033[31m[error]\033[0m %s\n' "$*"; exit 1; }

[ "$(id -u)" = "0" ] || die "需要 root 运行"
[ -f "$SRC/platform/server.py" ] || die "找不到平台：$SRC/platform/server.py"

ARCH=$(uname -m)
[ "$ARCH" = "x86_64" ] || warn "当前架构 $ARCH，包内二进制只对 x86_64 有效"

if command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
  DETECTED=rhel
elif command -v apt-get >/dev/null 2>&1; then
  DETECTED=ubuntu
else
  die "既没有 dnf/yum 也没有 apt-get，无法判断发行版"
fi
[ -n "$FLAVOR" ] || FLAVOR=$DETECTED
[ "$FLAVOR" = "$DETECTED" ] || warn "指定 flavor=$FLAVOR，但本机是 $DETECTED 系，依赖清单仍按本机实际收集"

VER=$(tr -d ' \r\n' < "$SRC/VERSION" 2>/dev/null); [ -n "$VER" ] || VER=0.0.0
STAMP=$(date +%Y%m%d)
NAME="sandboxbenchlab-platform-${VER}-${STAMP}-${FLAVOR}"
STAGE="$OUTROOT/stage/$NAME"
OUTFILE="$OUTROOT/${NAME}-${ARCH}.tar.zst"
MISS="$OUTROOT/pkgs-missing.txt"

OS_NAME=$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-unknown}")
PYVER=$(python3 -V 2>&1 | awk '{print $2}')

log "发行包：$NAME"
log "来源 $SRC（v$VER）｜资产 $ASSET_HOME｜架构 $ARCH｜Python $PYVER｜$OS_NAME"

rm -rf "$STAGE"; mkdir -p "$STAGE" "$OUTROOT"
BUILD_LOG="$OUTROOT/build-${NAME}.log"
: > "$MISS"
exec > >(tee -a "$BUILD_LOG") 2>&1

# ---------------------------------------------------------------- 1 平台本体
collect_platform(){
  log "复制平台代码（排 data/ evidence/ 缓存 临时件）"
  ( cd "$SRC" && tar -cf - \
      --exclude='./data' --exclude='./evidence' --exclude='./.tmp' \
      --exclude='__pycache__' --exclude='*.pyc' --exclude='*.pyo' \
      --exclude='*.log' --exclude='*.bak' \
      platform web catalog tools deploy docs start.sh README.md VERSION MANIFEST.txt \
      2>/dev/null | tar -C "$STAGE" -xf - ) || warn "平台复制有告警（多为被排除的路径不存在）"

  [ -f "$STAGE/platform/server.py" ] || die "平台复制失败：缺 $STAGE/platform/server.py"
  log "平台文件 $(find "$STAGE/platform" "$STAGE/web" "$STAGE/catalog" "$STAGE/tools" "$STAGE/deploy" "$STAGE/docs" -type f | wc -l) 个，$(du -sh "$STAGE" | awk '{print $1}')"
}

# ---------------------------------------------------------------- 2 实验资产
collect_assets(){
  if [ "$WITH_ASSETS" != "1" ]; then warn "按参数跳过资产"; return 0; fi
  if [ ! -d "$ASSET_HOME" ]; then warn "本机没有 $ASSET_HOME，跳过资产"; return 0; fi
  log "复制实验资产 $ASSET_HOME（排运行期目录与大文件）"
  local dst="$STAGE/assets/opt_sandboxbenchlab"
  mkdir -p "$dst"
  tar -C "$ASSET_HOME" -cf - \
      --exclude='./evidence' --exclude='./logs' \
      --exclude='./fio' --exclude='./pg' --exclude='./rel-fault-01' --exclude='./s3' \
      --exclude='./bench/kafka/data' --exclude='./bench/kafka/zk' --exclude='./bench/kafka/logs' \
      --exclude='./bench/zstd-*/.git' \
      --exclude='./data/stor-algo-01/rand-*.bin' \
      --exclude='./build/*' \
      --exclude='*.log' --exclude='*.bak' --exclude='__pycache__' --exclude='*.pyc' \
      . 2>/dev/null | tar -C "$dst" -xf - || warn "资产复制有告警"

  # tar 排掉目录后不会补空目录，用例脚本会直接 cd 进去，这里补回来
  local d
  for d in logs evidence fio pg rel-fault-01 s3 bench/kafka/data bench/kafka/zk bench/kafka/logs build; do
    mkdir -p "$dst/$d"
  done
  # MEM-BANDWIDTH-01 的两份布局清单在 logs 里，是资产不是日志
  local f
  for f in mem-bandwidth-01-layouts.txt mem-bandwidth-01-layout-mem.txt; do
    [ -f "$ASSET_HOME/logs/$f" ] && cp -a "$ASSET_HOME/logs/$f" "$dst/logs/" 2>/dev/null
  done
  log "资产 $(find "$dst" -type f | wc -l) 个，$(du -sh "$dst" | awk '{print $1}')"
}

# ---------------------------------------------------------------- 3 系统依赖
RPM_PKGS="sysbench fio stress-ng hyperfine jq numactl
python3-pillow dejavu-sans-mono-fonts google-noto-sans-cjk-ttc-fonts
podman
postgresql-server postgresql-contrib redis
python3-docx libreoffice-writer
gcc gcc-c++ make git zstd lz4
verilator
ipmitool nvme-cli smartmontools pciutils ethtool iperf3 htop sysstat kernel-tools
kernel-modules-extra
openmpi-devel openblas-devel lapack-devel
bpftrace criu nghttp2 perftest libibverbs-utils rdma-core socat"

DEB_PKGS="sysbench fio stress-ng hyperfine jq numactl
python3-pil fonts-dejavu-core fonts-wqy-zenhei
docker.io
postgresql postgresql-contrib redis-server
python3-docx libreoffice-writer
build-essential git zstd lz4 gfortran
ffmpeg verilator
ipmitool nvme-cli smartmontools pciutils ethtool iperf3 htop sysstat linux-tools-generic
libopenmpi-dev libopenblas-dev
nghttp2-client criu perftest ibverbs-utils rdma-core socat"

collect_pkgs_rpm(){
  local dst="$STAGE/pkgs/rpm" dl="$OUTROOT/rpm-download.log"
  mkdir -p "$dst"; : > "$dl"

  if ! command -v createrepo_c >/dev/null 2>&1; then
    log "装 createrepo_c（生成目标机可用的本地仓库元数据）"
    if command -v dnf >/dev/null 2>&1; then dnf -y install createrepo_c; else yum -y install createrepo_c; fi \
      >/tmp/sandboxbenchlab-createrepo.log 2>&1 || warn "createrepo_c 装不上，目标机将退回 rpm -Uvh"
  fi

  # 沿用上一轮下好的 rpm（包名改过、或者只想补几个包时，不必重拉 1G）
  if [ -n "$REUSE_PKGS" ] && [ -d "$REUSE_PKGS/rpm" ]; then
    log "沿用已下载的 rpm：$REUSE_PKGS/rpm"
    cp -a "$REUSE_PKGS/rpm"/*.rpm "$dst"/ 2>/dev/null
    log "沿用 $(ls -1 "$dst"/*.rpm 2>/dev/null | wc -l) 个，本次只补缺的"
  fi

  log "下载 rpm 及其依赖闭包（最慢的一步，日志 $dl）"
  local p
  for p in $RPM_PKGS; do
    printf '  %-34s' "$p"
    if dnf download --resolve --alldeps --exclude='*.i686' --destdir="$dst" "$p" >>"$dl" 2>&1; then
      printf 'ok\n'
    else
      printf 'MISS\n'; echo "$p" >> "$MISS"
    fi
  done

  local n; n=$(ls -1 "$dst"/*.rpm 2>/dev/null | wc -l)
  log "rpm $n 个，$(du -sh "$dst" | awk '{print $1}')"
  if [ "$n" -gt 0 ]; then
    if command -v createrepo_c >/dev/null 2>&1; then
      createrepo_c -q "$dst" >/dev/null 2>&1 && log "本地仓库元数据已建（repodata/）" || warn "createrepo_c 失败"
    else
      warn "没有 createrepo_c：目标机将用 rpm -Uvh 整批装"
    fi
  fi
}

collect_pkgs_deb(){
  local dst="$STAGE/pkgs/deb" err="$OUTROOT/deb-download.err"
  mkdir -p "$dst"; : > "$err"

  # 沿用上一轮下好的 deb：包名没变时不必再把 700 多个包重拉一遍。
  # 复用目录可能是 <reuse>/pkgs/deb，也可能直接指到 deb 目录，两种都认。
  if [ -n "$REUSE_PKGS" ]; then
    local rd=""
    [ -d "$REUSE_PKGS/deb" ] && rd="$REUSE_PKGS/deb"
    [ -z "$rd" ] && [ -d "$REUSE_PKGS" ] && ls "$REUSE_PKGS"/*.deb >/dev/null 2>&1 && rd="$REUSE_PKGS"
    if [ -n "$rd" ]; then
      log "沿用已下载的 deb：$rd"
      cp -a "$rd"/*.deb "$dst"/ 2>/dev/null
      log "沿用 $(ls -1 "$dst"/*.deb 2>/dev/null | wc -l) 个，本次只补缺的"
    else
      warn "复用目录里没找到 deb：$REUSE_PKGS"
    fi
  fi

  log "展开 deb 依赖闭包（几百个包，慢）"
  local names
  names=$(
    for p in $DEB_PKGS; do
      apt-cache depends --recurse --no-recommends --no-suggests --no-conflicts \
        --no-breaks --no-replaces --no-enhances "$p" 2>/dev/null
    done | grep -oE '^[a-z0-9][a-z0-9+.-]*' | sort -u
  )
  local cnt; cnt=$(echo "$names" | wc -l)
  log "共 $cnt 个包名，4 路并发下载"
  echo "$names" | xargs -r -n 8 -P 4 sh -c 'cd "$0" && apt-get download "$@" 2>>"'"$err"'"' "$dst" || true

  local fail
  fail=$(grep -oE "Unable to fetch (file|package) [^:]+" "$err" 2>/dev/null | awk '{print $NF}' | sort -u)
  if [ -n "$fail" ]; then
    log "补下载 $(echo "$fail" | wc -l) 个失败包"
    echo "$fail" | xargs -r -n 4 -P 2 sh -c 'cd "$0" && apt-get download "$@" 2>>"'"$err"'"' "$dst" || true
  fi

  local n; n=$(ls -1 "$dst"/*.deb 2>/dev/null | wc -l)
  log "deb $n 个，$(du -sh "$dst" | awk '{print $1}')"
  if [ "$n" -gt 0 ] && command -v dpkg-scanpackages >/dev/null 2>&1; then
    ( cd "$dst" && dpkg-scanpackages . /dev/null 2>/dev/null > Packages && gzip -9 -f -k Packages )
    log "本地仓库索引已建（Packages / Packages.gz）"
  elif [ "$n" -gt 0 ]; then
    warn "没有 dpkg-scanpackages，目标机将用 dpkg -i --force-depends 整批装"
  fi
}

# ---------------------------------------------------------------- 4 pip 轮子
WHEEL_PKGS="numpy pandas pillow python-docx faiss-cpu onnxruntime ray[default]"

collect_wheels(){
  local dst="$STAGE/wheels"
  mkdir -p "$dst"
  log "下载 pip 轮子（目标机 Python $PYVER / $ARCH）"
  if ! python3 -m pip download -q --dest "$dst" --only-binary=:all: $WHEEL_PKGS >/tmp/sandboxbenchlab-wheel.log 2>&1; then
    warn "纯轮子模式失败，改用允许源码包的模式重试"
    python3 -m pip download -q --dest "$dst" $WHEEL_PKGS >>/tmp/sandboxbenchlab-wheel.log 2>&1 \
      || warn "仍有轮子下载失败，详见 /tmp/sandboxbenchlab-wheel.log"
  fi
  log "轮子 $(ls -1 "$dst" | wc -l) 个，$(du -sh "$dst" | awk '{print $1}')"
}

# ---------------------------------------------------------------- 5 容器镜像
RT=""
collect_images(){
  if command -v podman >/dev/null 2>&1; then RT=podman
  elif command -v docker >/dev/null 2>&1; then RT=docker
  else warn "本机没有 podman/docker，跳过镜像"; return 0; fi
  if [ "$WITH_IMAGES" != "1" ]; then warn "按参数跳过镜像"; return 0; fi

  local dst="$STAGE/images" tag out
  mkdir -p "$dst"
  for tag in localhost/sandboxbenchlab-sbx/base:3 localhost/sandboxbenchlab-sbx/db:1; do
    out="$dst/$(echo "$tag" | tr '/:' '__').tar"
    if ! "$RT" image inspect "$tag" >/dev/null 2>&1; then
      warn "镜像不存在：$tag（目标机上对应用例会 BLOCKED）"; continue
    fi
    log "导出 $tag（$RT）"
    if [ "$RT" = "podman" ]; then
      "$RT" save --format docker-archive -o "$out" "$tag" || { warn "导出失败 $tag"; rm -f "$out"; continue; }
    else
      "$RT" save -o "$out" "$tag" || { warn "导出失败 $tag"; rm -f "$out"; continue; }
    fi
    log "  → $(basename "$out") $(du -h "$out" | awk '{print $1}')"
  done
}

# ---------------------------------------------------------------- 6 单文件二进制
collect_bins(){
  local dst="$STAGE/bin"; mkdir -p "$dst"

  # 静态 ffmpeg：APP-MEDIA-01 要 libx264，RHEL 的 ffmpeg-free 通常没有；imageio-ffmpeg
  # 自带的就是静态构建，拷过去不依赖任何 .so。
  local ff
  ff=$(ls -1 /usr/local/lib/python3*/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-* 2>/dev/null | head -1)
  [ -n "$ff" ] && cp -aL "$ff" "$dst/ffmpeg-static" && chmod 755 "$dst/ffmpeg-static" 2>/dev/null
  if [ -x "$dst/ffmpeg-static" ]; then
    log "静态 ffmpeg $(du -h "$dst/ffmpeg-static" | awk '{print $1}')"
  else
    warn "没有静态 ffmpeg：目标机 APP-MEDIA-01 只靠发行版包（可能缺 libx264）"
  fi

  # SeaweedFS / warp：STOR-OBJ-01 被测端与压测器，单文件静态二进制
  local b src
  for b in weed warp; do
    src=$(command -v "$b" 2>/dev/null)
    [ -z "$src" ] && src=$(ls -1 /opt/sandboxbenchlab/build/"$b" 2>/dev/null | head -1)
    if [ -n "$src" ] && [ -f "$src" ]; then
      cp -a "$src" "$dst/$b" && chmod 755 "$dst/$b"
      log "$b $(du -h "$dst/$b" | awk '{print $1}')"
    else
      warn "本机没有 $b（STOR-OBJ-01 在目标机可能 BLOCKED）"
    fi
  done

  # verilator 源码：Debian 的 4.038 缺 verilated_std.sv，APP-EDA-01 现场补 include/ 需要它。
  # 离线机器没法上网，随包带一份同版本源码。
  local vv
  vv=$(verilator --version 2>/dev/null | awk '{print $2}' | grep -Eo '^[0-9]+\.[0-9]+')
  if [ -n "$vv" ]; then
    log "带 verilator v$vv 源码（目标机 include/ 不全时就地补）"
    if curl -fsSL -m 300 -o "$dst/verilator-$vv.tar.gz" \
        "https://codeload.github.com/verilator/verilator/tar.gz/v$vv" >>/tmp/sandboxbenchlab-verilator.log 2>&1; then
      log "  → $(du -h "$dst/verilator-$vv.tar.gz" | awk '{print $1}')"
    else
      rm -f "$dst/verilator-$vv.tar.gz"
      warn "verilator 源码下载失败"
    fi
    echo "$vv" > "$dst/verilator.version"
  fi

  # 打包机的 OS 指纹：目标机对不上时能一眼看出包从哪来
  (. /etc/os-release 2>/dev/null && cat <<EOF
OS_ID=$ID
OS_VER=$VERSION_ID
OS_NAME=$PRETTY_NAME
PYVER=$PYVER
ARCH=$ARCH
BUILT_ON=$(hostname)
BUILT_AT=$(date '+%Y-%m-%d %H:%M:%S')
EOF
  ) > "$dst/build-env.txt"
}

# ---------------------------------------------------------------- 7 安装脚本
copy_installers(){
  local f
  for f in install.sh check.sh README-OFFLINE.md; do
    if [ -f "$HERE/$f" ]; then
      local tgt="$STAGE/$f"
      [ "$f" = "README-OFFLINE.md" ] && tgt="$STAGE/README-OFFLINE.md"
      cp -a "$HERE/$f" "$tgt"; chmod 755 "$tgt" 2>/dev/null
    else
      warn "缺 $HERE/$f（包里将没有它）"
    fi
  done
  # 平台自带的 install.sh 不进包：包根只有一个入口，免得现场跑错。
  rm -f "$STAGE/install.sh.orig" 2>/dev/null
}

write_pkglist(){
  # 安装脚本按这份清单装，避免「打包时改了清单、安装脚本没跟上」这类漂移。
  local dst="$STAGE/pkgs/pkglist.txt"
  mkdir -p "$STAGE/pkgs"
  {
    echo "# 由 build_release.sh 生成：装机时按这份清单从包内本地仓库安装"
    echo "# 打包机：$OS_NAME  $ARCH  $PYVER"
    echo "# 包管理器：$DETECTED"
    echo
    if [ "$DETECTED" = "rhel" ]; then printf '%s\n' $RPM_PKGS; else printf '%s\n' $DEB_PKGS; fi
  } > "$dst"
  log "依赖清单 → pkgs/pkglist.txt（$(grep -vc '^#' "$dst") 个包）"
}

write_info(){
  cat > "$STAGE/BUILD-INFO.txt" <<EOF
# sandboxbenchlab 测试平台 · 离线发行包
包名        $NAME
架构        $ARCH
打包机      $(hostname) $(hostname -I 2>/dev/null | awk '{print $1}')
打包时间    $(date '+%Y-%m-%d %H:%M:%S')
系统        $OS_NAME
Python      $PYVER
包管理器    $DETECTED
平台版本    v$VER

# 安装
tar --zstd -xf $(basename "$OUTFILE") -C /opt
cd /opt/$NAME && bash install.sh

# 自检
bash /opt/$NAME/check.sh
EOF

  {
    printf '# 组件清单（目录  体积  文件数）\n'
    local d
    for d in platform web catalog tools deploy docs assets pkgs wheels images bin; do
      [ -e "$STAGE/$d" ] || continue
      printf '%-10s %-8s %s\n' "$d" "$(du -sh "$STAGE/$d" 2>/dev/null | awk '{print $1}')" \
        "$(find "$STAGE/$d" -type f 2>/dev/null | wc -l)"
    done
  } > "$STAGE/COMPONENTS.txt"

  mkdir -p "$STAGE/pkgs"
  if [ -s "$MISS" ]; then cp "$MISS" "$STAGE/pkgs/MISSING.txt"; fi
}

pack(){
  log "打包 zstd -$ZSTD_LEVEL ……"
  rm -f "$OUTFILE"
  tar -C "$OUTROOT/stage" -I "zstd -T0 -$ZSTD_LEVEL -q" -cf "$OUTFILE" "$NAME" || die "打包失败"
  ( cd "$OUTROOT" && sha256sum "$(basename "$OUTFILE")" > "$(basename "$OUTFILE").sha256" )
  log "完成 $OUTFILE （$(du -h "$OUTFILE" | awk '{print $1}')）"
  log "校验 $(basename "$OUTFILE").sha256"
}

collect_platform
collect_assets
if [ "$WITH_PKGS" = "1" ]; then
  if [ "$FLAVOR" = "rhel" ]; then collect_pkgs_rpm; else collect_pkgs_deb; fi
else
  warn "按参数跳过系统依赖"
fi
if [ "$WITH_WHEELS" = "1" ]; then collect_wheels; else warn "按参数跳过轮子"; fi
collect_images
collect_bins
copy_installers
write_pkglist
write_info
pack

[ "$KEEP_STAGE" = "1" ] || rm -rf "$OUTROOT/stage"

echo
echo "  包： $OUTFILE"
echo "  sha256：$(cat "$OUTFILE.sha256" 2>/dev/null | awk '{print $1}')"
echo "  日志： $BUILD_LOG"
[ -s "$MISS" ] && echo "  缺件： $MISS"
echo
log "目标机上：tar --zstd -xf $(basename "$OUTFILE") -C /opt && cd /opt/$NAME && bash install.sh"
