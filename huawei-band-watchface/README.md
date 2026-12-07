# Big Digital — watch face for HUAWEI Band 9 / Band 10

A minimal, high-legibility watch face for the Huawei Band 9 and Band 10
(HWHD07 screen, 194 x 368). Pure black background, white rectangular
digital numbers. Every value is bound to a live data field of the band,
so the display is always accurate.

![preview](preview_3x.png)

## Layout

| Position | Element | Data |
|---|---|---|
| Top left | Date `DD-MM` | day of month + month |
| Top centre | Foot icon + step count | steps today |
| Top right | Battery icon (11 fill levels) | battery level |
| Centre | Big rectangular digital clock `HH:MM` | time (24 h) |
| Bottom left | Heart icon + bpm | current heart rate |
| Bottom centre | Envelope icon (dims when nothing unread) | unread messages |
| Bottom right | Moon icon + sleep time (device-rendered text) | last night's sleep |

## Files

| File | What |
|---|---|
| `BigDigital.hwt` | the ready-to-install watch face package |
| `build_face.py` | generator (Python 3 + Pillow). Rebuild with `python3 build_face.py` |
| `preview_3x.png` | 3x preview render with sample data |

## Install

Huawei Health cannot import custom faces; use [Gadgetbridge](https://gadgetbridge.org/)
on Android:

1. Pair the band with Huawei Health first, then disable Health.
2. Pair the band in Gadgetbridge (Huawei account ID).
3. Open `BigDigital.hwt` on the phone with Gadgetbridge and install it.
4. On the band: Settings → watch faces (or Gadgetbridge → App Manager →
   Installed watchfaces) and activate the new entry. Every upload gets its
   own entry with a random numeric name.

Notes:

* Without custom AOD layers the band shows its own generic always-on
  display — that is normal.
* HarmonyOS 6.1 and later firmware only accepts faces signed by Huawei's
  servers; on such firmware the install is refused. If custom faces matter
  to you, do not update the band.
* A firmware update removes custom faces — keep the `.hwt` file.
* Sleep shows `_ _` until the band has tracked a night with TruSleep on.

## Format

The `.hwt` is a zip with `com.huawei.watchface` (the binary the band
receives), `description.xml` (screen code `HWHD07`) and two preview JPEGs.
The binary contains a TemplateWatch2 protobuf layout plus a BGRA image
table with RLE compression. The encoder in `build_face.py` follows the
format verified on real Band 8/9/10 hardware by
[hammerbird](https://github.com/dotMavriQ/hammerbird),
[lab-band8-kanagawa-watchface](https://github.com/menezesx2k26-byte/lab-band8-kanagawa-watchface)
and [noname-03/huawei-band10](https://github.com/noname-03/huawei-band10).

Value-type bindings used (verified on Band 9): steps `0`, heart rate `2`,
battery level `54`, day `17`, month `51`, hour/minute digits `59`–`62`,
unread messages `72`, sleep `142`.
