#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""img_bench.py — APP-MEDIA-01 的图像批处理基准（Pillow）。

测什么：单张图在一组固定处理下的处理耗时（ms）。判据是同一配置重跑的 CV，
不是绝对耗时，所以素材只要固定、可重复即可；换素材等于换条件。

素材：
    默认读 /opt/sandboxbenchlab/data/media/img-<w>x<h>.png。
    缺素材时 `--gen` 会按固定内容生成（同一尺寸每次都逐字节一致），
    这样「素材指纹」是稳定的，不会因为随机噪声让两次的 CV 失真。

配置表 CONFIGS 就是 20 个处理组合，第 c 个对应 video.txt 之外的另一半覆盖：
缩放、锐化、模糊、旋转、灰度化、拼接。不做业务语义判断，只测处理耗时。
"""
from __future__ import annotations

import json
import os
import sys
import time

MEDIA = "/opt/sandboxbenchlab/data/media"

# (名称, 源图尺寸, 操作) —— 序号从 1 开始，与 video.txt 的 24 条并列构成「24 视频 + 20 图像」
CONFIGS = [
    ("resize-4k-to-1080p", (3840, 2160), "resize:1920x1080"),
    ("resize-4k-to-720p", (3840, 2160), "resize:1280x720"),
    ("resize-4k-to-640", (3840, 2160), "resize:640x360"),
    ("resize-1080p-to-512", (1920, 1080), "resize:512x512"),
    ("resize-1080p-to-thumb", (1920, 1080), "thumbnail:256"),
    ("blur-1080p-r2", (1920, 1080), "blur:2"),
    ("blur-1080p-r6", (1920, 1080), "blur:6"),
    ("blur-4k-r4", (3840, 2160), "blur:4"),
    ("sharpen-1080p", (1920, 1080), "sharpen"),
    ("sharpen-4k", (3840, 2160), "sharpen"),
    ("rotate-1080p-90", (1920, 1080), "rotate:90"),
    ("rotate-1080p-45", (1920, 1080), "rotate:45"),
    ("rotate-4k-180", (3840, 2160), "rotate:180"),
    ("gray-1080p", (1920, 1080), "gray"),
    ("gray-4k", (3840, 2160), "gray"),
    ("convert-1080p-jpeg", (1920, 1080), "save:JPEG:90"),
    ("convert-4k-jpeg", (3840, 2160), "save:JPEG:85"),
    ("convert-1080p-webp", (1920, 1080), "save:WEBP:80"),
    ("composite-1080p", (1920, 1080), "composite"),
    ("composite-4k", (3840, 2160), "composite"),
]


def _path(w, h):
    return os.path.join(MEDIA, "img-%dx%d.png" % (w, h))


def gen(w, h):
    """按固定图案生成素材。不用随机数：同一尺寸每次生成结果一致。"""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    step = max(8, w // 64)
    for y in range(0, h, step):
        for x in range(0, w, step):
            v = ((x // step) * 7 + (y // step) * 13) % 256
            d.rectangle([x, y, x + step - 1, y + step - 1], fill=(v, (v * 3) % 256, (v * 7) % 256))
    d.ellipse([w // 4, h // 4, w * 3 // 4, h * 3 // 4], outline=(255, 255, 255), width=max(2, w // 400))
    return img


def ensure_media():
    from PIL import Image
    os.makedirs(MEDIA, exist_ok=True)
    made = []
    for _, (w, h), _op in CONFIGS:
        p = _path(w, h)
        if os.path.exists(p):
            continue
        gen(w, h).save(p, format="PNG")
        made.append(p)
    return made


def run_one(idx):
    from PIL import Image, ImageFilter
    name, (w, h), op = CONFIGS[idx]
    src = _path(w, h)
    if not os.path.exists(src):
        raise SystemExit("缺素材 %s（先跑 img_bench.py --gen）" % src)
    img = Image.open(src)
    img.load()
    t0 = time.perf_counter()
    kind, _, arg = op.partition(":")
    if kind == "resize":
        tw, th = (int(x) for x in arg.split("x"))
        out = img.resize((tw, th), Image.BILINEAR)
    elif kind == "thumbnail":
        out = img.copy()
        out.thumbnail((int(arg), int(arg)), Image.BILINEAR)
    elif kind == "blur":
        out = img.filter(ImageFilter.GaussianBlur(float(arg)))
    elif kind == "sharpen":
        out = img.filter(ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3))
    elif kind == "rotate":
        out = img.rotate(float(arg), expand=True)
    elif kind == "gray":
        out = img.convert("L")
    elif kind == "save":
        fmt, _, q = arg.partition(":")
        tmp = os.path.join("/tmp", "app-media-01-bench-%d.%s" % (idx, fmt.lower()))
        img.save(tmp, format=fmt, quality=int(q or 90))
        os.unlink(tmp)
        out = img
    elif kind == "composite":
        # 贴一张缩放后的自身：模拟水印/拼图这类常见批量操作
        out = img.copy()
        small = img.resize((w // 4, h // 4))
        out.paste(small, (w // 8, h // 8))
    else:
        raise SystemExit("未知操作 %s" % op)
    ms = (time.perf_counter() - t0) * 1000.0
    del out
    return {"config": "c%02d" % (idx + 1), "name": name, "ms": round(ms, 3),
            "src": os.path.basename(src), "op": op}


def main(argv):
    cfg = None
    out = None
    do_gen = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--config" and i + 1 < len(argv):
            cfg = int(argv[i + 1]); i += 2; continue
        if a == "--out" and i + 1 < len(argv):
            out = argv[i + 1]; i += 2; continue
        if a == "--gen":
            do_gen = True; i += 1; continue
        i += 1

    if do_gen:
        made = ensure_media()
        print("素材就位：新建 %d 个，目录 %s" % (len(made), MEDIA))
        return 0
    if cfg is None:
        print("用法：img_bench.py --config <1-20> --out x.json | --gen", file=sys.stderr)
        return 2
    if not (1 <= cfg <= len(CONFIGS)):
        print("配置序号越界：%d（共 %d 个）" % (cfg, len(CONFIGS)), file=sys.stderr)
        return 2

    rec = run_one(cfg - 1)
    text = json.dumps(rec, ensure_ascii=False)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
