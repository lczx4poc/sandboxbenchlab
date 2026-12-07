#!/usr/bin/env bash
# adapt.sh — 部署适配层（被 install.sh source，不单独执行）
#
# 目标：同一份代码在 RHEL 系 / Debian 系、x86_64 / aarch64 上都能把沙箱镜像建起来。
#
# 两级分派：
#   包管理器  dnf|yum → rpm 族，走 dnf --installroot 装到空目录再归档
#             apt-get → deb 族，走 debootstrap 造 minbase rootfs 再归档
#   运行时    podman 优先，缺失则用 docker（部分测试机只装了 docker）
#
# 两条构建路径产出同一个标签 localhost/sandboxbenchlab-sbx/base:3，
# 下游用例只认标签、不关心镜像是怎么造出来的。
#
# 架构不单独分派：dnf installroot 与 debootstrap 都跟随本机架构装包，
# 同一套包名在 aarch64 / x86_64 仓库里都存在。真正需要按架构分支的是
# 内核模块包（见 ensure_kernel_modules）。

ADAPT_RT=""          # podman | docker | ""
ADAPT_FAMILY=""      # rpm | deb | ""
BASE_TAG=${BASE_TAG:-localhost/sandboxbenchlab-sbx/base:3}
DB_TAG=${DB_TAG:-localhost/sandboxbenchlab-sbx/db:1}

type log >/dev/null 2>&1 || log(){ printf '[adapt] %s\n' "$*"; }
type warn >/dev/null 2>&1 || warn(){ printf '[adapt][warn] %s\n' "$*"; }

# ---------------- 探测 ----------------

detect_runtime(){
  [ -n "$ADAPT_RT" ] && return 0
  if command -v podman >/dev/null 2>&1; then ADAPT_RT=podman
  elif command -v docker >/dev/null 2>&1; then ADAPT_RT=docker
  else ADAPT_RT=""; return 1
  fi
  return 0
}

detect_family(){
  [ -n "$ADAPT_FAMILY" ] && return 0
  if command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then ADAPT_FAMILY=rpm
  elif command -v apt-get >/dev/null 2>&1; then ADAPT_FAMILY=deb
  else ADAPT_FAMILY=""; return 1
  fi
  return 0
}

# 宿主容器运行时的命令名（宿主编排处用，如 systemctl 单元名）
runtime_service(){
  case "$ADAPT_RT" in
    podman) echo "podman.socket" ;;
    docker) echo "docker.service" ;;
    *) echo "" ;;
  esac
}

# docker 没有 `image exists` 子命令（rc=1 且无区分度），统一走 inspect：
# podman / docker 都支持，且镜像不存在时都返回非 0。
img_exists(){
  [ -n "$ADAPT_RT" ] || return 1
  "$ADAPT_RT" image inspect "$1" >/dev/null 2>&1
}

img_rm(){
  [ -n "$ADAPT_RT" ] || return 1
  "$ADAPT_RT" rmi -f "$1" >/dev/null 2>&1 || true
}

# 归档导入：rootfs 目录 → 本地镜像标签
# podman / docker 的 import 都支持 `-` 从 stdin 读 tar，但选项不同：
#   podman 有 -q（quiet），docker 没有，传 -q 会直接 unknown shorthand flag 退出。
# 失败时必须把真实报错留下来，否则上层只能看到一句「导入失败」，无从排查。
img_import(){
  local root=$1 tag=$2 q="" err=/tmp/sandboxbenchlab-import.log
  [ "$ADAPT_RT" = "podman" ] && q="-q"
  tar -C "$root" -cf - . | "$ADAPT_RT" import $q - "$tag" >"$err" 2>&1
  if [ $? -ne 0 ]; then
    warn "镜像导入失败（$ADAPT_RT import）：$(tail -2 "$err" 2>/dev/null | tr '\n' ' ')"
    return 1
  fi
  return 0
}

# ---------------- 包清单 ----------------

# 宿主侧工具（跑用例的机器本身要有的）。
# 容器运行时单独处理：机器上已经有 podman 或 docker 就不再装第二个，
# 免得同一台机出现两套运行时、镜像各存一份互相看不见。
HOST_PKGS_RPM="sysbench fio stress-ng jq numactl hyperfine curl iproute procps-ng tar gzip"
HOST_PKGS_DEB="sysbench fio stress-ng jq numactl hyperfine curl iproute2 procps tar gzip"
# 截图依赖：Pillow 负责把原始输出画成 PNG，等宽字体负责列对齐。
# 中文字体不放进这张表——RHEL 的 wqy 在 EPEL、Noto CJK 在 AppStream，
# 缺哪个都会让整批装包失败（dnf 有一个找不到就全不装）。见 ensure_cjk_font。
HOST_PKGS_RPM="$HOST_PKGS_RPM python3-pillow dejavu-sans-mono-fonts"
HOST_PKGS_DEB="$HOST_PKGS_DEB python3-pil fonts-dejavu-core"

# 没有运行时时按族补：rpm 装 podman，deb 装 docker.io（Ubuntu 仓库里没有 podman 的稳定版）
RUNTIME_PKG_RPM="podman"
RUNTIME_PKG_DEB="docker.io"

# 镜像内工具链。语言工具链必须装在镜像里：B09 是在容器内编译并运行的，
# 只装宿主等于没装，用例照样判「缺 Java」。
BASE_PKGS_RPM="bash coreutils procps-ng iproute iproute-tc iptables-nft python3 curl findutils tar gzip gcc glibc-devel nodejs java-17-openjdk-devel"
BASE_PKGS_DEB="bash coreutils procps iproute2 iptables python3 curl findutils tar gzip gcc libc6-dev nodejs openjdk-17-jdk-headless ca-certificates sysbench fio stress-ng"

# 数据库沙箱镜像：除数据库本体内，用例真正会用到的工具也要在里面。
#   rpm 族沿用原有清单（已在 RHEL 9.2 上验证）
DB_PKGS_RPM="bash coreutils glibc filesystem shadow-utils util-linux postgresql-server postgresql-contrib redis sysbench iproute iproute-tc iptables python3 gcc java-17-openjdk-headless nodejs"
DB_PKGS_DEB="bash coreutils procps iproute2 iptables python3 curl findutils tar gzip gcc libc6-dev postgresql redis-server sysbench nodejs openjdk-17-jdk-headless ca-certificates"

# ---------------- 镜像内自检 ----------------

# 工具链齐不齐。缺一个就重建——比等到跑用例时才发现「镜像里没有 javac」便宜得多。
image_toolchain_ok(){
  local img=$1
  [ -n "$img" ] || return 1
  [ -n "$ADAPT_RT" ] || return 1
  "$ADAPT_RT" run --rm "$img" sh -c \
    'for t in python3 node javac gcc tc ip; do command -v $t >/dev/null 2>&1 || exit 1; done' \
    >/dev/null 2>&1
}

# ---------------- deb 族辅助 ----------------

# 从 apt 源里取一个可用的 base URI，避免硬编码官方源在离线/内网环境失效
deb_mirror(){
  local uri=""
  if [ -r /etc/apt/sources.list ]; then
    uri=$(grep -hoE '^[[:space:]]*deb[[:space:]]+https?://[^[:space:]]+' /etc/apt/sources.list 2>/dev/null \
          | awk '{print $2}' | grep -v 'security' | head -1)
  fi
  if [ -z "$uri" ] && ls /etc/apt/sources.list.d/*.sources >/dev/null 2>&1; then
    uri=$(grep -hoE '^URIs:[[:space:]]*https?://[^[:space:]]+' /etc/apt/sources.list.d/*.sources 2>/dev/null \
          | awk '{print $2}' | grep -v 'security' | head -1)
  fi
  if [ -z "$uri" ] && ls /etc/apt/sources.list.d/*.list >/dev/null 2>&1; then
    uri=$(grep -hoE '^[[:space:]]*deb[[:space:]]+https?://[^[:space:]]+' /etc/apt/sources.list.d/*.list 2>/dev/null \
          | awk '{print $2}' | grep -v 'security' | head -1)
  fi
  echo "${uri:-http://archive.ubuntu.com/ubuntu}"
}

deb_codename(){
  local cn=""
  if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    cn=$(. /etc/os-release; echo "${VERSION_CODENAME:-}")
  fi
  echo "${cn:-jammy}"
}

# ---------------- 构建：rpm 族 ----------------

build_rpm_image(){
  local target=$1 pkgs=$2 label=$3
  local root=/var/tmp/sandboxbenchlab-image-root-$$
  rm -rf "$root"; mkdir -p "$root"
  log "构建$label（dnf installroot，约 1–3 分钟）"
  local dnfcmd=dnf
  command -v dnf >/dev/null 2>&1 || dnfcmd=yum
  $dnfcmd -y --installroot="$root" --releasever=9 --setopt=install_weak_deps=False \
      --setopt=reposdir=/etc/yum.repos.d install $pkgs >/tmp/sandboxbenchlab-image.log 2>&1 \
    || { warn "镜像构建失败，详见 /tmp/sandboxbenchlab-image.log"; tail -5 /tmp/sandboxbenchlab-image.log 2>/dev/null; rm -rf "$root"; return 1; }
  img_import "$root" "$target" || { rm -rf "$root"; return 1; }
  rm -rf "$root"
  img_exists "$target" || { warn "镜像导入后仍不存在：$target"; return 1; }
  log "本地镜像就绪：$target"
  return 0
}

# ---------------- 构建：deb 族 ----------------

build_deb_image(){
  local target=$1 pkgs=$2 label=$3
  local root=/var/tmp/sandboxbenchlab-image-root-$$
  if ! command -v debootstrap >/dev/null 2>&1; then
    log "安装 debootstrap"
    DEBIAN_FRONTEND=noninteractive apt-get install -y debootstrap >/tmp/sandboxbenchlab-debootstrap-pkg.log 2>&1 \
      || { warn "debootstrap 安装失败，详见 /tmp/sandboxbenchlab-debootstrap-pkg.log"; return 1; }
  fi
  local cn mirror
  cn=$(deb_codename)
  mirror=$(deb_mirror)
  # 共享下载缓存：一次要拉几百兆，跨重试和跨镜像（base / db）复用，
  # 否则每次失败都从头再来，重试形同虚设。
  local cache=/var/cache/sandboxbenchlab-debootstrap
  mkdir -p "$cache" 2>/dev/null || cache=""
  local cacheopt=""
  [ -n "$cache" ] && cacheopt="--cache-dir=$cache"

  # debootstrap 是「全部包下载完才解包」，几百个包里任意一个超时整轮就失败。
  # 实测过 librtmp1 这类小包偶发超时，重试一次基本就过。
  local attempt=1 max=3 ok=0
  while [ $attempt -le $max ]; do
    rm -rf "$root"; mkdir -p "$root"
    log "构建$label（debootstrap $cn / $(dpkg --print-architecture)，第 $attempt/$max 次，约 3–8 分钟）"
    [ $attempt -eq 1 ] && log "镜像源：$mirror"
    # universe 必须开：sysbench / stress-ng / nodejs 都在 universe 里
    if debootstrap --variant=minbase --components=main,universe $cacheopt \
          --include="$(echo $pkgs | tr ' ' ',')" \
          "$cn" "$root" "$mirror" >/tmp/sandboxbenchlab-image.log 2>&1; then
      ok=1; break
    fi
    warn "debootstrap 第 $attempt 次失败：$(grep -E '^E:' /tmp/sandboxbenchlab-image.log | tail -1)"
    attempt=$((attempt+1))
    [ $attempt -le $max ] && sleep 8
  done

  if [ $ok -ne 1 ]; then
    warn "debootstrap 连续 $max 次失败，详见 /tmp/sandboxbenchlab-image.log"
    tail -6 /tmp/sandboxbenchlab-image.log 2>/dev/null
    rm -rf "$root"; return 1
  fi
  # minbase 的 rootfs 未必带 resolv.conf，容器内 curl 需要它解析域名
  [ -r /etc/resolv.conf ] && cp -L /etc/resolv.conf "$root/etc/resolv.conf" 2>/dev/null || true
  # Debian 系 postgres 的客户端工具不在 PATH（/usr/lib/postgresql/<ver>/bin），
  # 拉到 /usr/local/bin，sb_db.sh 里直接 `initdb` 才能找到。
  # 同时把 postgres 的 uid/gid 统一成 26：sb_db.sh 的沙箱容器按 RHEL 口径用
  # --user 26:26，Debian 默认分配 106/999，不统一的话容器里连自己的数据目录都写不进。
  local pgbin
  pgbin=$(ls -d "$root"/usr/lib/postgresql/*/bin 2>/dev/null | head -1)
  if [ -n "$pgbin" ]; then
    local olduid oldgid
    olduid=$(awk -F: '$1=="postgres"{print $3}' "$root/etc/passwd" 2>/dev/null)
    oldgid=$(awk -F: '$1=="postgres"{print $4}' "$root/etc/passwd" 2>/dev/null)
    if [ -n "$olduid" ] && [ "$olduid" != "26" ]; then
      sed -i "s/^postgres:x:$olduid:$oldgid:/postgres:x:26:26:/" "$root/etc/passwd"
      sed -i "s/^postgres:x:$oldgid:/postgres:x:26:/" "$root/etc/group"
      [ -d "$root/var/lib/postgresql" ] && chown -R 26:26 "$root/var/lib/postgresql" 2>/dev/null || true
      [ -d "$root/var/run/postgresql" ] && chown -R 26:26 "$root/var/run/postgresql" 2>/dev/null || true
    fi
    mkdir -p "$root/usr/local/bin" "$root/var/lib/pgsql/data"
    local f
    for f in "$pgbin"/*; do
      ln -sf "${f#$root}" "$root/usr/local/bin/$(basename "$f")" 2>/dev/null || true
    done
    # sb_db.sh 按 /var/lib/pgsql/data 挂载，属主必须是镜像里的 postgres
    chown -R 26:26 "$root/var/lib/pgsql/data" 2>/dev/null || true
  fi
  # rootfs 里不需要留下载缓存，几百兆白白撑大镜像（保留 apt lists，
  # 容器内若要用 apt 不必先 update）
  rm -rf "$root"/var/cache/apt/archives/*.deb 2>/dev/null || true
  img_import "$root" "$target" || { rm -rf "$root"; return 1; }
  rm -rf "$root"
  img_exists "$target" || { warn "镜像导入后仍不存在：$target"; return 1; }
  log "本地镜像就绪：$target"
  return 0
}

# ---------------- 统一入口 ----------------

# build_image <标签> <rpm 包清单> <deb 包清单> <中文名> [是否校验工具链]
# 已存在且工具链齐全则直接复用；存在但缺工具链则删掉重建。
# 数据库镜像不校验完整工具链——它本来就只带 headless JDK，没有 javac，
# 用基础镜像的标准去卡它会导致每次部署都白重建一遍。
build_image(){
  local target=$1 pkg_rpm=$2 pkg_deb=$3 label=$4 check_tc=${5:-1}
  detect_runtime || { warn "无 podman / docker，无法构建$label"; return 1; }
  detect_family  || { warn "未识别包管理器（dnf/yum/apt-get 均不可用），无法构建$label"; return 1; }

  if img_exists "$target"; then
    if [ "$check_tc" = "0" ] || image_toolchain_ok "$target"; then
      log "$label已存在：$target"
      return 0
    fi
    warn "$label存在但缺工具链（node / javac / tc），重建：$target"
    img_rm "$target"
  fi

  case "$ADAPT_FAMILY" in
    rpm)
      # RHEL 系的 stress-ng 常来自 EPEL，仓库里没有时会让整轮 installroot 失败。
      # 所以这几个基准工具按「宿主装上了才带进镜像」处理，不写死在清单里。
      local extra="" t
      for t in sysbench fio stress-ng; do
        command -v "$t" >/dev/null 2>&1 && extra="$extra $t"
      done
      build_rpm_image "$target" "$pkg_rpm$extra" "$label"
      ;;
    deb) build_deb_image "$target" "$pkg_deb" "$label" ;;
    *)   return 1 ;;
  esac
}

build_sandbox_image(){ build_image "$BASE_TAG" "$BASE_PKGS_RPM" "$BASE_PKGS_DEB" "基础镜像" 1; }
build_db_image(){      build_image "$DB_TAG"   "$DB_PKGS_RPM"   "$DB_PKGS_DEB"   "数据库镜像" 0; }

# ---------------- 内核模块 ----------------

# 内核能力可用性。不能拿 modprobe 一刀切：
#   sch_netem  是独立模块，modprobe 能判；
#   dm-error   在 Debian 系通常内建在 dm_mod 里，没有独立 .ko，
#              modprobe 找不到 ≠ 不可用，要看 device-mapper 注册了哪些 target。
kmod_ok(){
  case "$1" in
    sch_netem) modprobe sch_netem >/dev/null 2>&1 ;;
    dm_error)  dmsetup targets 2>/dev/null | awk '$1=="error"{f=1} END{exit !f}' ;;
    *)         modprobe "$1" >/dev/null 2>&1 ;;
  esac
}

# tcp netem / dm-error 这类能力不一定随内核主包装提供。
# RHEL 系 sch_netem 在 kernel-modules-extra，且版本必须与运行内核一致才会被加载——
# 装成了别的版本，modprobe 仍然失败，只能重启进新内核。
# Debian 系通常已内建，只有 sch_netem 缺失时才值得补 linux-modules-extra。
ensure_kernel_modules(){
  local mods="sch_netem dm_error" missing="" m
  for m in $mods; do
    kmod_ok "$m" || missing="$missing $m"
  done
  [ -z "$missing" ] && { log "内核能力就绪：$mods"; return 0; }

  warn "内核能力缺失：$missing"
  # dm_error 装包解决不了（要么内建要么该内核就没有），只补 sch_netem 这一类模块
  case "$missing" in
    *sch_netem*)
      local krel
      krel=$(uname -r)
      case "$ADAPT_FAMILY" in
        rpm)
          # 优先精确匹配运行内核的包；仓库里往往只有更新版本，装了要重启才生效
          dnf -y install "kernel-modules-extra-$krel" >/tmp/sandboxbenchlab-kmod.log 2>&1 \
            || dnf -y install kernel-modules-extra >>/tmp/sandboxbenchlab-kmod.log 2>&1 \
            || warn "kernel-modules-extra 安装失败，详见 /tmp/sandboxbenchlab-kmod.log"
          ;;
        deb)
          DEBIAN_FRONTEND=noninteractive apt-get install -y "linux-modules-extra-$krel" >/tmp/sandboxbenchlab-kmod.log 2>&1 \
            || warn "linux-modules-extra-$krel 安装失败（该内核版本可能无对应包）"
          ;;
      esac
      ;;
  esac

  missing=""
  for m in $mods; do
    kmod_ok "$m" || missing="$missing $m"
  done
  if [ -z "$missing" ]; then
    log "内核能力已补齐：$mods"
    return 0
  fi

  case "$missing" in
    *sch_netem*) warn "sch_netem 仍不可用：新装的内核模块版本与运行内核 $(uname -r) 不一致，需重启一次后才能注入丢包" ;;
  esac
  case "$missing" in
    *dm_error*) warn "dm-error target 不可用：IO 错误注入一项会缺数据（不影响其他用例）" ;;
  esac
  return 1
}

# 中文字体：测试记录截图里的中文注释（步骤提示、失败原因）要靠它。
# 单独装、单独判，不并进 HOST_PKGS_*——那张表里缺一个包，
# dnf 会整批拒绝安装，连 Pillow 都装不上，截图功能就整个哑掉。
ensure_cjk_font(){
  command -v fc-list >/dev/null 2>&1 || return 0
  fc-list 2>/dev/null | grep -qiE 'WenQuanYi|Noto Sans CJK|Noto Sans Mono CJK' && return 0
  log "补装中文字体（截图里的中文行需要）"
  case "$ADAPT_FAMILY" in
    deb) DEBIAN_FRONTEND=noninteractive apt-get install -y fonts-wqy-zenhei >/dev/null 2>&1 || true ;;
    rpm) if command -v dnf >/dev/null 2>&1; then
           dnf install -y google-noto-sans-cjk-ttc-fonts >/dev/null 2>&1 || true
         else
           yum install -y google-noto-sans-cjk-ttc-fonts >/dev/null 2>&1 || true
         fi ;;
  esac
  fc-list 2>/dev/null | grep -qiE 'WenQuanYi|CJK' \
    || warn "中文字体未装上：截图里的中文会缺字。可手动装 fonts-wqy-zenhei（deb）/ google-noto-sans-cjk-ttc-fonts（rpm）"
}

# Word 导出依赖：python-docx。同样单独装、单独判——它只影响「Word 版」这一个
# 按钮，装不上不该让整台机器部署失败，HTML 记录与附件包照常可用。
ensure_docx_pkg(){
  python3 -c 'import docx' >/dev/null 2>&1 && return 0
  log "补装 python-docx（测试记录导出 Word 需要）"
  case "$ADAPT_FAMILY" in
    deb) DEBIAN_FRONTEND=noninteractive apt-get install -y python3-docx >/dev/null 2>&1 || true ;;
    rpm) if command -v dnf >/dev/null 2>&1; then
           dnf install -y python3-docx >/dev/null 2>&1 || true
         else
           yum install -y python3-docx >/dev/null 2>&1 || true
         fi ;;
  esac
  python3 -c 'import docx' >/dev/null 2>&1 \
    || warn "python-docx 未装上：「Word 版」按钮会报缺依赖。可手动装 python3-docx"
}

# PDF 导出依赖：LibreOffice 无头转换（docx → pdf）。
# 单独装、单独判，只影响「PDF 版」这一个按钮。包体不小（300–600MB），
# 但它是唯一能保证「PDF 与签批用的 Word 逐页一致」的做法——再写一套 PDF
# 排版，两边迟早会讲出两个版本的事实。离线机器装不上就只提示，不影响其他功能。
ensure_pdf_tool(){
  command -v soffice >/dev/null 2>&1 && return 0
  command -v libreoffice >/dev/null 2>&1 && return 0
  log "补装 LibreOffice（测试记录导出 PDF 需要，包体较大请耐心）"
  case "$ADAPT_FAMILY" in
    deb) DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
           libreoffice-writer >/dev/null 2>&1 || true ;;
    rpm) if command -v dnf >/dev/null 2>&1; then
           dnf install -y libreoffice-writer >/dev/null 2>&1 || true
         else
           yum install -y libreoffice-writer >/dev/null 2>&1 || true
         fi ;;
  esac
  if command -v soffice >/dev/null 2>&1 || command -v libreoffice >/dev/null 2>&1; then
    return 0
  fi
  warn "LibreOffice 未装上：「PDF 版」按钮会报缺依赖，Word 版与 HTML 记录不受影响。可手动装 libreoffice-writer"
}
