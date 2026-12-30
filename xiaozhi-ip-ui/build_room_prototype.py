"""Build standalone offline HTML prototype for 知间 Mango & 小猫 Full-Bleed 45° Isometric Pixel Room (320x240).

Fixes all 4 previous issues:
1. FULL-BLEED 320x240 isometric room (SX=24, SY=12, OX=160, OY=76) — fills 100% edge-to-edge with warm
   pixel-textured wood planks, beadboard walls, AO shadows & cozy furniture (ZERO dead void corners!).
2. GENUINELY SEATED Study Mango (mango_sit_study_0/1) sitting squarely on the chair pad behind the desk.
3. STRAIGHT, SYMMETRIC (0° non-crooked!) Anthropomorphic Sleeping Head resting on the plush white pillow
   tucked cleanly UNDER the 3D sage gingham quilt blanket.
4. VARIED Play Choreography on the rug: Feather Cat-Teaser Wand (逗猫棒) play with Kitten -> Yarn-Ball
   Rolling & Chasing -> Cozy Rug Rest & Purr (NO repetitive pogo-jumping!).
Strictly 3 physical buttons (no touchscreen) & single unified Mango model throughout.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
LOGO_SVG = ROOT / "public" / "assets" / "brand" / "logo" / "zhijian-mark.svg"
OUT_HTML = Path(__file__).resolve().parent / "mango_room_prototype.html"

ASSET_KEYS = [
    "iso_room_day",
    "iso_room_night",
    "iso_desk_day",
    "iso_desk_night",
    "iso_quilt_day",
    "iso_quilt_night",
    "iso_fg_day",
    "iso_fg_night",
    "mango_walk_0",
    "mango_walk_1",
    "mango_walk_2",
    "mango_walk_3",
    "mango_sit_study_0",
    "mango_sit_study_1",
    "mango_sit_smile",
    "mango_sit_tv",
    "mango_sit_idle",
    "mango_sit_talk",
    "mango_sit_listen",
    "mango_sit_happy",
    "mango_bed_idle",
    "mango_bed_listen",
    "mango_bed_talk",
    "mango_bed_happy",
    "mango_talk_open",
    "mango_happy",
    "mango_listen",
    "mango_sleep_bed",
    "cat_walk_0",
    "cat_walk_1",
    "cat_walk_2",
    "cat_walk_3",
    "cat_nap",
    "cat_alert",
]


ASSET_KEYS_2X = [
    "iso2x_room_day",
    "iso2x_room_night",
    "iso2x_desk_day",
    "iso2x_desk_night",
    "iso2x_quilt_day",
    "iso2x_quilt_night",
    "iso2x_fg_day",
    "iso2x_fg_night",
    "px2_mango_walk_0",
    "px2_mango_walk_1",
    "px2_mango_walk_2",
    "px2_mango_walk_3",
    "px2_mango_sit_study_0",
    "px2_mango_sit_study_1",
    "px2_mango_sit_smile",
    "px2_mango_sit_tv",
    "px2_mango_sit_idle",
    "px2_mango_sit_talk",
    "px2_mango_sit_listen",
    "px2_mango_sit_happy",
    "px2_mango_bed_idle",
    "px2_mango_bed_listen",
    "px2_mango_bed_talk",
    "px2_mango_bed_happy",
    "px2_mango_talk_open",
    "px2_mango_happy",
    "px2_mango_listen",
    "px2_mango_sleep_bed",
    "px2_cat_walk_0",
    "px2_cat_walk_1",
    "px2_cat_walk_2",
    "px2_cat_walk_3",
    "px2_cat_nap",
    "px2_cat_alert",
]


def encode_file(path: Path, mime: str) -> str:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def build() -> None:
    sprites = {}
    total_raw_1x = 0
    for key in ASSET_KEYS:
        p = ASSETS_DIR / f"{key}.png"
        if not p.exists():
            raise FileNotFoundError(f"Missing asset: {p}. Run prepare_hd_pixel_assets.py & prepare_iso_pixel_assets.py first.")
        total_raw_1x += p.stat().st_size
        sprites[key] = encode_file(p, "image/png")

    total_raw_2x = 0
    for key in ASSET_KEYS_2X:
        p = ASSETS_DIR / f"{key}.png"
        if not p.exists():
            raise FileNotFoundError(f"Missing 2x asset: {p}. Run prepare_iso_2x_assets.py first.")
        total_raw_2x += p.stat().st_size
        sprites[key] = encode_file(p, "image/png")

    mark_uri = encode_file(LOGO_SVG, "image/svg+xml") if LOGO_SVG.exists() else ""
    html = HTML_TEMPLATE.replace("__ASSETS_JSON__", json.dumps(sprites, ensure_ascii=False))
    html = html.replace("__MARK_URI__", mark_uri)
    html = html.replace("__FLASH_2X_KB__", f"{total_raw_2x / 1024:.0f}")
    html = html.replace("__FLASH_1X_KB__", f"{total_raw_1x / 1024:.0f}")
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"Wrote {OUT_HTML} ({OUT_HTML.stat().st_size / 1024:.1f} KB, Flash 2x: {total_raw_2x / 1024:.1f} KB / 1x: {total_raw_1x / 1024:.1f} KB)")


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>知间 Mango &amp; 小猫 · 满屏 45° 等轴测像素小屋（320×240 · 无触控）</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@600;700&family=Noto+Sans+SC:wght@400;500;600;700&display=swap" rel="stylesheet" />
  <style>
    :root {
      --studio-bg: #ede7dc;
      --studio-paper: #f8f6f0;
      --studio-ink: #25362c;
      --studio-muted: #5a6c60;
      --studio-accent: #365c49;
      --studio-accent-soft: #e3ede4;
      --studio-line: rgba(54, 92, 73, 0.14);
      --studio-shadow: 0 24px 56px rgba(30, 44, 36, 0.13), 0 4px 12px rgba(30, 44, 36, 0.05);
      --font-display: "LXGW WenKai", "Noto Serif SC", "Songti SC", serif;
      --font-body: "Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }

    body {
      min-height: 100vh;
      font-family: var(--font-body);
      color: var(--studio-ink);
      background:
        radial-gradient(88% 52% at 12% 0%, rgba(227, 237, 228, 0.78) 0%, transparent 56%),
        radial-gradient(76% 48% at 90% 8%, rgba(247, 230, 220, 0.74) 0%, transparent 54%),
        var(--studio-bg);
      padding: 24px 22px 44px;
      -webkit-font-smoothing: antialiased;
    }

    .page { max-width: 1220px; margin: 0 auto; }

    .masthead {
      display: flex; align-items: flex-end; justify-content: space-between;
      gap: 18px; padding-bottom: 16px; border-bottom: 1px solid var(--studio-line);
      margin-bottom: 24px; flex-wrap: wrap;
    }
    .brand-lockup { display: flex; align-items: center; gap: 14px; }
    .brand-badge {
      width: 44px; height: 44px; border-radius: 14px;
      background: var(--studio-paper); border: 1px solid var(--studio-line);
      display: grid; place-items: center;
      box-shadow: 0 6px 16px rgba(37, 54, 44, 0.08);
    }
    .brand-badge img { width: 28px; height: 28px; }
    .masthead h1 { font-family: var(--font-display); font-size: 23px; font-weight: 700; letter-spacing: 0.02em; }
    .masthead .subtitle { font-size: 13px; color: var(--studio-muted); margin-top: 3px; }
    .spec-pills { display: flex; flex-wrap: wrap; gap: 8px; }
    .spec-pill {
      font-size: 12px; padding: 5px 11px; border-radius: 999px;
      background: rgba(255, 255, 255, 0.8); border: 1px solid var(--studio-line);
      color: var(--studio-muted); font-weight: 500;
    }
    .spec-pill strong { color: var(--studio-accent); font-weight: 600; }

    .workspace {
      display: grid;
      grid-template-columns: minmax(480px, 1.18fr) minmax(360px, 0.82fr);
      gap: 24px; align-items: start;
    }
    @media (max-width: 980px) { .workspace { grid-template-columns: 1fr; } }

    .stage-card {
      background: linear-gradient(160deg, rgba(255, 255, 255, 0.88) 0%, rgba(248, 246, 240, 0.95) 100%);
      border: 1px solid rgba(255, 255, 255, 0.92);
      border-radius: 28px; padding: 20px 22px;
      box-shadow: var(--studio-shadow);
      display: flex; flex-direction: column; align-items: center;
      position: relative; overflow: hidden;
    }
    .stage-card::before {
      content: ""; position: absolute; inset: 0;
      background-image: radial-gradient(rgba(54, 92, 73, 0.065) 1px, transparent 1px);
      background-size: 18px 18px; pointer-events: none;
    }

    .stage-toolbar {
      position: relative; z-index: 2; width: 100%;
      display: flex; justify-content: space-between; align-items: center;
      gap: 8px; flex-wrap: wrap; margin-bottom: 18px;
    }
    .seg-group {
      display: inline-flex; background: rgba(37, 54, 44, 0.06);
      border-radius: 11px; padding: 3px; gap: 2px;
    }
    .seg-btn {
      border: none; background: transparent; color: var(--studio-muted);
      font-family: var(--font-body); font-size: 11.5px; font-weight: 500;
      padding: 5px 9px; border-radius: 8px; cursor: pointer; white-space: nowrap;
      transition: all 160ms ease;
    }
    .seg-btn.active {
      background: #ffffff; color: var(--studio-ink); font-weight: 600;
      box-shadow: 0 2px 7px rgba(37, 54, 44, 0.1);
    }

    .device-stage {
      position: relative; z-index: 2; min-height: 455px; width: 100%;
      display: flex; flex-direction: column; align-items: center; justify-content: center;
      padding: 10px 10px 6px;
    }
    .scale-wrap { transition: transform 260ms cubic-bezier(0.22, 1, 0.36, 1); transform-origin: center center; }
    .scale-wrap.zoom-lg { transform: scale(1.42); margin: 54px 0; }
    .scale-wrap.zoom-1x { transform: scale(1); margin: 6px 0; }
    @media (max-width: 680px) { .scale-wrap.zoom-lg { transform: scale(1.04); margin: 12px 0; } }

    .hw-shell {
      position: relative; border-radius: 26px; padding: 16px 26px 16px 20px;
      display: flex; align-items: center; gap: 12px; user-select: none;
      transition: all 280ms ease;
    }
    .hw-shell.shell-cream {
      background: linear-gradient(155deg, #f7f3ea 0%, #e7e0d2 100%);
      border: 1.5px solid #fefcf7;
      box-shadow:
        0 26px 46px rgba(35, 48, 40, 0.22),
        0 6px 14px rgba(35, 48, 40, 0.12),
        inset 0 2px 3px rgba(255, 255, 255, 0.9),
        inset 0 -3px 6px rgba(84, 72, 54, 0.12);
    }
    .hw-shell.shell-charcoal {
      background: linear-gradient(155deg, #313b36 0%, #1e2622 100%);
      border: 1.5px solid #44524b;
      box-shadow:
        0 28px 50px rgba(12, 20, 16, 0.44),
        0 6px 16px rgba(12, 20, 16, 0.28),
        inset 0 1.5px 2px rgba(255, 255, 255, 0.14),
        inset 0 -3px 6px rgba(0, 0, 0, 0.36);
    }

    .hw-side-strip {
      display: flex; flex-direction: column; align-items: center; justify-content: space-between;
      height: 234px; padding: 6px 0;
    }
    .hw-lens {
      width: 12px; height: 12px; border-radius: 50%;
      background: radial-gradient(circle at 38% 35%, #55687a 0%, #182026 54%, #0b0f12 100%);
      box-shadow: inset 0 1px 2px rgba(255, 255, 255, 0.28), 0 0 0 2px rgba(0, 0, 0, 0.12);
    }
    .hw-brand-vert {
      writing-mode: vertical-rl; transform: rotate(180deg);
      font-family: var(--font-display); font-size: 9px; letter-spacing: 0.24em;
      color: #5a5041; opacity: 0.56;
    }
    .shell-charcoal .hw-brand-vert { color: #b7c4ba; }
    .hw-led {
      width: 7px; height: 7px; border-radius: 50%;
      background: #6da483; box-shadow: 0 0 8px rgba(109, 164, 131, 0.85);
      transition: all 220ms ease;
    }
    .hw-led.led-listen { background: #46c07d; box-shadow: 0 0 10px rgba(70, 192, 125, 0.95); animation: ledBeat 1s infinite; }
    .hw-led.led-think { background: #e8a483; box-shadow: 0 0 10px rgba(232, 164, 131, 0.95); animation: ledBeat 0.75s infinite; }
    .hw-led.led-care { background: #e3866c; box-shadow: 0 0 11px rgba(227, 134, 108, 0.95); animation: ledBeat 1.5s infinite; }
    .hw-led.led-night { background: #f2be6b; box-shadow: 0 0 9px rgba(242, 190, 107, 0.8); }
    @keyframes ledBeat { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.42; transform: scale(0.84); } }

    .hw-top-buttons { position: absolute; top: -8px; right: 52px; display: flex; gap: 10px; }
    .hw-btn { height: 8px; border: none; border-radius: 4px 4px 0 0; cursor: pointer; position: relative; transition: transform 100ms ease; }
    .hw-btn:active { transform: translateY(2px); }
    .hw-btn-boot { width: 34px; background: linear-gradient(90deg, #5d856f 0%, #365c49 100%); box-shadow: 0 -2px 4px rgba(0, 0, 0, 0.16); }
    .hw-btn-vol { width: 22px; background: linear-gradient(90deg, #bbb4a7 0%, #9c9587 100%); box-shadow: 0 -2px 3px rgba(0, 0, 0, 0.14); }
    .shell-charcoal .hw-btn-vol { background: linear-gradient(90deg, #57655e 0%, #3d4943 100%); }
    .hw-btn::after {
      content: attr(data-tip); position: absolute; bottom: 13px; left: 50%; transform: translateX(-50%);
      white-space: nowrap; font-size: 10px; padding: 3px 7px; border-radius: 6px;
      background: rgba(37, 54, 44, 0.92); color: #f8f6f0;
      opacity: 0; pointer-events: none; transition: opacity 140ms ease;
    }
    .hw-btn:hover::after { opacity: 1; }

    .hw-speaker-vert {
      display: flex; flex-direction: column; gap: 5px; opacity: 0.4;
      position: absolute; right: 10px; top: 50%; transform: translateY(-50%);
    }
    .hw-speaker-vert span { width: 4px; height: 4px; border-radius: 50%; background: #4f473c; }
    .shell-charcoal .hw-speaker-vert span { background: #0c100e; }

    .lcd-bezel {
      background: #141816; padding: 7px; border-radius: 14px;
      box-shadow: inset 0 2px 6px rgba(0, 0, 0, 0.68); position: relative;
    }
    .lcd-bezel::after {
      content: ""; position: absolute; inset: 7px; border-radius: 8px;
      background: linear-gradient(132deg, rgba(255, 255, 255, 0.08) 0%, transparent 25%, transparent 82%, rgba(255, 255, 255, 0.03) 100%);
      pointer-events: none; z-index: 30;
    }

    .lcd-screen {
      width: 320px; height: 240px; border-radius: 8px;
      overflow: hidden; position: relative; background: #1e2724;
    }
    #roomCanvas {
      width: 320px; height: 240px; display: block;
      image-rendering: pixelated; image-rendering: crisp-edges;
    }

    .lcd-hud {
      position: absolute; top: 5px; left: 6px; right: 6px;
      display: flex; align-items: center; justify-content: space-between;
      pointer-events: none; z-index: 10;
    }
    .hud-pill {
      display: inline-flex; align-items: center; gap: 4px;
      padding: 2px 7px; border-radius: 6px;
      font-size: 9.5px; font-weight: 600; line-height: 1.25;
      background: rgba(252, 249, 241, 0.88); color: #2c3d32;
      border: 1px solid rgba(74, 46, 26, 0.25);
      box-shadow: 0 2px 0 rgba(48, 34, 24, 0.14);
      transition: all 220ms ease;
    }
    .lcd-screen.is-night .hud-pill {
      background: rgba(24, 32, 36, 0.86); color: #f3e9d2;
      border-color: rgba(242, 198, 122, 0.36);
      box-shadow: 0 2px 0 rgba(8, 12, 16, 0.38);
    }
    .hud-pill.tone-listen { background: #365c49 !important; color: #ffffff !important; border-color: #243f31 !important; }
    .hud-pill.tone-mcp { background: #f6e1d3 !important; color: #7c4531 !important; border-color: #c58d72 !important; }
    .hud-dot { width: 5px; height: 5px; border-radius: 1px; background: currentColor; animation: dotBlink 1s steps(2) infinite; }
    @keyframes dotBlink { 0%, 100% { opacity: 1; } 50% { opacity: 0.25; } }
    .hud-mark { width: 10px; height: 10px; border-radius: 2px; vertical-align: -1px; }
    .hud-right { display: inline-flex; align-items: center; gap: 5px; }
    .bat-box {
      display: inline-flex; align-items: stretch; width: 15px; height: 8px;
      border: 1.2px solid currentColor; border-radius: 2px; padding: 1px; position: relative;
    }
    .bat-box::after {
      content: ""; position: absolute; right: -2.4px; top: 1.5px;
      width: 1.6px; height: 3px; background: currentColor; border-radius: 0 1px 1px 0;
    }
    .bat-bar { display: block; width: 78%; height: 100%; background: #5a946e; }
    .lcd-screen.is-night .bat-bar { background: #a8d4b2; }

    .speech-layer { position: absolute; inset: 0; pointer-events: none; z-index: 14; }
    .speech-bubble {
      position: absolute;
      background: rgba(255, 252, 245, 0.96); color: #2b241d;
      border: 2px solid #4a2e1a; border-radius: 10px;
      padding: 6px 10px;
      box-shadow: 0 3px 0 rgba(74, 46, 26, 0.22);
      font-size: 11px; line-height: 1.44;
      opacity: 0; transform: translateY(5px) scale(0.96);
      transition: opacity 160ms ease, transform 180ms cubic-bezier(0.22, 1, 0.36, 1);
    }
    .speech-bubble.visible { opacity: 1; transform: translateY(0) scale(1); }
    .lcd-screen.is-night .speech-bubble {
      background: rgba(34, 45, 42, 0.95); color: #f3eedf;
      border-color: #d6b687; box-shadow: 0 3px 0 rgba(8, 12, 14, 0.48);
    }

    .bubble-tail { position: absolute; bottom: -8px; width: 10px; height: 8px; overflow: hidden; }
    .bubble-tail::before {
      content: ""; position: absolute; top: -5px; left: 1px; width: 8px; height: 8px;
      transform: rotate(45deg); border-right: 2px solid #4a2e1a; border-bottom: 2px solid #4a2e1a;
      background: #fffcf5;
    }
    /* Side-mounted tails so bubbles NEVER cover Mango's face at desk or bed! */
    .speech-bubble.dir-right .bubble-tail {
      bottom: auto; left: -8px !important; width: 8px; height: 10px;
    }
    .speech-bubble.dir-right .bubble-tail::before {
      top: 1px; left: 3px; border: none;
      border-left: 2px solid #4a2e1a; border-bottom: 2px solid #4a2e1a;
    }
    .speech-bubble.dir-left .bubble-tail {
      bottom: auto; left: auto !important; right: -8px; width: 8px; height: 10px;
    }
    .speech-bubble.dir-left .bubble-tail::before {
      top: 1px; left: -3px; border: none;
      border-right: 2px solid #4a2e1a; border-top: 2px solid #4a2e1a;
    }
    .lcd-screen.is-night .bubble-tail::before { background: #222d2a; border-color: #d6b687; }

    .thought-dots { position: absolute; bottom: -14px; display: none; flex-direction: column; align-items: center; gap: 2px; }
    .speech-bubble.dir-right .thought-dots {
      bottom: auto; left: -16px !important; flex-direction: row-reverse;
    }
    .speech-bubble.dir-left .thought-dots {
      bottom: auto; left: auto !important; right: -16px; flex-direction: row;
    }
    .speech-bubble.is-thought .bubble-tail { display: none; }
    .speech-bubble.is-thought .thought-dots { display: flex; }
    .thought-dots span { display: block; border-radius: 50%; background: #fffcf5; border: 1.5px solid #4a2e1a; }
    .lcd-screen.is-night .thought-dots span { background: #222d2a; border-color: #d6b687; }
    .thought-dots span:nth-child(1) { width: 7px; height: 7px; }
    .thought-dots span:nth-child(2) { width: 4.5px; height: 4.5px; }

    .bubble-kicker { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 9.5px; font-weight: 700; color: #365c49; margin-bottom: 2px; }
    .lcd-screen.is-night .bubble-kicker { color: #b7dbb8; }
    .speech-bubble.style-care .bubble-kicker { color: #9c5338; }
    .lcd-screen.is-night .speech-bubble.style-care .bubble-kicker { color: #f2bba0; }
    .bubble-text { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; word-break: break-word; }

    .px-wave { display: inline-flex; align-items: center; gap: 3px; height: 14px; margin-right: 6px; }
    .px-wave span { width: 3px; background: #365c49; border-radius: 1px; animation: pxWave 0.72s steps(3) infinite; }
    .lcd-screen.is-night .px-wave span { background: #a8d4b2; }
    .px-wave span:nth-child(1) { height: 6px; animation-delay: 0s; }
    .px-wave span:nth-child(2) { height: 12px; animation-delay: 0.12s; }
    .px-wave span:nth-child(3) { height: 14px; animation-delay: 0.24s; }
    .px-wave span:nth-child(4) { height: 9px; animation-delay: 0.36s; }
    .px-wave span:nth-child(5) { height: 7px; animation-delay: 0.18s; }
    @keyframes pxWave { 0%, 100% { transform: scaleY(0.45); } 50% { transform: scaleY(1); } }

    .mcp-chips { display: flex; gap: 4px; margin-top: 4px; flex-wrap: wrap; }
    .mcp-chip { font-size: 9px; padding: 1px 5px; border-radius: 4px; background: rgba(54, 92, 73, 0.12); color: #365c49; font-weight: 600; }
    .lcd-screen.is-night .mcp-chip { background: rgba(168, 212, 178, 0.16); color: #c7e6cc; }

    .lcd-settings {
      position: absolute; inset: 28px 14px 10px;
      background: rgba(250, 247, 239, 0.96); border: 2px solid #4a2e1a; border-radius: 10px;
      padding: 6px 8px; display: none; flex-direction: column; gap: 3px; z-index: 22;
      box-shadow: 0 4px 16px rgba(20, 28, 24, 0.28); pointer-events: none;
    }
    .lcd-screen.is-night .lcd-settings { background: rgba(28, 39, 36, 0.96); border-color: #d6b687; color: #f3eedf; }
    .lcd-settings.open { display: flex; }
    .settings-head { display: flex; justify-content: space-between; font-size: 11px; font-weight: 700; padding-bottom: 4px; border-bottom: 1px solid rgba(74, 46, 26, 0.18); color: #365c49; }
    .lcd-screen.is-night .settings-head { color: #b7dbb8; border-color: rgba(214, 182, 135, 0.24); }
    .settings-row { display: flex; justify-content: space-between; align-items: center; padding: 3.5px 7px; border-radius: 6px; font-size: 10.5px; }
    .settings-row.selected { background: #365c49; color: #ffffff; font-weight: 600; }
    .lcd-screen.is-night .settings-row.selected { background: #a8d4b2; color: #1d3025; }

    .lcd-toast {
      position: absolute; bottom: 8px; left: 50%; transform: translateX(-50%) translateY(6px);
      background: rgba(34, 46, 38, 0.92); color: #faf7ef; padding: 3px 10px; border-radius: 999px;
      font-size: 10px; font-weight: 600; opacity: 0; pointer-events: none; transition: all 170ms ease; z-index: 26; white-space: nowrap;
    }
    .lcd-toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }

    .hw-hint { position: relative; z-index: 2; margin-top: 10px; font-size: 12px; color: var(--studio-muted); text-align: center; line-height: 1.5; }
    .hw-hint strong { color: var(--studio-ink); }

    .controls-col { display: flex; flex-direction: column; gap: 14px; }
    .panel {
      background: rgba(255, 255, 255, 0.85); border: 1px solid rgba(255, 255, 255, 0.95);
      border-radius: 20px; padding: 15px 17px;
      box-shadow: 0 10px 26px rgba(37, 54, 44, 0.07);
    }
    .panel-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
    .panel-title { font-family: var(--font-display); font-size: 15.5px; font-weight: 700; color: var(--studio-ink); }
    .panel-sub { font-size: 11px; color: var(--studio-muted); margin-top: 1px; }

    .demo-btn {
      border: none; border-radius: 10px; background: var(--studio-accent); color: #ffffff;
      font-family: var(--font-body); font-size: 12px; font-weight: 600;
      padding: 7px 12px; cursor: pointer; white-space: nowrap;
      transition: transform 120ms ease, background 150ms ease;
    }
    .demo-btn:hover { background: #2b4b3b; }
    .demo-btn:active { transform: scale(0.97); }
    .demo-btn.playing { background: #b86843; }

    .chip-row { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 7px; margin-bottom: 8px; }
    .chip-row.cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    .chip-row:last-child { margin-bottom: 0; }
    .chip-btn {
      border: 1px solid var(--studio-line); background: var(--studio-paper);
      border-radius: 11px; padding: 7px 6px; font-family: var(--font-body);
      font-size: 11.5px; font-weight: 600; color: var(--studio-ink); cursor: pointer;
      display: flex; flex-direction: column; align-items: center; gap: 2px;
      transition: all 150ms ease;
    }
    .chip-btn small { font-size: 9.5px; font-weight: 400; color: var(--studio-muted); }
    .chip-btn:hover { border-color: rgba(54, 92, 73, 0.45); transform: translateY(-1px); }
    .chip-btn.active { background: var(--studio-accent-soft); border-color: var(--studio-accent); box-shadow: 0 3px 10px rgba(54, 92, 73, 0.12); }

    .state-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }
    .state-btn {
      text-align: left; border: 1px solid var(--studio-line); background: var(--studio-paper);
      border-radius: 12px; padding: 8px 10px; cursor: pointer; font-family: var(--font-body);
      transition: all 150ms ease;
    }
    .state-btn:hover { border-color: rgba(54, 92, 73, 0.42); transform: translateY(-1px); }
    .state-btn.active { background: var(--studio-accent-soft); border-color: var(--studio-accent); }
    .state-btn .st-top { display: flex; justify-content: space-between; align-items: center; font-size: 12.5px; font-weight: 600; }
    .state-btn .st-tag { font-size: 9.5px; padding: 1px 5px; border-radius: 999px; background: rgba(54, 92, 73, 0.1); color: var(--studio-accent); }
    .state-btn .st-desc { font-size: 10.5px; color: var(--studio-muted); margin-top: 2px; }

    .spec-list { display: grid; gap: 6px; font-size: 11.5px; color: var(--studio-muted); line-height: 1.48; }
    .spec-item {
      display: grid; grid-template-columns: 78px 1fr; gap: 8px;
      padding: 6px 9px; border-radius: 10px;
      background: var(--studio-paper); border: 1px solid rgba(54, 92, 73, 0.08);
    }
    .spec-item strong { color: var(--studio-ink); }
    .spec-item code { font-size: 10.5px; padding: 1px 4px; border-radius: 4px; background: rgba(54, 92, 73, 0.09); color: var(--studio-accent); }
  </style>
</head>
<body>
  <div class="page">
    <header class="masthead">
      <div class="brand-lockup">
        <div class="brand-badge"><img src="__MARK_URI__" alt="知间" /></div>
        <div>
          <h1>知间 Mango &amp; 小猫 · 满屏 45° 等轴测像素小屋</h1>
          <div class="subtitle">100% 满屏像素木地板与墙面（零黑边留白）· 真坐姿写字 · 端正平躺盖被 · 逗猫棒/滚球/小憩多段玩耍</div>
        </div>
      </div>
      <div class="spec-pills">
        <span class="spec-pill">满屏构图 <strong>100% 铺满 320×240</strong></span>
        <span class="spec-pill">输入 <strong>仅 3 实体键（无触控）</strong></span>
        <span class="spec-pill">Flash 实测 <strong id="flashBadge">__FLASH_2X_KB__ KB / 8 MB</strong></span>
      </div>
    </header>

    <main class="workspace">
      <section class="stage-card">
        <div class="stage-toolbar">
          <div class="seg-group">
            <button class="seg-btn active" id="btnDay" onclick="setTimeMode('day')">☀️ 白天</button>
            <button class="seg-btn" id="btnDusk" onclick="setTimeMode('dusk')">🌇 黄昏</button>
            <button class="seg-btn" id="btnNight" onclick="setTimeMode('night')">🌙 暖灯夜晚</button>
          </div>
          <div class="seg-group">
            <button class="seg-btn active" id="btnPx2x" onclick="setPixelMode('2x')">2× 复古像素</button>
            <button class="seg-btn" id="btnPx1x" onclick="setPixelMode('1x')">1× 细腻</button>
          </div>
          <div class="seg-group">
            <button class="seg-btn active" id="btnShellCream" onclick="setShell('cream')">暖白壳</button>
            <button class="seg-btn" id="btnShellDark" onclick="setShell('charcoal')">墨炭壳</button>
          </div>
          <div class="seg-group">
            <button class="seg-btn active" id="btnZoomLg" onclick="setZoom('lg')">放大预览</button>
            <button class="seg-btn" id="btnZoom1x" onclick="setZoom('1x')">1:1 像素</button>
          </div>
        </div>

        <div class="device-stage">
          <div class="scale-wrap zoom-lg" id="scaleWrap">
            <div class="hw-shell shell-cream" id="hwShell">
              <div class="hw-top-buttons">
                <button class="hw-btn hw-btn-boot" data-tip="绿键：单击对话/确认 · 双击进设置" onclick="handleBootClick()" ondblclick="handleBootDblClick()"></button>
                <button class="hw-btn hw-btn-vol" data-tip="灰键 +：调大音量 / 菜单上移" onclick="handleVol(+1)"></button>
                <button class="hw-btn hw-btn-vol" data-tip="灰键 -：调小音量 / 菜单下移" onclick="handleVol(-1)"></button>
              </div>

              <div class="hw-side-strip">
                <div class="hw-lens" title="2.0寸板载摄像头"></div>
                <div class="hw-brand-vert">ZHIJIAN · MANGO</div>
                <div class="hw-led" id="hwLed"></div>
              </div>

              <div class="lcd-bezel">
                <div class="lcd-screen" id="lcdScreen">
                  <canvas id="roomCanvas" width="320" height="240"></canvas>

                  <div class="lcd-hud">
                    <div class="hud-pill" id="hudLeft">
                      <span id="hudClockText">14:25 · 晴 22°</span>
                    </div>
                    <div class="hud-pill hud-right">
                      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round">
                        <path d="M5 12.55a11 11 0 0 1 14.08 0" />
                        <path d="M8.53 16.11a6 6 0 0 1 6.95 0" />
                        <circle cx="12" cy="19.5" r="1.3" fill="currentColor" stroke="none" />
                      </svg>
                      <span class="bat-box"><span class="bat-bar"></span></span>
                    </div>
                  </div>

                  <div class="speech-layer">
                    <div class="speech-bubble" id="speechBubble">
                      <div id="bubbleContent"></div>
                      <div class="bubble-tail" id="bubbleTail"></div>
                      <div class="thought-dots" id="thoughtDots"><span></span><span></span></div>
                    </div>
                  </div>

                  <div class="lcd-settings" id="lcdSettings">
                    <div class="settings-head">
                      <span>知间小屋设置</span>
                      <span style="font-size:9px;opacity:0.75;">灰键选 · 绿键确认</span>
                    </div>
                    <div id="settingsList"></div>
                  </div>

                  <div class="lcd-toast" id="lcdToast">音量 70%</div>
                </div>
              </div>

              <div class="hw-speaker-vert">
                <span></span><span></span><span></span><span></span><span></span><span></span>
              </div>
            </div>
          </div>
        </div>

        <p class="hw-hint">
          纯物理三键设备（无触控）：<strong>顶部绿键</strong> 单击对话/确认、双击开关设置；<strong>两个灰键</strong> 调音量或切菜单
        </p>
      </section>

      <section class="controls-col">
        <div class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">预览调试 · 天气与定时作息模拟</div>
              <div class="panel-sub">休闲模式只保留「坐扶手椅看复古小电视 ↔ 地毯坐下安静撸猫小憩」两段动作</div>
            </div>
            <button class="demo-btn" id="btnAutoStory" onclick="toggleStory()">▶ 演练小屋一天</button>
          </div>

          <div class="chip-row" id="weatherRow">
            <button class="chip-btn active" data-weather="sunny" onclick="setWeather('sunny')">☀️ 晴天<small>暖阳斜照</small></button>
            <button class="chip-btn" data-weather="cloudy" onclick="setWeather('cloudy')">⛅ 多云<small>柔和天光</small></button>
            <button class="chip-btn" data-weather="rain" onclick="setWeather('rain')">🌧️ 下雨<small>雨丝+亮灯</small></button>
            <button class="chip-btn" data-weather="snow" onclick="setWeather('snow')">❄️ 下雪<small>飘雪+暖屋</small></button>
          </div>

          <div class="chip-row cols-3" id="activityRow">
            <button class="chip-btn active" data-act="study" onclick="setActivity('study')">📖 书桌学习<small>坐椅伏案写字</small></button>
            <button class="chip-btn" data-act="play" onclick="setActivity('play')">📺 休闲时光<small>坐椅看电视 / 撸猫</small></button>
            <button class="chip-btn" data-act="sleep" onclick="setActivity('sleep')">💤 躺床睡觉<small>端正枕枕头盖被</small></button>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">预览调试 · 语音对话事件</div>
              <div class="panel-sub">全程唯一统一 Mango 形象，只微调眼神、张嘴和气泡</div>
            </div>
          </div>
          <div class="state-grid" id="stateGrid"></div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">本轮按你要求逐项改好的 4 处细节</div>
            </div>
          </div>
          <div class="spec-list">
            <div class="spec-item">
              <strong>合理分区</strong>
              <div>全屋只留 3 处自然绿植（后角琴叶榕 / 窗台雏菊 / 高架绿萝），左侧沿墙排齐复古小电视边柜与杂志筐，右侧沿墙排齐大床、闹钟柜、暖光书柜与猫咪角，中心大客厅地毯配面向电视的单人扶手椅和小茶几</div>
            </div>
            <div class="spec-item">
              <strong>真正坐着</strong>
              <div>书桌学习与聊天全程保持双脚前收的坐姿，稳稳坐在绿色椅垫上，侧向气泡自动避开人脸与窗景</div>
            </div>
            <div class="spec-item">
              <strong>自然卧睡</strong>
              <div>睡觉时端正枕在枕头上盖被安睡；被唤醒对话时直接坐在床上靠着枕头回答，聊完再躺回被窝；起床则顺势坐床沿再下地走动</div>
            </div>
            <div class="spec-item">
              <strong>自然休闲</strong>
              <div>休闲模式只留两个动作：正对复古小电视以 3/4 侧背影安心看剧（唤醒时自动下椅子走到地毯上正面回话），以及在地毯上安静垂手陪打呼噜的小猫</div>
            </div>
          </div>
        </div>
      </section>
    </main>
  </div>

  <script>
    const ASSET_URIS = __ASSETS_JSON__;
    const IMGS = {};
    let loadedCount = 0;
    const totalAssets = Object.keys(ASSET_URIS).length;

    const canvas = document.getElementById("roomCanvas");
    const dispCtx = canvas.getContext("2d");
    dispCtx.imageSmoothingEnabled = false;

    // Dedicated native 160x120 chunky pixel-art offscreen buffer (upscaled 2x integer nearest-neighbor -> 320x240!)
    const buf2x = document.createElement("canvas");
    buf2x.width = 160;
    buf2x.height = 120;
    const ctx2 = buf2x.getContext("2d");
    ctx2.imageSmoothingEnabled = false;

    let ctx = ctx2;
    let pixelMode = "2x"; // "2x" (160x120 chunky retro pixels -> 63 KB Flash!) | "1x" (320x240 fine -> 239 KB Flash)
    const FLASH_2X_KB = "__FLASH_2X_KB__";
    const FLASH_1X_KB = "__FLASH_1X_KB__";

    const W = 320;
    const H = 240;

    // Exact full-bleed 2:1 isometric projection matching prepare_iso_pixel_assets.py!
    const OX = 160;
    const OY = 76;
    const SX = 24;
    const SY = 12;

    function is2x() { return pixelMode === "2x"; }
    function iso(gx, gy, gz = 0) {
      return { x: OX + (gx - gy) * SX, y: OY + (gx + gy) * SY - gz };
    }
    function isoR(gx, gy, gz = 0) {
      const p = iso(gx, gy, gz);
      return is2x() ? { x: p.x * 0.5, y: p.y * 0.5 } : p;
    }
    function layerImg(name) { return is2x() ? IMGS["iso2x_" + name] : IMGS["iso_" + name]; }
    function sprImg(name) { return is2x() ? IMGS["px2_" + name] : IMGS[name]; }

    // Environment & UI State
    let timeMode = "day";      // "day" | "dusk" | "night"
    let weather = "sunny";     // "sunny" | "cloudy" | "rain" | "snow"
    let activity = "study";    // "study" | "play" | "sleep"
    let chatState = "idle";
    let curVolume = 70;
    let curMenuIdx = 0;
    let storyTimer = null;
    let bootTimer = null;
    let toastTimer = null;

    let fullBubbleText = "";
    let shownChars = 0;
    let typeAccum = 0;

    // Window sky particles (normalized 0..1 inside window parallelogram gy=[1.15..4.15], gz=[28..72])
    const raindrops = Array.from({ length: 24 }, (_, i) => ({ u: (i * 0.19) % 1, v: (i * 0.27) % 1, spd: 0.95 + (i % 3) * 0.28 }));
    const snowflakes = Array.from({ length: 22 }, (_, i) => ({ u: (i * 0.23) % 1, v: (i * 0.31) % 1, ph: i * 0.7, spd: 0.22 + (i % 3) * 0.08 }));
    const stars = [
      { u: 0.14, v: 0.18, p: 0.3 }, { u: 0.30, v: 0.26, p: 1.4 }, { u: 0.46, v: 0.14, p: 2.2 },
      { u: 0.62, v: 0.22, p: 0.8 }, { u: 0.80, v: 0.30, p: 2.9 }, { u: 0.22, v: 0.40, p: 1.9 },
      { u: 0.54, v: 0.38, p: 1.1 }
    ];

    // =========================================================================
    // FULL-BLEED ISOMETRIC COORDINATES & RICH PLAY CHOREOGRAPHY
    // Furniture footprints:
    //   Chair: gx=[0.58..1.42], gy=[2.25..3.18], seat gz=10
    //   Desk:  gx=[1.64..2.88], gy=[1.58..4.12], gz=0..23
    //   Bed:   gx=[3.35..6.05], gy=[0.28..2.22], pillow center=(4.02, 1.24, 19), quilt foot=(5.32, 1.28, 19)
    //   Rug:   gx=[2.50..5.10], gy=[3.50..6.00]
    // =========================================================================
    const SPOTS = {
      chairSeat:     { gx: 1.12, gy: 2.74, gz: 8 },
      deskEntry:     { gx: 1.42, gy: 4.72, gz: 0 },
      armchairEntry: { gx: 5.35, gy: 5.20, gz: 0 },
      armchairStand: { gx: 4.84, gy: 5.18, gz: 0 },
      armchairSeat:  { gx: 6.18, gy: 5.38, gz: 13 },
      rugWest:       { gx: 3.10, gy: 4.80, gz: 0 },
      rugEast:       { gx: 4.35, gy: 4.55, gz: 0 },
      bedSit:        { gx: 4.30, gy: 1.32, gz: 19 },
      bedEdge:       { gx: 4.30, gy: 2.15, gz: 10 },
      bedSide:       { gx: 4.35, gy: 2.68, gz: 0 },
      bedPillow:     { gx: 4.02, gy: 1.24, gz: 19 },
      bedCatFoot:    { gx: 5.48, gy: 1.28, gz: 19 }
    };

    // Real-Cat Autonomous Cozy Hangout Spots (randomly chosen & rotated calmly every 45-80s!)
    const CAT_SPOTS = {
      deskCorner: { gx: 2.64, gy: 2.08, gz: 23, entry: { gx: 3.22, gy: 2.35, gz: 0 }, pose: "napping", depth: 5.45, facing: -1 },
      rugSunny:   { gx: 3.65, gy: 5.15, gz: 0,  entry: null,                          pose: "napping", depth: null, facing: 1 },
      armchair:   { gx: 6.18, gy: 5.36, gz: 15, entry: { gx: 5.35, gy: 5.20, gz: 0 }, pose: "napping", depth: 12.2, facing: -1 },
      catTree:    { gx: 6.91, gy: 3.30, gz: 28, entry: { gx: 6.15, gy: 3.45, gz: 0 }, pose: "napping", depth: 13.5, facing: -1 },
      bedFoot:    { gx: 5.48, gy: 1.28, gz: 19, entry: { gx: 4.35, gy: 2.68, gz: 0 }, pose: "napping", depth: 6.60, facing: -1 },
      catBowls:   { gx: 5.42, gy: 3.22, gz: 0,  entry: null,                          pose: "eating",  depth: null, facing: 1 }
    };
    const CAT_STUDY_POOL = ["deskCorner", "rugSunny", "armchair", "catTree", "bedFoot", "catBowls"];
    const CAT_TV_POOL = ["rugSunny", "deskCorner", "catTree", "bedFoot"];
    const CAT_SLEEP_POOL = ["bedFoot", "bedFoot", "armchair", "catTree", "deskCorner"];

    const mango = {
      gx: SPOTS.chairSeat.gx, gy: SPOTS.chairSeat.gy, gz: SPOTS.chairSeat.gz,
      facing: 1,
      path: [],
      speed: 2.15,
      strideDist: 0,
      state: "studying", // "walking" | "studying" | "teaser" | "yarn_chase" | "cozy_rest" | "sleeping" | "bed_wake" | "bed_sit_edge" | "bed_sit_edge_enter"
      waitTimer: 0.6,
      bedTimer: 0,
      pendingDest: null,
      pendingBedEnter: false,
      returnToArmchair: false
    };

    const INIT_CAT_KEYS = ["deskCorner", "rugSunny", "armchair", "catTree", "bedFoot"];
    const initCatSpotKey = INIT_CAT_KEYS[Math.floor(Math.random() * INIT_CAT_KEYS.length)];
    const initCatSpot = CAT_SPOTS[initCatSpotKey];

    const cat = {
      gx: initCatSpot.gx, gy: initCatSpot.gy, gz: initCatSpot.gz,
      facing: initCatSpot.facing,
      path: [],
      speed: 2.35,
      strideDist: 0,
      state: initCatSpot.pose, // "walking" | "napping" | "eating" | "rug_cuddle"
      spotKey: initCatSpotKey,
      spotTimer: 45.0 + Math.random() * 35.0,
      waitTimer: 0.7
    };

    // Focused 2-Action Cozy Leisure Machine:
    //   "armchair_tv" (Mango lounging in the armchair watching the glowing retro CRT TV!)
    //   <-> "rug_cuddle" (Mango sitting calmly with relaxed arms beside purring Kitten!)
    let playPhase = "armchair_tv";
    let playPhaseTimer = 14.0;

    const CHAT_STATES = [
      { id: "idle", name: "待机小屋", tag: "自主生活", desc: "纯享 Mango 与小猫在小屋里的生活" },
      { id: "listening", name: "唤醒聆听", tag: "Listening", desc: "眼睛亮星光 + 统一对话气泡" },
      { id: "thinking", name: "翻看知间记忆", tag: "MCP", desc: "查阅待办画像 + 统一对话气泡" },
      { id: "speaking", name: "语音回复", tag: "Speaking", desc: "同一模型张嘴说话 + 流式字幕" },
      { id: "synced", name: "待办已同步", tag: "MCP 写入", desc: "开心庆祝 + 统一对话气泡" },
      { id: "care", name: "主动关怀", tag: "轻提醒", desc: "温柔关心 + 统一无标题气泡" }
    ];

    const MENU_ITEMS = [
      { label: "时段光照", getVal: () => ({ day: "白天", dusk: "黄昏", night: "暖灯夜晚" }[timeMode]), action: () => { const o = ["day", "dusk", "night"]; setTimeMode(o[(o.indexOf(timeMode) + 1) % 3]); } },
      { label: "窗外天气", getVal: () => ({ sunny: "晴天", cloudy: "多云", rain: "下雨", snow: "下雪" }[weather]), action: () => { const o = ["sunny", "cloudy", "rain", "snow"]; setWeather(o[(o.indexOf(weather) + 1) % 4]); } },
      { label: "小屋作息", getVal: () => ({ study: "书桌学习", play: "地毯玩耍", sleep: "躺床睡觉" }[activity]), action: () => { const o = ["study", "play", "sleep"]; setActivity(o[(o.indexOf(activity) + 1) % 3]); } },
      { label: "播报音量", getVal: () => curVolume + "%", action: () => { curVolume = curVolume >= 100 ? 40 : curVolume + 15; showToast("音量 " + curVolume + "%"); } },
      { label: "返回小屋", getVal: () => "退出菜单", action: () => setChatState("idle") }
    ];

    function buildFloorPath(fromGx, fromGy, dest) {
      const pts = [];
      const inChair = fromGx < 1.6 && fromGy < 4.2;
      const inArmchair = fromGx > 5.7 && fromGy > 4.8;
      const toChair = dest.gx < 1.6 && dest.gy < 4.2;
      const toArmchair = dest.gx > 5.7 && dest.gy > 4.8;
      if (inChair && !toChair) {
        pts.push({ ...SPOTS.deskEntry });
        pts.push({ ...SPOTS.rugWest });
      }
      if (inArmchair && !toArmchair) {
        pts.push({ ...SPOTS.armchairEntry });
      }
      if (toChair && !inChair) {
        pts.push({ ...SPOTS.rugWest });
        pts.push({ ...SPOTS.deskEntry });
      }
      if (toArmchair && !inArmchair) {
        pts.push({ ...SPOTS.armchairEntry });
      }
      pts.push({ ...dest });
      return pts;
    }

    function routeIso(actor, dest) {
      const isMango = actor === mango;
      const toBed = dest.gx > 3.1 && dest.gy < 2.2;
      const onBed = actor.state === "sleeping" || actor.state === "bed_wake" || actor.state === "bed_sit_edge" || actor.state === "bed_sit_edge_enter" || (actor.gx > 3.1 && actor.gy < 2.2);

      // Mango NEVER teleports upright on top of the bed! Use realistic wake -> sit on bedside edge -> step down sequence!
      if (isMango) {
        if (onBed && toBed) {
          mango.pendingDest = null;
          mango.pendingBedEnter = false;
          if (mango.state !== "sleeping") {
            mango.gx = SPOTS.bedPillow.gx; mango.gy = SPOTS.bedPillow.gy; mango.gz = SPOTS.bedPillow.gz;
            mango.path = [];
            mango.state = "sleeping";
          }
          return;
        }
        if (onBed && !toBed) {
          mango.pendingBedEnter = false;
          mango.pendingDest = { ...dest };
          mango.path = [];
          if (mango.state === "bed_sit_edge") {
            mango.bedTimer = Math.min(mango.bedTimer, 0.35);
          } else {
            mango.gx = SPOTS.bedPillow.gx; mango.gy = SPOTS.bedPillow.gy; mango.gz = SPOTS.bedPillow.gz;
            mango.state = "bed_wake";
            mango.bedTimer = 0.50;
          }
          return;
        }
        if (!onBed && toBed) {
          mango.pendingDest = null;
          mango.pendingBedEnter = true;
          if (Math.hypot(SPOTS.bedSide.gx - mango.gx, SPOTS.bedSide.gy - mango.gy) < 0.20) {
            mango.gx = SPOTS.bedEdge.gx; mango.gy = SPOTS.bedEdge.gy; mango.gz = SPOTS.bedEdge.gz;
            mango.path = [];
            mango.state = "bed_sit_edge_enter";
            mango.bedTimer = 0.42;
            mango.pendingBedEnter = false;
          } else {
            mango.path = buildFloorPath(mango.gx, mango.gy, SPOTS.bedSide);
            mango.state = "walking";
          }
          return;
        }
        mango.pendingDest = null;
        mango.pendingBedEnter = false;
      }

      if (Math.hypot(dest.gx - actor.gx, dest.gy - actor.gy) < 0.15) {
        actor.gx = dest.gx; actor.gy = dest.gy; actor.gz = dest.gz;
        actor.path = [];
        return;
      }
      const pts = [];
      const inChair = actor.gx < 1.6 && actor.gy < 4.2;
      const toChair = dest.gx < 1.6 && dest.gy < 4.2;
      if (inChair && !toChair) {
        pts.push({ ...SPOTS.deskEntry });
        pts.push({ ...SPOTS.rugWest });
      }
      if (onBed && !toBed) {
        pts.push({ ...SPOTS.bedSide });
      }
      if (toChair && !inChair) {
        pts.push({ ...SPOTS.rugWest });
        pts.push({ ...SPOTS.deskEntry });
      }
      if (toBed && !onBed) {
        pts.push({ ...SPOTS.bedSide });
      }
      pts.push({ ...dest });
      actor.path = pts;
      actor.state = "walking";
    }

    function routeCatToSpot(spotKey) {
      const dest = CAT_SPOTS[spotKey];
      if (!dest) return;
      const prev = CAT_SPOTS[cat.spotKey];
      const pts = [];
      // If currently perched high (desk, bed, armchair, cat tree), hop smoothly down to its floor entry first!
      if (cat.gz > 2 && prev && prev.entry && cat.spotKey !== spotKey) {
        pts.push({ ...prev.entry });
      }
      if (dest.entry && (cat.spotKey !== spotKey || Math.hypot(dest.gx - cat.gx, dest.gy - cat.gy) > 0.35)) {
        pts.push({ ...dest.entry });
      }
      pts.push({ gx: dest.gx, gy: dest.gy, gz: dest.gz });
      cat.spotKey = spotKey;
      cat.spotTimer = spotKey === "catBowls" ? (6.0 + Math.random() * 3.0) : (45.0 + Math.random() * 35.0);
      if (Math.hypot(dest.gx - cat.gx, dest.gy - cat.gy) < 0.18 && Math.abs(dest.gz - cat.gz) < 3) {
        cat.gx = dest.gx; cat.gy = dest.gy; cat.gz = dest.gz;
        cat.path = [];
        cat.state = dest.pose;
        cat.facing = dest.facing;
      } else {
        cat.path = pts;
        cat.state = "walking";
      }
    }

    function pickRandomCatSpot(pool) {
      const choices = pool.filter(k => k !== cat.spotKey);
      const picked = choices[Math.floor(Math.random() * choices.length)] || pool[0];
      routeCatToSpot(picked);
    }

    function routeCatOffPerchTo(dest) {
      const prev = CAT_SPOTS[cat.spotKey];
      const cPts = [];
      if (cat.gz > 2 && prev && prev.entry) cPts.push({ ...prev.entry });
      cPts.push({ ...dest });
      cat.spotKey = null;
      cat.path = cPts;
      cat.state = "walking";
    }

    function enterPlayPhase(phase) {
      playPhase = phase;
      mango.speed = 2.15;
      if (phase === "armchair_tv") {
        playPhaseTimer = 14.0;
        routeIso(mango, SPOTS.armchairSeat);
        if (!cat.spotKey || cat.spotKey === "armchair") {
          pickRandomCatSpot(CAT_TV_POOL);
        }
      } else {
        playPhaseTimer = 14.0;
        routeIso(mango, { gx: 3.35, gy: 5.05, gz: 0 });
        routeCatOffPerchTo({ gx: 4.10, gy: 5.00, gz: 0 });
      }
    }

    function sendActorsToActivity(act) {
      mango.speed = 2.15;
      if (act === "study") {
        routeIso(mango, SPOTS.chairSeat);
        pickRandomCatSpot(CAT_STUDY_POOL);
      } else if (act === "play") {
        enterPlayPhase(playPhase === "armchair_tv" && mango.state === "armchair_tv" ? "rug_cuddle" : "armchair_tv");
      } else if (act === "sleep") {
        routeIso(mango, SPOTS.bedPillow);
        pickRandomCatSpot(CAT_SLEEP_POOL);
      }
    }

    function advanceIsoPath(actor, dt) {
      if (actor.path.length === 0) return false;
      const tgt = actor.path[0];
      const dx = tgt.gx - actor.gx;
      const dy = tgt.gy - actor.gy;
      const dz = tgt.gz - actor.gz;
      const dist = Math.hypot(dx, dy);
      if (dist < 0.08) {
        actor.gx = tgt.gx; actor.gy = tgt.gy; actor.gz = tgt.gz;
        actor.path.shift();
        return actor.path.length > 0;
      }
      const step = Math.min(dist, actor.speed * dt);
      const frac = step / dist;
      actor.gx += dx * frac;
      actor.gy += dy * frac;
      actor.gz += dz * Math.min(1, frac * 1.4);
      const screenDx = dx - dy;
      if (Math.abs(screenDx) > 0.05) actor.facing = screenDx > 0 ? 1 : -1;
      actor.strideDist += step * 22;
      return true;
    }

    function updateSimulation(dt) {
      const activeChat = chatState !== "idle" && chatState !== "settings";

      if (fullBubbleText && shownChars < fullBubbleText.length) {
        typeAccum += dt * 16;
        if (typeAccum >= 1) {
          shownChars = Math.min(fullBubbleText.length, shownChars + Math.floor(typeAccum));
          typeAccum %= 1;
          const el = document.getElementById("bubbleTypeText");
          if (el) el.textContent = fullBubbleText.slice(0, shownChars);
        }
      }

      if (activeChat) {
        // When woken up while watching TV in the armchair, Mango briskly steps off the chair onto the rug to talk!
        if (mango.path.length > 0) {
          const moving = advanceIsoPath(mango, dt);
          if (moving) {
            mango.state = "walking";
          } else {
            mango.state = "rug_talk";
            mango.speed = 2.15;
          }
        }
        const mScr = iso(mango.gx, mango.gy, mango.gz);
        const cScr = iso(cat.gx, cat.gy, cat.gz);
        cat.facing = mScr.x >= cScr.x ? 1 : -1;
        positionBubbleLive();
        return;
      }

      // 1. Focused 2-Action Leisure Cycling (Armchair TV <-> Calm Rug Cuddle!)
      if (activity === "play") {
        playPhaseTimer -= dt;
        if (playPhaseTimer <= 0) {
          enterPlayPhase(playPhase === "armchair_tv" ? "rug_cuddle" : "armchair_tv");
        }
      }

      // 2. Mango autonomous routine (with realistic wake-up & bedtime sit-on-edge choreography!)
      if (mango.state === "bed_wake") {
        mango.bedTimer -= dt;
        if (mango.bedTimer <= 0) {
          // Slide naturally from pillow onto bedside edge sitting above slippers!
          mango.gx = SPOTS.bedEdge.gx; mango.gy = SPOTS.bedEdge.gy; mango.gz = SPOTS.bedEdge.gz;
          mango.state = "bed_sit_edge";
          mango.bedTimer = 0.45;
        }
      } else if (mango.state === "bed_sit_edge") {
        mango.bedTimer -= dt;
        if (mango.bedTimer <= 0) {
          // Step cleanly onto oak floor beside slippers, then walk to destination!
          mango.gx = SPOTS.bedSide.gx; mango.gy = SPOTS.bedSide.gy; mango.gz = 0;
          const dest = mango.pendingDest || SPOTS.rugWest;
          mango.pendingDest = null;
          mango.path = buildFloorPath(mango.gx, mango.gy, dest);
          mango.state = "walking";
        }
      } else if (mango.state === "bed_sit_edge_enter") {
        mango.bedTimer -= dt;
        if (mango.bedTimer <= 0) {
          // Tuck smoothly onto white pillow under the gingham quilt!
          mango.gx = SPOTS.bedPillow.gx; mango.gy = SPOTS.bedPillow.gy; mango.gz = SPOTS.bedPillow.gz;
          mango.state = "sleeping";
        }
      } else {
        const mMoving = advanceIsoPath(mango, dt);
        if (mMoving) {
          mango.state = "walking";
        } else if (mango.pendingBedEnter && mango.state === "walking") {
          // Reached bedside slippers -> sit briefly on edge of bed before tucking under quilt!
          mango.pendingBedEnter = false;
          mango.gx = SPOTS.bedEdge.gx; mango.gy = SPOTS.bedEdge.gy; mango.gz = SPOTS.bedEdge.gz;
          mango.state = "bed_sit_edge_enter";
          mango.bedTimer = 0.42;
        } else if (activity === "study" && Math.hypot(mango.gx - SPOTS.chairSeat.gx, mango.gy - SPOTS.chairSeat.gy) < 0.25) {
          mango.state = "studying";
          mango.facing = 1;
        } else if (activity === "sleep" && Math.hypot(mango.gx - SPOTS.bedPillow.gx, mango.gy - SPOTS.bedPillow.gy) < 0.35) {
          mango.state = "sleeping";
        } else if (activity === "play") {
          if (playPhase === "armchair_tv" && Math.hypot(mango.gx - SPOTS.armchairSeat.gx, mango.gy - SPOTS.armchairSeat.gy) < 0.35) {
            mango.state = "armchair_tv";
            mango.facing = -1;
          } else {
            mango.state = "rug_cuddle";
            mango.facing = 1;
          }
        }
      }

      // 3. Kitten autonomous real-cat routine (calm 45-80s naps across room, or curled beside Mango in rug_cuddle!)
      const cMoving = advanceIsoPath(cat, dt);
      if (cMoving) {
        cat.state = "walking";
      } else if (activity === "play" && playPhase === "rug_cuddle") {
        cat.state = "rug_cuddle";
      } else {
        const pool = activity === "sleep" ? CAT_SLEEP_POOL : (activity === "play" ? CAT_TV_POOL : CAT_STUDY_POOL);
        const curSpot = CAT_SPOTS[cat.spotKey];
        if (curSpot && !(activity === "play" && cat.spotKey === "armchair")) {
          cat.state = curSpot.pose;
          cat.facing = curSpot.facing;
          cat.spotTimer -= dt;
          if (cat.spotTimer <= 0) pickRandomCatSpot(pool);
        } else {
          pickRandomCatSpot(pool);
        }
      }
    }

    // =========================================================================
    // RENDERING (LIVE WINDOW SKY + PRE-BAKED TEXTURED ROOM + 3D Z-SORTED ACTORS)
    // =========================================================================
    function poly(pts, fill) {
      ctx.beginPath();
      ctx.moveTo(pts[0].x, pts[0].y);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
    }

    function drawWindowSky(tSec) {
      const frame = tSec * 10;
      const sc = is2x() ? 0.5 : 1.0;
      const wy0 = 1.10, wy1 = 4.20, wz0 = 27, wz1 = 73;
      const pTL = isoR(0, wy1, wz1), pTR = isoR(0, wy0, wz1), pBR = isoR(0, wy0, wz0), pBL = isoR(0, wy1, wz0);
      const isNight = timeMode === "night";
      const isDusk = timeMode === "dusk";

      ctx.save();
      ctx.beginPath();
      ctx.moveTo(pTL.x, pTL.y); ctx.lineTo(pTR.x, pTR.y);
      ctx.lineTo(pBR.x, pBR.y); ctx.lineTo(pBL.x, pBL.y);
      ctx.closePath();
      ctx.clip();

      const minY = Math.min(pTL.y, pTR.y), maxY = Math.max(pBL.y, pBR.y);
      const g = ctx.createLinearGradient(0, minY, 0, maxY);
      if (isNight) {
        g.addColorStop(0, "#101B32"); g.addColorStop(0.55, "#1E3254"); g.addColorStop(1, "#2D4970");
      } else if (isDusk) {
        g.addColorStop(0, "#4E4D7C"); g.addColorStop(0.45, "#B06E7B"); g.addColorStop(0.78, "#EE9F74"); g.addColorStop(1, "#FCE0A4");
      } else if (weather === "rain") {
        g.addColorStop(0, "#667E92"); g.addColorStop(0.6, "#889FB2"); g.addColorStop(1, "#B2C2CE");
      } else if (weather === "snow") {
        g.addColorStop(0, "#8BA3B7"); g.addColorStop(0.6, "#B6C9D8"); g.addColorStop(1, "#E2ECF2");
      } else if (weather === "cloudy") {
        g.addColorStop(0, "#8CAEC4"); g.addColorStop(0.6, "#B8CDD9"); g.addColorStop(1, "#E0EBEF");
      } else {
        g.addColorStop(0, "#6AC0EA"); g.addColorStop(0.55, "#A2DCF4"); g.addColorStop(1, "#E5F6FA");
      }
      ctx.fillStyle = g;
      ctx.fillRect(pTL.x - 4 * sc, minY - 4 * sc, (pTR.x - pTL.x) + 8 * sc, (maxY - minY) + 8 * sc);

      const winPt = (u, v) => isoR(0, wy1 + (wy0 - wy1) * u, wz1 + (wz0 - wz1) * v);

      if (isNight) {
        stars.forEach(s => {
          const pt = winPt(s.u, s.v);
          const br = Math.sin(frame * 0.32 + s.p) > 0.05;
          ctx.fillStyle = br ? "#FFF5C2" : "#6D89B0";
          const sz = is2x() ? 1 : (br ? 2 : 1);
          ctx.fillRect(Math.round(pt.x), Math.round(pt.y), sz, sz);
        });
        const mp = winPt(0.70, 0.24);
        const moon = is2x() ? [".YY", "YY.", ".YY"] : ["..YYY.", ".YYYY.", "YYY...", "YYY...", ".YYYY.", "..YYY."];
        ctx.fillStyle = "#FCE89B";
        moon.forEach((row, r) => {
          for (let c = 0; c < row.length; c++) if (row[c] === "Y") ctx.fillRect(Math.round(mp.x + c), Math.round(mp.y + r), 1, 1);
        });
      } else if (isDusk) {
        const sp = winPt(0.52, 0.62);
        ctx.fillStyle = "#FFE7A6"; ctx.fillRect(Math.round(sp.x - 6 * sc), Math.round(sp.y - 5 * sc), Math.round(12 * sc), Math.round(10 * sc));
        ctx.fillStyle = "#FFF4CC"; ctx.fillRect(Math.round(sp.x - 4 * sc), Math.round(sp.y - 7 * sc), Math.round(8 * sc), Math.round(12 * sc));
      } else if (weather === "sunny") {
        const sp = winPt(0.24, 0.22);
        ctx.fillStyle = "#FFF0A6"; ctx.fillRect(Math.round(sp.x - 5 * sc), Math.round(sp.y - 5 * sc), Math.round(10 * sc), Math.round(10 * sc));
        ctx.fillStyle = "#FFFDF0"; ctx.fillRect(Math.round(sp.x - 3 * sc), Math.round(sp.y - 3 * sc), Math.round(6 * sc), Math.round(6 * sc));
      }

      if (!isNight) {
        const drift = (frame * 0.012) % 1.3;
        const cCol = weather === "rain" ? "#728697" : weather === "cloudy" ? "#F0F5F7" : isDusk ? "#F9CAAE" : "#FFFFFF";
        const drawCloud = (u0, v0, cw) => {
          const p = winPt(((u0 + drift) % 1.3) - 0.15, v0);
          const w = Math.max(4, Math.round(cw * sc));
          const h = Math.max(1, Math.round(3 * sc));
          ctx.fillStyle = cCol;
          ctx.fillRect(Math.round(p.x - w / 2 + 1), Math.round(p.y - h), w - 2, h);
          ctx.fillRect(Math.round(p.x - w / 2), Math.round(p.y - 1), w, h);
        };
        drawCloud(0.20, 0.30, 16);
        drawCloud(0.65, 0.42, 14);
        if (weather !== "sunny") drawCloud(0.42, 0.22, 18);
      }

      const hillCol = isNight ? "#1C2E3F" : isDusk ? "#6B576A" : weather === "snow" ? "#CAD9E3" : "#8BB493";
      poly([winPt(0, 0.72), winPt(0.35, 0.64), winPt(0.7, 0.68), winPt(1, 0.63), winPt(1, 1), winPt(0, 1)], hillCol);
      if (isNight || isDusk) {
        [0.18, 0.30, 0.46, 0.62, 0.76].forEach((u, idx) => {
          const dp = winPt(u, 0.76 + (idx % 2) * 0.05);
          ctx.fillStyle = (Math.floor(frame) + idx * 3) % 14 === 0 ? "#FFF4C2" : "#F5BE62";
          ctx.fillRect(Math.round(dp.x), Math.round(dp.y), is2x() ? 1 : 2, is2x() ? 1 : 2);
        });
      }

      if (weather === "rain") {
        ctx.fillStyle = isNight ? "rgba(155, 198, 235, 0.85)" : "rgba(228, 244, 252, 0.9)";
        raindrops.forEach(d => {
          const u = ((d.u - tSec * d.spd * 0.18) % 1 + 1) % 1;
          const v = (d.v + tSec * d.spd * 0.85) % 1;
          const p = winPt(u, v);
          const steps = is2x() ? 3 : 5;
          for (let k = 0; k < steps; k++) ctx.fillRect(Math.round(p.x - k * 0.4), Math.round(p.y + k), 1, 1);
        });
      } else if (weather === "snow") {
        ctx.fillStyle = "rgba(255, 255, 255, 0.94)";
        snowflakes.forEach(s => {
          const u = ((s.u + Math.sin(tSec * 1.4 + s.ph) * 0.04) % 1 + 1) % 1;
          const v = (s.v + tSec * s.spd) % 1;
          const p = winPt(u, v);
          ctx.fillRect(Math.round(p.x), Math.round(p.y), is2x() ? 1 : 2, is2x() ? 1 : 2);
        });
      }
      ctx.restore();
    }

    function drawLayerBlend(dayImg, nightImg, yOff = 0) {
      if (timeMode === "night") {
        ctx.drawImage(nightImg, 0, yOff);
      } else {
        ctx.drawImage(dayImg, 0, yOff);
        if (timeMode === "dusk") {
          ctx.save(); ctx.globalAlpha = 0.42;
          ctx.drawImage(nightImg, 0, yOff);
          ctx.restore();
        }
      }
    }

    function drawShadow(cx, cy, rx, ry, alpha = 0.22) {
      ctx.save();
      ctx.fillStyle = `rgba(38, 26, 18, ${alpha})`;
      ctx.beginPath();
      ctx.ellipse(Math.round(cx), Math.round(cy), rx, ry, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    function drawAnchored(img, footX, footY, flipX = false, tint = "day") {
      if (!img) return;
      const drawX = Math.round(footX - img.width / 2);
      const drawY = Math.round(footY - img.height);
      ctx.save();
      if (tint === "night-dim") ctx.filter = "brightness(0.84) sepia(0.14) saturate(0.95)";
      else if (tint === "night-lamp") ctx.filter = "brightness(0.96) sepia(0.18) saturate(1.04)";
      else if (tint === "dusk") ctx.filter = "brightness(0.95) sepia(0.16) saturate(1.06)";
      else if (tint === "rain") ctx.filter = "brightness(0.94) saturate(0.92)";
      if (flipX) {
        ctx.translate(drawX + img.width, drawY);
        ctx.scale(-1, 1);
        ctx.drawImage(img, 0, 0);
      } else {
        ctx.drawImage(img, drawX, drawY);
      }
      ctx.restore();
    }

    // High-contrast Animated Bamboo Feather Cat-Teaser Wand (逗猫棒!) scaled cleanly for both 2x & 1x!
    function drawFeatherTeaser(handX, handY, nowSec) {
      const sc = is2x() ? 0.5 : 1.0;
      const sway = Math.sin(nowSec * 4.4);
      const tipX = Math.round(handX + (26 + sway * 5) * sc);
      const tipY = Math.round(handY + (-22 + Math.cos(nowSec * 4.4) * 3) * sc);
      ctx.strokeStyle = "#3D2314"; ctx.lineWidth = is2x() ? 2 : 3;
      ctx.beginPath(); ctx.moveTo(Math.round(handX), Math.round(handY));
      ctx.quadraticCurveTo(Math.round(handX + 12 * sc), Math.round(handY - 16 * sc), tipX, tipY); ctx.stroke();
      ctx.strokeStyle = "#F4DCA6"; ctx.lineWidth = is2x() ? 1 : 1.5;
      ctx.beginPath(); ctx.moveTo(Math.round(handX), Math.round(handY));
      ctx.quadraticCurveTo(Math.round(handX + 12 * sc), Math.round(handY - 16 * sc), tipX, tipY); ctx.stroke();
      const fX = Math.round(tipX + (4 + sway * 7) * sc);
      const fY = Math.round(tipY + (15 + Math.abs(sway) * 2) * sc);
      ctx.strokeStyle = "#F6EBD8"; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(tipX, tipY); ctx.quadraticCurveTo(tipX + 2 * sc, tipY + 8 * sc, fX, fY); ctx.stroke();
      if (is2x()) {
        ctx.fillStyle = "#F7CB54"; ctx.fillRect(fX, fY - 1, 1, 1);
        ctx.fillStyle = "#3D2314"; ctx.fillRect(fX - 2, fY, 5, 3);
        ctx.fillStyle = "#EE7C64"; ctx.fillRect(fX - 1, fY + 1, 3, 2);
        ctx.fillStyle = "#FFF5DA"; ctx.fillRect(fX, fY + 1, 2, 1);
      } else {
        ctx.fillStyle = "#3D2314"; ctx.fillRect(fX - 2, fY - 3, 4, 4);
        ctx.fillStyle = "#F7CB54"; ctx.fillRect(fX - 1, fY - 2, 2, 2);
        ctx.fillStyle = "#3D2314"; ctx.fillRect(fX - 4, fY, 9, 5); ctx.fillRect(fX - 2, fY + 4, 6, 3);
        ctx.fillStyle = "#EE7C64"; ctx.fillRect(fX - 3, fY + 1, 7, 3);
        ctx.fillStyle = "#FFF5DA"; ctx.fillRect(fX - 1, fY + 1, 4, 2); ctx.fillRect(fX - 1, fY + 4, 4, 2);
      }
    }

    function drawMusicNote(x, y, col) {
      ctx.fillStyle = col;
      const rx = Math.round(x), ry = Math.round(y);
      if (is2x()) {
        ctx.fillRect(rx, ry, 1, 1); ctx.fillRect(rx + 1, ry - 2, 1, 3);
        ctx.fillRect(rx + 2, ry - 2, 2, 1); ctx.fillRect(rx + 3, ry - 1, 1, 2);
        return;
      }
      ctx.fillRect(rx, ry, 2, 2);
      ctx.fillRect(rx + 1, ry - 4, 1, 5);
      ctx.fillRect(rx + 2, ry - 4, 3, 1);
      ctx.fillRect(rx + 4, ry - 4, 1, 4);
      ctx.fillRect(rx + 3, ry - 1, 2, 2);
    }

    function drawPixelYarn(cx, cy) {
      const grid = is2x()
        ? [".OO.", "ORrO", "OrRO", ".OO."]
        : ["..OOOO..", ".ORRRRO.", "ORrRRrRO", "ORRRrRRO", "ORrRRRRO", "ORRRrRRO", ".ORrRRO.", "..OOOO.."];
      const pal = { O: "#4A2E1A", R: "#E57A66", r: "#B85240" };
      const sz = grid.length;
      for (let r = 0; r < sz; r++) {
        for (let c = 0; c < sz; c++) if (pal[grid[r][c]]) {
          ctx.fillStyle = pal[grid[r][c]]; ctx.fillRect(Math.round(cx - sz / 2 + c), Math.round(cy - sz + r), 1, 1);
        }
      }
    }

    function drawPixelHeart(cx, cy) {
      const grid = is2x()
        ? ["R.R", "RRR", ".R."]
        : [".OO.OO.", "ORRORRO", "ORRRRRO", "ORRRRRO", ".ORRRO.", "..ORO..", "...O..."];
      const pal = { O: "#5B2B22", R: "#F07D6B" };
      for (let r = 0; r < grid.length; r++) {
        for (let c = 0; c < grid[r].length; c++) if (pal[grid[r][c]]) {
          ctx.fillStyle = pal[grid[r][c]]; ctx.fillRect(Math.round(cx + c), Math.round(cy + r), 1, 1);
        }
      }
    }

    function drawPixelSparkle(cx, cy, col) {
      ctx.fillStyle = col;
      if (is2x()) {
        ctx.fillRect(Math.round(cx), Math.round(cy - 1), 1, 3);
        ctx.fillRect(Math.round(cx - 1), Math.round(cy), 3, 1);
        ctx.fillStyle = "#FFFDF0"; ctx.fillRect(Math.round(cx), Math.round(cy), 1, 1);
        return;
      }
      ctx.fillRect(Math.round(cx), Math.round(cy - 3), 1, 7);
      ctx.fillRect(Math.round(cx - 3), Math.round(cy), 7, 1);
      ctx.fillStyle = "#FFFDF0";
      ctx.fillRect(Math.round(cx - 1), Math.round(cy - 1), 3, 3);
    }

    function drawPixelZ(x, y, col, big = true) {
      ctx.fillStyle = col;
      const rx = Math.round(x), ry = Math.round(y);
      if (is2x()) {
        ctx.fillRect(rx, ry, 3, 1); ctx.fillRect(rx + 1, ry + 1, 1, 1); ctx.fillRect(rx, ry + 2, 3, 1);
        return;
      }
      if (big) {
        ctx.fillRect(rx, ry, 6, 1); ctx.fillRect(rx + 4, ry + 1, 1, 1); ctx.fillRect(rx + 3, ry + 2, 1, 1);
        ctx.fillRect(rx + 2, ry + 3, 1, 1); ctx.fillRect(rx + 1, ry + 4, 1, 1); ctx.fillRect(rx, ry + 5, 6, 1);
      } else {
        ctx.fillRect(rx, ry, 4, 1); ctx.fillRect(rx + 2, ry + 1, 1, 1); ctx.fillRect(rx + 1, ry + 2, 1, 1); ctx.fillRect(rx, ry + 3, 4, 1);
      }
    }

    function effectiveMangoPose() {
      const activeChat = chatState !== "idle" && chatState !== "settings";
      if (mango.state === "bed_wake") return "bed_wake";
      if (mango.state === "bed_sit_edge" || mango.state === "bed_sit_edge_enter") return "bed_sit_edge";
      if (mango.state === "studying" || (activeChat && Math.hypot(mango.gx - SPOTS.chairSeat.gx, mango.gy - SPOTS.chairSeat.gy) < 0.35)) {
        return "studying";
      }
      if (mango.state === "armchair_tv" || (activeChat && mango.path.length === 0 && Math.hypot(mango.gx - SPOTS.armchairSeat.gx, mango.gy - SPOTS.armchairSeat.gy) < 0.45)) {
        return "armchair_tv";
      }
      if (mango.state === "sleeping" || (activeChat && Math.hypot(mango.gx - SPOTS.bedPillow.gx, mango.gy - SPOTS.bedPillow.gy) < 0.45)) {
        return "sleeping";
      }
      return mango.state;
    }

    function getMangoSprite(nowSec) {
      const activeChat = chatState !== "idle" && chatState !== "settings";
      const pose = effectiveMangoPose();
      if (activeChat && mango.path.length > 0) {
        const idx = Math.floor(mango.strideDist / 7) % 4;
        return { img: sprImg("mango_walk_" + idx), flip: mango.facing < 0 };
      }
      const isSeatedCtx = pose === "studying" || pose === "rug_cuddle" || pose === "bed_sit_edge" || pose === "sleeping" || pose === "bed_wake";
      if (activeChat) {
        if (chatState === "listening") return { img: sprImg(isSeatedCtx ? "mango_sit_listen" : "mango_listen"), flip: false };
        if (chatState === "thinking") return { img: sprImg(isSeatedCtx ? "mango_sit_idle" : "mango_walk_1"), flip: false };
        if (chatState === "synced") {
          const happy = Math.floor(nowSec * 3.5) % 2 === 0;
          return { img: sprImg(isSeatedCtx ? (happy ? "mango_sit_happy" : "mango_sit_talk") : (happy ? "mango_happy" : "mango_talk_open")), flip: false };
        }
        const isStreaming = shownChars < fullBubbleText.length;
        const mouthOpen = isStreaming ? (Math.floor(nowSec * 7.5) % 2 === 0) : (Math.floor(nowSec * 2.0) % 4 === 0);
        return { img: sprImg(isSeatedCtx ? (mouthOpen ? "mango_sit_talk" : "mango_sit_idle") : (mouthOpen ? "mango_talk_open" : "mango_walk_1")), flip: false };
      }
      if (pose === "bed_wake") return { img: sprImg("mango_bed_idle"), flip: false };
      if (pose === "bed_sit_edge") return { img: sprImg("mango_sit_idle"), flip: false };
      if (mango.state === "walking") {
        const idx = Math.floor(mango.strideDist / 7) % 4;
        return { img: sprImg("mango_walk_" + idx), flip: mango.facing < 0 };
      }
      if (mango.state === "studying") {
        const idx = Math.floor(nowSec * 2.4) % 2;
        return { img: sprImg("mango_sit_study_" + idx), flip: false };
      }
      if (mango.state === "armchair_tv") {
        // Seated snugly inside the -gx armchair gazing 3/4 UP-LEFT at the glowing retro CRT TV!
        return { img: sprImg("mango_sit_tv"), flip: false };
      }
      if (mango.state === "rug_cuddle") {
        // Calm relaxed seated Mango beside purring Kitten — arms stay gently lowered (ZERO flailing arms!)
        const smile = Math.floor(nowSec * 0.65) % 3 === 0;
        return { img: sprImg(smile ? "mango_sit_smile" : "mango_sit_idle"), flip: false };
      }
      if (mango.state === "sleeping") return { img: sprImg("mango_sleep_bed"), flip: false };
      return { img: sprImg("mango_walk_1"), flip: mango.facing < 0 };
    }

    function getCatSprite(nowSec) {
      const activeChat = chatState !== "idle" && chatState !== "settings";
      if (activeChat) return { img: sprImg("cat_alert"), flip: cat.facing > 0 };
      if (cat.state === "walking") {
        const idx = Math.floor(cat.strideDist / 6) % 4;
        return { img: sprImg("cat_walk_" + idx), flip: cat.facing < 0 };
      }
      if (cat.state === "napping" || cat.state === "rug_cuddle") return { img: sprImg("cat_nap"), flip: false };
      return { img: sprImg("cat_alert"), flip: cat.facing > 0 };
    }

    function renderScene(nowSec) {
      if (loadedCount < totalAssets) return;
      const sc = is2x() ? 0.5 : 1.0;
      const RW = is2x() ? 160 : W;
      const RH = is2x() ? 120 : H;
      ctx = is2x() ? ctx2 : dispCtx;
      ctx.imageSmoothingEnabled = false;
      ctx.clearRect(0, 0, RW, RH);

      const isNight = timeMode === "night";
      const isDusk = timeMode === "dusk";
      const isRainSnow = !isNight && !isDusk && (weather === "rain" || weather === "snow");
      const lampOn = isNight || isDusk || isRainSnow;
      const activeChat = chatState !== "idle" && chatState !== "settings";
      const tintDesk = isNight ? "night-lamp" : isDusk ? "dusk" : (isRainSnow ? "rain" : "day");
      const tintRoom = isNight ? "night-dim" : isDusk ? "dusk" : (isRainSnow ? "rain" : "day");

      // 1. Live Outdoor Weather Sky behind transparent window glass
      drawWindowSky(nowSec);

      // 2. Full-Bleed Pre-Baked Textured Isometric Room Base
      drawLayerBlend(layerImg("room_day"), layerImg("room_night"));
      if (isDusk) {
        ctx.fillStyle = "rgba(240, 148, 92, 0.13)"; ctx.fillRect(0, 0, RW, RH);
      } else if (weather === "rain" && !isNight) {
        ctx.fillStyle = "rgba(62, 82, 102, 0.14)"; ctx.fillRect(0, 0, RW, RH);
      } else if (weather === "snow" && !isNight) {
        ctx.fillStyle = "rgba(130, 160, 188, 0.08)"; ctx.fillRect(0, 0, RW, RH);
      }

      // 3. Warm Diagonal Sunbeams across the isometric wood planks (Sunny / Dusk)
      if (!isNight && (weather === "sunny" || isDusk)) {
        ctx.save();
        poly([isoR(0, 1.3, 28), isoR(0, 4.0, 28), isoR(4.2, 5.4, 0), isoR(2.0, 2.7, 0)],
             isDusk ? "rgba(255, 190, 118, 0.17)" : "rgba(255, 248, 204, 0.18)");
        ctx.restore();
      }

      // 4. Warm Multi-Lamp Room Ambient Lighting (Wall Sconce + Fairy Lights + Backlit Bookcase!)
      if (lampOn) {
        const sp = isoR(0.42, 0.04, 60);
        const sg = ctx.createRadialGradient(sp.x, sp.y, 2 * sc, sp.x, sp.y + 4 * sc, (isNight ? 58 : 40) * sc);
        sg.addColorStop(0, isNight ? "rgba(255, 224, 134, 0.56)" : "rgba(255, 228, 152, 0.34)");
        sg.addColorStop(0.45, isNight ? "rgba(248, 178, 86, 0.22)" : "rgba(248, 188, 102, 0.12)");
        sg.addColorStop(1, "rgba(248, 178, 86, 0)");
        ctx.fillStyle = sg; ctx.fillRect(sp.x - 60 * sc, sp.y - 45 * sc, 120 * sc, 110 * sc);
      }
      if (isNight || isDusk) {
        [1.8, 2.55, 3.3, 4.05, 4.75].forEach((bx, idx) => {
          const bp = isoR(bx, 0.42, 53);
          const glow = 0.24 + Math.sin(nowSec * 2.5 + idx * 1.3) * 0.07;
          const fg = ctx.createRadialGradient(bp.x, bp.y, 1 * sc, bp.x, bp.y, 16 * sc);
          fg.addColorStop(0, `rgba(255, 226, 138, ${isNight ? glow + 0.28 : glow})`);
          fg.addColorStop(1, "rgba(255, 210, 120, 0)");
          ctx.fillStyle = fg; ctx.fillRect(bp.x - 16 * sc, bp.y - 16 * sc, 32 * sc, 32 * sc);
          ctx.fillStyle = "#FFF4B8"; ctx.fillRect(Math.round(bp.x - (is2x() ? 0 : 1)), Math.round(bp.y), is2x() ? 1 : 2, is2x() ? 1 : 2);
        });
        const bk = isoR(7.05, 1.15, 24);
        const bg = ctx.createRadialGradient(bk.x, bk.y, 6 * sc, bk.x - 8 * sc, bk.y + 8 * sc, 68 * sc);
        bg.addColorStop(0, isNight ? "rgba(255, 206, 116, 0.28)" : "rgba(255, 206, 116, 0.14)");
        bg.addColorStop(1, "rgba(255, 186, 92, 0)");
        ctx.fillStyle = bg; ctx.fillRect(bk.x - 80 * sc, bk.y - 60 * sc, 130 * sc, 130 * sc);
      }

      // Live Animated Retro CRT TV Screen when Mango is watching TV from the armchair!
      const tvOn = (mango.state === "armchair_tv" || (activity === "play" && playPhase === "armchair_tv"));
      if (tvOn) {
        const pTL = isoR(0.84, 5.01, 32.5), pTR = isoR(0.84, 5.65, 32.5), pBR = isoR(0.84, 5.65, 21.5), pBL = isoR(0.84, 5.01, 21.5);
        const sceneIdx = Math.floor(nowSec * 0.45) % 3;
        const skyCols = ["#8ADAF2", "#F7C496", "#AEE6C2"];
        const gndCols = ["#6CA876", "#8B6E8C", "#E89A7E"];
        ctx.save();
        ctx.beginPath();
        ctx.moveTo(pTL.x, pTL.y); ctx.lineTo(pTR.x, pTR.y); ctx.lineTo(pBR.x, pBR.y); ctx.lineTo(pBL.x, pBL.y);
        ctx.closePath();
        ctx.clip();
        ctx.fillStyle = skyCols[sceneIdx];
        ctx.fillRect(Math.min(pTL.x, pBL.x) - 2, Math.min(pTL.y, pTR.y) - 2, 32 * sc, 28 * sc);
        // Moving cute cartoon horizon + tiny animated sprite inside CRT glass!
        const midL = isoR(0.84, 5.01, 25.5), midR = isoR(0.84, 5.65, 25.5);
        poly([midL, midR, pBR, pBL], gndCols[sceneIdx]);
        const tvU = 0.25 + ((nowSec * 0.25) % 0.55);
        const tvSp = isoR(0.84, 5.01 + tvU * 0.64, 27 + Math.sin(nowSec * 4) * 1.4);
        ctx.fillStyle = "#FFF9E6";
        ctx.fillRect(Math.round(tvSp.x - 1 * sc), Math.round(tvSp.y - 1 * sc), Math.max(2, Math.round(4 * sc)), Math.max(2, Math.round(4 * sc)));
        ctx.restore();
        // Cozy flickering CRT TV ambient light cone spilling onto the floor in front of the console!
        const tvCenter = isoR(0.95, 5.35, 26);
        const tvPulse = 0.04 * Math.sin(nowSec * 7.5);
        const tvg = ctx.createRadialGradient(tvCenter.x, tvCenter.y, 2 * sc, tvCenter.x + 18 * sc, tvCenter.y + 8 * sc, 62 * sc);
        tvg.addColorStop(0, `rgba(176, 232, 242, ${(isNight ? 0.34 : isDusk ? 0.22 : 0.14) + tvPulse})`);
        tvg.addColorStop(1, "rgba(176, 232, 242, 0)");
        ctx.fillStyle = tvg; ctx.fillRect(0, 0, RW, RH);
      }

      // 5. TRUE 3D ISOMETRIC Z-SORTED FOREGROUND FURNITURE & ACTORS
      const queue = [];

      queue.push({
        depth: 5.0,
        draw: () => {
          drawLayerBlend(layerImg("desk_day"), layerImg("desk_night"));
          const mugTop = isoR(2.32, 3.70, 31);
          const st = (nowSec * 7) % 12;
          if (st < 9) {
            ctx.fillStyle = isNight ? "rgba(255, 236, 196, 0.58)" : "rgba(255, 255, 255, 0.80)";
            ctx.fillRect(Math.round(mugTop.x + Math.sin(st) * 1.2 * sc), Math.round(mugTop.y - st * sc), is2x() ? 1 : 2, is2x() ? 1 : 2);
          }
        }
      });

      const sleepBr = (mango.state === "sleeping" || mango.state === "bed_wake") && !activeChat ? (Math.sin(nowSec * 2.0) > 0 ? 0 : (is2x() ? 0 : -1)) : 0;
      queue.push({
        depth: 6.1,
        draw: () => drawLayerBlend(layerImg("quilt_day"), layerImg("quilt_night"), sleepBr)
      });

      const mSpr = getMangoSprite(nowSec);
      const mPose = effectiveMangoPose();
      const isBedChatSit = activeChat && (mPose === "sleeping" || mPose === "bed_wake");
      const isBedEdgeSit = mPose === "bed_sit_edge";
      const mDepth = (isBedChatSit || isBedEdgeSit) ? 6.50
                   : (mPose === "sleeping" || mPose === "bed_wake") ? 5.25
                   : (mPose === "armchair_tv") ? 12.2
                   : (mango.gx + mango.gy);
      queue.push({
        depth: mDepth,
        draw: () => {
          const p = isBedChatSit
            ? isoR(SPOTS.bedSit.gx, SPOTS.bedSit.gy, SPOTS.bedSit.gz)
            : (isBedEdgeSit ? isoR(SPOTS.bedEdge.gx, SPOTS.bedEdge.gy, SPOTS.bedEdge.gz) : isoR(mango.gx, mango.gy, mango.gz));
          const br = Math.sin(nowSec * 2.0) > 0 ? 0 : (is2x() ? 0 : 1);
          if (isBedChatSit) {
            // Seated squarely ON THE BED mattress/quilt leaning against the white pillow!
            const bob = Math.sin(nowSec * 2.4) > 0 ? 0 : (is2x() ? 0 : 1);
            drawShadow(p.x, p.y + 1 * sc, 11 * sc, 4.5 * sc, isNight ? 0.28 : 0.16);
            drawAnchored(mSpr.img, p.x, p.y + 3 * sc + bob, false, tintRoom);
          } else if (isBedEdgeSit) {
            const bob = Math.sin(nowSec * 2.4) > 0 ? 0 : (is2x() ? 0 : 1);
            drawShadow(p.x, p.y + 3 * sc, 11 * sc, 4.5 * sc, isNight ? 0.30 : 0.18);
            drawAnchored(mSpr.img, p.x, p.y + 5 * sc + bob, false, tintRoom);
          } else if (mPose === "sleeping" || mPose === "bed_wake") {
            drawAnchored(mSpr.img, p.x + 5 * sc, p.y + 14 * sc + br, false, tintRoom);
          } else if (mPose === "studying") {
            const bob = Math.sin(nowSec * 2.6) > 0 ? 0 : (is2x() ? 0 : 1);
            drawAnchored(mSpr.img, p.x + 1 * sc, p.y + 5 * sc + bob, false, tintDesk);
          } else if (mPose === "armchair_tv") {
            // Relaxed seated Mango watching the glowing retro CRT TV across the rug!
            const bob = Math.sin(nowSec * 1.8) > 0 ? 0 : (is2x() ? 0 : 1);
            drawAnchored(mSpr.img, p.x, p.y + 4 * sc + bob, mSpr.flip, tintRoom);
          } else if (mPose === "rug_cuddle") {
            drawShadow(p.x, p.y + 1 * sc, 13 * sc, 5.5 * sc, isNight ? 0.32 : 0.20);
            drawAnchored(mSpr.img, p.x, p.y + 2 * sc, false, tintRoom);
            if (!activeChat && Math.floor(nowSec * 1.5) % 2 === 0) {
              drawPixelHeart(p.x + 11 * sc, p.y - 36 * sc - (Math.floor(nowSec * 4) % 3) * sc);
            }
          } else {
            drawShadow(p.x, p.y, 12 * sc, 5.5 * sc, isNight ? 0.34 : 0.20);
            drawAnchored(mSpr.img, p.x, p.y, mSpr.flip, tintRoom);
          }
        }
      });

      const cSpr = getCatSprite(nowSec);
      const curCatSpot = CAT_SPOTS[cat.spotKey];
      const onSpot = curCatSpot && Math.hypot(cat.gx - curCatSpot.gx, cat.gy - curCatSpot.gy) < 0.35 && Math.abs(cat.gz - curCatSpot.gz) < 6;
      const cDepth = (onSpot && curCatSpot.depth !== null) ? curCatSpot.depth
                   : (cat.gx > 3.4 && cat.gy < 2.2 && cat.gz > 10) ? 6.6
                   : (cat.gx > 1.5 && cat.gx < 3.0 && cat.gy > 1.5 && cat.gy < 4.2 && cat.gz > 14) ? 5.45
                   : (cat.gx > 5.7 && cat.gy > 4.7 && cat.gz > 8) ? 12.2
                   : (cat.gx > 6.4 && cat.gy > 2.8 && cat.gz > 16) ? 13.5
                   : (cat.gx + cat.gy);
      queue.push({
        depth: cDepth,
        draw: () => {
          const p = isoR(cat.gx, cat.gy, cat.gz);
          const br = (cat.state === "napping" || cat.state === "rug_cuddle") ? (Math.sin(nowSec * 2.1 + 0.8) > 0 ? 0 : (is2x() ? 0 : 1)) : 0;
          const eatBob = (cat.state === "eating" && !activeChat) ? (Math.sin(nowSec * 6.5) > 0 ? 0 : (is2x() ? 0 : 1)) : 0;
          drawShadow(p.x, p.y, ((cat.state === "napping" || cat.state === "rug_cuddle") ? 12 : 9.5) * sc, 4.2 * sc, isNight ? 0.3 : 0.18);
          drawAnchored(cSpr.img, p.x, p.y + br + eatBob, cSpr.flip, tintRoom);
          if ((cat.state === "rug_cuddle" || (cat.state === "napping" && onSpot && cat.spotKey !== "bedFoot")) && !activeChat && Math.floor(nowSec * 1.4) % 4 === 0) {
            drawMusicNote(p.x + 11 * sc, p.y - 19 * sc - (Math.floor(nowSec * 5) % 4) * sc, isNight ? "#FCE8A6" : "#5B8366");
          }
        }
      });

      queue.push({
        depth: 13.0,
        draw: () => drawLayerBlend(layerImg("fg_day"), layerImg("fg_night"))
      });

      queue.sort((a, b) => a.depth - b.depth);
      queue.forEach(item => item.draw());

      // 6. Warm Olive Desk Lamp Bulb + Glow Pool (Rain / Snow / Dusk / Night!)
      if (lampOn) {
        const bulb = isoR(2.24, 2.16, 39);
        ctx.fillStyle = "#FFF5B8";
        ctx.fillRect(Math.round(bulb.x - 2 * sc), Math.round(bulb.y), Math.max(2, Math.round(6 * sc)), Math.max(1, Math.round(3 * sc)));
        const lp = isoR(2.24, 2.16, 36);
        const pulse = Math.sin(nowSec * 2.2) * 0.025;
        const lg = ctx.createRadialGradient(lp.x, lp.y, 4 * sc, lp.x + 8 * sc, lp.y + 14 * sc, 92 * sc);
        if (isNight) {
          lg.addColorStop(0, `rgba(255, 226, 138, ${0.44 + pulse})`);
          lg.addColorStop(0.45, `rgba(246, 184, 92, ${0.18 + pulse * 0.5})`);
          lg.addColorStop(1, "rgba(246, 184, 92, 0)");
        } else {
          lg.addColorStop(0, "rgba(255, 230, 145, 0.36)");
          lg.addColorStop(0.50, "rgba(246, 190, 102, 0.13)");
          lg.addColorStop(1, "rgba(246, 190, 102, 0)");
        }
        ctx.fillStyle = lg;
        ctx.fillRect(0, 0, RW, RH);
      }

      // 7. Floating Sleep Zzz / Chat Sparkles & Heart
      const mScr = isBedChatSit
        ? isoR(SPOTS.bedSit.gx, SPOTS.bedSit.gy, SPOTS.bedSit.gz)
        : (isBedEdgeSit ? isoR(SPOTS.bedEdge.gx, SPOTS.bedEdge.gy, SPOTS.bedEdge.gz) : isoR(mango.gx, mango.gy, mango.gz));
      if (mango.state === "sleeping" && !activeChat) {
        const zLift = (nowSec * 9) % 18;
        drawPixelZ(mScr.x + (10 + Math.sin(nowSec * 2) * 2) * sc, mScr.y - (24 + zLift) * sc, isNight ? "#FCE8A6" : "#5D8268", true);
        if (zLift > 5) drawPixelZ(mScr.x + 20 * sc, mScr.y - (32 + ((zLift + 6) % 18)) * sc, isNight ? "#D3E3D7" : "#89AA91", false);
      }
      if (activeChat && chatState === "synced") {
        const sp = Math.floor(nowSec * 4) % 2 === 0;
        drawPixelSparkle(mScr.x - 20 * sc, mScr.y - 44 * sc, sp ? "#FFD84D" : "#FFF3B0");
        drawPixelSparkle(mScr.x + 20 * sc, mScr.y - 48 * sc, sp ? "#FFF3B0" : "#FFD84D");
      }
      if (activeChat && chatState === "care") {
        drawPixelHeart(mScr.x + 15 * sc, mScr.y - (44 + (Math.floor(nowSec * 3) % 2) * 2) * sc);
      }

      // 8. Blit 160x120 chunky pixel buffer -> 320x240 LCD at crisp exact 2x nearest-neighbor!
      if (is2x()) {
        dispCtx.imageSmoothingEnabled = false;
        dispCtx.clearRect(0, 0, W, H);
        dispCtx.drawImage(buf2x, 0, 0, W, H);
      }
    }

    // =========================================================================
    // LIVE BUBBLE POSITIONING & 3-BUTTON CONTROLS
    // =========================================================================
    function positionBubbleLive() {
      const bubble = document.getElementById("speechBubble");
      if (!bubble.classList.contains("visible")) return;
      const tail = document.getElementById("bubbleTail");
      const dots = document.getElementById("thoughtDots");
      const mPose = effectiveMangoPose();
      const isSleep = mPose === "sleeping" || mPose === "bed_wake" || mPose === "bed_sit_edge";
      const isStudy = mPose === "studying";
      const mScr = (mPose === "bed_sit_edge")
        ? iso(SPOTS.bedEdge.gx, SPOTS.bedEdge.gy, SPOTS.bedEdge.gz)
        : (isSleep ? iso(SPOTS.bedSit.gx, SPOTS.bedSit.gy, SPOTS.bedSit.gz) : iso(mango.gx, mango.gy, mango.gz));
      const headX = mScr.x;
      const headMidY = mScr.y - 24;
      const headTopY = mScr.y - 44;

      bubble.classList.remove("dir-right", "dir-left");
      tail.style.top = ""; dots.style.top = "";
      tail.style.left = ""; dots.style.left = "";

      const baseW = chatState === "listening" ? 160 : chatState === "thinking" ? 158 : 168;
      bubble.style.width = baseW + "px";
      const bubbleH = bubble.offsetHeight || 50;

      // Smart 3-way placement so the speech bubble MATHEMATICALLY NEVER covers Mango's face or ears!
      const canFitAbove = !isStudy && !isSleep && (headTopY - bubbleH - 10 >= 22);
      if (isStudy || (!canFitAbove && headX < 160)) {
        // Place cleanly to the RIGHT of seated Mango, high enough to keep Mango, rainy window, lamp & Kitten visible!
        bubble.classList.add("dir-right");
        const leftPx = Math.min(320 - baseW - 8, Math.max(headX + 22, 142));
        const topPx = 26;
        const tTop = Math.max(12, Math.min(bubbleH - 14, headMidY - topPx - 6));
        bubble.style.left = Math.round(leftPx) + "px";
        bubble.style.top = Math.round(topPx) + "px";
        tail.style.top = Math.round(tTop) + "px";
        dots.style.top = Math.round(tTop) + "px";
      } else if (isSleep || !canFitAbove) {
        // Place cleanly to the LEFT of Mango sitting up in bed, high enough to keep Mango, Kitten & desk lamp visible!
        bubble.classList.add("dir-left");
        const leftPx = Math.max(8, headX - baseW - 24);
        const topPx = 26;
        const tTop = Math.max(12, Math.min(bubbleH - 14, headMidY - topPx - 6));
        bubble.style.left = Math.round(leftPx) + "px";
        bubble.style.top = Math.round(topPx) + "px";
        tail.style.top = Math.round(tTop) + "px";
        dots.style.top = Math.round(tTop) + "px";
      } else {
        // On the spacious lower rug: float cleanly ABOVE Mango's ears with bottom tail!
        const leftPx = Math.max(8, Math.min(320 - baseW - 8, headX - baseW * 0.45));
        const topPx = Math.max(22, Math.min(headTopY - bubbleH - 9, 98));
        const tailOffset = Math.max(14, Math.min(baseW - 22, headX - leftPx - 5));
        bubble.style.left = Math.round(leftPx) + "px";
        bubble.style.top = Math.round(topPx) + "px";
        tail.style.left = Math.round(tailOffset) + "px";
        dots.style.left = Math.round(tailOffset) + "px";
      }
    }

    function updateHUDAndBubble() {
      const screen = document.getElementById("lcdScreen");
      const hudLeft = document.getElementById("hudLeft");
      const hudClockText = document.getElementById("hudClockText");
      const led = document.getElementById("hwLed");
      const bubble = document.getElementById("speechBubble");
      const content = document.getElementById("bubbleContent");
      const settings = document.getElementById("lcdSettings");

      screen.classList.toggle("is-night", timeMode === "night");
      settings.classList.toggle("open", chatState === "settings");
      if (chatState === "settings") renderSettingsMenu();

      const clockStr = timeMode === "night" ? "22:30" : timeMode === "dusk" ? "18:10" : "14:25";
      const wxLabel = timeMode === "night"
        ? { sunny: "晴夜 18°", cloudy: "多云 16°", rain: "夜雨 14°", snow: "夜雪 0°" }[weather]
        : { sunny: "晴 22°", cloudy: "多云 19°", rain: "小雨 16°", snow: "小雪 1°" }[weather];

      hudLeft.className = "hud-pill";
      led.className = "hw-led" + (timeMode === "night" ? " led-night" : "");

      if (chatState === "listening") {
        hudLeft.classList.add("tone-listen");
        hudClockText.innerHTML = `<span class="hud-dot"></span> 聆听中…`;
        led.className = "hw-led led-listen";
      } else if (chatState === "thinking") {
        hudLeft.classList.add("tone-listen");
        hudClockText.innerHTML = `<span class="hud-dot"></span> 思考中…`;
        led.className = "hw-led led-think";
      } else if (chatState === "speaking" || chatState === "synced" || chatState === "care") {
        hudClockText.textContent = `${clockStr} · ${wxLabel}`;
        led.className = "hw-led " + (chatState === "care" ? "led-care" : "led-listen");
      } else {
        hudClockText.textContent = `${clockStr} · ${wxLabel}`;
      }

      const showBubble = ["listening", "thinking", "speaking", "synced", "care"].includes(chatState);
      bubble.className = "speech-bubble";
      fullBubbleText = "";
      shownChars = 0;
      if (!showBubble) return;

      // Unified single clean comic bubble across ALL conversation states (NO varying themes or headers!)
      if (chatState === "listening") {
        content.innerHTML = `
          <div style="display:flex;align-items:center;">
            <span class="px-wave"><span></span><span></span><span></span><span></span><span></span></span>
            <span>我在听，随时可以说话…</span>
          </div>
        `;
      } else if (chatState === "thinking") {
        content.innerHTML = `<div class="bubble-text">我想一下，翻翻最近的记录…</div>`;
      } else if (chatState === "speaking") {
        fullBubbleText = "好呀！先发完 Q4 复盘最轻松，剩下的留给周末泡茶慢慢聊。";
        shownChars = 4;
        content.innerHTML = `<div class="bubble-text" id="bubbleTypeText">${fullBubbleText.slice(0, shownChars)}</div>`;
      } else if (chatState === "synced") {
        fullBubbleText = "已帮你勾掉「周五前发完 Q4 项目复盘」啦！";
        shownChars = 4;
        content.innerHTML = `<div class="bubble-text" id="bubbleTypeText">${fullBubbleText.slice(0, shownChars)}</div>`;
      } else if (chatState === "care") {
        fullBubbleText = "连续晚归辛苦啦，今晚先泡个热水脚歇会儿，复盘明早再发也来得及。";
        shownChars = 4;
        content.innerHTML = `<div class="bubble-text" id="bubbleTypeText">${fullBubbleText.slice(0, shownChars)}</div>`;
      }

      bubble.classList.add("visible");
      requestAnimationFrame(positionBubbleLive);
    }

    function renderControls() {
      document.getElementById("btnDay").classList.toggle("active", timeMode === "day");
      document.getElementById("btnDusk").classList.toggle("active", timeMode === "dusk");
      document.getElementById("btnNight").classList.toggle("active", timeMode === "night");
      document.querySelectorAll("#weatherRow .chip-btn").forEach(b => b.classList.toggle("active", b.dataset.weather === weather));
      document.querySelectorAll("#activityRow .chip-btn").forEach(b => b.classList.toggle("active", b.dataset.act === activity));
      document.getElementById("stateGrid").innerHTML = CHAT_STATES.map(s => `
        <button class="state-btn ${s.id === chatState ? "active" : ""}" onclick="setChatState('${s.id}')">
          <div class="st-top"><span>${s.name}</span><span class="st-tag">${s.tag}</span></div>
          <div class="st-desc">${s.desc}</div>
        </button>
      `).join("");
    }

    function renderSettingsMenu() {
      document.getElementById("settingsList").innerHTML = MENU_ITEMS.map((it, i) => `
        <div class="settings-row ${i === curMenuIdx ? "selected" : ""}">
          <span>${it.label}</span><span style="opacity:0.85;font-size:10px;">${it.getVal()}</span>
        </div>
      `).join("");
    }

    function setTimeMode(m) { timeMode = m; renderControls(); updateHUDAndBubble(); }
    function setWeather(w) { weather = w; renderControls(); updateHUDAndBubble(); }
    function setActivity(a) {
      activity = a;
      mango.returnToArmchair = false;
      if (chatState !== "idle" && chatState !== "settings") chatState = "idle";
      sendActorsToActivity(a);
      renderControls();
      updateHUDAndBubble();
    }
    function setChatState(s) {
      const enteringChat = s !== "idle" && s !== "settings";
      const inArmchair = mango.state === "armchair_tv" || Math.hypot(mango.gx - SPOTS.armchairSeat.gx, mango.gy - SPOTS.armchairSeat.gy) < 0.48;
      if (enteringChat && inArmchair) {
        // Step smoothly off the TV armchair onto the rug to face the user and answer!
        mango.returnToArmchair = true;
        mango.speed = 3.8;
        mango.path = [{ ...SPOTS.armchairEntry }, { ...SPOTS.armchairStand }];
        mango.state = "walking";
      } else if (!enteringChat && mango.returnToArmchair) {
        mango.returnToArmchair = false;
        mango.speed = 2.15;
        if (activity === "play" && playPhase === "armchair_tv") {
          routeIso(mango, SPOTS.armchairSeat);
        }
      }
      chatState = s;
      renderControls();
      updateHUDAndBubble();
    }

    function setPixelMode(m) {
      pixelMode = m;
      document.getElementById("btnPx2x").classList.toggle("active", m === "2x");
      document.getElementById("btnPx1x").classList.toggle("active", m === "1x");
      const fb = document.getElementById("flashBadge");
      if (fb) fb.textContent = (m === "2x" ? FLASH_2X_KB : FLASH_1X_KB) + " KB / 8 MB";
    }
    function setShell(s) {
      const el = document.getElementById("hwShell");
      el.classList.toggle("shell-cream", s === "cream");
      el.classList.toggle("shell-charcoal", s === "charcoal");
      document.getElementById("btnShellCream").classList.toggle("active", s === "cream");
      document.getElementById("btnShellDark").classList.toggle("active", s === "charcoal");
    }
    function setZoom(z) {
      const el = document.getElementById("scaleWrap");
      el.classList.toggle("zoom-lg", z === "lg");
      el.classList.toggle("zoom-1x", z === "1x");
      document.getElementById("btnZoomLg").classList.toggle("active", z === "lg");
      document.getElementById("btnZoom1x").classList.toggle("active", z === "1x");
    }

    function showToast(msg) {
      const t = document.getElementById("lcdToast");
      t.textContent = msg; t.classList.add("show");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => t.classList.remove("show"), 1200);
    }

    function handleBootClick() {
      clearTimeout(bootTimer);
      bootTimer = setTimeout(() => {
        stopStory();
        if (chatState === "settings") { MENU_ITEMS[curMenuIdx].action(); renderSettingsMenu(); return; }
        const cycle = ["idle", "listening", "thinking", "speaking"];
        setChatState(cycle[(cycle.indexOf(chatState) + 1) % cycle.length]);
      }, 210);
    }
    function handleBootDblClick() {
      clearTimeout(bootTimer); stopStory();
      setChatState(chatState === "settings" ? "idle" : "settings");
    }
    function handleVol(delta) {
      if (chatState === "settings") {
        curMenuIdx = (curMenuIdx - delta + MENU_ITEMS.length) % MENU_ITEMS.length;
        renderSettingsMenu();
      } else {
        curVolume = Math.max(0, Math.min(100, curVolume + delta * 10));
        showToast("音量 " + curVolume + "%");
      }
    }

    function stopStory() {
      if (storyTimer) { clearTimeout(storyTimer); storyTimer = null; }
      const b = document.getElementById("btnAutoStory");
      b.classList.remove("playing");
      b.textContent = "▶ 演练小屋一天";
    }

    function toggleStory() {
      if (storyTimer) { stopStory(); return; }
      const b = document.getElementById("btnAutoStory");
      b.classList.add("playing");
      b.textContent = "■ 停止演练";
      const scenes = [
        { time: "day", wx: "sunny", act: "study", chat: "idle", delay: 2400 },
        { time: "day", wx: "rain", act: "study", chat: "speaking", delay: 3200 },
        { time: "dusk", wx: "cloudy", act: "play", chat: "idle", delay: 5600 },
        { time: "night", wx: "sunny", act: "sleep", chat: "idle", delay: 4600 },
        { time: "night", wx: "sunny", act: "sleep", chat: "care", delay: 3200 },
        { time: "night", wx: "sunny", act: "sleep", chat: "idle", delay: 2400 }
      ];
      let idx = 0;
      function next() {
        const sc = scenes[idx];
        const actChanged = sc.act !== activity;
        timeMode = sc.time; weather = sc.wx; activity = sc.act; chatState = sc.chat;
        if (actChanged) sendActorsToActivity(activity);
        renderControls();
        updateHUDAndBubble();
        idx++;
        if (idx < scenes.length) storyTimer = setTimeout(next, sc.delay);
        else stopStory();
      }
      next();
    }

    let lastTs = performance.now();
    function gameLoop(ts) {
      const dt = Math.min(0.06, (ts - lastTs) / 1000);
      lastTs = ts;
      updateSimulation(dt);
      renderScene(ts / 1000);
      requestAnimationFrame(gameLoop);
    }

    for (const [k, uri] of Object.entries(ASSET_URIS)) {
      const img = new Image();
      img.onload = () => {
        loadedCount++;
        if (loadedCount === totalAssets) {
          lastTs = performance.now();
          requestAnimationFrame(gameLoop);
        }
      };
      img.src = uri;
      IMGS[k] = img;
    }

    renderControls();
    updateHUDAndBubble();
  </script>
</body>
</html>
"""


if __name__ == "__main__":
    build()
