"""Prepare unified, proportion-correct 320x240 pixel assets for Mango & Kitten.

Key craft rules enforced here:
1. SINGLE unified Mango model (ONLY mango_sprite_sheet_v2_1797962180284.jpg) — zero art-style mutation!
   - Standing, walking, studying, talking, listening, thinking, and lying-in-bed sleeping all share
     the exact same head silhouette, 1px dark-brown pixel outline, and two-green-leaf bowtie.
2. Honest room scale: Mango ~48px tall (matches 64px desk & 32px stool!), Kitten ~28px tall (real pet scale!).
3. Real bed quilt foreground layer (bed_quilt_day / bed_quilt_night) so anthropomorphic Mango lies
   horizontally on the white pillow UNDER the sage gingham blanket like a sleeping person!
"""

from __future__ import annotations

from collections import deque
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "assets"
OUT.mkdir(parents=True, exist_ok=True)

BRAIN = Path(r"C:\Users\kiralinn\.gemini\antigravity\brain\fb856822-8d12-46dc-a311-b7fb3e62df8e")
DAY_SRC = BRAIN / "study_bedroom_day_pixel_v3_1797961401985.jpg"
NIGHT_SRC = BRAIN / "study_bedroom_night_pixel_v2_1797961490281.jpg"

# SINGLE unified upright Mango source (strictly NO mixing second mismatched sheet!)
MANGO_UNIFIED_SRC = BRAIN / "mango_sprite_sheet_v2_1797962180284.jpg"
KITTEN_POSE_SRC = BRAIN / "kitten_sprite_sheet_2x2_1797961353031.jpg"
KITTEN_WALK_SRC = BRAIN / "kitten_walk_cycle_4x1_1797962128668.jpg"


def remove_magenta(img: Image.Image) -> Image.Image:
    arr = np.array(img.convert("RGBA"), dtype=np.int16)
    h, w, _ = arr.shape
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    m = np.minimum(r, b) - g
    cand = (m > 28) & (r > 120) & (b > 120)

    bg = np.zeros((h, w), dtype=bool)
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        if cand[0, x]:
            bg[0, x] = True
            q.append((0, x))
        if cand[h - 1, x]:
            bg[h - 1, x] = True
            q.append((h - 1, x))
    for y in range(h):
        if cand[y, 0]:
            bg[y, 0] = True
            q.append((y, 0))
        if cand[y, w - 1]:
            bg[y, w - 1] = True
            q.append((y, w - 1))
    while q:
        cy, cx = q.popleft()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ny, nx = cy + dy, cx + dx
            if 0 <= ny < h and 0 <= nx < w and not bg[ny, nx] and cand[ny, nx]:
                bg[ny, nx] = True
                q.append((ny, nx))

    # Catch enclosed pure neon-magenta pockets (between tail & legs)
    bg |= (m > 85) & (r > 175) & (b > 175) & (g < 95)

    for _ in range(2):
        adj = np.zeros((h, w), dtype=bool)
        adj[1:, :] |= bg[:-1, :]
        adj[:-1, :] |= bg[1:, :]
        adj[:, 1:] |= bg[:, :-1]
        adj[:, :-1] |= bg[:, 1:]
        bg |= adj & (~bg) & (m > 10) & ((r + b) > (2 * g + 22))

    out = arr.copy()
    out[bg, 3] = 0

    adj = np.zeros((h, w), dtype=bool)
    adj[1:, :] |= bg[:-1, :]
    adj[:-1, :] |= bg[1:, :]
    adj[:, 1:] |= bg[:, :-1]
    adj[:, :-1] |= bg[:, 1:]
    rim = adj & (~bg) & (m > 4)
    out[rim, 2] = np.minimum(out[rim, 2], out[rim, 1])
    out[rim, 0] = np.minimum(out[rim, 0], out[rim, 1] + 28)
    return Image.fromarray(out.astype(np.uint8), "RGBA")


def save_pixel_png(img: Image.Image, out_p: Path, colors: int = 64) -> int:
    ra = np.array(img.convert("RGBA"), dtype=np.uint8)
    ra[ra[:, :, 3] < 130, 3] = 0
    ra[ra[:, :, 3] >= 130, 3] = 255
    rgb_q = Image.fromarray(ra[:, :, :3], "RGB").quantize(
        colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
    ).convert("RGB")
    qa = np.dstack([np.array(rgb_q), ra[:, :, 3]])
    Image.fromarray(qa, "RGBA").save(out_p, optimize=True)
    return out_p.stat().st_size


def resize_clean(img: Image.Image, scale: float) -> Image.Image:
    nw = max(1, round(img.size[0] * scale))
    nh = max(1, round(img.size[1] * scale))
    return img.resize((nw, nh), Image.Resampling.LANCZOS)


def build_unified_mango() -> int:
    """Cut ALL Mango animations from ONE single unified sprite sheet so Mango NEVER mutates."""
    im = Image.open(MANGO_UNIFIED_SRC)
    w, h = im.size
    cw, ch = w / 4, h / 2
    cell_names = [
        "mango_walk_0", "mango_walk_1", "mango_walk_2", "mango_walk_3",
        "mango_study_0", "mango_study_1", "mango_talk_open", "mango_happy",
    ]
    raw_cells: dict[str, Image.Image] = {}
    for idx, name in enumerate(cell_names):
        r, c = divmod(idx, 4)
        cell = im.crop((round(c * cw), round(r * ch), round((c + 1) * cw), round((r + 1) * ch)))
        clean = remove_magenta(cell)
        bbox = clean.getbbox()
        if not bbox:
            raise RuntimeError(f"Empty Mango cell: {name}")
        raw_cells[name] = clean.crop(bbox)

    # Honest room scale: 48px standing height (matches 64px desk, 32px stool, 34px pillow!)
    ref_h = raw_cells["mango_walk_1"].size[1]
    scale = 48.0 / ref_h
    total = 0

    for name, trimmed in raw_cells.items():
        resized = resize_clean(trimmed, scale)
        sz = save_pixel_png(resized, OUT / f"{name}.png")
        total += sz
        print(f"  {name}.png: {trimmed.size} -> {resized.size} ({sz / 1024:.1f} KB)")

    # 1. Create mango_listen.png directly from downscaled mango_walk_1 (exact eye pixel sparkle!)
    walk1_sm = Image.open(OUT / "mango_walk_1.png").convert("RGBA")
    larr = np.array(walk1_sm, dtype=np.uint8)
    # Exact eye pixels from pixel map: left eye x=12..14,y=14..16; right eye x=23..25,y=14..16
    for cx, cy in [(13, 15), (24, 15)]:
        larr[cy, cx] = [255, 252, 224, 255]
        larr[cy - 1, cx] = [255, 218, 78, 255]
        larr[cy + 1, cx] = [255, 218, 78, 255]
        larr[cy, cx - 1] = [255, 218, 78, 255]
        larr[cy, cx + 1] = [255, 218, 78, 255]
    Image.fromarray(larr, "RGBA").save(OUT / "mango_listen.png", optimize=True)
    sz = (OUT / "mango_listen.png").stat().st_size
    total += sz
    print(f"  mango_listen.png (crisp 1px eye sparkle): {walk1_sm.size} ({sz / 1024:.1f} KB)")

    # 2. Create anthropomorphic LYING-IN-BED Mango directly from downscaled mango_walk_1!
    # Preserves 100% IDENTICAL head, ears, nose, whiskers, blush & 2-leaf bowtie — ONLY closes eyes (- -)
    sarr = np.array(walk1_sm, dtype=np.uint8)
    fur = np.array([255, 250, 238, 255], dtype=np.uint8)
    ink = np.array([74, 46, 26, 255], dtype=np.uint8)
    # Clear ONLY the two dark eye ovals (never touching nose at x=18..22, y=17..19!)
    sarr[13:18, 11:16] = fur
    sarr[13:18, 22:27] = fur
    # Draw crisp peaceful closed sleeping eye arcs (- -)
    sarr[16, 11:15] = ink
    sarr[16, 23:27] = ink
    # Keep head + 2-leaf tie + upper shoulders (rows 0..34) so sage plaid quilt tucks cleanly over body!
    sleep_im = Image.fromarray(sarr[:34, :], "RGBA")
    sleep_im.save(OUT / "mango_sleep_bed.png", optimize=True)
    sz = (OUT / "mango_sleep_bed.png").stat().st_size
    total += sz
    print(f"  mango_sleep_bed.png (unified pixel-crisp sleeping head): {sleep_im.size} ({sz / 1024:.1f} KB)")
    return total


def build_unified_kitten() -> int:
    """Keep Kitten strictly minimalist & realistic pet scale (~27px walking, ~22px curled nap)."""
    total = 0

    # 4-frame smooth kitten trot at realistic pet scale (27px tall!)
    w_im = Image.open(KITTEN_WALK_SRC)
    ww, wh = w_im.size
    cw = ww / 4
    w_cells = []
    for i in range(4):
        cell = w_im.crop((round(i * cw), 0, round((i + 1) * cw), wh))
        clean = remove_magenta(cell)
        w_cells.append(clean.crop(clean.getbbox()))
    w_scale = 27.0 / w_cells[0].size[1]
    for i, trimmed in enumerate(w_cells):
        resized = resize_clean(trimmed, w_scale)
        sz = save_pixel_png(resized, OUT / f"cat_walk_{i}.png")
        total += sz
        print(f"  cat_walk_{i}.png: {resized.size} ({sz / 1024:.1f} KB)")

    # Curled nap + alert sitting (same exact kitten, realistic pet scale!)
    p_im = Image.open(KITTEN_POSE_SRC)
    pw, ph = p_im.size
    pcw, pch = pw / 2, ph / 2
    pose_map = [(0, 0, "cat_nap"), (1, 0, "cat_alert")]  # row, col
    p_cells = {}
    for r, c, name in pose_map:
        cell = p_im.crop((round(c * pcw), round(r * pch), round((c + 1) * pcw), round((r + 1) * pch)))
        clean = remove_magenta(cell)
        p_cells[name] = clean.crop(clean.getbbox())
    p_scale = 30.0 / p_cells["cat_alert"].size[1]
    for name, trimmed in p_cells.items():
        resized = resize_clean(trimmed, p_scale)
        sz = save_pixel_png(resized, OUT / f"{name}.png")
        total += sz
        print(f"  {name}.png: {resized.size} ({sz / 1024:.1f} KB)")

    return total


def build_room_layers() -> int:
    """Prepare 320x240 Day/Night room + window cutout + REAL bed quilt blanket overlay + lamp glow."""
    day_320 = Image.open(DAY_SRC).convert("RGBA").resize((320, 240), Image.Resampling.LANCZOS)
    night_320 = Image.open(NIGHT_SRC).convert("RGBA").resize((320, 240), Image.Resampling.LANCZOS)

    darr = np.array(day_320, dtype=np.int16)
    narr = np.array(night_320, dtype=np.int16)

    # 1. Surgical 4-pane window glass cutout
    r, g, b = darr[:, :, 0], darr[:, :, 1], darr[:, :, 2]
    win_zone = np.zeros((240, 320), dtype=bool)
    win_zone[34:120, 50:136] = True
    sky_core = win_zone & (b > 200) & (g > 170) & (r < 195) & ((b - r) > 32)
    adj = np.zeros((240, 320), dtype=bool)
    adj[1:, :] |= sky_core[:-1, :]
    adj[:-1, :] |= sky_core[1:, :]
    adj[:, 1:] |= sky_core[:, :-1]
    adj[:, :-1] |= sky_core[:, 1:]
    sky_mask = sky_core | (adj & win_zone & (b > 170) & ((b - r) > 20) & (g > 145))

    day_out = darr.copy()
    night_out = narr.copy()
    day_out[sky_mask, 3] = 0
    night_out[sky_mask, 3] = 0

    total = 0
    for fname, arr in [("room_day.png", day_out), ("room_night.png", night_out)]:
        sz = save_pixel_png(Image.fromarray(arr.astype(np.uint8), "RGBA"), OUT / fname, colors=128)
        total += sz
        print(f"  {fname}: 320x240 ({sz / 1024:.1f} KB)")

    # 2. Extract SAGE GINGHAM QUILT + CREAM DUVET CUFF foreground layer (x=180..268, y=148..203)
    # Drawn OVER lying Mango's body so Mango is genuinely tucked INSIDE the quilt with head on pillow!
    qx0, qy0, qx1, qy1 = 180, 148, 268, 203
    q_day = day_out[qy0:qy1, qx0:qx1].copy()
    q_night = night_out[qy0:qy1, qx0:qx1].copy()

    # Build clean quilt-only alpha mask from day room:
    # Exclude beige wainscoting above quilt top edge AND exclude the right white pillow beyond the duvet cuff!
    qh, qw = qy1 - qy0, qx1 - qx0
    qmask = np.zeros((qh, qw), dtype=bool)
    # Quilt & cream duvet cuff occupy a clean slightly-curved polygon inside local [0..88, 0..55]
    # Left blanket edge x_local=2..72 (world 182..252), folded cream duvet cuff slants slightly x_local=66..82 (world 246..262)
    for ly in range(qh):
        for lx in range(qw):
            # Top edge of blanket sits cleanly below wainscoting (ly=5) so zero beige wall peeks above!
            top_y = 5 if lx < 68 else 5 + int((lx - 68) * 0.22)
            # Right edge of duvet cuff slants neatly along the pillow contact line
            right_x = int(70 + max(0, ly - 5) * 0.34)
            if ly >= top_y and ly <= 51 and lx >= 2 and lx <= right_x:
                qmask[ly, lx] = True

    for fname, qarr in [("bed_quilt_day.png", q_day), ("bed_quilt_night.png", q_night)]:
        qarr[~qmask, 3] = 0
        sz = save_pixel_png(Image.fromarray(qarr.astype(np.uint8), "RGBA"), OUT / fname, colors=64)
        total += sz
        print(f"  {fname}: {qw}x{qh} ({sz / 1024:.1f} KB)")

    # 3. Warm glowing lamp patch for daytime Rain / Snow
    lamp_patch = night_out[90:158, 36:86].copy()
    yy, xx = np.mgrid[0:68, 0:50]
    dist = np.sqrt(((xx - 27) / 24.0) ** 2 + ((yy - 24) / 34.0) ** 2)
    alpha_f = np.clip((1.0 - dist) * 1.45, 0.0, 1.0)
    lamp_patch[:, :, 3] = (alpha_f * (lamp_patch[:, :, 3] / 255.0) * 255.0).astype(np.uint8)
    p_lamp = OUT / "lamp_glow_patch.png"
    Image.fromarray(lamp_patch.astype(np.uint8), "RGBA").save(p_lamp, optimize=True)
    total += p_lamp.stat().st_size
    return total


def main() -> None:
    for old in OUT.glob("*.png"):
        old.unlink()
    total = 0
    total += build_unified_mango()
    total += build_unified_kitten()
    total += build_room_layers()
    print(f"GRAND TOTAL UNIFIED ASSET BUDGET: {total / 1024:.1f} KB / 8,192 KB ESP32-S3 Flash!")


if __name__ == "__main__":
    main()
