"""Bake a realistic, warmly lived-in full-bleed 320x240 isometric pixel apartment + unified Mango sprites.

Rational Interior Floor Plan (ZERO scattered floor plants or random clutter!):
- Only 3 purposeful, realistic plants in the entire room:
  1. Tall corner fiddle-leaf tree tucked cleanly in the back corner (gx=0.48, gy=0.50).
  2. Small potted daisies sitting on the sunny windowsill (gx=0.16, gy=3.72).
  3. Trailing pothos ivy cascading from the high wall bookshelf (gx=4.42, gy=0.22).
- 4 Cohesive Functional Zones anchored cleanly to walls & the living-room rug:
  1. Study & Window Wall (back-left): cottage window + desk + chair + lamp + open sketchbook + mug.
  2. Music & Storage Wall (front-left, flush to gx=0 wall): walnut sideboard w/ vinyls, retro radio,
     mini globe, framed art, cat-ear scarf hook & woven magazine crate.
  3. Sleeping & Storage Wall (right wall, flush to gy=0 wall): bedside nightstand w/ alarm clock,
     cozy bed w/ white pillow & 3D gingham quilt, bedside slippers, tall backlit 3-shelf oak bookcase.
  4. Living Lounge & Cat Corner (center-front): generous living-room tasseled rug, cohesive Cat Corner
     (twin bowls + sisal scratching tree) by the bed foot, plus a cozy mid-century wooden-frame reading
     armchair facing inward toward the rug with a small round tea side-table!
"""

from __future__ import annotations

from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "assets"
OUT.mkdir(parents=True, exist_ok=True)

W, H = 320, 240
OX, OY = 160.0, 76.0
SX, SY = 24.0, 12.0


def iso(gx: float, gy: float, gz: float = 0.0) -> tuple[float, float]:
    return (OX + (gx - gy) * SX, OY + (gx + gy) * SY - gz)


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


def apply_pixel_texture(img: Image.Image, seed: int, strength: int = 4) -> Image.Image:
    """Add subtle warm hand-crafted paper/wood pixel grain."""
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


def draw_corner_fiddle_tree(img: Image.Image, gx: float, gy: float, night: bool, ol) -> None:
    """The ONE floor houseplant in the apartment — tucked neatly into the back corner."""
    cx, cy = iso_i(gx, gy, 0.0)
    draw_soft_ao_ellipse(img, cx, cy + 2, 9, 4, (28, 16, 10, 56))
    dr = ImageDraw.Draw(img)

    pot_side = (128, 70, 46, 255) if night else (182, 106, 68, 255)
    pot_rim = (182, 112, 78, 255) if night else (232, 158, 116, 255)
    poly_fill(dr, [(cx - 6, cy - 8), (cx + 6, cy - 8), (cx + 4, cy + 1), (cx - 4, cy + 1)], pot_side, ol)
    dr.rectangle([cx - 7, cy - 10, cx + 7, cy - 8], fill=pot_rim, outline=ol)
    dr.line([(cx - 5, cy - 9), (cx + 5, cy - 9)], fill=(64, 42, 28, 255), width=1)

    leaf_d = (36, 74, 44, 255) if night else (58, 112, 62, 255)
    leaf_m = (52, 102, 58, 255) if night else (86, 148, 76, 255)
    leaf_l = (76, 132, 74, 255) if night else (126, 184, 98, 255)
    stem = (42, 76, 44, 255) if night else (68, 116, 62, 255)

    base_y = cy - 10
    dr.line([(cx, base_y), (cx - 1, base_y - 26)], fill=(86, 56, 36, 255), width=2)
    dr.line([(cx, base_y - 10), (cx - 9, base_y - 18)], fill=stem, width=1)
    dr.line([(cx, base_y - 13), (cx + 10, base_y - 20)], fill=stem, width=1)
    dr.line([(cx - 1, base_y - 20), (cx - 8, base_y - 29)], fill=stem, width=1)
    dr.line([(cx - 1, base_y - 21), (cx + 8, base_y - 30)], fill=stem, width=1)
    leaves = [
        (cx - 10, base_y - 19, 6, 4, leaf_d),
        (cx + 10, base_y - 20, 6, 4, leaf_d),
        (cx - 8, base_y - 28, 6, 4, leaf_m),
        (cx + 8, base_y - 29, 6, 4, leaf_m),
        (cx, base_y - 34, 7, 5, leaf_l),
        (cx - 5, base_y - 23, 5, 4, leaf_l),
        (cx + 5, base_y - 24, 5, 4, leaf_l),
        (cx, base_y - 15, 6, 4, leaf_m),
    ]
    for lx, ly, rx, ry, lc in leaves:
        dr.ellipse([lx - rx, ly - ry, lx + rx, ly + ry], fill=lc, outline=ol)
        dr.line([(lx - rx + 2, ly), (lx + rx - 2, ly)], fill=leaf_l if lc == leaf_m else leaf_m, width=1)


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
            "wainHi": (90, 94, 82, 255),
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
            "shelfGlow": (182, 136, 72, 255),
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
        "wainHi": (236, 228, 208, 255),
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


def bake_room_variant(night: bool) -> dict[str, int]:
    tag = "night" if night else "day"
    pal = get_pal(night)
    ol = pal["outline"]
    sizes: dict[str, int] = {}

    # =========================================================================
    # 1. FULL-BLEED BASE ROOM (Striped Wallpaper, Wood Floor, Wall-Anchored Furniture)
    # =========================================================================
    room = Image.new("RGBA", (W, H), pal["wallR"])
    dr = ImageDraw.Draw(room)

    # Back Walls extending past ALL screen edges
    poly_fill(dr, [iso_i(0, 0, 190), iso_i(0, 11.5, 190), iso_i(0, 11.5, 0), iso_i(0, 0, 0)], pal["wallL"])
    poly_fill(dr, [iso_i(0, 0, 190), iso_i(11.5, 0, 190), iso_i(11.5, 0, 0), iso_i(0, 0, 0)], pal["wallR"])

    # Warm Vertical-Striped Cottage Wallpaper
    stripe_w = 0.42
    for i in range(28):
        if i % 2 == 1:
            v0, v1 = i * stripe_w, (i + 1) * stripe_w
            poly_fill(dr, [iso_i(0, v0, 190), iso_i(0, v1, 190), iso_i(0, v1, 25), iso_i(0, v0, 25)], pal["wallLStripe"])
            poly_fill(dr, [iso_i(v0, 0, 190), iso_i(v1, 0, 190), iso_i(v1, 0, 25), iso_i(v0, 0, 25)], pal["wallRStripe"])

    # Lower Wainscoting Panel Band (gz = 0..24) with Beadboard Grooves & Chair Rail
    poly_fill(dr, [iso_i(0, 0, 24), iso_i(0, 11.5, 24), iso_i(0, 11.5, 0), iso_i(0, 0, 0)], pal["wainL"])
    poly_fill(dr, [iso_i(0, 0, 24), iso_i(11.5, 0, 24), iso_i(11.5, 0, 0), iso_i(0, 0, 0)], pal["wainR"])
    for step in range(1, 32):
        v = step * 0.35
        dr.line([iso_i(0, v, 23), iso_i(0, v, 1)], fill=pal["wainGroove"], width=1)
        dr.line([iso_i(0, v + 0.04, 23), iso_i(0, v + 0.04, 1)], fill=pal["wainHi"], width=1)
        dr.line([iso_i(v, 0, 23), iso_i(v, 0, 1)], fill=pal["wainGroove"], width=1)
        dr.line([iso_i(v + 0.04, 0, 23), iso_i(v + 0.04, 0, 1)], fill=pal["wainHi"], width=1)
    poly_fill(dr, [iso_i(0, 0, 26), iso_i(0, 11.5, 26), iso_i(0, 11.5, 23), iso_i(0, 0, 23)], pal["trim"], ol)
    poly_fill(dr, [iso_i(0, 0, 26), iso_i(11.5, 0, 26), iso_i(11.5, 0, 23), iso_i(0, 0, 23)], pal["woodL"], ol)
    dr.line([iso_i(0, 0, 190), iso_i(0, 0, 0)], fill=ol, width=1)

    # Full-Bleed Staggered Honey-Oak Wood Plank Floor (11.5 x 11.5)
    plank_cols = [pal["floorA"], pal["floorB"], pal["floorC"]]
    for gy_i in range(24):
        y0, y1 = gy_i * 0.5, (gy_i + 1) * 0.5
        offset = (gy_i % 3) * 0.65
        for seg in range(10):
            x0 = max(0.0, seg * 1.4 - offset)
            x1 = min(12.0, (seg + 1) * 1.4 - offset)
            if x1 <= x0:
                continue
            col = plank_cols[(gy_i + seg) % 3]
            poly_fill(dr, [iso_i(x0, y0, 0), iso_i(x1, y0, 0), iso_i(x1, y1, 0), iso_i(x0, y1, 0)], col, pal["floorSeam"])

    # Baseboard wooden molding + subtle wall-floor AO shadow
    poly_fill(dr, [iso_i(0, 0, 4), iso_i(0, 11.5, 4), iso_i(0, 11.5, 0), iso_i(0, 0, 0)], pal["woodL"], ol)
    poly_fill(dr, [iso_i(0, 0, 4), iso_i(11.5, 0, 4), iso_i(11.5, 0, 0), iso_i(0, 0, 0)], pal["woodR"], ol)
    draw_soft_ao_quad(room, [iso_i(0, 0, 0), iso_i(0, 11.5, 0), iso_i(0.45, 11.5, 0), iso_i(0.45, 0.45, 0)], (32, 18, 10, 48))
    draw_soft_ao_quad(room, [iso_i(0, 0, 0), iso_i(11.5, 0, 0), iso_i(11.5, 0.45, 0), iso_i(0.45, 0.45, 0)], (32, 18, 10, 52))

    room = apply_pixel_texture(room, seed=101 if not night else 202, strength=4)
    dr = ImageDraw.Draw(room)

    # --- GENEROUS REAL-SIZED LIVING ROOM WOVEN RUG (gx=2.15..5.45, gy=3.55..6.65) ---
    # Anchors the entire center-front of the apartment naturally without needing floor-clutter filler!
    draw_soft_ao_quad(room, [iso_i(2.23, 3.63, 0), iso_i(5.53, 3.63, 0), iso_i(5.53, 6.73, 0), iso_i(2.23, 6.73, 0)], (32, 20, 12, 40))
    dr = ImageDraw.Draw(room)
    tassel_col = (182, 172, 152, 255) if night else (246, 238, 218, 255)
    for k in range(1, 11):
        ty = 3.62 + k * 0.27
        dr.line([iso_i(2.15, ty, 0), iso_i(1.98, ty, 0)], fill=tassel_col, width=1)
        dr.line([iso_i(5.45, ty, 0), iso_i(5.62, ty, 0)], fill=tassel_col, width=1)
    poly_fill(dr, [iso_i(2.15, 3.55, 0), iso_i(5.45, 3.55, 0), iso_i(5.45, 6.65, 0), iso_i(2.15, 6.65, 0)], pal["rugOut"], ol)
    poly_fill(dr, [iso_i(2.40, 3.80, 0), iso_i(5.20, 3.80, 0), iso_i(5.20, 6.40, 0), iso_i(2.40, 6.40, 0)], pal["rugIn"], pal["rugTrim"])
    poly_fill(dr, [iso_i(2.58, 3.98, 0), iso_i(5.02, 3.98, 0), iso_i(5.02, 6.22, 0), iso_i(2.58, 6.22, 0)], None, pal["rugTrim"])
    for cx_r, cy_r in [(2.82, 4.22), (4.78, 4.22), (2.82, 5.98), (4.78, 5.98)]:
        rp = iso_i(cx_r, cy_r, 0)
        dr.rectangle([rp[0] - 1, rp[1] - 1, rp[0] + 1, rp[1] + 1], fill=pal["rugTrim"])

    # --- LEFT WALL BIG ISOMETRIC COTTAGE WINDOW (gx=0, gy=1.15..4.15, gz=28..72) ---
    wy0, wy1, wz0, wz1 = 1.15, 4.15, 28.0, 72.0
    poly_fill(dr, [iso_i(0, wy1 + 0.18, wz1 + 3), iso_i(0, wy0 - 0.18, wz1 + 3),
                   iso_i(0, wy0 - 0.18, wz0 - 2), iso_i(0, wy1 + 0.18, wz0 - 2)], pal["woodL"], ol)
    dr.line([iso_i(0.05, wy1 + 0.35, wz1 + 6), iso_i(0.05, wy0 - 0.35, wz1 + 6)], fill=pal["woodR"], width=2)
    glass_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glass_mask).polygon([iso_i(0, wy1, wz1), iso_i(0, wy0, wz1), iso_i(0, wy0, wz0), iso_i(0, wy1, wz0)], fill=255)
    rarr = np.array(room)
    rarr[np.array(glass_mask) > 128, 3] = 0
    room = Image.fromarray(rarr, "RGBA")
    dr = ImageDraw.Draw(room)

    dr.line([iso_i(0, (wy0 + wy1) / 2, wz1), iso_i(0, (wy0 + wy1) / 2, wz0)], fill=pal["woodR"], width=3)
    dr.line([iso_i(0, (wy0 + wy1) / 2, wz1), iso_i(0, (wy0 + wy1) / 2, wz0)], fill=pal["woodTop"], width=1)
    dr.line([iso_i(0, wy1, (wz0 + wz1) / 2), iso_i(0, wy0, (wz0 + wz1) / 2)], fill=pal["woodR"], width=3)
    dr.line([iso_i(0, wy1, (wz0 + wz1) / 2), iso_i(0, wy0, (wz0 + wz1) / 2)], fill=pal["woodTop"], width=1)
    poly_fill(dr, [iso_i(0, wy1, wz1), iso_i(0, wy0, wz1), iso_i(0, wy0, wz0), iso_i(0, wy1, wz0)], None, ol)

    draw_iso_box(dr, 0.0, wy0 - 0.22, wz0 - 3, 0.30, wy1 + 0.22, wz0, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])

    # Soft pleated linen curtain + sage tieback
    poly_fill(dr, [iso_i(0.06, wy0 - 0.12, wz1 + 5), iso_i(0.06, wy0 + 0.62, wz1 + 5),
                   iso_i(0.06, wy0 + 0.34, wz0 + 16), iso_i(0.06, wy0 + 0.54, wz0 - 8),
                   iso_i(0.06, wy0 - 0.12, wz0 - 8)], pal["curtain"], ol)
    dr.line([iso_i(0.06, wy0 + 0.15, wz1 + 4), iso_i(0.06, wy0 + 0.15, wz0 - 7)], fill=pal["curtainFold"], width=1)
    dr.line([iso_i(0.06, wy0 + 0.36, wz1 + 4), iso_i(0.06, wy0 + 0.24, wz0 + 16)], fill=pal["curtainFold"], width=1)
    dr.line([iso_i(0.07, wy0 - 0.10, wz0 + 16), iso_i(0.07, wy0 + 0.36, wz0 + 16)], fill=pal["quiltA"], width=2)

    # Plant #2 (realistic sunny spot!): Potted white daisies on windowsill
    draw_iso_box(dr, 0.04, 3.55, wz0, 0.28, 3.88, wz0 + 6, (218, 146, 108, 255), (194, 118, 82, 255), (164, 94, 62, 255), ol)
    dp = iso_i(0.16, 3.72, wz0 + 6)
    dr.line([(dp[0], dp[1]), (dp[0] - 2, dp[1] - 7)], fill=(84, 134, 78, 255), width=1)
    dr.line([(dp[0], dp[1]), (dp[0] + 3, dp[1] - 6)], fill=(84, 134, 78, 255), width=1)
    for fx, fy in [(dp[0] - 2, dp[1] - 8), (dp[0] + 3, dp[1] - 7)]:
        dr.ellipse([fx - 2, fy - 2, fx + 2, fy + 2], fill=(255, 253, 245, 255), outline=ol)
        dr.point((fx, fy), fill=(246, 198, 76, 255))

    # --- LEFT WALL MUSIC & STORAGE ZONE (FLUSH AGAINST gx=0 WALL — CLEAN ARCHITECTURAL RUN!) ---
    # 1. Framed Botanical Mini Poster + Cat-Shaped Scarf Hook
    poly_fill(dr, [iso_i(0.03, 5.65, 50), iso_i(0.03, 4.75, 50), iso_i(0.03, 4.75, 34), iso_i(0.03, 5.65, 34)], pal["woodR"], ol)
    poly_fill(dr, [iso_i(0.04, 5.55, 48), iso_i(0.04, 4.85, 48), iso_i(0.04, 4.85, 36), iso_i(0.04, 5.55, 36)],
              (198, 190, 170, 255) if night else (252, 246, 232, 255))
    bp = iso_i(0.05, 5.20, 42)
    dr.ellipse([bp[0] - 3, bp[1] - 3, bp[0] + 3, bp[1] + 3], fill=(82, 130, 84, 255) if not night else (56, 92, 62, 255), outline=ol)
    hp_c = iso_i(0.04, 6.10, 43)
    dr.polygon([(hp_c[0] - 3, hp_c[1] - 3), (hp_c[0] - 4, hp_c[1] - 7), (hp_c[0] - 1, hp_c[1] - 4),
                (hp_c[0] + 1, hp_c[1] - 4), (hp_c[0] + 4, hp_c[1] - 7), (hp_c[0] + 3, hp_c[1] - 3),
                (hp_c[0] + 4, hp_c[1] + 2), (hp_c[0] - 4, hp_c[1] + 2)],
               fill=(178, 134, 102, 255) if not night else (114, 84, 64, 255), outline=ol)
    dr.rectangle([hp_c[0] - 2, hp_c[1] + 2, hp_c[0] + 2, hp_c[1] + 11], fill=(168, 114, 118, 255) if not night else (112, 74, 80, 255), outline=ol)
    dr.line([(hp_c[0] - 1, hp_c[1] + 5), (hp_c[0] + 1, hp_c[1] + 5)], fill=(238, 224, 198, 255))
    dr.line([(hp_c[0] - 1, hp_c[1] + 8), (hp_c[0] + 1, hp_c[1] + 8)], fill=(238, 224, 198, 255))

    # 2. Longer Vintage Walnut Sideboard / Vinyl & Radio Cabinet (flush against left wall, gy=4.75..6.65)
    draw_soft_ao_quad(room, [iso_i(0.06, 4.75, 0), iso_i(1.02, 4.75, 0), iso_i(1.02, 6.75, 0), iso_i(0.06, 6.75, 0)], (28, 16, 10, 56))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 0.06, 4.75, 0, 0.88, 6.65, 19, pal["darkWoodTop"], pal["darkWoodL"], pal["darkWoodR"], ol, pal["woodHi"])
    poly_fill(dr, [iso_i(0.89, 4.92, 16), iso_i(0.89, 6.48, 16), iso_i(0.89, 6.48, 4), iso_i(0.89, 4.92, 4)], (48, 30, 20, 255), ol)
    vinyl_cols = [(198, 112, 88, 255), (108, 148, 118, 255), (218, 178, 96, 255),
                  (118, 146, 168, 255), (176, 118, 134, 255), (156, 168, 118, 255)]
    for vi, vc in enumerate(vinyl_cols):
        vy0 = 5.00 + vi * 0.24
        poly_fill(dr, [iso_i(0.89, vy0, 15), iso_i(0.89, vy0 + 0.19, 15), iso_i(0.89, vy0 + 0.19, 5), iso_i(0.89, vy0, 5)], vc, ol)
    # Retro Wooden-Case CRT Television with Bunny-Ear Antennas on Console (gx=0.14..0.82, gy=4.90..5.94, gz=19..35)
    tv_top = (176, 128, 86, 255) if not night else (116, 82, 54, 255)
    tv_l = (146, 100, 66, 255) if not night else (92, 62, 40, 255)
    tv_r = (118, 76, 48, 255) if not night else (72, 48, 30, 255)
    draw_iso_box(dr, 0.14, 4.90, 19, 0.82, 5.94, 35, tv_top, tv_l, tv_r, ol, pal["woodHi"])
    # Recessed dark CRT glass screen facing right across the rug toward the reading armchair (gx=0.83 face!)
    scr_col = (34, 46, 48, 255) if night else (52, 68, 70, 255)
    poly_fill(dr, [iso_i(0.83, 4.98, 33), iso_i(0.83, 5.68, 33), iso_i(0.83, 5.68, 21), iso_i(0.83, 4.98, 21)], scr_col, ol)
    # Subtle glass reflection streak on powered-off screen
    dr.line([iso_i(0.84, 5.10, 31), iso_i(0.84, 5.26, 27)], fill=(96, 118, 118, 255) if not night else (62, 78, 80, 255), width=1)
    # Two vintage metallic tuning dials beside screen (gy=5.80)
    for kz in (29, 24):
        kp = iso_i(0.83, 5.82, kz)
        dr.ellipse([kp[0] - 1, kp[1] - 1, kp[0] + 1, kp[1] + 1], fill=(218, 186, 124, 255), outline=ol)
    # Classic V-shaped silver bunny-ear antennas on top of TV
    ant_base = iso_i(0.46, 5.42, 35)
    dr.ellipse([ant_base[0] - 2, ant_base[1] - 1, ant_base[0] + 2, ant_base[1] + 1], fill=(96, 86, 78, 255), outline=ol)
    dr.line([ant_base, (ant_base[0] - 8, ant_base[1] - 10)], fill=(182, 190, 194, 255), width=1)
    dr.line([ant_base, (ant_base[0] + 9, ant_base[1] - 11)], fill=(182, 190, 194, 255), width=1)
    dr.point((ant_base[0] - 8, ant_base[1] - 10), fill=(244, 244, 240, 255))
    dr.point((ant_base[0] + 9, ant_base[1] - 11), fill=(244, 244, 240, 255))
    # Mini Brass Globe tucked neatly beside the TV (gy=6.32)
    gp = iso_i(0.46, 6.32, 19)
    dr.line([(gp[0] - 2, gp[1]), (gp[0] + 2, gp[1])], fill=ol, width=2)
    dr.line([(gp[0], gp[1]), (gp[0], gp[1] - 4)], fill=(184, 142, 74, 255), width=1)
    dr.ellipse([gp[0] - 5, gp[1] - 13, gp[0] + 5, gp[1] - 3], fill=(74, 124, 148, 255) if not night else (52, 88, 108, 255), outline=ol)
    dr.rectangle([gp[0] - 3, gp[1] - 10, gp[0] + 1, gp[1] - 7], fill=(104, 158, 96, 255) if not night else (68, 108, 66, 255))
    dr.rectangle([gp[0], gp[1] - 7, gp[0] + 3, gp[1] - 5], fill=(104, 158, 96, 255) if not night else (68, 108, 66, 255))

    # 3. Woven Magazine & Blanket Basket tucked right against the sideboard end (gy=6.78..7.48, flush to wall!)
    draw_soft_ao_quad(room, [iso_i(0.12, 6.75, 0), iso_i(0.92, 6.75, 0), iso_i(0.92, 7.55, 0), iso_i(0.12, 7.55, 0)], (28, 16, 10, 48))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 0.14, 6.76, 0, 0.86, 7.45, 10, (196, 154, 106, 255) if not night else (128, 96, 64, 255),
                 (168, 126, 82, 255) if not night else (104, 74, 48, 255),
                 (142, 104, 66, 255) if not night else (84, 58, 38, 255), ol)
    # Rolled cream throw blanket + magazines peeking cleanly out of basket
    poly_fill(dr, [iso_i(0.24, 6.86, 14), iso_i(0.58, 6.86, 14), iso_i(0.58, 7.05, 10), iso_i(0.24, 7.05, 10)], (214, 128, 112, 255), ol)
    poly_fill(dr, [iso_i(0.32, 7.06, 13), iso_i(0.72, 7.06, 13), iso_i(0.72, 7.34, 10), iso_i(0.32, 7.34, 10)], pal["throwTop"], ol)

    # --- BACK CORNER: PLANT #1 (TALL FIDDLE-LEAF TREE) + GLOWING TULIP WALL SCONCE + CUCKOO CLOCK ---
    draw_corner_fiddle_tree(room, 0.48, 0.50, night, ol)
    dr = ImageDraw.Draw(room)

    # Warm Vintage Tulip Wall Sconce (gx=0.42, gy=0.04, gz=60)
    sp = iso_i(0.42, 0.04, 60)
    dr.rectangle([sp[0] - 2, sp[1] + 2, sp[0] + 2, sp[1] + 8], fill=pal["woodR"], outline=ol)
    sconce_col = (255, 232, 152, 255) if night else (252, 238, 198, 255)
    dr.polygon([(sp[0] - 4, sp[1] - 4), (sp[0] + 4, sp[1] - 4), (sp[0] + 3, sp[1] + 3), (sp[0] - 3, sp[1] + 3)],
               fill=sconce_col, outline=ol)
    dr.point((sp[0], sp[1] - 1), fill=(255, 252, 230, 255))

    # Cozy Wooden Cuckoo-House Wall Clock (gx=1.08, gy=0.04, gz=58)
    cp = iso_i(1.08, 0.04, 58)
    dr.line([(cp[0] - 2, cp[1] + 7), (cp[0] - 2, cp[1] + 14)], fill=ol, width=1)
    dr.line([(cp[0] + 2, cp[1] + 7), (cp[0] + 2, cp[1] + 12)], fill=ol, width=1)
    dr.ellipse([cp[0] - 3, cp[1] + 13, cp[0] - 1, cp[1] + 16], fill=(186, 134, 72, 255), outline=ol)
    dr.ellipse([cp[0] + 1, cp[1] + 11, cp[0] + 3, cp[1] + 14], fill=(186, 134, 72, 255), outline=ol)
    dr.polygon([(cp[0], cp[1] - 11), (cp[0] + 8, cp[1] - 4), (cp[0] + 6, cp[1] + 7),
                (cp[0] - 6, cp[1] + 7), (cp[0] - 8, cp[1] - 4)], fill=pal["darkWoodL"], outline=ol)
    dr.line([(cp[0], cp[1] - 11), (cp[0] + 8, cp[1] - 4)], fill=pal["woodHi"], width=1)
    dr.ellipse([cp[0] - 4, cp[1] - 3, cp[0] + 4, cp[1] + 5], fill=(224, 218, 200, 255) if night else (255, 253, 246, 255), outline=ol)
    dr.line([(cp[0], cp[1] + 1), (cp[0], cp[1] - 2)], fill=(54, 92, 73, 255), width=1)
    dr.line([(cp[0], cp[1] + 1), (cp[0] + 2, cp[1] + 2)], fill=ol, width=1)

    # --- RIGHT WALL: FRAMED LANDSCAPE PAINTING, FLOATING BOOKSHELF, BOOKS, PLANT #3 (TRAILING IVY) ---
    poly_fill(dr, [iso_i(1.95, 0.03, 46), iso_i(2.98, 0.03, 46), iso_i(2.98, 0.03, 30), iso_i(1.95, 0.03, 30)], pal["woodL"], ol)
    poly_fill(dr, [iso_i(2.06, 0.04, 44), iso_i(2.87, 0.04, 44), iso_i(2.87, 0.04, 32), iso_i(2.06, 0.04, 32)],
              (28, 46, 76, 255) if night else (154, 212, 240, 255))
    poly_fill(dr, [iso_i(2.06, 0.04, 37), iso_i(2.87, 0.04, 37), iso_i(2.87, 0.04, 32), iso_i(2.06, 0.04, 32)],
              (36, 62, 54, 255) if night else (126, 170, 120, 255))
    if night:
        mp = iso_i(2.62, 0.04, 41)
        dr.rectangle([mp[0], mp[1], mp[0] + 2, mp[1] + 2], fill=(252, 232, 155, 255))
    else:
        cp2 = iso_i(2.34, 0.04, 41)
        dr.rectangle([cp2[0], cp2[1], cp2[0] + 4, cp2[1] + 2], fill=(255, 255, 255, 255))

    draw_soft_ao_quad(room, [iso_i(1.55, 0.0, 54), iso_i(4.95, 0.0, 54), iso_i(4.95, 0.0, 48), iso_i(1.55, 0.0, 48)], (28, 18, 12, 46))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 1.55, 0.0, 54, 4.95, 0.46, 57, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])
    books = [
        (1.75, 2.04, 10, (112, 148, 118, 255), (82, 114, 88, 255)),
        (2.06, 2.34, 8, (226, 156, 128, 255), (182, 116, 90, 255)),
        (2.36, 2.66, 11, (216, 182, 108, 255), (174, 142, 74, 255)),
        (2.74, 3.04, 9, (126, 158, 150, 255), (90, 118, 112, 255)),
        (3.12, 3.42, 10, (186, 108, 88, 255), (144, 76, 60, 255)),
    ]
    for bx0, bx1, bh, ct, cs in books:
        draw_iso_box(dr, bx0, 0.06, 57, bx1, 0.38, 57 + bh, ct, cs, cs, ol)
    # Plant #3 (realistic high shelf spot!): Trailing Ivy cascading down right side of shelf
    draw_iso_box(dr, 4.15, 0.06, 57, 4.70, 0.40, 64, (216, 144, 104, 255), (186, 112, 76, 255), (154, 88, 56, 255), ol)
    ivy_leaves = [
        (4.3, 66), (4.5, 67), (4.7, 65), (4.2, 63), (4.6, 62), (4.85, 59),
        (4.72, 54), (4.92, 49), (4.80, 43), (4.96, 38), (4.55, 51), (4.62, 45), (4.48, 39)
    ]
    for idx, (ix, iz) in enumerate(ivy_leaves):
        ip = iso_i(ix, 0.25, iz)
        lc = (44, 78, 58, 255) if night else ((90, 142, 84, 255) if idx % 2 == 0 else (130, 182, 106, 255))
        dr.rectangle([ip[0] - 2, ip[1] - 2, ip[0] + 2, ip[1] + 2], fill=lc, outline=ol)

    # --- PRACTICAL BEDSIDE NIGHTSTAND WITH MINI ALARM CLOCK (NO PLANT!) ---
    draw_soft_ao_quad(room, [iso_i(2.74, 0.16, 0), iso_i(3.34, 0.16, 0), iso_i(3.34, 1.05, 0), iso_i(2.74, 1.05, 0)], (28, 16, 10, 44))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 2.78, 0.18, 0, 3.30, 0.96, 16, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])
    # Cute mint-green bedside twin-bell alarm clock sitting visibly beside the bed!
    ac = iso_i(2.98, 0.56, 20)
    dr.ellipse([ac[0] - 4, ac[1] - 4, ac[0] + 4, ac[1] + 4], fill=(116, 166, 134, 255) if not night else (82, 122, 98, 255), outline=ol)
    dr.ellipse([ac[0] - 2, ac[1] - 2, ac[0] + 2, ac[1] + 2], fill=(252, 248, 232, 255))
    dr.point((ac[0] - 3, ac[1] - 4), fill=(228, 186, 98, 255))
    dr.point((ac[0] + 3, ac[1] - 4), fill=(228, 186, 98, 255))

    # --- STUDY CHAIR (gx = 0.58..1.42, gy = 2.25..3.18, seat gz = 10) ---
    draw_soft_ao_quad(room, [iso_i(0.55, 2.25, 0), iso_i(1.48, 2.25, 0), iso_i(1.48, 3.22, 0), iso_i(0.55, 3.22, 0)], (32, 20, 12, 48))
    dr = ImageDraw.Draw(room)
    for lx0, ly0 in [(0.62, 2.30), (0.62, 3.00), (1.26, 2.30), (1.26, 3.00)]:
        draw_iso_box(dr, lx0, ly0, 0, lx0 + 0.14, ly0 + 0.14, 10, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 0.58, 2.28, 10, 0.74, 3.16, 27, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])
    draw_iso_box(dr, 0.60, 2.26, 10, 1.42, 3.18, 13, pal["chairPad"], pal["woodL"], pal["woodR"], ol)

    # --- SINGLE BED FRAME, MATTRESS & PLUSH ROUNDED WHITE PILLOW (gx=3.35..6.05, gy=0.28..2.22) ---
    draw_soft_ao_quad(room, [iso_i(3.38, 2.22, 0), iso_i(6.12, 2.22, 0), iso_i(6.12, 2.55, 0), iso_i(3.38, 2.55, 0)], (30, 18, 10, 56))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 3.35, 0.28, 0, 3.58, 2.22, 28, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])
    draw_iso_box(dr, 3.58, 2.02, 0, 3.76, 2.20, 5, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 5.82, 2.02, 0, 6.00, 2.20, 5, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 3.55, 0.30, 4, 6.02, 2.20, 11, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 3.58, 0.36, 11, 5.98, 2.14, 16, pal["pillowTop"], pal["pillowSide"], pal["pillowSide"], ol)
    draw_iso_box(dr, 3.64, 0.50, 16, 4.42, 2.00, 21, pal["pillowHi"], pal["pillowSide"], pal["pillowSide"], ol, pal["pillowTop"])
    dr.line([iso_i(3.85, 0.72, 21), iso_i(4.25, 1.75, 21)], fill=pal["pillowSide"], width=1)

    # --- WARM BACKLIT 3-SHELF TALL OAK DISPLAY BOOKCASE FLUSH ALONG RIGHT WALL (CLEAN TOP, NO EXTRA PLANT!) ---
    draw_soft_ao_quad(room, [iso_i(6.22, 1.05, 0), iso_i(7.95, 1.05, 0), iso_i(7.95, 1.42, 0), iso_i(6.22, 1.42, 0)], (26, 15, 9, 54))
    dr = ImageDraw.Draw(room)
    draw_iso_box(dr, 6.28, 0.14, 0, 7.90, 1.05, 48, pal["darkWoodTop"], pal["darkWoodL"], pal["darkWoodR"], ol, pal["woodHi"])
    for s_idx, (sz0, sz1) in enumerate([(4, 16), (18, 30), (32, 44)]):
        poly_fill(dr, [iso_i(6.38, 1.06, sz1), iso_i(7.80, 1.06, sz1), iso_i(7.80, 1.06, sz0), iso_i(6.38, 1.06, sz0)],
                  pal["shelfGlow"] if night else (112, 74, 48, 255), ol)
        if night:
            dr.line([iso_i(6.42, 1.07, sz1 - 1), iso_i(7.76, 1.07, sz1 - 1)], fill=(255, 232, 152, 255), width=2)
        s_cols = [
            [(186, 108, 86, 255), (104, 146, 114, 255), (218, 174, 92, 255), (126, 154, 168, 255), (194, 126, 104, 255)],
            [(216, 174, 114, 255), (118, 152, 166, 255), (194, 126, 104, 255), (112, 152, 120, 255), (222, 184, 102, 255)],
            [(126, 158, 124, 255), (212, 148, 112, 255), (182, 134, 88, 255), (154, 116, 134, 255), (208, 164, 104, 255)],
        ][s_idx]
        for bi, bc in enumerate(s_cols):
            bx0 = 6.46 + bi * 0.25
            poly_fill(dr, [iso_i(bx0, 1.07, sz0 + 8), iso_i(bx0 + 0.20, 1.07, sz0 + 8),
                           iso_i(bx0 + 0.20, 1.07, sz0 + 1), iso_i(bx0, 1.07, sz0 + 1)], bc, ol)
    # Neat storage basket & tiny wooden box on top of bookcase (practical storage!)
    draw_iso_box(dr, 6.48, 0.28, 48, 7.04, 0.86, 55, (206, 168, 122, 255) if not night else (142, 112, 78, 255),
                 (178, 138, 94, 255) if not night else (114, 86, 58, 255),
                 (150, 114, 76, 255) if not night else (94, 68, 46, 255), ol)

    # --- BEDSIDE SLIPPERS + CAT DINING MAT & BOWLS (NEATLY TUCKED ALONG BED EDGE) ---
    sl_col = (204, 194, 176, 255) if night else (248, 240, 224, 255)
    sl_in = (132, 158, 136, 255) if not night else (86, 112, 92, 255)
    for sx_s in (4.18, 4.46):
        sp_f = iso_i(sx_s, 2.52, 0)
        dr.ellipse([sp_f[0] - 4, sp_f[1] - 2, sp_f[0] + 4, sp_f[1] + 2], fill=sl_col, outline=ol)
        dr.ellipse([sp_f[0] - 2, sp_f[1] - 1, sp_f[0] + 1, sp_f[1] + 1], fill=sl_in)

    poly_fill(dr, [iso_i(5.15, 2.50, 0), iso_i(5.95, 2.50, 0), iso_i(5.95, 3.06, 0), iso_i(5.15, 3.06, 0)],
              (196, 166, 132, 255) if not night else (128, 102, 78, 255), ol)
    dr.line([iso_i(5.32, 2.54, 0), iso_i(5.32, 3.02, 0)], fill=(238, 224, 198, 255) if not night else (164, 148, 126, 255))
    dr.line([iso_i(5.78, 2.54, 0), iso_i(5.78, 3.02, 0)], fill=(238, 224, 198, 255) if not night else (164, 148, 126, 255))
    fb = iso_i(5.42, 2.76, 1)
    dr.ellipse([fb[0] - 4, fb[1] - 2, fb[0] + 4, fb[1] + 3], fill=(224, 146, 108, 255) if not night else (156, 98, 72, 255), outline=ol)
    dr.ellipse([fb[0] - 3, fb[1] - 2, fb[0] + 3, fb[1] + 1], fill=(124, 78, 48, 255))
    wb = iso_i(5.74, 2.82, 1)
    dr.ellipse([wb[0] - 4, wb[1] - 2, wb[0] + 4, wb[1] + 3], fill=(128, 166, 138, 255) if not night else (86, 118, 96, 255), outline=ol)
    dr.ellipse([wb[0] - 3, wb[1] - 2, wb[0] + 3, wb[1] + 1], fill=(138, 196, 226, 255) if not night else (78, 126, 152, 255))

    # --- READING ARMCHAIR BACK & SEAT BASE (faces -gx UP-LEFT, DIRECTLY TOWARD THE LEFT-WALL CRT TV!) ---
    # Drawn in iso_room so Mango (watching TV) or Kitten (napping) at depth 12.2 sits genuinely INSIDE!
    draw_soft_ao_quad(room, [iso_i(5.72, 4.82, 0), iso_i(6.95, 4.82, 0), iso_i(6.95, 6.08, 0), iso_i(5.72, 6.08, 0)], (28, 16, 10, 56))
    dr = ImageDraw.Draw(room)
    for lx0, ly0 in [(5.80, 4.88), (6.66, 4.88), (5.80, 5.78), (6.66, 5.78)]:
        draw_iso_box(dr, lx0, ly0, 0, lx0 + 0.14, ly0 + 0.14, 7, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    # Far wooden armrest (gy=4.84..4.98) BEHIND sitter!
    draw_iso_box(dr, 5.78, 4.84, 7, 6.82, 4.98, 18, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])
    # Seat wooden base + plush apricot-terracotta seat cushion UNDER sitter!
    draw_iso_box(dr, 5.78, 4.96, 6, 6.66, 5.84, 10, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(dr, 5.82, 4.98, 10, 6.64, 5.82, 15, pal["sofaTop"], pal["sofaL"], pal["sofaR"], ol)

    p_room = OUT / f"iso_room_{tag}.png"
    room.save(p_room, optimize=True)
    sizes[f"iso_room_{tag}"] = p_room.stat().st_size

    # =========================================================================
    # 2. FOREGROUND STUDY DESK LAYER (occludes Mango's seated legs cleanly!)
    # =========================================================================
    desk = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ddr = ImageDraw.Draw(desk)
    draw_soft_ao_quad(desk, [iso_i(1.70, 1.70, 0), iso_i(2.96, 1.70, 0), iso_i(2.96, 4.20, 0), iso_i(1.70, 4.20, 0)], (30, 18, 10, 44))
    ddr = ImageDraw.Draw(desk)
    for lx0, ly0 in [(1.72, 1.66), (2.68, 1.66), (1.72, 3.92), (2.68, 3.92)]:
        draw_iso_box(ddr, lx0, ly0, 0, lx0 + 0.16, ly0 + 0.16, 20, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(ddr, 1.76, 3.24, 8, 2.78, 4.02, 20, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    hp = iso_i(2.79, 3.64, 15)
    ddr.rectangle([hp[0] - 2, hp[1] - 1, hp[0] + 1, hp[1] + 1], fill=(224, 184, 108, 255), outline=ol)
    draw_iso_box(ddr, 1.64, 1.58, 20, 2.88, 4.12, 23, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])
    ddr.line([iso_i(2.05, 1.62, 23), iso_i(2.05, 4.08, 23)], fill=pal["woodL"], width=1)
    ddr.line([iso_i(2.48, 1.62, 23), iso_i(2.48, 4.08, 23)], fill=pal["woodL"], width=1)

    poly_fill(ddr, [iso_i(1.90, 2.30, 23.5), iso_i(2.62, 2.30, 23.5), iso_i(2.62, 3.32, 23.5), iso_i(1.90, 3.32, 23.5)], pal["paper"], ol)
    ddr.line([iso_i(2.26, 2.32, 23.5), iso_i(2.26, 3.30, 23.5)], fill=(184, 168, 144, 255), width=1)
    for row in [2.52, 2.74, 2.96]:
        ddr.line([iso_i(2.00, row, 23.5), iso_i(2.18, row, 23.5)], fill=(166, 178, 168, 255), width=1)
        ddr.line([iso_i(2.34, row, 23.5), iso_i(2.52, row, 23.5)], fill=(166, 178, 168, 255), width=1)

    # Petite Ceramic Cream-and-Matcha Mug
    mp = iso_i(2.34, 3.74, 24)
    ddr.arc([mp[0] + 2, mp[1] - 6, mp[0] + 8, mp[1] - 1], 270, 90, fill=ol, width=2)
    ddr.arc([mp[0] + 2, mp[1] - 5, mp[0] + 7, mp[1] - 2], 270, 90, fill=(244, 236, 220, 255), width=1)
    ddr.rounded_rectangle([mp[0] - 4, mp[1] - 7, mp[0] + 4, mp[1] + 1], radius=2,
                          fill=(138, 174, 140, 255) if not night else (86, 114, 92, 255), outline=ol)
    ddr.ellipse([mp[0] - 4, mp[1] - 9, mp[0] + 4, mp[1] - 5],
                fill=(248, 242, 228, 255) if not night else (186, 176, 158, 255), outline=ol)
    ddr.ellipse([mp[0] - 3, mp[1] - 8, mp[0] + 3, mp[1] - 6], fill=(92, 116, 76, 255))

    # Iconic Olive-Green Articulated Retro Desk Lamp
    draw_iso_box(ddr, 1.94, 1.72, 23, 2.38, 2.12, 25, (96, 128, 92, 255), (72, 98, 70, 255), (58, 80, 56, 255), ol)
    lb = iso_i(2.16, 1.92, 25)
    lk = iso_i(1.96, 1.74, 35)
    lh = iso_i(2.24, 2.16, 40)
    ddr.line([lb, lk, lh], fill=(66, 86, 62, 255), width=3)
    ddr.line([lb, lk, lh], fill=(104, 132, 96, 255), width=1)
    ddr.pieslice([lh[0] - 6, lh[1] - 4, lh[0] + 10, lh[1] + 9], 185, 365, fill=pal["lampShade"], outline=ol)
    if night:
        ddr.ellipse([lh[0] - 2, lh[1] + 1, lh[0] + 6, lh[1] + 6], fill=(255, 244, 180, 255))

    desk = apply_pixel_texture(desk, seed=303 if not night else 404, strength=3)
    p_desk = OUT / f"iso_desk_{tag}.png"
    desk.save(p_desk, optimize=True)
    sizes[f"iso_desk_{tag}"] = p_desk.stat().st_size

    # =========================================================================
    # 3. FOREGROUND 3D SAGE GINGHAM QUILT BLANKET LAYER
    # =========================================================================
    quilt = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    qdr = ImageDraw.Draw(quilt)
    draw_iso_box(qdr, 4.34, 0.34, 15, 4.68, 2.22, 19, pal["cuffTop"], pal["cuffSide"], pal["cuffSide"], ol)

    qx0, qx1, qy0, qy1, qzT, qzB = 4.68, 6.02, 0.34, 2.22, 19.0, 8.0
    nx, ny = 4, 4
    for ix in range(nx):
        for iy in range(ny):
            ax = qx0 + (qx1 - qx0) * (ix / nx)
            bx = qx0 + (qx1 - qx0) * ((ix + 1) / nx)
            ay = qy0 + (qy1 - qy0) * (iy / ny)
            by = qy0 + (qy1 - qy0) * ((iy + 1) / ny)
            col = pal["quiltA"] if (ix + iy) % 2 == 0 else (pal["quiltB"] if ix % 2 == 0 else pal["quiltC"])
            poly_fill(qdr, [iso_i(ax, ay, qzT), iso_i(bx, ay, qzT), iso_i(bx, by, qzT), iso_i(ax, by, qzT)], col)
    for ix in range(nx):
        ax = qx0 + (qx1 - qx0) * (ix / nx)
        bx = qx0 + (qx1 - qx0) * ((ix + 1) / nx)
        poly_fill(qdr, [iso_i(ax, qy1, qzT), iso_i(bx, qy1, qzT), iso_i(bx, qy1, qzB), iso_i(ax, qy1, qzB)],
                  pal["quiltC"] if ix % 2 == 0 else pal["quiltA"])
    for iy in range(ny):
        ay = qy0 + (qy1 - qy0) * (iy / ny)
        by = qy0 + (qy1 - qy0) * ((iy + 1) / ny)
        poly_fill(qdr, [iso_i(qx1, ay, qzT), iso_i(qx1, by, qzT), iso_i(qx1, by, qzB), iso_i(qx1, ay, qzB)],
                  pal["quiltC"] if iy % 2 == 0 else pal["quiltA"])
    poly_fill(qdr, [iso_i(qx0, qy0, qzT), iso_i(qx1, qy0, qzT), iso_i(qx1, qy1, qzT), iso_i(qx0, qy1, qzT)], None, ol)
    poly_fill(qdr, [iso_i(qx0, qy1, qzT), iso_i(qx1, qy1, qzT), iso_i(qx1, qy1, qzB), iso_i(qx0, qy1, qzB)], None, ol)
    poly_fill(qdr, [iso_i(qx1, qy0, qzT), iso_i(qx1, qy1, qzT), iso_i(qx1, qy1, qzB), iso_i(qx1, qy0, qzB)], None, ol)
    draw_iso_box(qdr, 5.98, 0.30, 0, 6.14, 2.20, 16, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])

    quilt = apply_pixel_texture(quilt, seed=505 if not night else 606, strength=3)
    p_quilt = OUT / f"iso_quilt_{tag}.png"
    quilt.save(p_quilt, optimize=True)
    sizes[f"iso_quilt_{tag}"] = p_quilt.stat().st_size

    # =========================================================================
    # 4. FOREGROUND REAL FURNITURE LAYER (depth = 13.0 — ZERO SCATTERED FLOOR PLANTS!)
    #    - Cohesive Cat Scratching Tree (completing the Cat Corner by bed foot & bookcase)
    #    - Cozy Mid-Century Reading Armchair facing inward toward the living-room rug
    #    - Matching Low Round Wooden Tea Side-Table with ceramic teapot & teacup
    #    - Low Wooden Floor Book-Bench tucked neatly along the lower-left rug edge
    # =========================================================================
    fg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fdr = ImageDraw.Draw(fg)

    # 1. Sisal Cat Scratching Tree (cleanly in front of bed footboard, completing the Cat Corner!)
    draw_soft_ao_quad(fg, [iso_i(6.55, 2.95, 0), iso_i(7.30, 2.95, 0), iso_i(7.30, 3.70, 0), iso_i(6.55, 3.70, 0)], (28, 16, 10, 50))
    fdr = ImageDraw.Draw(fg)
    draw_iso_box(fdr, 6.60, 3.00, 0, 7.22, 3.60, 4, pal["pillowSide"], pal["woodL"], pal["woodR"], ol)
    p_bot = iso_i(6.91, 3.30, 4)
    p_top = iso_i(6.91, 3.30, 25)
    fdr.rectangle([p_bot[0] - 3, p_top[1], p_bot[0] + 3, p_bot[1]],
                  fill=(218, 188, 142, 255) if not night else (148, 122, 88, 255), outline=ol)
    for ry in range(p_top[1] + 3, p_bot[1], 3):
        fdr.line([(p_bot[0] - 2, ry), (p_bot[0] + 2, ry)], fill=(176, 142, 98, 255) if not night else (112, 88, 62, 255))
    draw_iso_box(fdr, 6.58, 2.98, 24, 7.24, 3.62, 28, pal["chairPad"], pal["pillowSide"], pal["pillowSide"], ol)
    pm0 = iso_i(6.62, 3.58, 24)
    fdr.line([pm0, (pm0[0] - 1, pm0[1] + 7)], fill=(238, 228, 210, 255), width=1)
    fdr.ellipse([pm0[0] - 3, pm0[1] + 6, pm0[0] + 1, pm0[1] + 10], fill=(232, 126, 106, 255), outline=ol)

    # 2. Reading Armchair Foreground Enclosure (sleek mid-century low backrest + near armrest facing -gx straight at TV!)
    draw_iso_box(fdr, 6.60, 4.88, 10, 6.84, 5.92, 23, pal["sofaTop"], pal["sofaL"], pal["sofaR"], ol)
    draw_iso_box(fdr, 5.78, 5.82, 7, 6.82, 5.96, 18, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])

    # 3. Matching Round Wooden Tea Side-Table tucked neatly beside the Reading Armchair (gx=6.92, gy=4.15)
    tc = iso_i(6.92, 4.18, 0)
    draw_soft_ao_ellipse(fg, tc[0], tc[1] + 2, 12, 5, (28, 16, 10, 50))
    fdr = ImageDraw.Draw(fg)
    # Three slender mid-century tapered table legs
    for dx_l in (-6, 0, 6):
        fdr.line([(tc[0] + dx_l, tc[1] - 12), (tc[0] + dx_l, tc[1] + 1)], fill=ol, width=3)
        fdr.line([(tc[0] + dx_l, tc[1] - 12), (tc[0] + dx_l, tc[1])], fill=pal["woodL"], width=1)
    # Warm walnut tabletop
    fdr.ellipse([tc[0] - 12, tc[1] - 17, tc[0] + 12, tc[1] - 8], fill=pal["woodL"], outline=ol)
    fdr.ellipse([tc[0] - 11, tc[1] - 19, tc[0] + 11, tc[1] - 10], fill=pal["woodTop"], outline=ol)
    # Cute ceramic sage teapot & cream teacup sitting on the side-table!
    tp_c = (118, 158, 128, 255) if not night else (82, 112, 92, 255)
    fdr.ellipse([tc[0] - 7, tc[1] - 22, tc[0] + 1, tc[1] - 14], fill=tp_c, outline=ol)
    fdr.point((tc[0] - 3, tc[1] - 23), fill=ol)
    fdr.line([(tc[0] - 7, tc[1] - 18), (tc[0] - 9, tc[1] - 20)], fill=ol, width=1)
    fdr.rounded_rectangle([tc[0] + 3, tc[1] - 19, tc[0] + 8, tc[1] - 14], radius=1, fill=pal["throwTop"], outline=ol)

    # 4. Low Walnut Floor Book-Bench / Magazine Shelf neatly parallel to lower-left rug edge (gx=2.35..3.75, gy=6.95..7.62)
    draw_soft_ao_quad(fg, [iso_i(2.32, 6.95, 0), iso_i(3.82, 6.95, 0), iso_i(3.82, 7.70, 0), iso_i(2.32, 7.70, 0)], (28, 16, 10, 48))
    fdr = ImageDraw.Draw(fg)
    # Clean low wooden slatted bench holding neat storybooks & a soft sage floor cushion
    for lx0, ly0 in [(2.40, 7.00), (3.58, 7.00), (2.40, 7.46), (3.58, 7.46)]:
        draw_iso_box(fdr, lx0, ly0, 0, lx0 + 0.12, ly0 + 0.12, 6, pal["woodTop"], pal["woodL"], pal["woodR"], ol)
    draw_iso_box(fdr, 2.35, 6.96, 6, 3.74, 7.60, 9, pal["woodTop"], pal["woodL"], pal["woodR"], ol, pal["woodHi"])
    # Neat stacked hardcover books on left half of bench
    draw_iso_box(fdr, 2.50, 7.06, 9, 2.98, 7.50, 12, (116, 152, 126, 255), (88, 120, 96, 255), (70, 98, 78, 255), ol)
    draw_iso_box(fdr, 2.56, 7.10, 12, 2.94, 7.46, 15, (224, 152, 124, 255), (186, 114, 88, 255), (154, 90, 68, 255), ol)
    # Folded sage cushion / knit pillow on right half of bench
    draw_iso_box(fdr, 3.12, 7.06, 9, 3.62, 7.52, 13, pal["chairPad"], pal["quiltC"], pal["quiltC"], ol)

    fg = apply_pixel_texture(fg, seed=707 if not night else 808, strength=3)
    p_fg = OUT / f"iso_fg_{tag}.png"
    fg.save(p_fg, optimize=True)
    sizes[f"iso_fg_{tag}"] = p_fg.stat().st_size

    return sizes


def build_unified_mango_poses() -> dict[str, int]:
    """Create seated Mango sprites & pixel-aligned in-bed head sprites from ONE unified Mango model."""
    sizes = {}
    fur = (255, 250, 238, 255)
    shade = (232, 220, 200, 255)
    ink = (74, 46, 26, 255)

    seated_variants = [
        ("mango_study_0", "mango_sit_study_0"),
        ("mango_study_1", "mango_sit_study_1"),
        ("mango_walk_1", "mango_sit_idle"),
        ("mango_talk_open", "mango_sit_talk"),
        ("mango_listen", "mango_sit_listen"),
        ("mango_happy", "mango_sit_happy"),
    ]
    for src_name, dst_name in seated_variants:
        src = Image.open(OUT / f"{src_name}.png").convert("RGBA")
        sw, _sh = src.size
        cx = sw // 2
        seated = Image.new("RGBA", (sw, 42), (0, 0, 0, 0))
        seated.paste(src.crop((0, 0, sw, 38)), (0, 0))
        dr = ImageDraw.Draw(seated)
        dr.rectangle([cx - 8, 36, cx + 8, 40], fill=fur)
        dr.line([(cx - 8, 39), (cx + 8, 39)], fill=shade, width=1)
        dr.ellipse([cx - 9, 35, cx - 1, 41], fill=fur, outline=ink)
        dr.ellipse([cx + 1, 35, cx + 9, 41], fill=fur, outline=ink)
        p = OUT / f"{dst_name}.png"
        seated.save(p, optimize=True)
        sizes[dst_name] = p.stat().st_size

    bed_variants = [
        ("mango_walk_1", "mango_bed_idle"),
        ("mango_listen", "mango_bed_listen"),
        ("mango_talk_open", "mango_bed_talk"),
        ("mango_happy", "mango_bed_happy"),
    ]
    for src_name, dst_name in bed_variants:
        src = Image.open(OUT / f"{src_name}.png").convert("RGBA")
        sw, _sh = src.size
        bed_spr = src.crop((0, 0, sw, 34))
        p = OUT / f"{dst_name}.png"
        bed_spr.save(p, optimize=True)
        sizes[dst_name] = p.stat().st_size

    # 3. Calm Seated Smiling Mango (exact mango_sit_idle with lowered calm arms + gentle warm ^ ^ eyes — NO waving!)
    base_sit = Image.open(OUT / "mango_sit_idle.png").convert("RGBA")
    sm = base_sit.copy()
    sdr = ImageDraw.Draw(sm)
    # Erase strictly the eye ovals (y=12..16), keeping Mango's nose (x=16..20, y=17..19) 100% untouched!
    sdr.rectangle([11, 12, 15, 16], fill=fur)
    sdr.rectangle([20, 12, 24, 16], fill=fur)
    # Soft curved happy ^ ^ eyes while arms stay completely relaxed by his lap!
    for ex in (11, 20):
        sdr.point((ex, 15), fill=ink)
        sdr.line([(ex + 1, 14), (ex + 2, 14)], fill=ink)
        sdr.point((ex + 3, 15), fill=ink)
    p_sm = OUT / "mango_sit_smile.png"
    sm.save(p_sm, optimize=True)
    sizes["mango_sit_smile"] = p_sm.stat().st_size

    # 4. Cute 3/4 Back-Left Watching-TV Mango (`mango_sit_tv.png`) — facing straight UP-LEFT into the CRT TV!
    # Horizontally mirroring `mango_sit_idle.png` first gives 100% anatomically exact back-view chirality
    # (floppy left ear on viewer's left, pointed right ear on viewer's right) + natural 3/4 UP-LEFT head angle!
    tv_pose = base_sit.transpose(Image.FLIP_LEFT_RIGHT)
    tdr = ImageDraw.Draw(tv_pose)
    head_fur = (255, 252, 240, 255)
    soft_sh = (232, 220, 202, 255)
    deep_sh = (210, 194, 174, 255)
    ribbon_g = (138, 182, 122, 255)
    ribbon_d = (98, 138, 86, 255)

    # 1) Clear front face interior (eyes, nose, whiskers) -> clean fluffy rounded white 3/4 back of head!
    for py in range(11, 24):
        for px in range(5, 30):
            r, g, b, a = tv_pose.getpixel((px, py))
            if a > 128 and px >= 6 and px <= 29 and py <= 22:
                # Keep outermost 1px dark outline on far left cheek intact, clear all interior whiskers/face!
                if px >= 7 or (py >= 16 and py <= 20 and r > 120):
                    tv_pose.putpixel((px, py), head_fur)
    # Paint over the front inner-ear dark triangle on the pointed right ear (x=25..30, y=3..11 -> white back of ear!)
    for py in range(3, 11):
        for px in range(25, 30):
            r, g, b, a = tv_pose.getpixel((px, py))
            if a > 128 and (r < 210 or g < 190):
                if px <= 28 and py >= 4:
                    tv_pose.putpixel((px, py), soft_sh if (px == 27 and py <= 8) else head_fur)

    # 2) Subtle 3D spherical shading along the lower-right back of head (away from the upper-left glowing CRT TV!)
    for py in range(12, 24):
        for px in range(22, 31):
            r, g, b, a = tv_pose.getpixel((px, py))
            if a > 200 and r > 230 and g > 220:
                if px >= 26 or (px >= 23 and py >= 19) or py >= 22:
                    tv_pose.putpixel((px, py), soft_sh)
    # Subtle soft shadow curve beneath the left drooping floppy ear for clean 3D depth
    tdr.line([(7, 14), (9, 15)], fill=deep_sh, width=1)
    tdr.line([(8, 16), (9, 19)], fill=soft_sh, width=1)

    # 3) Clean rounded white plush back & shoulders (erase front bowtie & front-facing O O feet -> natural seated back!)
    tdr.rectangle([0, 26, 33, 41], fill=(0, 0, 0, 0))
    tdr.rounded_rectangle([9, 25, 26, 39], radius=6, fill=head_fur, outline=ink, width=1)
    tdr.rectangle([21, 27, 24, 37], fill=soft_sh)
    tdr.line([(12, 37), (23, 37)], fill=soft_sh, width=1)
    # Tiny cute sage-green ribbon tie wrapping across the nape of the neck (back of Mango's 2-leaf bowtie!)
    tdr.rectangle([12, 25, 23, 27], fill=ribbon_g)
    tdr.line([(12, 25), (23, 25)], fill=ink, width=1)
    tdr.rectangle([17, 26, 19, 29], fill=ribbon_d)
    tdr.point((18, 27), fill=ribbon_g)

    p_tv = OUT / "mango_sit_tv.png"
    tv_pose.save(p_tv, optimize=True)
    sizes["mango_sit_tv"] = p_tv.stat().st_size

    return sizes


def main() -> None:
    all_sizes = {}
    all_sizes.update(bake_room_variant(night=False))
    all_sizes.update(bake_room_variant(night=True))
    all_sizes.update(build_unified_mango_poses())
    total = sum(all_sizes.values())
    for k, v in all_sizes.items():
        print(f"  {k}.png: {v / 1024:.1f} KB")
    print(f"BAKED REALISTIC ISO LAYERS TOTAL: {total / 1024:.1f} KB")


if __name__ == "__main__":
    main()
