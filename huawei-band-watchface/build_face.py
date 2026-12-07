#!/usr/bin/env python3
"""Big Digital: watch face for Huawei Band 9 / Band 10 (HWHD07, 194x368).

Layout (black background, white art):
  top left      date DD-MM (day from valueType 17, month from 51)
  top centre    foot icon + steps (valueType 0)
  top right     battery status icon (valueType 54, 11 levels)
  centre        big rectangular digital clock (valueTypes 59-62)
  bottom row    heart rate (2) | unread messages (72) | sleep (142, device text)

Encoder follows the format verified on real Band 8/9/10 hardware
(dotMavriQ/hammerbird, menezesx2k26-byte/lab-band8-kanagawa-watchface,
noname-03/huawei-band10):
  watchface.bin = <BBHHHII header> + TemplateWatch2 protobuf + FAT + body
  body = b"UUUU\\x01\\x00\\x00\\x01" + images
  image = 45 23 88 88, u16 w, u16 h, BGRA with RLE (89 67 45 23 escape)
  slot 0 (res "001") = 1x1 placeholder; res name "NNN" lives in slot NNN-1
"""
from __future__ import annotations

import io
import struct
import sys
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

W, H = 194, 368
SS = 4  # supersampling factor for all drawing
WHITE = (255, 255, 255)
GRAY = (110, 110, 110)
DARK = (45, 45, 45)

OUT = Path(__file__).resolve().parent / "dist"
TITLE = "Big Digital"

# ---------------------------------------------------------------- protobuf
def _varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def pv(field: int, value: int) -> bytes:
    return _varint(field << 3) + _varint(value)


def pb(field: int, payload: bytes | str) -> bytes:
    if isinstance(payload, str):
        payload = payload.encode()
    return _varint(field << 3 | 2) + _varint(len(payload)) + payload


def pos(x, y):
    return pv(1, x) + pv(2, y)


def layer_single(index, name, x, y):
    return pv(1, index) + pv(2, 1) + pb(4, pb(1, name) + pb(2, pos(x, y)))


def layer_selected(index, value_type, names, x, y):
    body = b"".join(pb(1, n) for n in names) + pb(2, pos(x, y)) + pv(3, value_type)
    return pv(1, index) + pv(2, 2) + pb(5, body)


def layer_combined(index, value_type, digit_names, x, y, align, defaults):
    body = b"".join(pb(1, n) for n in digit_names)
    body += pb(2, defaults[0]) + pb(2, defaults[1])  # resDefault: [zero, blank]
    body += pb(3, pos(x, y)) + pv(4, align) + pv(5, value_type)
    return pv(1, index) + pv(2, 3) + pb(6, body)


def layer_text(index, value_type, rect, font_type, align):
    x, y, w, h = rect
    body = pb(1, pv(1, x) + pv(2, y) + pv(3, w) + pv(4, h))
    body += pb(2, pv(1, WHITE[0]) + pv(2, WHITE[1]) + pv(3, WHITE[2]) + pv(4, 255))
    body += pv(3, font_type) + pv(4, align) + pv(5, value_type)
    return pv(1, index) + pv(2, 0) + pb(3, body)


def element(label, layers=(), containers=()):
    body = pv(1, label) + pv(2, 0)
    body += b"".join(pb(5, l) for l in layers)
    body += b"".join(pb(8, c) for c in containers)
    return body


def container(index, layer, data_type):
    rect = pv(1, 0) + pv(2, 0) + pv(3, W) + pv(4, H)
    return pv(1, index) + pv(2, 0) + pb(5, rect) + pb(6, layer) + pv(8, data_type)


# ---------------------------------------------------------------- images
ESC = bytes([0x89, 0x67, 0x45, 0x23])


def encode_image(im: Image.Image) -> bytes:
    im = im.convert("RGBA")
    w, h = im.size
    px = im.tobytes()  # RGBA
    pixels = [bytes((px[i + 2], px[i + 1], px[i], px[i + 3])) for i in range(0, len(px), 4)]  # BGRA
    out = bytearray(b"\x45\x23\x88\x88" + struct.pack("<HH", w, h))
    i, n = 0, len(pixels)
    while i < n:
        j = i
        while j < n and pixels[j] == pixels[i]:
            j += 1
        run = j - i
        if run >= 4 or pixels[i] == ESC:
            out += ESC + pixels[i] + struct.pack("<I", run)
        else:
            out += pixels[i] * run
        i = j
    return bytes(out)


def build_bin(resources: list[Image.Image], proto: bytes) -> bytes:
    blobs = [encode_image(im) for im in resources]
    body = bytearray(b"UUUU\x01\x00\x00\x01")
    fat = bytearray()
    for blob in blobs:
        fat += struct.pack("<II", len(body), len(blob))
        body += blob
    header = struct.pack("<BBHHHII", 2, 0, len(proto), len(fat), 0, len(body), 0)
    return header + proto + bytes(fat) + bytes(body)


# ---------------------------------------------------------------- segment digits
# classic 7-segment table, rectangular flat segments
SEGMENTS = {
    "0": "ABCDEF", "1": "BC", "2": "ABGED", "3": "ABGCD", "4": "FGBC",
    "5": "AFGCD", "6": "AFGEDC", "7": "ABC", "8": "ABCDEFG", "9": "ABCDFG",
    "-": "G",
}


def digit_cell(char: str, cell: tuple[int, int], color=WHITE, italic_shift=0.0) -> Image.Image:
    """One character drawn as rectangular 7-segment blocks in a fixed cell."""
    w, h = cell
    s = SS
    im = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if char not in SEGMENTS:
        return im.resize((w, h), Image.LANCZOS)
    t = max(2 * s, w * s // 5)          # segment thickness
    g = max(s, t // 2)                  # gap between segments
    inner_w = w * s - 2 * (g + t) // 2 * 2
    x0, y0 = t // 2, t // 2
    x1, y1 = w * s - t // 2, h * s - t // 2
    xm = (x0 + x1) // 2
    ym = (y0 + y1) // 2
    half_w = (x1 - x0) // 2

    def hseg(xa, xb, ya):
        d.rectangle([xa + g // 2, ya - t // 2, xb - g // 2, ya + t // 2], fill=color + (255,))

    def vseg(ya, yb, xa):
        d.rectangle([xa - t // 2, ya + g // 2, xa + t // 2, yb - g // 2], fill=color + (255,))

    on = SEGMENTS[char]
    # italic slant: shift upper part right for a digital look
    def slant(y):
        return int((y1 - y) * italic_shift)

    if "A" in on: hseg(x0 + slant(y0), x1 + slant(y0), y0)
    if "G" in on: hseg(x0 + slant(ym), x1 + slant(ym), ym)
    if "D" in on: hseg(x0 + slant(y1), x1 + slant(y1), y1)
    if "F" in on: vseg(y0, ym, x0 + slant((y0 + ym) // 2))
    if "B" in on: vseg(y0, ym, x1 + slant((y0 + ym) // 2))
    if "E" in on: vseg(ym, y1, x0 + slant((ym + y1) // 2))
    if "C" in on: vseg(ym, y1, x1 + slant((ym + y1) // 2))
    return im.resize((w, h), Image.LANCZOS)


# ---------------------------------------------------------------- icons
def icon_foot(color, size=20):
    s = SS
    im = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = color + (255,)
    S = size * s
    d.ellipse([S * 0.30, S * 0.34, S * 0.70, S * 0.72], fill=c)      # sole
    d.ellipse([S * 0.36, S * 0.74, S * 0.64, S * 0.96], fill=c)      # heel
    for tx, ty, tr in [(0.16, 0.30, 0.10), (0.38, 0.16, 0.11),
                       (0.62, 0.13, 0.11), (0.84, 0.20, 0.10)]:
        d.ellipse([S * (tx - tr), S * (ty - tr), S * (tx + tr), S * (ty + tr)], fill=c)
    return im.resize((size, size), Image.LANCZOS)


def digits_cell(text: str, cell: tuple[int, int], color=WHITE) -> Image.Image:
    """Several segment digits side by side inside one fixed cell (left-aligned)."""
    w, h = cell
    n = len(text)
    dw = w // n
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for k, ch in enumerate(text):
        im.alpha_composite(digit_cell(ch, (dw, h), color), (k * dw + (w - n * dw) // 2, 0))
    return im


def icon_heart(color, size=20):
    s = SS
    im = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = color + (255,)
    S = size * s
    r = S * 0.26
    d.ellipse([S * 0.08, S * 0.12, S * 0.08 + 2 * r, S * 0.12 + 2 * r], fill=c)
    d.ellipse([S * 0.92 - 2 * r, S * 0.12, S * 0.92, S * 0.12 + 2 * r], fill=c)
    d.polygon([(S * 0.1, S * 0.40), (S * 0.9, S * 0.40), (S * 0.5, S * 0.92)], fill=c)
    return im.resize((size, size), Image.LANCZOS)


def icon_moon(color, size=20):
    s = SS
    im = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = color + (255,)
    S = size * s
    d.ellipse([S * 0.10, S * 0.06, S * 0.90, S * 0.94], fill=c)
    d.ellipse([S * 0.32, S * -0.06, S * 1.10, S * 0.78], fill=(0, 0, 0, 0))
    return im.resize((size, size), Image.LANCZOS)


def icon_mail(color, size=20, unread=False):
    s = SS
    im = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = color + (255,)
    S = size * s
    lw = max(2 * s, S // 9)
    d.rounded_rectangle([S * 0.05, S * 0.20, S * 0.95, S * 0.82], radius=lw, outline=c, width=lw)
    d.line([S * 0.08, S * 0.26, S * 0.50, S * 0.58], fill=c, width=lw)
    d.line([S * 0.92, S * 0.26, S * 0.50, S * 0.58], fill=c, width=lw)
    if unread:
        r = S * 0.14
        d.ellipse([S * 0.72 - r, S * 0.06 - r, S * 0.72 + r, S * 0.06 + r], fill=c)
    return im.resize((size, size), Image.LANCZOS)


def icon_battery(level: int, size=(26, 14)):
    """Battery outline with a fill proportional to level (0..10)."""
    s = SS
    bw, bh = size
    im = Image.new("RGBA", (bw * s, bh * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = WHITE + (255,)
    S = bw * s
    T = size[1] * s
    lw = max(2 * s, T // 8)
    d.rounded_rectangle([0, T * 0.08, S * 0.88, T * 0.92], radius=lw, outline=c, width=lw)
    d.rounded_rectangle([S * 0.90, T * 0.32, S * 0.99, T * 0.68], radius=lw // 2, fill=c)
    if level > 0:
        pad = lw + s
        x0, x1 = pad, S * 0.88 - pad
        xa = x0 + (x1 - x0) * (level - 1) / 9
        d.rectangle([x0, T * 0.08 + pad, xa, T * 0.92 - pad], fill=c)
    return im.resize((bw, bh), Image.LANCZOS)


# ---------------------------------------------------------------- tiny bitmap font (preview only)
MINI = {
    "0": ["111", "101", "101", "101", "111"], "1": ["010", "110", "010", "010", "111"],
    "2": ["111", "001", "111", "100", "111"], "3": ["111", "001", "111", "001", "111"],
    "4": ["101", "101", "111", "001", "001"], "5": ["111", "100", "111", "001", "111"],
    "6": ["111", "100", "111", "101", "111"], "7": ["111", "001", "010", "010", "010"],
    "8": ["111", "101", "111", "101", "111"], "9": ["111", "101", "111", "001", "111"],
    "h": ["101", "101", "111", "101", "101"], "m": ["000", "111", "111", "101", "101"],
    "s": ["111", "100", "111", "001", "111"],
}


def mini_text(text, px=2, color=WHITE):
    w = (len(text) * 4 - 1) * px
    im = Image.new("RGBA", (w, 5 * px), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for i, ch in enumerate(text):
        glyph = MINI.get(ch)
        if not glyph:
            continue
        for r, row in enumerate(glyph):
            for col, bit in enumerate(row):
                if bit == "1":
                    d.rectangle([(i * 4 + col) * px, r * px, (i * 4 + col) * px + px - 1,
                                 r * px + px - 1], fill=color + (255,))
    return im


# ---------------------------------------------------------------- layout constants
BIG = (38, 72)            # clock digits
SMALL = (12, 20)          # date / steps / heart-rate digits
MONTH_CELL = (24, 20)     # month image cell (2 digits wide)

TIME_Y = 148
X_HT, X_HO, X_MT, X_MO = 8, 51, 104, 147
DATE_Y = 8
X_DATE, X_MONTH = 6, 40
FOOT_ICON_XY = (87, 4)
STEPS_Y = 30              # steps digits centred on (97, 30)
BAT_XY = (164, 10)
BOTTOM_Y = 328
X_HEART_ICON = 10
X_HR_RIGHT = 58           # heart digits right edge
X_MAIL = 87
X_MOON = 96
SLEEP_TEXT_RECT = (118, BOTTOM_Y, 68, 22)   # right-aligned device text

# resource slots (slot N holds res name "NNN"; slot 1 = placeholder, slot 2 = background)
R_BIG0, R_SMALL0, R_MONTH0, R_BAT0 = 3, 13, 33, 46
R_MAIL_OFF, R_MAIL_ON = 57, 58
R_SMALL_BLANK = 23

BIG_ITALIC = 0.0          # set >0 for slanted digits


def main():
    OUT.mkdir(exist_ok=True)
    res: dict[int, Image.Image] = {}
    res[1] = Image.new("RGBA", (1, 1), (0, 0, 0, 0))                     # placeholder

    big = [digit_cell(str(i), BIG, WHITE, BIG_ITALIC) for i in range(10)]
    small = [digit_cell(str(i), SMALL, WHITE) for i in range(10)]
    for k in range(10):
        res[R_BIG0 + k] = big[k]            # 003-012 clock digits
        res[R_SMALL0 + k] = small[k]        # 013-022 small digits
    res[R_SMALL_BLANK] = Image.new("RGBA", SMALL, (0, 0, 0, 0))          # 023 small blank

    months = [Image.new("RGBA", MONTH_CELL, (0, 0, 0, 0))]               # 033 blank (never shown)
    months += [digits_cell("%02d" % m, MONTH_CELL, WHITE) for m in range(1, 13)]
    for k, im in enumerate(months):
        res[R_MONTH0 + k] = im              # 033-045

    for k in range(11):                     # 046-056 battery levels 0-10
        res[R_BAT0 + k] = icon_battery(k)

    res[R_MAIL_OFF] = icon_mail(GRAY, 20, unread=False)                  # 057
    res[R_MAIL_ON] = icon_mail(WHITE, 20, unread=True)                   # 058

    # background: black + static icons + colon + date hyphen
    bg = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 255))
    d = ImageDraw.Draw(bg)
    t = 4 * SS
    d.rounded_rectangle([91 * SS, (TIME_Y + 16) * SS, 100 * SS, (TIME_Y + 24) * SS],
                        radius=2 * SS, fill=WHITE + (255,))
    d.rounded_rectangle([91 * SS, (TIME_Y + 48) * SS, 100 * SS, (TIME_Y + 56) * SS],
                        radius=2 * SS, fill=WHITE + (255,))
    d.rectangle([32 * SS, (DATE_Y + 8) * SS, 38 * SS, (DATE_Y + 8) * SS + t - 1], fill=WHITE + (255,))

    def paste(im, x, y):
        bg.alpha_composite(im, (x * SS, y * SS))

    paste(icon_foot(WHITE, 20), *FOOT_ICON_XY)
    paste(icon_heart(WHITE, 20), X_HEART_ICON, BOTTOM_Y)
    paste(icon_moon(WHITE, 18), X_MOON, BOTTOM_Y + 1)
    bg = bg.resize((W, H), Image.LANCZOS)
    res[2] = bg

    n = max(res)
    resources = [res.get(k, Image.new("RGBA", (1, 1), (0, 0, 0, 0))) for k in range(1, n + 1)]

    nm = lambda k: f"{k:03d}"
    big_n = [nm(R_BIG0 + k) for k in range(10)]
    small_n = [nm(R_SMALL0 + k) for k in range(10)]
    month_n = [nm(R_MONTH0 + k) for k in range(13)]
    bat_n = [nm(R_BAT0 + k) for k in range(11)]
    sdef = (nm(R_SMALL0), nm(R_SMALL_BLANK))

    e_bg = element(0, [layer_single(0, "002", 0, 0)])

    e_time = element(1, [
        layer_selected(0, 59, big_n[:3], X_HT, TIME_Y),      # hour tens: 0-2
        layer_selected(1, 60, big_n, X_HO, TIME_Y),          # hour ones
        layer_selected(2, 61, big_n[:6], X_MT, TIME_Y),      # minute tens: 0-5
        layer_selected(3, 62, big_n, X_MO, TIME_Y),          # minute ones
    ])

    e_date = element(2, [
        layer_combined(0, 17, small_n, X_DATE, DATE_Y, 0, sdef),
        layer_selected(1, 51, month_n, X_MONTH, DATE_Y),
    ])

    conts = [
        container(0, layer_combined(0, 0, small_n, 97, STEPS_Y, 1, sdef), 10),   # steps
        container(1, layer_selected(0, 54, bat_n, *BAT_XY), 17),                 # battery level icon
        container(2, layer_combined(0, 2, small_n, X_HR_RIGHT, BOTTOM_Y, 2, sdef), 11),  # heart rate
        container(3, layer_selected(0, 72, [nm(R_MAIL_OFF), nm(R_MAIL_ON)], X_MAIL, BOTTOM_Y - 2), 18),  # messages
        container(4, layer_text(0, 142, SLEEP_TEXT_RECT, 146, 2), 25),           # sleep, device text
    ]
    e_data = element(3, containers=conts)

    proto = b"".join(pb(1, e) for e in (e_bg, e_time, e_date, e_data))
    proto += pb(2, TITLE) + pb(3, TITLE) + pb(4, "194x368")
    assert proto[0] == 0x0A
    wf = build_bin(resources, proto)

    # ---------------------------------------------------------------- preview
    def compose(sample=True):
        im = bg.copy()
        if not sample:
            return im
        for ch, x in (("1", X_HT), ("2", X_HO), ("4", X_MT), ("7", X_MO)):
            im.alpha_composite(big[int(ch)], (x, TIME_Y))
        for k, ch in enumerate("05"):
            im.alpha_composite(small[int(ch)], (X_DATE + k * SMALL[0], DATE_Y))
        im.alpha_composite(months[12], (X_MONTH, DATE_Y))
        st = "8421"
        for k, ch in enumerate(st):
            im.alpha_composite(small[int(ch)], (97 - SMALL[0] * len(st) // 2 + k * SMALL[0], STEPS_Y))
        im.alpha_composite(res[R_BAT0 + 8], BAT_XY)
        im.alpha_composite(res[R_MAIL_ON], (X_MAIL, BOTTOM_Y - 2))
        for k, ch in enumerate("96"):
            im.alpha_composite(small[int(ch)], (X_HR_RIGHT - SMALL[0] * 2 + k * SMALL[0], BOTTOM_Y))
        sl = mini_text("7h30m", px=2)
        im.alpha_composite(sl, (SLEEP_TEXT_RECT[0] + SLEEP_TEXT_RECT[2] - sl.width,
                                BOTTOM_Y + (SMALL[1] - sl.height) // 2))
        return im

    preview = compose().convert("RGB")
    cover = io.BytesIO(); preview.save(cover, "JPEG", quality=92)
    ico = io.BytesIO(); preview.resize((97, 184), Image.LANCZOS).save(ico, "JPEG", quality=92)

    desc = ('<?xml version="1.0" encoding="UTF-8"?>\r\n'
            f"<HwTheme><title>{TITLE}</title><title-cn>{TITLE}</title-cn>\r\n"
            "<author>vibe</author><designer>vibe</designer><screen>HWHD07</screen>\r\n"
            "<version>1.0.0</version><font>Default</font><font-cn>Default</font-cn></HwTheme>")
    hwt = OUT / "BigDigital.hwt"
    with zipfile.ZipFile(hwt, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("com.huawei.watchface", wf)
        z.writestr("description.xml", desc)
        z.writestr("preview/cover.jpg", cover.getvalue())
        z.writestr("preview/icon_small.jpg", ico.getvalue())
    preview.resize((W * 3, H * 3), Image.NEAREST).save(OUT / "preview_3x.png")
    print(hwt, hwt.stat().st_size, "bytes;", len(resources), "resources; proto", len(proto), "bytes")


if __name__ == "__main__":
    main()
