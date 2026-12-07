#!/bin/sh
# s3_setup.sh — 装 S3 兼容端（SeaweedFS）与 warp 压测器。
#
# 为什么不是 MinIO：MinIO 社区版的服务端与 mc 客户端在 2025 年整体归档，
# dl.min.io 上所有社区构建都返回 410，脚本拉不到东西。SeaweedFS 仍然发布
# 单文件静态二进制（weed），且自带 S3 网关，是同一类被测端：本机单卷、
# S3 协议、可被 warp 以标准 S3 请求压测。被测端的更换要写进结论，
# 不能拿它冒充 MinIO 的成绩。
#
# 装不上不算失败：没网时 STOR-OBJ-01 本来就该判 BLOCKED，这里只提示。
set -u

BIN=/usr/local/bin
DIR=/opt/sandboxbenchlab/build
mkdir -p "$DIR" /opt/sandboxbenchlab/s3 /opt/sandboxbenchlab/evidence/STOR-OBJ-01

miss=""
[ -x "$BIN/weed" ] || command -v weed >/dev/null 2>&1 || miss="$miss weed"
[ -x "$BIN/warp" ] || command -v warp >/dev/null 2>&1 || miss="$miss warp"
if [ -z "$miss" ]; then
    echo "weed / warp 已就位"
    exit 0
fi

fetch() {
    url="$1"; dst="$2"
    if curl -fsSL -m 120 -o "$dst.part" "$url"; then
        chmod +x "$dst.part"
        mv "$dst.part" "$dst"
        echo "已装 $(basename "$dst")"
    else
        rm -f "$dst.part"
        echo "下载失败：$url"
        return 1
    fi
}

for b in $miss; do
    case "$b" in
        weed)
            if curl -fsSL -m 120 -o "$DIR/weed.tgz" \
                https://github.com/seaweedfs/seaweedfs/releases/latest/download/linux_amd64.tar.gz; then
                tar -xzf "$DIR/weed.tgz" -C "$DIR" weed 2>/dev/null \
                    && install -m 755 "$DIR/weed" "$BIN/weed" && echo "已装 weed"
                rm -f "$DIR/weed.tgz" "$DIR/weed"
            else
                echo "下载失败：seaweedfs"
            fi
            ;;
        warp)
            fetch "https://dl.min.io/aistor/warp/release/linux-amd64/warp" "$BIN/warp" ;;
    esac
done

echo "现状：$(command -v weed || echo 缺weed) $(command -v warp || echo 缺warp)"
