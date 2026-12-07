# -*- coding: utf-8 -*-
r"""shot.py — 把用例的原始输出渲染成终端截图（PNG）。

为什么要有这个：测试记录里的「测试结果」如果只是一段可编辑文本，
任何人都能改两个字而不留痕。截图是像素，改不动；再配上原始文件与
SHA256，就能回答「这一行结果是谁跑出来的」。

取图规则（不掺人工判断）：
  1. 扫描该用例目录下所有原始输出文件（stdout / stderr / *.out / r*\/stdout）
  2. 在每个文件里用正则定位「关键结果行」
  3. 只截关键行上方 CTX 行、下方 CTX 行，重叠窗口合并
  4. 每个用例最多两张：优先含 ##METRICS## 的文件，其次含指标行的文件

画面只保留终端正文：没有标题栏、没有行号、没有水印。
来源文件、行号区间、SHA256 一律写到图外（HTML 的图注里），
避免把「说明文字」混进「原始输出」。
"""
from __future__ import annotations

import hashlib
import os
import re

from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------- 配色
# MobaXterm 深色主题观感：纯黑底、浅灰正文、青/黄/绿/红点缀
BG      = (12, 12, 12)
TXT     = (204, 204, 204)
DIM     = (122, 122, 122)
TS      = (86, 156, 214)      # 时间戳：蓝
MARK    = (78, 201, 176)      # 阶段标记 ①②③：青
OK      = (35, 209, 139)      # 通过：绿
FAIL    = (241, 76, 76)       # 失败：红
NUM     = (255, 255, 255)     # 数值：白
UNIT    = (220, 220, 170)     # 单位与关键字：黄
META    = (150, 150, 112)     # ##METRICS##：暗黄
KEYBOX  = (235, 74, 74)       # 关键行红框（不用底色，改圈边框）
KEYBOX_W = 2                  # 红框线宽

PAD     = 10
FS      = 14
LH      = 22
CTX     = 6          # 关键行上下各保留的行数
MAX_COLS = 132       # 超宽行折行上限
LINE_MIN = 88        # 画布最小列宽（不足时右侧留黑，跟真终端一致）
MAX_SHOT = 2

# ---------------------------------------------------------------- 关键行
KEY_RX = re.compile(
    r"##METRICS##"
    r"|events per second"
    r"|retention|保持率"
    r"|median|中位"
    r"|95th percentile"
    r"|^\s*VAL\s"
    r"|^\s*\[(OK|PASS|FAIL)\]",
    re.I)

# ---------------------------------------------------------------- 着色规则
# 顺序即优先级，靠前的先匹配
RULES = [
    (re.compile(r"\[\d\d:\d\d:\d\d\]"), "ts"),
    (re.compile(r"\[(OK|PASS|SUCCESS|DONE)\]"), "ok"),
    (re.compile(r"\[(FAIL|ERROR|ERR|WARN)\]"), "fail"),
    (re.compile(r"\b(FAIL|FAILED|error|Error|ERROR)\b"), "fail"),
    (re.compile(r"[①②③④⑤⑥⑦⑧⑨⑩]"), "mark"),
    (re.compile(r"^-+[A-Za-z][\w \-]*?-+$"), "mark"),
    (re.compile(r"(?<=\d)(?:tps|rps|ops/s|GiB|MiB|KiB|GB|MB|KB|ms|us|ns|%|\s?s\b)"), "unit"),
    (re.compile(r"\d+(?:\.\d+)?"), "num"),
    (re.compile(r"\b(?:host|sbox|sbx)[AB]?\b"), "unit"),
    (re.compile(r"\b(?:PASS|READY|OK)\b"), "ok"),
]

SGR = {
    30: (60, 60, 60), 31: FAIL, 32: OK, 33: UNIT, 34: TS,
    35: (214, 112, 214), 36: MARK, 37: TXT,
    90: DIM, 91: FAIL, 92: OK, 93: UNIT, 94: TS, 95: (214, 112, 214), 96: MARK, 97: (255, 255, 255),
}
ANSI_RX = re.compile(r"\x1b\[([0-9;]*)m")

MONO_CAND = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/cour.ttf",
]
CJK_CAND = [
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansMonoCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansMonoCJKsc-Regular.otf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simsun.ttc",
]
CJK_RX = re.compile(r"[\u1100-\u115f\u2e80-\ua4cf\ua960-\ua97f\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6]")


def _scan_fonts(keywords):
    """字体路径兜底：按关键字扫 /usr/share/fonts，应对不同发行版打包路径差异。"""
    out = []
    for root in ("/usr/share/fonts", "/usr/local/share/fonts"):
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if not f.lower().endswith((".ttf", ".ttc", ".otf")):
                    continue
                low = f.lower()
                if all(k in low for k in keywords):
                    out.append(os.path.join(dirpath, f))
    return sorted(out)


_FONT_CACHE = {}


def _font(size, cjk=False):
    key = (size, cjk)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    cands = list(CJK_CAND if cjk else MONO_CAND)
    # 发行版把字体打包在各自的目录下，路径千奇百怪，按文件名关键字兜底扫一遍。
    # 中文这一路放宽到「文件名含 cjk 即可」：NotoSansCJK-Regular.ttc 这类
    # 文件名里并没有 mono，只按 mono 找会全部落空。
    cands += _scan_fonts(["mono", "cjk"]) if cjk else _scan_fonts(["mono"])
    if cjk:
        cands += _scan_fonts(["cjk"])
    for p in cands:
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, size)
                _FONT_CACHE[key] = f
                return f
            except Exception:  # noqa: BLE001
                continue
    # 最后兜底：Pillow 自带位图字体（中文会缺字，但不至于崩）
    f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def font_status():
    """部署自检用：返回实际选中的字体路径，缺字体时能一眼看出来。"""
    mono = _font(FS, False)
    cjk = _font(FS, True)
    return {
        "mono": getattr(mono, "path", "builtin"),
        "cjk": getattr(cjk, "path", "builtin"),
        "cjk_ok": bool(getattr(cjk, "path", "")),
    }


# ---------------------------------------------------------------- 文本预处理
def _clean(raw_line):
    """还原「终端上最终看到的那一行」。

    进度条用 \\r 原地刷新，真实终端只留最后一帧，这里照做；
    ANSI 颜色序列拆出来，后面按 SGR 上色。
    """
    text = raw_line.rstrip("\n")
    if "\r" in text:
        text = text.split("\r")[-1]
    text = text.replace("\b", "")
    segs, pos = [], 0
    color = None
    for m in ANSI_RX.finditer(text):
        if m.start() > pos:
            segs.append((text[pos:m.start()], color))
        codes = [int(x) for x in m.group(1).split(";") if x] or [0]
        for c in codes:
            if c == 0:
                color = None
            elif c == 1:
                pass
            elif c in SGR:
                color = SGR[c]
            elif 38 <= c <= 48:
                pass
        pos = m.end()
    if pos < len(text):
        segs.append((text[pos:], color))
    return segs or [("", None)]


def _paint(segs):
    """对没有 ANSI 颜色的片段做语义着色，返回 [(text, rgb)]。"""
    out = []
    for text, color in segs:
        if color is not None:
            out.append((text, color))
            continue
        pos, n = 0, len(text)
        while pos < n:
            for rx, style in RULES:
                m = rx.match(text, pos)
                if m and m.end() > pos:
                    out.append((m.group(0), _style_color(style)))
                    pos = m.end()
                    break
            else:
                # 未命中任何规则：吃一个字符，与相邻默认色合并
                if out and out[-1][1] == TXT:
                    out[-1] = (out[-1][0] + text[pos], TXT)
                else:
                    out.append((text[pos], TXT))
                pos += 1
    # 合并相邻同色
    merged = []
    for t, c in out:
        if merged and merged[-1][1] == c:
            merged[-1] = (merged[-1][0] + t, c)
        else:
            merged.append((t, c))
    return merged


def _style_color(style):
    return {"ts": TS, "ok": OK, "fail": FAIL, "mark": MARK,
            "num": NUM, "unit": UNIT, "meta": META}.get(style, TXT)


# ---------------------------------------------------------------- 取图
OUT_PATTERNS = [
    (re.compile(r"^stdout$"), 0),
    (re.compile(r"^stderr$"), 1),
    (re.compile(r"^[\w\-.]+\.out$"), 2),
    (re.compile(r"^[\w\-.]+\.err$"), 3),
    (re.compile(r"^r\d+$/"), 4),
]


def _candidates(case_dir):
    """列出候选输出文件，按「主输出优先」排序。"""
    found = []
    for name in os.listdir(case_dir):
        full = os.path.join(case_dir, name)
        if os.path.isfile(full):
            for rx, rank in OUT_PATTERNS:
                if rx.match(name):
                    found.append((rank, name, full))
                    break
        elif os.path.isdir(full) and re.match(r"^r\d+", name):
            for sub in ("stdout", "stderr"):
                p = os.path.join(full, sub)
                if os.path.isfile(p):
                    found.append((5, "%s/%s" % (name, sub), p))
    found.sort(key=lambda x: (x[0], x[1]))
    return [(rel, path) for _r, rel, path in found]


def _windows(lines, ctx=CTX):
    """关键行 → 合并后的行窗口 [(start, end)]（end 不含）。

    文件本身不足「关键行 ± ctx」两倍时整段给出：本来就只有七八行，
    再去头去尾切一段，读者反而看不出上下文。短文件的截图应该就是全部内容。
    """
    total = len(lines)
    if total <= ctx * 2 + 2:
        return [(0, total)] if total else []
    hits = [i for i, s in enumerate(lines) if KEY_RX.search(s)]
    if not hits:
        return []
    spans = []
    for i in hits:
        a, b = max(0, i - ctx), min(total, i + ctx + 1)
        if spans and a <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], b))
        else:
            spans.append((a, b))
    # 窗口太多时只留最关键的两段：含 metrics 的优先
    if len(spans) > 2:
        first_metrics = next(
            (s for s in spans if any("##METRICS##" in lines[k] for k in range(s[0], s[1]))),
            spans[0])
        keep = [first_metrics] + [s for s in spans if s is not first_metrics][:1]
        spans = sorted(set(keep))
    return spans


def _prio(line):
    """关键行的主次。数字越小越该被高亮。"""
    low = line.lower()
    for kw, p in (("##metrics##", 0), ("retention", 1), ("保持率", 1),
                  ("events per second", 2), ("median", 3), ("中位", 3),
                  ("95th percentile", 4), ("val ", 5), ("[fail]", 0), ("[ok]", 0)):
        if kw in low:
            return p
    return 99


def _highlights(lines, spans):
    """每张图只标 1~2 行。

    整屏都是黄底等于没标——读者一眼要看到的是「哪一行是判定依据」。
    规则：最靠前的主关键行 + ##METRICS##（若有），最多两行。
    """
    cand = []
    for a, b in spans:
        for i in range(a, b):
            p = _prio(lines[i])
            if p < 99:
                cand.append((p, i))
    if not cand:
        return set()
    cand.sort()
    out = {cand[0][1]}
    for _p, i in cand:
        if "##METRICS##" in lines[i] and i not in out:
            out.add(i)
            break
    return out


def _wrap_px(max_px, cw, cw2):
    """按像素宽度折行（中文用自身字宽，不再硬套 2 倍列宽）。"""
    def _do(text):
        out, cur, w = [], [], 0.0
        for ch in text:
            cwid = cw2 if CJK_RX.match(ch) else cw
            if cur and w + cwid > max_px:
                out.append("".join(cur))
                cur, w = [], 0.0
            cur.append(ch)
            w += cwid
        out.append("".join(cur))
        return out or [""]
    return _do


def render(lines, spans, out_png, fs=FS):
    """把指定的行窗口渲染成 PNG，返回 (path, 行号区间列表)。"""
    mono = _font(fs, False)
    cjk = _font(fs, True)
    cw = mono.getlength("M")
    cw2 = cjk.getlength("中") or cw * 2
    lh = LH if fs == FS else int(fs * 1.57)

    # 画布宽度由显示窗口内最宽的普通行决定；##METRICS## 这类超长行让它自然折行
    widest = 0.0
    for a, b in spans:
        for i in range(a, b):
            plain = "".join(t for t, _c in _clean(lines[i]))
            if len(plain) > MAX_COLS:
                continue
            widest = max(widest, sum(cw2 if CJK_RX.match(ch) else cw for ch in plain))
    # 画布宽度固定在一个下限之上：真实终端一屏就是固定列宽，
    # 内容短时右侧本来就该是黑的。宽度随内容忽大忽小反而不像截图。
    cols_px = max(LINE_MIN * cw, min(MAX_COLS * cw, widest + cw * 2))
    wrap = _wrap_px(cols_px, cw, cw2)

    hl = _highlights(lines, spans)
    rows = []   # (lineno, [(text,rgb)], is_key, is_cont, src_idx)
    for a, b in spans:
        for i in range(a, b):
            painted = _paint(_clean(lines[i]))
            is_key = i in hl
            plain = "".join(t for t, _c in painted)
            parts = wrap(plain)
            # 折行后按字符位置重新上色
            cut, start = [], 0
            for p in parts:
                cut.append((start, start + len(p)))
                start += len(p)
            for k, (s0, s1) in enumerate(cut):
                sub, acc = [], 0
                for t, c in painted:
                    t0, t1 = acc, acc + len(t)
                    acc = t1
                    a0, a1 = max(t0, s0), min(t1, s1)
                    if a0 < a1:
                        sub.append((t[a0 - t0:a1 - t0], c))
                rows.append((i + 1 if k == 0 else 0, sub, is_key, k > 0, i))

    width = int(cols_px) + PAD * 2 + 4
    height = len(rows) * lh + PAD * 2
    img = Image.new("RGB", (max(width, 320), height), BG)
    d = ImageDraw.Draw(img)
    # 先按「同一源行」把连续的关键行分段：一条关键行折成两行时，
    # 两行共用一个红框，而不是上下叠两个框。
    boxes = []
    for idx, (_no, _sub, is_key, _cont, src) in enumerate(rows):
        if not is_key:
            continue
        if boxes and boxes[-1][2] == src and boxes[-1][1] == idx - 1:
            boxes[-1][1] = idx
        else:
            boxes.append([idx, idx, src])
    for top, bot, _src in boxes:
        # 沿行格边界画框：上下都不切入正文，相邻行的字也就不会被框线压到
        y0 = PAD + top * lh
        y1 = PAD + (bot + 1) * lh - 1
        d.rectangle([3, y0, img.width - 4, y1], outline=KEYBOX, width=KEYBOX_W)
    for idx, (no, sub, is_key, _cont, _src) in enumerate(rows):
        y = PAD + idx * lh
        x = PAD + 4
        for text, color in sub:
            for ch in text:
                if CJK_RX.match(ch):
                    d.text((x, y + (lh - fs) / 2 - 1), ch, font=cjk, fill=color)
                    x += cw2
                else:
                    d.text((x, y + (lh - fs) / 2 - 1), ch, font=mono, fill=color)
                    x += cw
    img = img.convert("P", palette=Image.ADAPTIVE, colors=128)
    img.save(out_png, "PNG", optimize=True)
    return out_png, [(a + 1, b) for a, b in spans]


def shots_for_case(case_dir, out_dir, cid, ctx=CTX):
    """为一个用例挑图并渲染。

    返回 [{png, src, ranges, sha256, bytes}]；没有可截内容时返回 []。
    """
    os.makedirs(out_dir, exist_ok=True)
    scored = []
    for rel, path in _candidates(case_dir):
        try:
            if os.path.getsize(path) > 8 * 1024 * 1024:      # 单文件上限，超了不截
                continue
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            continue
        text = raw.decode("utf-8", "replace")
        lines = text.splitlines()
        if not lines:
            continue
        spans = _windows(lines, ctx)
        if not spans:
            continue
        has_meta = 1 if "##METRICS##" in text else 0
        hits = len(KEY_RX.findall(text)) if not KEY_RX.groups else len(
            [1 for s in lines if KEY_RX.search(s)])
        scored.append({"rel": rel, "path": path, "raw": raw, "lines": lines,
                       "spans": spans, "score": (has_meta, hits, len(lines))})
    if not scored:
        return []
    scored.sort(key=lambda x: x["score"], reverse=True)

    out = []
    for item in scored[:MAX_SHOT]:
        safe = re.sub(r"[^\w.\-]", "_", item["rel"]).replace(".", "_")
        png = os.path.join(out_dir, "%s_%s.png" % (cid, safe))
        try:
            render(item["lines"], item["spans"], png)
        except Exception:  # noqa: BLE001
            continue
        out.append({
            "png": png,
            "src": item["rel"],
            "ranges": [(a + 1, b) for a, b in item["spans"]],
            "total": len(item["lines"]),
            "sha256": hashlib.sha256(item["raw"]).hexdigest(),
            "bytes": os.path.getsize(png),
        })
    return out


if __name__ == "__main__":  # 手工调试：python3 shot.py <case_dir> <out_dir> <cid>
    import sys
    import json
    cd, od, cid = sys.argv[1], sys.argv[2], sys.argv[3]
    print(json.dumps(shots_for_case(cd, od, cid), ensure_ascii=False, indent=1))
