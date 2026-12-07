#!/usr/bin/env bash
# install.sh — 安装/升级 sandboxbenchlab 测试平台运行环境（幂等，可反复执行）
#
# 用法：
#   sudo bash deploy/install.sh                 # 原地部署（脚本所在目录即平台目录）
#   sudo bash deploy/install.sh --port 8080     # 指定端口
#   sudo bash deploy/install.sh --no-packages   # 跳过装包（离线机器，仅建镜像/装服务）
#   sudo bash deploy/install.sh --skip-db       # 跳过 PostgreSQL/Redis 依赖（DB 组将 BLOCKED）
#   sudo bash deploy/install.sh --profile verify # 装验证档实验资产到 /opt/sandboxbenchlab（虚拟机/演示机用）
#   sudo bash deploy/install.sh --profile verify --refresh-assets  # 强制覆盖现场改过的资产（先备份 .bak）
#   sudo bash deploy/install.sh --unit sandboxbenchlab-2   # 换 systemd 单元名（一台机器跑多套时用）
#
# 退出码：0 成功（含"部分依赖缺失但平台可用"）；非 0 为致命错误。
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
APPDIR=${APPDIR:-$(cd "$SCRIPT_DIR/.." && pwd)}
PORT=8000
UNIT=sandboxbenchlab
WITH_PKGS=1
WITH_DB=1
PROFILE=verify
REFRESH_ASSETS=0

while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --unit) UNIT="$2"; shift 2 ;;
    --no-packages) WITH_PKGS=0; shift ;;
    --skip-db) WITH_DB=0; shift ;;
    --profile) PROFILE="$2"; shift 2 ;;
    --refresh-assets) REFRESH_ASSETS=1; shift ;;
    --appdir) APPDIR="$2"; shift 2 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "未知参数：$1"; exit 2 ;;
  esac
done

log(){ printf '\033[32m[install]\033[0m %s\n' "$*"; }
warn(){ printf '\033[33m[warn]\033[0m %s\n' "$*"; }
die(){ printf '\033[31m[error]\033[0m %s\n' "$*"; exit 1; }

[ "$(id -u)" = "0" ] || die "需要 root 运行（sudo bash deploy/install.sh）"
[ -f "$APPDIR/platform/server.py" ] || die "目录不完整：$APPDIR 下找不到 platform/server.py"
command -v python3 >/dev/null 2>&1 || die "缺少 python3（本平台零第三方依赖，但需要 Python 3.9+）"

log "平台目录：$APPDIR"
log "监听端口：$PORT"
log "服务单元：$UNIT"

# ---------------- 适配层 ----------------
# 运行时（podman/docker）与包管理器族（rpm/deb）在这里定，
# 后面所有装包、建镜像、装内核模块都按这两个结论分派。
# shellcheck source=adapt.sh
. "$SCRIPT_DIR/adapt.sh"
detect_runtime || true
detect_family  || true
log "架构：$(uname -m)  包管理器族：${ADAPT_FAMILY:-未知}  容器运行时：${ADAPT_RT:-无}"

# ---------------- 系统包 ----------------

install_pkgs(){
  local pkgs=""
  case "$ADAPT_FAMILY" in
    rpm) pkgs=$HOST_PKGS_RPM ;;
    deb) pkgs=$HOST_PKGS_DEB ;;
    *) warn "未识别的包管理器，跳过装包（可加 --no-packages 手动准备）"; return 0 ;;
  esac
  if [ "$ADAPT_FAMILY" = "deb" ]; then
    log "安装测试工具（apt）"
    apt-get update -y >/dev/null 2>&1
    DEBIAN_FRONTEND=noninteractive apt-get install -y $pkgs \
      >/tmp/sandboxbenchlab-pkg.log 2>&1 || warn "部分包安装失败，详见 /tmp/sandboxbenchlab-pkg.log"
  else
    local pm=dnf
    command -v dnf >/dev/null 2>&1 || pm=yum
    log "安装测试工具（$pm）"
    $pm -y install $pkgs >/tmp/sandboxbenchlab-pkg.log 2>&1 || warn "部分包安装失败，详见 /tmp/sandboxbenchlab-pkg.log"
  fi
  ensure_runtime_pkg
  ensure_cjk_font
  ensure_docx_pkg
  ensure_pdf_tool
}

# 容器运行时：已经有 podman 或 docker 就一个都不装
ensure_runtime_pkg(){
  if command -v podman >/dev/null 2>&1 || command -v docker >/dev/null 2>&1; then
    ADAPT_RT=""; detect_runtime || true
    log "容器运行时已存在：$ADAPT_RT"
    return 0
  fi
  log "安装容器运行时"
  if [ "$ADAPT_FAMILY" = "deb" ]; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y "$RUNTIME_PKG_DEB" \
      >>/tmp/sandboxbenchlab-pkg.log 2>&1 || warn "$RUNTIME_PKG_DEB 安装失败，详见 /tmp/sandboxbenchlab-pkg.log"
  else
    local pm=dnf
    command -v dnf >/dev/null 2>&1 || pm=yum
    $pm -y install "$RUNTIME_PKG_RPM" >>/tmp/sandboxbenchlab-pkg.log 2>&1 || warn "$RUNTIME_PKG_RPM 安装失败"
  fi
  ADAPT_RT=""; detect_runtime || true
  [ -n "$ADAPT_RT" ] && log "容器运行时就绪：$ADAPT_RT"
  return 0
}

[ "$WITH_PKGS" = "1" ] && install_pkgs

mkdir -p "$APPDIR"/{data,evidence,catalog,web,platform,tools}

write_setting(){
  # write_setting <key> <value> —— 保留 settings.json 其余键，不覆盖用户配置
  python3 - "$APPDIR/data/settings.json" "$1" "$2" <<'PY'
import json, os, sys
path, key, val = sys.argv[1], sys.argv[2], sys.argv[3]
data = {}
if os.path.exists(path):
    try:
        data = json.load(open(path))
    except Exception:
        data = {}
data[key] = val
os.makedirs(os.path.dirname(path), exist_ok=True)
json.dump(data, open(path, "w"), ensure_ascii=False, indent=1)
PY
}

# ---------------- 基础镜像 ----------------
# 构建逻辑在 adapt.sh：rpm 族走 dnf --installroot，deb 族走 debootstrap，
# 运行时 podman / docker 都支持。这里只负责调用与记录结果。
IMAGE_OK=""
if build_sandbox_image; then
  IMAGE_OK="$BASE_TAG"
fi

# 本地构建失败才退公共镜像。但 alpine 没有 sysbench / fio / 语言栈，
# 退过去等于把容器类用例整体废掉，所以必须是显式告警，不能静默降级。
IMAGE_FALLBACK=""
if [ -z "$IMAGE_OK" ] && [ -n "$ADAPT_RT" ]; then
  warn "本地镜像构建失败，退化为公共镜像（容器内将缺 sysbench/fio/语言栈）"
  for cand in quay.io/libpod/alpine:3.20 docker.io/library/alpine:3.20; do
    if "$ADAPT_RT" pull -q "$cand" >/dev/null 2>&1; then
      IMAGE_OK="$cand"; IMAGE_FALLBACK="1"; break
    fi
  done
fi

if [ -n "$IMAGE_OK" ]; then
  log "基础镜像：$IMAGE_OK"
  write_setting image "$IMAGE_OK"
  write_setting image_fallback "$IMAGE_FALLBACK"
  if [ -n "$IMAGE_FALLBACK" ]; then
    warn "当前为兜底镜像，依赖容器内工具链的用例（AG / DB / AI / ST 组）会失败或降级"
    warn "根因见 /tmp/sandboxbenchlab-image.log，修好后重跑本脚本即可重建正式镜像"
  fi
else
  warn "未获得可用基础镜像，容器类用例将判 BLOCKED（可在设置页手工指定）"
fi
write_setting port "$PORT"

# ---------------- 数据库依赖（DB 组） ----------------
DB_IMG=${DB_IMAGE:-localhost/sandboxbenchlab-sbx/db:1}
DB_TAG=$DB_IMG      # adapt.sh 的构建入口读这个

# Debian 系的 pgbench/psql 有 /usr/bin 包装器，但 initdb / postgres 只存在于
# /usr/lib/postgresql/<ver>/bin，不在 PATH 里。sb_db.sh 直接调 initdb，
# 所以必须单独补这一层——只看 pgbench 会误以为已经就绪。
# 这一步要在「已安装」的早退判断之前跑，否则装好包的机器永远补不上。
ensure_pg_tools(){
  [ "$ADAPT_FAMILY" = "deb" ] || return 0
  if command -v initdb >/dev/null 2>&1 && command -v postgres >/dev/null 2>&1; then
    return 0
  fi
  local pgbin
  pgbin=$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | head -1)
  [ -n "$pgbin" ] || return 0
  for f in "$pgbin"/*; do ln -sf "$f" "/usr/local/bin/$(basename "$f")" 2>/dev/null || true; done
  hash -r 2>/dev/null || true
  log "已补齐 PostgreSQL 工具到 /usr/local/bin（initdb / postgres 等）"
}

pg_ready(){
  command -v pgbench >/dev/null 2>&1 \
    && command -v initdb >/dev/null 2>&1 \
    && command -v postgres >/dev/null 2>&1 \
    && command -v redis-server >/dev/null 2>&1
}

db_host_pkgs(){
  ensure_pg_tools
  if pg_ready; then
    log "PostgreSQL / Redis 已安装"; return 0
  fi
  if [ "$WITH_PKGS" != "1" ]; then
    warn "跳过数据库依赖（--no-packages），DB 组将 BLOCKED"; return 1
  fi
  log "安装 PostgreSQL / Redis（DB 组依赖）"
  case "$ADAPT_FAMILY" in
    rpm) dnf -y install postgresql-server postgresql-contrib redis >/tmp/sandboxbenchlab-db-pkg.log 2>&1 ;;
    deb) DEBIAN_FRONTEND=noninteractive apt-get install -y postgresql postgresql-contrib redis-server \
           >/tmp/sandboxbenchlab-db-pkg.log 2>&1 ;;
    *)   return 1 ;;
  esac
  ensure_pg_tools
  if pg_ready; then
    log "PostgreSQL / Redis 就绪"; return 0
  fi
  warn "数据库依赖未装全，DB 组将判 BLOCKED（详见 /tmp/sandboxbenchlab-db-pkg.log）"; return 1
}

prepare_db_dirs(){
  mkdir -p /srv/pgdata-host /srv/pgdata-sbx 2>/dev/null || return 1
  id postgres >/dev/null 2>&1 && chown -R postgres:postgres /srv/pgdata-host 2>/dev/null
  # 沙箱数据目录属主必须与镜像里 postgres 的 uid 一致（镜像里统一成 26），
  # 否则容器 --user 26:26 写不了这个挂载点，initdb 直接失败。
  chown -R 26:26 /srv/pgdata-sbx 2>/dev/null
  log "数据库数据目录：/srv/pgdata-host、/srv/pgdata-sbx"
}

if [ "$WITH_DB" = "1" ]; then
  if db_host_pkgs && build_db_image; then
    prepare_db_dirs || warn "数据目录准备失败，DB 组首次运行时会重试"
    write_setting db_image "$DB_IMG"
  else
    warn "DB 组（PostgreSQL / Redis）依赖未就绪，用例将显示 BLOCKED 而不是 FAIL"
  fi
else
  warn "已跳过数据库依赖（--skip-db），DB 组将 BLOCKED"
fi

# ---------------- 内核模块（RE 组故障注入） ----------------
# 这一步不能省：sch_netem 缺失时故障注入的丢包项直接不可用，
# 而它不在任何用例的 requires 里，表现成「指标为 0」而不是「没条件测」。
ensure_kernel_modules || warn "内核模块未就绪，RE 组（稳定性与故障恢复）对应指标可能为 0（见上面的提示）"

# ---------------- 验证档实验资产（/opt/sandboxbenchlab） ----------------
# 用例命令里写的是 /opt/sandboxbenchlab/...（辅助脚本、配置矩阵、测试卷），真机上由现场准备。
# 虚拟机上没有这些，第一次跑就是 No such file——所以验证档随包装一份轻量资产。
# 已存在的文件不再一律保留：装过的资产会被新版覆盖（否则包里的修复永远到不了现场，
# 上一版就因为这个，median_cv 的 --field 缺省值改了却没生效）。
# 判据是「这个文件自上次安装以来有没有被人改过」——记在 /opt/sandboxbenchlab/.labassets.sha256：
#   现场改过 → 保留，打印 [改]，要覆盖得显式 --refresh-assets
#   没人改过 → 认为是上一版装的，直接更新
install_lab_assets(){
  # 两行写：`local a=... b="$a/x"` 里 $a 在同一条 local 中还没赋值，
  # 开了 set -u 直接 unbound variable 退出，而且退出点在写 systemd 单元之前
  # ——服务会被停在旧版上，看起来像"装到一半挂了"。
  local src="$APPDIR/platform/labassets"
  local mf="$src/manifest.json"
  if [ "$PROFILE" != "verify" ]; then
    log "档位 ${PROFILE}：不安装实验资产（按全量口径，资产由现场自备）"
    return 0
  fi
  if [ ! -f "$mf" ]; then
    warn "包里没有 platform/labassets/manifest.json，跳过实验资产"
    return 0
  fi
  log "安装验证档实验资产到 /opt/sandboxbenchlab"
  python3 - "$mf" "$src" "$REFRESH_ASSETS" <<'PY'
import hashlib, io, json, os, shutil, subprocess, sys
mf, src, force = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
with io.open(mf, encoding="utf-8") as f:
    d = json.load(f)

STATE = "/opt/sandboxbenchlab/.labassets.sha256"


def _sha(p):
    try:
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


# rec：上次安装后每个目标文件的哈希。当前文件哈希与它相同 = 没人动过 = 可以更新。
rec = {}
if os.path.exists(STATE):
    try:
        with io.open(STATE, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
new = {}

stat = {"new": 0, "upd": 0, "same": 0, "kept": 0}


def put(sp, tp, mode=None):
    """放一个文件。返 ['新'|'更'|'留'|'同', 说明]。

    判据不是「目标存在与否」，而是「目标自上次安装以来被改过没有」：
    包里的修复必须能到现场，现场的手改也不许被悄悄抹掉。
    """
    hs = _sha(sp)
    if not os.path.exists(tp):
        _mk(tp)
        shutil.copy2(sp, tp)
        if mode:
            os.chmod(tp, mode)
        new[tp] = hs
        stat["new"] += 1
        return "新", ""
    hc = _sha(tp)
    if hc == hs:
        new[tp] = hs
        stat["same"] += 1
        return "同", ""
    if force or rec.get(tp) == hc:
        # force：用户明确要求覆盖；rec 命中：这文件是上一版装的，没被改过
        if force:
            shutil.copy2(tp, tp + ".bak")
        shutil.copy2(sp, tp)
        if mode:
            os.chmod(tp, mode)
        new[tp] = hs
        stat["upd"] += 1
        return "更", ""
    new[tp] = hc
    stat["kept"] += 1
    return "留", "现场改过，保留（要覆盖加 --refresh-assets）"


def _mk(p):
    d_ = os.path.dirname(p)
    if d_:
        os.makedirs(d_, exist_ok=True)


def copy_tree(s, t):
    n = 0
    for root, _dirs, files in os.walk(s):
        rel = os.path.relpath(root, s)
        dst = t if rel == "." else os.path.join(t, rel)
        os.makedirs(dst, exist_ok=True)
        for fn in files:
            tag, _ = put(os.path.join(root, fn), os.path.join(dst, fn))
            if tag in ("新", "更"):
                n += 1
    return n


for p in d.get("dirs") or []:
    os.makedirs(p, exist_ok=True)

# 先装目录树：items 里可能引用的文件就在树里，顺序反了会重复报[缺]
for tr in d.get("trees") or []:
    s = os.path.join(src, tr["src"])
    if not os.path.isdir(s):
        print("  [缺]   %s 目录不在包里" % tr["src"])
        continue
    n = copy_tree(s, tr["dst"])
    print("  [树]   %s -> %s（新增/更新 %d 个文件）" % (tr["src"], tr["dst"], n))

for it in d.get("items") or []:
    s = os.path.join(src, it["src"])
    t = it["dst"]
    if not os.path.exists(s):
        print("  [缺]   %s 源文件不在包里" % it["src"])
        continue
    if it.get("build") == "cc":
        # 有编译器就编出原生程序；没有就退回同名 .py，产物里 mode 字段能看出
        # 这一轮没测到硬件路径。已存在且没人改过时也要重编——否则换了机器
        # （有无 SSE4.2）还留着上一台的二进制。
        tag = "新"
        if os.path.exists(t):
            hc = _sha(t)
            if not (force or rec.get(t) == hc):
                print("  [留]   %s 现场改过，保留（要覆盖加 --refresh-assets）" % t)
                new[t] = hc
                stat["kept"] += 1
                continue
            tag = "更"
        cc = shutil.which("gcc") or shutil.which("cc")
        if not cc:
            py_src = os.path.join(src, "bin", "crc32c_bench.py")
            if os.path.exists(py_src):
                _mk(t)
                shutil.copy2(py_src, t)
                os.chmod(t, 0o755)
                new[t] = _sha(t)
            print("  [兜]   %s 宿主无编译器，改用 Python 兜底" % t)
            stat["upd" if tag == "更" else "new"] += 1
            continue
        _mk(t)
        r = subprocess.run([cc, "-O2", "-o", t + ".tmp", s],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode != 0:
            print("  [败]   %s 编译失败：%s" % (
                t, (r.stdout or b"").decode("utf-8", "replace")[:160]))
            # 编译失败不能把这一步留成空：用例直接调这个路径，
            # 文件不存在就是 No such file，整条 STOR-ALGO-01 断在这里。
            py_src = os.path.join(src, "bin", "crc32c_bench.py")
            if os.path.exists(py_src):
                shutil.copy2(py_src, t)
                os.chmod(t, 0o755)
                new[t] = _sha(t)
                print("  [兜]   %s 改用 Python 兜底（缺编译器或头文件）" % t)
            continue
        os.replace(t + ".tmp", t)
        os.chmod(t, 0o755)
        new[t] = _sha(t)
        print("  [编]   %s" % t)
        stat["upd" if tag == "更" else "new"] += 1
        continue
    tag, why = put(s, t, int(it.get("mode") or "644", 8))
    line = "  [%s]   %s" % (tag, t)
    if why:
        line += "  —— " + why
    print(line)

# 只记本次真正落地的文件；已经不在清单里的旧条目自然淘汰
try:
    with io.open(STATE, "w", encoding="utf-8") as f:
        f.write(json.dumps(new, ensure_ascii=False, indent=0, sort_keys=True))
except OSError as exc:
    print("  [warn] 安装记录写不进去（%s），下次升级会按「现场改过」处理" % exc)

# 装完文件之后才能跑的步骤（素材生成这类：脚本本身要先落地）。
# 失败只提示、不中断安装：缺 ffmpeg 时素材必然生成不出来，但资产文件已经
# 装好了，这时候把安装打断只会留下"装到一半"的状态，更难查。
for st in d.get("setup") or []:
    r = subprocess.run(["bash", "-lc", st["cmd"]],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
    if r.returncode == 0:
        print("  [就绪] %s" % (st.get("why") or st["cmd"]))
    else:
        print("  [跳过] %s —— %s" % (st.get("why") or st["cmd"],
                                      lines[-1] if lines else "命令返回 %d" % r.returncode))

print("实验资产：新增 %d，更新 %d，未变 %d，保留现场版 %d" % (
    stat["new"], stat["upd"], stat["same"], stat["kept"]))
PY
}
install_lab_assets

# ---------------- 服务 ----------------
PY=$(command -v python3)

if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  cat > /etc/systemd/system/$UNIT.service <<EOF
[Unit]
Description=sandboxbenchlab Test Platform
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$APPDIR
# 平台进程要用 shutil.which 判断「用例需要的工具装没装」，而 systemd 不读
# /etc/profile.d，不显式给 PATH 就只剩默认的 /usr/bin:/bin。实测后果是
# 明明装好的工具被判 MISSING，对应用例被标成 DEGRADED。
Environment=PATH=/opt/sandboxbenchlab/bin:/opt/sandboxbenchlab/kcbin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=$PY $APPDIR/platform/server.py --port $PORT
Restart=on-failure
RestartSec=3
StandardOutput=append:/var/log/sandboxbenchlab.log
StandardError=append:/var/log/sandboxbenchlab.log

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable $UNIT >/dev/null 2>&1
  systemctl restart $UNIT
  sleep 2
  if systemctl is-active $UNIT >/dev/null 2>&1; then
    log "服务已启动（systemd: $UNIT）"
  else
    warn "服务未激活，查看 /var/log/sandboxbenchlab.log"
    tail -20 /var/log/sandboxbenchlab.log 2>/dev/null
  fi
else
  warn "本机无 systemd，请用前台方式启动：bash $APPDIR/start.sh --port $PORT"
fi

# ---------------- 健康检查 ----------------
HEALTH=""
for i in 1 2 3 4 5; do
  HEALTH=$(curl -s -m 3 "http://127.0.0.1:$PORT/api/health" 2>/dev/null)
  [ -n "$HEALTH" ] && break
  sleep 1
done

IP=$(hostname -I 2>/dev/null | awk '{print $1}')

echo
if [ -n "$HEALTH" ]; then
  log "健康检查通过：$HEALTH"
  log "控制台地址： http://${IP:-127.0.0.1}:$PORT"
  if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
    firewall-cmd --add-port=$PORT/tcp --permanent >/dev/null 2>&1 && firewall-cmd --reload >/dev/null 2>&1 \
      && log "已在 firewalld 放通 $PORT/tcp"
  fi
  echo
  echo "  下一步：浏览器打开上面的地址 → 环境页点「重新探测」→ 选用例 → 新建 Plan → 开始"
  exit 0
else
  warn "健康检查未通过（curl http://127.0.0.1:$PORT/api/health 无响应）"
  echo "  排查：systemctl status $UNIT ; tail -50 /var/log/sandboxbenchlab.log"
  echo "  手工前台启动：bash $APPDIR/start.sh --port $PORT"
  exit 1
fi
