"""Bake authentic native 160x120 (2x integer upscale -> 320x240) chunky pixel-art room & sprites!

Why 160x120 (2x) is ideal for the 2.0-inch 320x240 (200 PPI) ESP32-S3 LCD:
1. Every art pixel is a crisp 2x2 LCD block (0.254mm) — true GBA / Stardew / Tamagotchi pixel texture
   that is unmistakably readable as pixel art on a 4.06cm x 3.05cm physical screen!
2. Cuts decoded PSRAM & Flash PNG footprint by ~4x (~65 KB total Flash PNGs vs ~240 KB at 1x!).
3. Eliminates mixels: room outlines, furniture, Mango & Kitten share ONE single 160x120 pixel grid,
   while Chinese speech bubbles and clean logo-free status bar stay crisp at native 320x240!
"""

from __future__ import annotations

from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "assets"
OUT.mkdir(parents=True, exist_ok=True)

# Exact half-resolution logical grid (upscaled 2x nearest-neighbor -> 320x240!)
W, H = 160, 120
OX, OY = 80.0, 38.0
SX, SY = 12.0, 6.0


def iso(gx: float, gy: float, gz: float = 0.0) -> tuple[float, float]:
    # gz is passed in 320x240 units and divided by 2 so coordinates match build_room_prototype.py 1:1!
    return (OX + (gx - gy) * SX, OY + (gx + gy) * SY - gz * 0.5)


def iso_i(gx: float, gy: float, gz: float = 0.0) -> tuple[int, int]:
    x, y = iso(gx, gy, gz)
    return (round(x), round(y))


def poly_fill(dr: ImageDraw.ImageDraw, pts: list[tuple[int, int]], fill, outline=None) -> None:
    dr.polygon(pts, fill=fill)
    if outline is not None:
        dr.line(pts + [pts[0]], fill=outline, width=1)


def draw_iso_box(
    dr: ImageDraw.ImageDraw,
    x0: float, y0: float, z0: float,
    x1: float, y1: float, z1: float,
    col_top, col_left, col_right,
    outline=(74, 46, 26, 255),
    bevel_hi=None,
) -> None:
    t0, t1, t2, t3 = iso_i(x0, y0, z1), iso_i(x1, y0, z1), iso_i(x1, y1, z1), iso_i(x0, y1, z1)
    b1, b2, b3 = iso_i(x1, y0, z0), iso_i(x1, y1, z0), iso_i(x0, y1, z0)
    poly_fill(dr, [t3, t2, b2, b3], col_left, outline)
    poly_fill(dr, [t1, t2, b2, b1], col_right, outline)
    poly_fill(dr, [t0, t1, t2, t3], col_top, outline)
    if bevel_hi is not None:
        dr.line([t0, t1], fill=bevel_hi, width=1)
        dr.line([t0, t3], fill=bevel_hi, width=1)


def apply_pixel_texture(img: Image.Image, seed: int, strength: int = 3) -> Image.Image:
    arr = np.array(img, dtype=np.int16)
    rng = np.random.default_rng(seed)
    noise = rng.integers(-strength, strength + 1, size=(arr.shape[0], arr.shape[1], 1))
    mask = arr[:, :, 3:4] > 200
    arr[:, :, :3] = np.where(mask, np.clip(arr[:, :, :3] + noise, 0, 255), arr[:, :, :3])
    return Image.fromarray(arr.astype(np.uint8), "RGBA")


def draw_soft_ao_quad(base: Image.Image, pts: list[tuple[int, int]], rgba: tuple[int, int, int, int]) -> None:
    ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(ov).polygon(pts, fill=rgba)
    base.alpha_composite(ov)


def draw_soft_ao_ellipse(base: Image.Image, cx: int, cy: int, rx: int, ry: int, rgba: tuple[int, int, int, int]) -> None:
    ov = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(ov).ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=rgba)
    base.alpha_composite(ov)


def get_pal(night: bool) -> dict:
    if night:
        return {
            "outline": (40, 24, 16, 255),
            "wallL": (64, 70, 72, 255),
            "wallLStripe": (56, 62, 65, 255),
            "wallR": (54, 59, 63, 255),
            "wallRStripe": (47, 52, 56, 255),
            "wainL": (76, 80, 70, 255),
            "wainR": (64, 68, 60, 255),
            "wainGroove": (47, 50, 45, 255),
            "trim": (100, 70, 48, 255),
            "floorA": (98, 70, 48, 255),
            "floorB": (88, 62, 42, 255),
            "floorC": (80, 55, 38, 255),
            "floorSeam": (58, 39, 27, 255),
            "woodTop": (128, 88, 58, 255),
            "woodHi": (154, 110, 76, 255),
            "woodL": (96, 64, 42, 255),
            "woodR": (74, 48, 31, 255),
            "darkWoodTop": (92, 60, 40, 255),
            "darkWoodL": (72, 46, 30, 255),
            "darkWoodR": (56, 35, 22, 255),
            "rugOut": (66, 94, 76, 255),
            "rugIn": (96, 118, 98, 255),
            "rugTrim": (156, 122, 92, 255),
            "chairPad": (88, 118, 94, 255),
            "pillowTop": (208, 200, 184, 255),
            "pillowHi": (228, 220, 204, 255),
            "pillowSide": (158, 150, 136, 255),
            "quiltA": (68, 98, 76, 255),
            "quiltB": (94, 126, 100, 255),
            "quiltC": (50, 74, 56, 255),
            "cuffTop": (214, 204, 186, 255),
            "cuffSide": (168, 158, 140, 255),
            "curtain": (142, 132, 116, 255),
            "curtainFold": (110, 100, 86, 255),
            "paper": (238, 226, 198, 255),
            "lampShade": (144, 182, 126, 255),
            "shelfGlow": (186, 140, 74, 255),
            "sofaTop": (176, 118, 92, 255),
            "sofaL": (146, 94, 72, 255),
            "sofaR": (120, 74, 56, 255),
            "throwTop": (186, 178, 158, 255),
            "throwSide": (152, 144, 126, 255),
        }
    return {
        "outline": (72, 44, 25, 255),
        "wallL": (246, 236, 214, 255),
        "wallLStripe": (236, 224, 198, 255),
        "wallR": (236, 224, 200, 255),
        "wallRStripe": (226, 212, 186, 255),
        "wainL": (224, 214, 190, 255),
        "wainR": (212, 201, 178, 255),
        "wainGroove": (184, 172, 148, 255),
        "trim": (172, 124, 84, 255),
        "floorA": (216, 168, 118, 255),
        "floorB": (205, 156, 108, 255),
        "floorC": (196, 147, 100, 255),
        "floorSeam": (162, 116, 76, 255),
        "woodTop": (186, 132, 88, 255),
        "woodHi": (212, 158, 112, 255),
        "woodL": (152, 100, 64, 255),
        "woodR": (124, 78, 48, 255),
        "darkWoodTop": (144, 96, 64, 255),
        "darkWoodL": (118, 76, 48, 255),
        "darkWoodR": (94, 58, 36, 255),
        "rugOut": (118, 154, 124, 255),
        "rugIn": (226, 232, 212, 255),
        "rugTrim": (208, 154, 118, 255),
        "chairPad": (148, 182, 150, 255),
        "pillowTop": (255, 251, 240, 255),
        "pillowHi": (255, 255, 250, 255),
        "pillowSide": (226, 216, 198, 255),
        "quiltA": (112, 150, 120, 255),
        "quiltB": (148, 184, 154, 255),
        "quiltC": (86, 122, 94, 255),
        "cuffTop": (252, 244, 228, 255),
        "cuffSide": (224, 210, 188, 255),
        "curtain": (250, 243, 228, 255),
        "curtainFold": (224, 212, 192, 255),
        "paper": (255, 252, 244, 255),
        "lampShade": (118, 154, 108, 255),
        "shelfGlow": (176, 128, 86, 255),
        "sofaTop": (228, 156, 124, 255),
        "sofaL": (198, 128, 98, 255),
        "sofaR": (168, 102, 76, 255),
        "throwTop": (246, 238, 218, 255),
        "throwSide": (214, 202, 180, 255),
    }


def draw_corner_fiddle_tree_2x(img: Image.Image, gx: float, gy: float, night: bool, ol) -> None:
    cx, cy = iso_i(gx, gy, 0.0)
    draw_soft_ao_ellipse(img, cx, cy + 1, 5, 2, (28, 16, 10, 56))
    dr = ImageDraw.Draw(img)
    pot_side = (128, 70, 46, 255) if night else (182, 106, 68, 255)
    pot_rim = (182, 112, 78, 255) if night else (232, 158, 116, 255)
    poly_fill(dr, [(cx - 3, cy - 4), (cx + 3, cy - 4), (cx + 2, cy + 1), (cx - 2, cy + 1)], pot_side, ol)
    dr.rectangle([cx - 4, cy - 5, cx + 4, cy - 4], fill=pot_rim, outline=ol)
    leaf_d = (36, 74, 44, 255) if night else (58, 112, 62, 255)
    leaf_m = (52, 102, 58, 255) if night else (86, 148, 76, 255)
    leaf_l = (76, 132, 74, 255) if night else (126, 184, 98, 255)
    by = cy - 5
    dr.line([(cx, by), (cx, by - 13)], fill=(86, 56, 36, 255), width=1)
    for lx, ly, rx, ry, lc in [
        (cx - 5, by - 9, 3, 2, leaf_d),
        (cx + 5, by - 10, 3, 2, leaf_d),
        (cx - 4, by - 14, 3, 2, leaf_m),
        (cx + 4, by - 14, 3, 2, leaf_m),
        (cx, by - 17, 4, 3, leaf_l),
        (cx, by - 10, 3, 2, leaf_l),
    ]:
        dr.ellipse([lx - rx, ly - ry, lx + rx, ly + ry], fill=lc, outline=ol)


def bake_room_2x(night: bool) -> dict[str, int]:
    tag = "night" if night else "day"
    pal = get_pal(night)
    ol = pal["outline"]
    sizes: dict[str, int] = {}

    # 1. FULL-BLEED 160x120 BASE ROOM
    room = Image.new("RGBA", (W, H), pal["wallR"])
    dr = ImageDraw.Draw(room)

    poly_fill(dr, [iso_i(0, 0, 190), iso_i(0, 11.5, 190), iso_i(0, 11.5, 0), iso_i(0, 0, 0)], pal["wallL"])
    poly_fill(dr, [iso_i(0, 0, 190), iso_i(11.5, 0, 190), iso_i(11.5, 0, 0), iso_i(0, 0, 0)], pal["wallR"])

    # Warm vertical striped cottage wallpaper
    stripe_w = 0.50
    for i in range(24):
        if i % 2 == 1:
            v0, v1 = i * stripe_w, (i + 1) * stripe_w
            poly_fill(dr, [iso_i(0, v0, 190), iso_i(0, v1, 190), iso_i(0, v1, 25), iso_i(0, v0, 25)], pal["wallLStripe"])
            poly_fill(dr, [iso_i(v0, 0, 190), iso_i(v1, 0, 190), iso_i(v1, 0, 25), iso_i(v0, 0, 25)], pal["wallRStripe"])

    # Lower wainscoting with beadboard grooves
    poly_fill(dr, [iso_i(0, 0, 24), iso_i(0, 11.5, 24), iso_i(0, 11.5, 0), iso_i(0, 0, 0)], pal["wainL"])
    poly_fill(dr, [iso_i(0, 0, 24), iso_i(11.5, 0, 24), iso_i(11.5, 0, 0), iso_i(0, 0, 0)], pal["wainR"])
    for step in range(1, 24):
        v = step * 0.48
        dr.line([iso_i(0, v, 23), iso_i(0, v, 2)], fill=pal["wainGroove"], width=1)
        dr.line([iso_i(v, 0, 23), iso_i(v, 0, 2)], fill=pal["wainGroove"], width=1)
    poly_fill(dr, [iso_i(0, 0, 26), iso_i(0, 11.5, 26), iso_i(0, 11.5, 23), iso_i(0, 0, 23)], pal["trim"], ol)
    poly_fill(dr, [iso_i(0, 0, 26), iso_i(11.5, 0, 26), iso_i(11.5, 0, 23), iso_i(0, 0, 23)], pal["woodL"], ol)
    dr.line([iso_i(0, 0, 190), iso_i(0, 0, 0)], fill=ol, width=1)

    # Full-bleed chunky oak floorboards
    plank_cols = [pal["floorA"], pal["floorB"], pal["floorC"]]
    for gy_i in range(16):
        y0, y1 = gy_i * 0.75, (gy_i + 1) * 0.75
        offset = (gy_i % 3) * 0.7
        for seg in range(8):
            x0 = max(0.0, seg * 1.75 - offset)
            x1 = min(12.0, (seg + 1) * 1.75 - offset)
            if x1 <= x0:
                continue
            col = plank_cols[(gy_i + seg) % 3]
            poly_fill(dr, [iso_i(x0, y0, 0), iso_i(x1, y0, 0), iso_i(x1, y1, 0), iso_i(x0, y1, 0)], col, pal["floorSeam"])

    # Baseboard & soft AO
    poly_fill(dr, [iso_i(0, 0, 4), iso_i(0, 11.5, 4), iso_i(0, 11.5, 0), iso_i(0, 0, 0)], pal["woodL"], ol)
    poly_fill(dr, [iso_i(0, 0, 4), iso_i(11.5, 0, 4), iso_i(11.5, 0, 0), iso_i(0, 0, 0)], pal["woodR"], ol)
    draw_soft_ao_quad(room, [iso_i(0, 0, 0), iso_i(0, 11.5, 0), iso_i(0.45, 11.5, 0), iso_i(0.45, 0.45, 0)], (32, 18, 10, 48))
    draw_soft_ao_quad(room, [iso_i(0, 0, 0), iso_i(11.5, 0, 0), iso_i(11.5, 0.45, 0), iso_i(0.45, 0.45, 0)], (32, 18, 10, 52))

    room = apply_pixel_texture(room, seed=111 if not night else 222, strength=3)
    dr = ImageDraw.Draw(room)

    # Living-room woven tasseled rug
    draw_soft_ao_quad(room, [iso_i(2.23, 3.63, 0), iso_i(5.53, 3.63, 0), iso_i(5.53, 6.73, 0), iso_i(2.23, 6.73, 0)], (32, 20, 12, 38))
    dr = ImageDraw.Draw(room)
    tassel_col = (182, 172, 152, 255) if night else (246, 238, 218, 255)
    for k in range(1, 8):
        ty = 3.62 + k * 0.38
        dr.point(iso_i(2.04, ty, 0), fill=tassel_col)
        dr.point(iso_i(5.56, ty, 0), fill=tassel_col)
    poly_fill(dr, [iso_i(2.15, 3.55, 0), iso_i(5.45, 3.55, 0), iso_i(5.45, 6.65, 0), iso_i(2.15, 6.65, 0)], pal["rugOut"], ol)
    poly_fill(dr, [iso_i(2.42, 3.82, 0), iso_i(5.18, 3.82, 0), iso_i(5.18, 6.38, 0), iso_i(2.42, 6.38, 0)], pal["rugIn"], pal["rugTrim"])
    for cx_r, cy_r in [(2.82, 4.22), (4.78, 4.22), (2.82, 5.98), (4.78, 5.98)]:
        dr.point(iso_i(cx_r, cy_r, 0), fill=pal["rugTrim"])

    # Cottage window (transparent cutout!)
    wy0, wy1, wz0, wz1 = 1.15, 4.15, 28.0, 72.0
    poly_fill(dr, [iso_i(0, wy1 + 0.18, wz1 + 3), iso_i(0, wy0 - 0.18, wz1 + 3),
                   iso_i(0, wy0 - 0.18, wz0 - 2), iso_i(0, wy1 + 0.18, wz0 - 2)], pal["woodL"], ol)
    dr.line([iso_i(0.05, wy1 + 0.35, wz1 + 6), iso_i(0.05, wy0 - 0.35, wz1 + 6)], fill=pal["woodR"], width=1)
    glass_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glass_mask).polygon([iso_i(0, wy1, wz1), iso_i(0, wy0, wz1), iso_i(0, wy0, wz0), iso_i(0, wy1, wz0)], fill=255)
    rarr = np.array(room)
    rarr[np.array(glass_mask) > 128, 3] = 0
    room = Image.fromarray(rarr, "RGBA")
    dr = ImageDraw.Draw(room)

    dr.line([iso_i(0, (wy0 + wy1) / 2, wz1), iso_i(0, (wy0 + wy1) / 2, wz0)], fill=pal["woodR"], width=2)
    dr.line([iso_i(0, wy1, (wz0 + wz1) / 2), iso_i(0, wy0, (wz0 + wz1) / 2)], fill=pal["woodR"], width=2)
    poly_fill(dr, [iso_i(0, wy1, wz1), iso_i(0, wy0, wz1), iso_i(0, wy0, wz0), iso_i(0, wy1, wz0)], None, ol)
    draw_iso_box(dr, 0.0, wy0 - 0.22, wz0 - 3, 0.30, wy1 + 0.22, wz0, pal["woodTop"], pal["woodL"], pal["woodR"], ol)

    # Curtain
    poly_fill(dr, [iso_i(0.06, wy0 - 0.12, wz1 + 5), iso_i(0.06, wy0 + 0.62, wz1 + 5),
                   iso_i(0.06, wy0 + 0.34, wz0 + 16), iso_i(0.06, wy0 + 0.54, wz0 - 8),
                   iso_i(0.06, wy0 - 0.12, wz0 - 8)], pal["curtain"], ol)
    dr.line([iso_i(0.07, wy0 - 0.10, wz0 + 16), iso_i(0.07, wy0 + 0.36, wz0 + 16)], fill=pal["quiltA"], width=1)

    # Plant #2: windowsill daisy pot
    draw_iso_box(dr, 0.04, 3.55, wz0, 0.30, 3.88, wz0 + 6, (218, 146, 108, 255), (194, 118, 82, 255), (164, 94, 62, 255), ol)
    dp = iso_i(0.16, 3.72, wz0 + 6)
    dr.line([(dp[0], dp[1]), (dp[0] - 1, dp[1] - 3)], fill=(84, 134, 78, 255), width=1)
    dr.line([(dp[0], dp[1]), (dp[0] + 2, dp[1] - 3)], fill=(84, 134, 78, 255), width=1)
    for fx, fy in [(dp[0] - 1, dp[1] - 4), (dp[0] + 2, dp[1] - 4)]:
        dr.rectangle([fx - 1, fy - 1, fx + 1, fy + 1], fill=(255, 253, 245, 255))
        dr.point((fx, fy), fill=(246, 198, 76, 255))

    # Left-wall art, cat hook, sideboard, radio, globe & magazine basket
    poly_fill(dr, [iso_i(0.03, 5.65, 50), iso_i(0.03, 4.75, 50), iso_i(0.03, 4.75, 34), iso_i(0.03, 5.65, 34)], pal["woodR"], ol)
    poly_fill(dr, [iso_i(0.04, 5.52, 47), iso_i(0.04, 4.88, 47), iso_i(0.04, 4.88, 37), iso_i(0.04, 5.52, 37)],
              (198, 190, 170, 255) if night else (252, 246, 232, 255))
    bp = iso_i(0.05, 5.20, 42)
    dr.rectangle([bp[0] - 1, bp[1] - 1, bp[0] + 1, bp[1] + 1], fill=(82, 130, 84, 255) if not night else (56, 92, 62, 255))
    hp_c = iso_i(0.04, 6.10, 43)
    dr.rectangle([hp_c[0] - 2, hp_c[1] - 2, hp_c[0] + 2, hp_c[1] + 1], fill=(178, 134, 102, 255) if not night else (114, 84, 64, 255), outline=ol)
    dr.rectangle([hp_c[0] - 1, hp_c[1] + 1, hp_c[0] + 1, hp_c[1] + 6], fill=(168, 114, 118, 255) if not night else (112, 74, 80, 255), outline=ol)

    draw_soft_ao_quad(room, [iso_i(0.06, 4.75, 0), iso_i(1.02, 4.75, 0), iso_i(1.02, 6.75, 0), iso_i(0.06, 6.75, 0)], (28, 16, 10, 56))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 0.06, 4.75, 0, 0.88, 6.65, 19, pal["darkWoodTop"], pal["darkWoodL"], pal["darkWoodR"], ol)
    poly_fill(dr, [iso_i(0.89, 4.92, 16), iso_i(0.89, 6.48, 16), iso_i(0.89, 6.48, 4), iso_i(0.89, 4.92, 4)], (48, 30, 20, 255), ol)
    for vi, vc in enumerate([(198, 112, 88, 255), (108, 148, 118, 255), (218, 178, 96, 255), (118, 146, 168, 255), (176, 118, 134, 255)]):
        vy0 = 5.02 + vi * 0.28
        poly_fill(dr, [iso_i(0.89, vy0, 14), iso_i(0.89, vy0 + 0.22, 14), iso_i(0.89, vy0 + 0.22, 5), iso_i(0.89, vy0, 5)], vc)
    # Retro CRT TV with Bunny-Ear Antennas on left console (facing +gx across rug toward armchair!)
    tv_top = (176, 128, 86, 255) if not night else (116, 82, 54, 255)
    tv_l = (146, 100, 66, 255) if not night else (92, 62, 40, 255)
    tv_r = (118, 76, 48, 255) if not night else (72, 48, 30, 255)
    draw_iso_box(dr, 0.14, 4.90, 19, 0.82, 5.94, 35, tv_top, tv_l, tv_r, ol)
    scr_col = (34, 46, 48, 255) if night else (52, 68, 70, 255)
    poly_fill(dr, [iso_i(0.83, 4.98, 33), iso_i(0.83, 5.68, 33), iso_i(0.83, 5.68, 21), iso_i(0.83, 4.98, 21)], scr_col, ol)
    dr.point(iso_i(0.84, 5.14, 30), fill=(96, 118, 118, 255) if not night else (62, 78, 80, 255))
    kp = iso_i(0.83, 5.82, 27)
    dr.point(kp, fill=(218, 186, 124, 255))
    ant_base = iso_i(0.46, 5.42, 35)
    dr.line([ant_base, (ant_base[0] - 4, ant_base[1] - 5)], fill=(182, 190, 194, 255), width=1)
    dr.line([ant_base, (ant_base[0] + 5, ant_base[1] - 6)], fill=(182, 190, 194, 255), width=1)
    gp = iso_i(0.46, 6.32, 19)
    dr.ellipse([gp[0] - 3, gp[1] - 7, gp[0] + 3, gp[1] - 1], fill=(74, 124, 148, 255) if not night else (52, 88, 108, 255), outline=ol)
    dr.point((gp[0] - 1, gp[1] - 4), fill=(104, 158, 96, 255))
    draw_iso_box(dr, 0.14, 6.76, 0, 0.86, 7.45, 10, (196, 154, 106, 255) if not night else (128, 96, 64, 255),
                 (168, 126, 82, 255) if not night else (104, 74, 48, 255),
                 (142, 104, 66, 255) if not night else (84, 58, 38, 255), ol)

    # Plant #1: corner fiddle-leaf tree + wall sconce + cuckoo clock
    draw_corner_fiddle_tree_2x(room, 0.48, 0.50, night, ol)
    dr = ImageDraw.Draw(room)

    sp = iso_i(0.42, 0.04, 60)
    dr.rectangle([sp[0] - 1, sp[1] + 1, sp[0] + 1, sp[1] + 4], fill=pal["woodR"], outline=ol)
    dr.rectangle([sp[0] - 2, sp[1] - 2, sp[0] + 2, sp[1] + 1], fill=(255, 232, 152, 255) if night else (252, 238, 198, 255), outline=ol)

    cp = iso_i(1.08, 0.04, 58)
    dr.line([(cp[0] - 1, cp[1] + 3), (cp[0] - 1, cp[1] + 7)], fill=ol, width=1)
    dr.line([(cp[0] + 1, cp[1] + 3), (cp[0] + 1, cp[1] + 6)], fill=ol, width=1)
    dr.polygon([(cp[0], cp[1] - 6), (cp[0] + 4, cp[1] - 2), (cp[0] + 3, cp[1] + 3),
                (cp[0] - 3, cp[1] + 3), (cp[0] - 4, cp[1] - 2)], fill=pal["darkWoodL"], outline=ol)
    dr.ellipse([cp[0] - 2, cp[1] - 2, cp[0] + 2, cp[1] + 2], fill=(224, 218, 200, 255) if night else (255, 253, 246, 255), outline=ol)

    # Right-wall painting, floating bookshelf, books & Plant #3 (trailing ivy)
    poly_fill(dr, [iso_i(1.95, 0.03, 46), iso_i(2.98, 0.03, 46), iso_i(2.98, 0.03, 30), iso_i(1.95, 0.03, 30)], pal["woodL"], ol)
    poly_fill(dr, [iso_i(2.08, 0.04, 43), iso_i(2.85, 0.04, 43), iso_i(2.85, 0.04, 33), iso_i(2.08, 0.04, 33)],
              (28, 46, 76, 255) if night else (154, 212, 240, 255))
    poly_fill(dr, [iso_i(2.08, 0.04, 37), iso_i(2.85, 0.04, 37), iso_i(2.85, 0.04, 33), iso_i(2.08, 0.04, 33)],
              (36, 62, 54, 255) if night else (126, 170, 120, 255))

    draw_iso_box(dr, 1.55, 0.0, 54, 4.95, 0.46, 57, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    for bx0, bx1, bh, ct, cs in [
        (1.75, 2.04, 10, (112, 148, 118, 255), (82, 114, 88, 255)),
        (2.06, 2.34, 8, (226, 156, 128, 255), (182, 116, 90, 255)),
        (2.36, 2.66, 11, (216, 182, 108, 255), (174, 142, 74, 255)),
        (2.74, 3.04, 9, (126, 158, 150, 255), (90, 118, 112, 255)),
        (3.12, 3.42, 10, (186, 108, 88, 255), (144, 76, 60, 255)),
    ]:
        draw_iso_box(dr, bx0, 0.06, 57, bx1, 0.38, 57 + bh, ct, cs, cs, ol)
    draw_iso_box(dr, 4.15, 0.06, 57, 4.70, 0.40, 64, (216, 144, 104, 255), (186, 112, 76, 255), (154, 88, 56, 255), ol)
    for idx, (ix, iz) in enumerate([(4.3, 66), (4.6, 65), (4.8, 60), (4.7, 54), (4.9, 48), (4.75, 42), (4.55, 49)]):
        ip = iso_i(ix, 0.25, iz)
        lc = (44, 78, 58, 255) if night else ((90, 142, 84, 255) if idx % 2 == 0 else (130, 182, 106, 255))
        dr.rectangle([ip[0] - 1, ip[1] - 1, ip[0] + 1, ip[1] + 1], fill=lc, outline=ol)

    # Bedside nightstand + alarm clock
    draw_iso_box(dr, 2.78, 0.18, 0, 3.30, 0.96, 16, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    ac = iso_i(2.98, 0.56, 20)
    dr.ellipse([ac[0] - 2, ac[1] - 2, ac[0] + 2, ac[1] + 2], fill=(116, 166, 134, 255) if not night else (82, 122, 98, 255), outline=ol)
    dr.point((ac[0], ac[1]), fill=(252, 248, 232, 255))

    # Study Chair
    draw_soft_ao_quad(room, [iso_i(0.55, 2.25, 0), iso_i(1.48, 2.25, 0), iso_i(1.48, 3.22, 0), iso_i(0.55, 3.22, 0)], (32, 20, 12, 48))
    dr = ImageDraw.Draw(room)
    for lx0, ly0 in [(0.62, 2.30), (0.62, 3.00), (1.26, 2.30), (1.26, 3.00)]:
        draw_iso_box(dr, lx0, ly0, 0, lx0 + 0.14, ly0 + 0.14, 10, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 0.58, 2.28, 10, 0.74, 3.16, 27, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 0.60, 2.26, 10, 1.42, 3.18, 13, pal["chairPad"], pal["woodL"], pal["woodR"], ol)

    # Bed frame + mattress + plush white pillow
    draw_soft_ao_quad(room, [iso_i(3.38, 2.22, 0), iso_i(6.12, 2.22, 0), iso_i(6.12, 2.55, 0), iso_i(3.38, 2.55, 0)], (30, 18, 10, 56))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 3.35, 0.28, 0, 3.58, 2.22, 28, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 3.58, 2.02, 0, 3.76, 2.20, 5, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 5.82, 2.02, 0, 6.00, 2.20, 5, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 3.55, 0.30, 4, 6.02, 2.20, 11, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 3.58, 0.36, 11, 5.98, 2.14, 16, pal["pillowTop"], pal["pillowSide"], pal["pillowSide"], ol)
    draw_iso_box(dr, 3.64, 0.50, 16, 4.42, 2.00, 21, pal["pillowHi"], pal["pillowSide"], pal["pillowSide"], ol)

    # Tall backlit right-wall bookcase
    draw_soft_ao_quad(room, [iso_i(6.22, 1.05, 0), iso_i(7.95, 1.05, 0), iso_i(7.95, 1.42, 0), iso_i(6.22, 1.42, 0)], (26, 15, 9, 54))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 6.28, 0.14, 0, 7.90, 1.05, 48, pal["darkWoodTop"], pal["darkWoodL"], pal["darkWoodR"], ol)
    for s_idx, (sz0, sz1) in enumerate([(4, 16), (18, 30), (32, 44)]):
        poly_fill(dr, [iso_i(6.38, 1.06, sz1), iso_i(7.80, 1.06, sz1), iso_i(7.80, 1.06, sz0), iso_i(6.38, 1.06, sz0)],
                  pal["shelfGlow"] if night else (112, 74, 48, 255), ol)
        if night:
            dr.line([iso_i(6.42, 1.07, sz1 - 2), iso_i(7.76, 1.07, sz1 - 2)], fill=(255, 232, 152, 255), width=1)
        for bi, bc in enumerate([(186, 108, 86, 255), (104, 146, 114, 255), (218, 174, 92, 255), (126, 154, 168, 255)]):
            bx0 = 6.46 + bi * 0.30
            poly_fill(dr, [iso_i(bx0, 1.07, sz0 + 8), iso_i(bx0 + 0.22, 1.07, sz0 + 8),
                           iso_i(bx0 + 0.22, 1.07, sz0 + 2), iso_i(bx0, 1.07, sz0 + 2)], bc)
    draw_iso_box(dr, 6.48, 0.28, 48, 7.04, 0.86, 55, (206, 168, 122, 255) if not night else (142, 112, 78, 255),
                 (178, 138, 94, 255) if not night else (114, 86, 58, 255),
                 (150, 114, 76, 255) if not night else (94, 68, 46, 255), ol)

    # Bedside slippers & cat dining mat + bowls
    sl_col = (204, 194, 176, 255) if night else (248, 240, 224, 255)
    for sx_s in (4.18, 4.46):
        sp_f = iso_i(sx_s, 2.52, 0)
        dr.rectangle([sp_f[0] - 2, sp_f[1] - 1, sp_f[0] + 1, sp_f[1] + 1], fill=sl_col, outline=ol)
    poly_fill(dr, [iso_i(5.15, 2.50, 0), iso_i(5.95, 2.50, 0), iso_i(5.95, 3.06, 0), iso_i(5.15, 3.06, 0)],
              (196, 166, 132, 255) if not night else (128, 102, 78, 255), ol)
    fb = iso_i(5.42, 2.76, 1)
    dr.rectangle([fb[0] - 2, fb[1] - 1, fb[0] + 1, fb[1] + 1], fill=(224, 146, 108, 255) if not night else (156, 98, 72, 255), outline=ol)
    wb = iso_i(5.74, 2.82, 1)
    dr.rectangle([wb[0] - 2, wb[1] - 1, wb[0] + 1, wb[1] + 1], fill=(138, 196, 226, 255) if not night else (78, 126, 152, 255), outline=ol)

    # Reading armchair seat base (faces -gx UP-LEFT straight at the left-wall CRT TV!)
    draw_soft_ao_quad(room, [iso_i(5.72, 4.82, 0), iso_i(6.95, 4.82, 0), iso_i(6.95, 6.08, 0), iso_i(5.72, 6.08, 0)], (28, 16, 10, 56))
    dr = ImageDraw.Draw(room)
    for lx0, ly0 in [(5.80, 4.88), (6.66, 4.88), (5.80, 5.78), (6.66, 5.78)]:
        draw_iso_box(dr, lx0, ly0, 0, lx0 + 0.14, ly0 + 0.14, 7, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 5.78, 4.84, 7, 6.82, 4.98, 18, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 5.78, 4.96, 6, 6.66, 5.84, 10, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 5.82, 4.98, 10, 6.64, 5.82, 15, pal["sofaTop"], pal["sofaL"], pal["sofaR"], ol)

    p_room = OUT / f"iso2x_room_{tag}.png"
    room.save(p_room, optimize=True)
    sizes[f"iso2x_room_{tag}"] = p_room.stat().st_size

    # 2. 160x120 FOREGROUND STUDY DESK
    desk = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ddr = ImageDraw.Draw(desk)
    draw_soft_ao_quad(desk, [iso_i(1.70, 1.70, 0), iso_i(2.96, 1.70, 0), iso_i(2.96, 4.20, 0), iso_i(1.70, 4.20, 0)], (30, 18, 10, 44))
    ddr = ImageDraw.Draw(desk)
    for lx0, ly0 in [(1.72, 1.66), (2.68, 1.66), (1.72, 3.92), (2.68, 3.92)]:
        draw_iso_box(ddr, lx0, ly0, 0, lx0 + 0.16, ly0 + 0.16, 20, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(ddr, 1.76, 3.24, 8, 2.78, 4.02, 20, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(ddr, 1.64, 1.58, 20, 2.88, 4.12, 23, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])
    poly_fill(ddr, [iso_i(1.90, 2.30, 23.5), iso_i(2.62, 2.30, 23.5), iso_i(2.62, 3.32, 23.5), iso_i(1.90, 3.32, 23.5)], pal["paper"], ol)
    ddr.line([iso_i(2.26, 2.32, 23.5), iso_i(2.26, 3.30, 23.5)], fill=(184, 168, 144, 255), width=1)
    # Matcha mug
    mp = iso_i(2.34, 3.74, 24)
    ddr.rectangle([mp[0] - 2, mp[1] - 4, mp[0] + 2, mp[1]], fill=(138, 174, 140, 255) if not night else (86, 114, 92, 255), outline=ol)
    ddr.line([(mp[0] - 1, mp[1] - 4), (mp[0] + 1, mp[1] - 4)], fill=(248, 242, 228, 255))
    # Olive lamp
    draw_iso_box(ddr, 1.94, 1.72, 23, 2.38, 2.12, 25, (96, 128, 92, 255), (72, 98, 70, 255), (58, 80, 56, 255), ol)
    lb = iso_i(2.16, 1.92, 25)
    lk = iso_i(1.96, 1.74, 35)
    lh = iso_i(2.24, 2.16, 40)
    ddr.line([lb, lk, lh], fill=(66, 86, 62, 255), width=1)
    ddr.pieslice([lh[0] - 3, lh[1] - 2, lh[0] + 5, lh[1] + 5], 185, 365, fill=pal["lampShade"], outline=ol)
    if night:
        ddr.rectangle([lh[0] - 1, lh[1] + 1, lh[0] + 3, lh[1] + 3], fill=(255, 244, 180, 255))

    p_desk = OUT / f"iso2x_desk_{tag}.png"
    desk.save(p_desk, optimize=True)
    sizes[f"iso2x_desk_{tag}"] = p_desk.stat().st_size

    # 3. 160x120 3D SAGE GINGHAM QUILT
    quilt = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    qdr = ImageDraw.Draw(quilt)
    draw_iso_box(qdr, 4.34, 0.34, 15, 4.68, 2.22, 19, pal["cuffTop"], pal["cuffSide"], pal["cuffSide"], ol)
    qx0, qx1, qy0, qy1, qzT, qzB = 4.68, 6.02, 0.34, 2.22, 19.0, 8.0
    for ix in range(4):
        for iy in range(4):
            ax = qx0 + (qx1 - qx0) * (ix / 4)
            bx = qx0 + (qx1 - qx0) * ((ix + 1) / 4)
            ay = qy0 + (qy1 - qy0) * (iy / 4)
            by = qy0 + (qy1 - qy0) * ((iy + 1) / 4)
            col = pal["quiltA"] if (ix + iy) % 2 == 0 else (pal["quiltB"] if ix % 2 == 0 else pal["quiltC"])
            poly_fill(qdr, [iso_i(ax, ay, qzT), iso_i(bx, ay, qzT), iso_i(bx, by, qzT), iso_i(ax, by, qzT)], col)
    poly_fill(qdr, [iso_i(qx0, qy1, qzT), iso_i(qx1, qy1, qzT), iso_i(qx1, qy1, qzB), iso_i(qx0, qy1, qzB)], pal["quiltC"], ol)
    poly_fill(qdr, [iso_i(qx1, qy0, qzT), iso_i(qx1, qy1, qzT), iso_i(qx1, qy1, qzB), iso_i(qx1, qy0, qzB)], pal["quiltA"], ol)
    poly_fill(qdr, [iso_i(qx0, qy0, qzT), iso_i(qx1, qy0, qzT), iso_i(qx1, qy1, qzT), iso_i(qx0, qy1, qzT)], None, ol)
    draw_iso_box(qdr, 5.98, 0.30, 0, 6.14, 2.20, 16, pal["woodTop"], pal["woodL"], pal["woodR"], ol)

    p_quilt = OUT / f"iso2x_quilt_{tag}.png"
    quilt.save(p_quilt, optimize=True)
    sizes[f"iso2x_quilt_{tag}"] = p_quilt.stat().st_size

    # 4. 160x120 FOREGROUND FURNITURE LAYER (Cat Tree, Armchair Front Enclosure, Tea Side-Table, Book Bench)
    fg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fdr = ImageDraw.Draw(fg)
    # Cat Tree
    draw_soft_ao_quad(fg, [iso_i(6.55, 2.95, 0), iso_i(7.30, 2.95, 0), iso_i(7.30, 3.70, 0), iso_i(6.55, 3.70, 0)], (28, 16, 10, 50))
    fdr = ImageDraw.Draw(fg)
    draw_iso_box(fdr, 6.60, 3.00, 0, 7.22, 3.60, 4, pal["pillowSide"], pal["woodL"], pal["woodR"], ol)
    p_bot = iso_i(6.91, 3.30, 4)
    p_top = iso_i(6.91, 3.30, 25)
    fdr.rectangle([p_bot[0] - 2, p_top[1], p_bot[0] + 2, p_bot[1]],
                  fill=(218, 188, 142, 255) if not night else (148, 122, 88, 255), outline=ol)
    draw_iso_box(fdr, 6.58, 2.98, 24, 7.24, 3.62, 28, pal["chairPad"], pal["pillowSide"], pal["pillowSide"], ol)
    pm0 = iso_i(6.62, 3.58, 24)
    fdr.line([pm0, (pm0[0], pm0[1] + 4)], fill=(238, 228, 210, 255), width=1)
    fdr.rectangle([pm0[0] - 1, pm0[1] + 3, pm0[0] + 1, pm0[1] + 5], fill=(232, 126, 106, 255), outline=ol)

    # Armchair Front Enclosure (sleek low backrest + near armrest facing -gx straight at CRT TV!)
    draw_iso_box(fdr, 6.60, 4.88, 10, 6.84, 5.92, 23, pal["sofaTop"], pal["sofaL"], pal["sofaR"], ol)
    draw_iso_box(fdr, 5.78, 5.82, 7, 6.82, 5.96, 18, pal["woodTop"], pal["woodL"], pal["woodR"], ol)

    # Round Tea Side-Table
    tc = iso_i(6.92, 4.18, 0)
    draw_soft_ao_ellipse(fg, tc[0], tc[1] + 1, 6, 3, (28, 16, 10, 50))
    fdr = ImageDraw.Draw(fg)
    for dx_l in (-3, 0, 3):
        fdr.line([(tc[0] + dx_l, tc[1] - 6), (tc[0] + dx_l, tc[1])], fill=ol, width=1)
    fdr.ellipse([tc[0] - 6, tc[1] - 9, tc[0] + 6, tc[1] - 4], fill=pal["woodTop"], outline=ol)
    fdr.ellipse([tc[0] - 3, tc[1] - 11, tc[0] + 1, tc[1] - 7], fill=(118, 158, 128, 255) if not night else (82, 112, 92, 255), outline=ol)
    fdr.rectangle([tc[0] + 2, tc[1] - 9, tc[0] + 4, tc[1] - 7], fill=pal["throwTop"], outline=ol)

    # Low Walnut Floor Book-Bench
    draw_soft_ao_quad(fg, [iso_i(2.32, 6.95, 0), iso_i(3.82, 6.95, 0), iso_i(3.82, 7.70, 0), iso_i(2.32, 7.70, 0)], (28, 16, 10, 48))
    fdr = ImageDraw.Draw(fg)
    for lx0, ly0 in [(2.40, 7.00), (3.58, 7.00), (2.40, 7.46), (3.58, 7.46)]:
        draw_iso_box(fdr, lx0, ly0, 0, lx0 + 0.12, ly0 + 0.12, 6, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(fdr, 2.35, 6.96, 6, 3.74, 7.60, 9, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(fdr, 2.50, 7.06, 9, 2.98, 7.50, 14, (224, 152, 124, 255), (186, 114, 88, 255), (154, 90, 68, 255), ol)
    draw_iso_box(fdr, 3.12, 7.06, 9, 3.62, 7.52, 13, pal["chairPad"], pal["quiltC"], pal["quiltC"], ol)

    p_fg = OUT / f"iso2x_fg_{tag}.png"
    fg.save(p_fg, optimize=True)
    sizes[f"iso2x_fg_{tag}"] = p_fg.stat().st_size

    return sizes


def crisp_downsample_sprite_2x(src_path: Path, dst_path: Path) -> int:
    """Smart 2x pixel-art downscaler that preserves crisp dark outlines, eyes, blush & 2 green bowtie leaves!

    Instead of naive nearest-neighbor (which randomly drops 1px features) or bilinear (which turns mushy),
    each 2x2 block elects the most visually decisive pixel:
    - If transparent majority (alpha < 120 in >=3 of 4 pixels) -> transparent
    - Else prioritize strong dark ink pixels (eyes/nose/outline) or vivid green bowtie / blush / golden sparkle
      so every facial expression & 2-leaf bowtie stays sharp and recognizable at 160x120!
    """
    im = Image.open(src_path).convert("RGBA")
    arr = np.array(im, dtype=np.uint8)
    h, w, _ = arr.shape
    nh, nw = h // 2, w // 2
    out = np.zeros((nh, nw, 4), dtype=np.uint8)

    for y in range(nh):
        for x in range(nw):
            blk = arr[y * 2 : y * 2 + 2, x * 2 : x * 2 + 2].reshape(4, 4)
            opaque = blk[blk[:, 3] > 140]
            if len(opaque) < 2:
                continue
            # Check for eye sparkle (bright gold), green bowtie leaf, coral blush, or dark ink features
            r = opaque[:, 0].astype(np.int16)
            g = opaque[:, 1].astype(np.int16)
            b = opaque[:, 2].astype(np.int16)
            lum = (r * 3 + g * 6 + b) // 10

            # 1. Vivid green leaf bowtie pixels (require >=2 green pixels OR strong leaf center so 2 leaves stay crisp & separate!)
            green_mask = (g - r > 14) & (g - b > 14)
            if np.sum(green_mask) >= 2:
                out[y, x] = opaque[np.argmax(green_mask)]
                out[y, x, 3] = 255
                continue
            # 2. Bright golden eye sparkle (listen state!)
            gold_mask = (r > 235) & (g > 200) & (b < 150)
            if np.any(gold_mask):
                out[y, x] = opaque[np.argmax(gold_mask)]
                out[y, x, 3] = 255
                continue
            # 3. Dark ink / eyes / nose (keep outlines & eyes super crisp, pick darkest if >=2 dark OR very dark)
            dark_idx = np.argmin(lum)
            if lum[dark_idx] < 95 and (np.sum(lum < 125) >= 2 or lum[dark_idx] < 70):
                out[y, x] = opaque[dark_idx]
                out[y, x, 3] = 255
                continue
            # 4. Warm coral blush / orange tabby fur accent (high saturation)
            sat = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
            max_sat = np.argmax(sat)
            if sat[max_sat] > 55 and np.sum(sat > 40) >= 2:
                out[y, x] = opaque[max_sat]
                out[y, x, 3] = 255
                continue
            # 5. Otherwise pick clean representative fur/body median pixel (sharp, no alpha halo)
            med = np.median(opaque[:, :3], axis=0).astype(np.uint8)
            out[y, x, :3] = med
            out[y, x, 3] = 255

    res = Image.fromarray(out, "RGBA")
    res.save(dst_path, optimize=True)
    return dst_path.stat().st_size


def main() -> None:
    sizes: dict[str, int] = {}
    sizes.update(bake_room_2x(night=False))
    sizes.update(bake_room_2x(night=True))

    sprite_names = [
        "mango_walk_0", "mango_walk_1", "mango_walk_2", "mango_walk_3",
        "mango_sit_study_0", "mango_sit_study_1",
        "mango_sit_smile", "mango_sit_tv",
        "mango_sit_idle", "mango_sit_talk", "mango_sit_listen", "mango_sit_happy",
        "mango_bed_idle", "mango_bed_listen", "mango_bed_talk", "mango_bed_happy",
        "mango_talk_open", "mango_happy", "mango_listen", "mango_sleep_bed",
        "cat_walk_0", "cat_walk_1", "cat_walk_2", "cat_walk_3", "cat_nap", "cat_alert",
    ]
    for name in sprite_names:
        sz = crisp_downsample_sprite_2x(OUT / f"{name}.png", OUT / f"px2_{name}.png")
        sizes[f"px2_{name}"] = sz

    total = sum(sizes.values())
    room_kb = sum(v for k, v in sizes.items() if k.startswith("iso2x_")) / 1024
    spr_kb = sum(v for k, v in sizes.items() if k.startswith("px2_")) / 1024
    print(f"160x120 (2x) Room Layers: {room_kb:.1f} KB | Sprites: {spr_kb:.1f} KB | GRAND TOTAL: {total / 1024:.1f} KB")


if __name__ == "__main__":
    main()
