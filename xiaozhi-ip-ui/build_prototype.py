"""Build standalone offline-ready 1:1 HTML prototype for the 2.0-inch 知间 Mango Xiaozhi LCD UI."""

from __future__ import annotations

import base64
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOOD_DIR = ROOT / "public" / "assets" / "dogcat" / "crayon-moods"
LOGO_SVG = ROOT / "public" / "assets" / "brand" / "logo" / "zhijian-mark.svg"
OUT_HTML = Path(__file__).resolve().parent / "mango_screen_prototype.html"

STICKER_FILES = {
    "calm": "mood-calm.webp",
    "expectant": "mood-expectant.webp",
    "confused": "mood-confused.webp",
    "approve": "mood-approve.webp",
    "proud": "mood-proud.webp",
    "missing": "mood-missing.webp",
    "tease": "mood-tease.webp",
    "tired": "mood-tired.webp",
    "crying": "mood-crying.webp",
    "cool": "mood-cool.webp",
    "angry": "mood-angry.webp",
    "awkward": "mood-awkward.webp",
    "overloaded": "mood-overloaded.webp",
}


def encode_webp(path: Path) -> str:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/webp;base64,{b64}"


def encode_svg(path: Path) -> str:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def build() -> None:
    stickers = {key: encode_webp(MOOD_DIR / fname) for key, fname in STICKER_FILES.items()}
    mark_uri = encode_svg(LOGO_SVG) if LOGO_SVG.exists() else ""

    html = HTML_TEMPLATE.replace("__STICKERS_JSON__", json.dumps(stickers, ensure_ascii=False))
    html = html.replace("__MARK_URI__", mark_uri)
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"Wrote {OUT_HTML} ({OUT_HTML.stat().st_size / 1024:.1f} KB)")


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>知间 Mango × 小智 2.0 寸专属 IP 屏幕示意（1:1 交互原型）</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@500;700&family=Noto+Sans+SC:wght@400;500;600;700&display=swap" rel="stylesheet" />
  <style>
    :root {
      /* Studio page palette — warm stationery atelier */
      --studio-bg: #efeae0;
      --studio-paper: #f8f7f2;
      --studio-surface: #ffffff;
      --studio-ink: #26382e;
      --studio-muted: #5b6d61;
      --studio-accent: #365c49;
      --studio-accent-soft: #e5eee5;
      --studio-peach: #e5a68e;
      --studio-rose: #f4e8e3;
      --studio-line: rgba(54, 92, 73, 0.14);
      --studio-shadow: 0 22px 54px rgba(32, 46, 38, 0.12), 0 4px 12px rgba(32, 46, 38, 0.05);
      --font-display: "LXGW WenKai", "Noto Serif SC", "Songti SC", "STKaiti", serif;
      --font-body: "Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }

    body {
      min-height: 100vh;
      font-family: var(--font-body);
      color: var(--studio-ink);
      background:
        radial-gradient(90% 55% at 10% 0%, rgba(229, 238, 229, 0.75) 0%, transparent 58%),
        radial-gradient(80% 50% at 92% 10%, rgba(244, 232, 227, 0.72) 0%, transparent 55%),
        var(--studio-bg);
      padding: 26px 24px 48px;
      -webkit-font-smoothing: antialiased;
    }

    .page {
      max-width: 1180px;
      margin: 0 auto;
    }

    /* Editorial Top Header */
    .masthead {
      display: flex;
      align-items: flex-end;
      justify-content: space-between;
      gap: 20px;
      padding-bottom: 18px;
      border-bottom: 1px solid var(--studio-line);
      margin-bottom: 28px;
      flex-wrap: wrap;
    }
    .brand-lockup {
      display: flex;
      align-items: center;
      gap: 14px;
    }
    .brand-badge {
      width: 44px;
      height: 44px;
      border-radius: 14px;
      background: var(--studio-paper);
      border: 1px solid var(--studio-line);
      display: grid;
      place-items: center;
      box-shadow: 0 6px 18px rgba(38, 56, 46, 0.08);
    }
    .brand-badge img { width: 28px; height: 28px; }
    .masthead h1 {
      font-family: var(--font-display);
      font-size: 24px;
      font-weight: 700;
      letter-spacing: 0.02em;
      color: var(--studio-ink);
    }
    .masthead .subtitle {
      font-size: 13px;
      color: var(--studio-muted);
      margin-top: 3px;
    }
    .spec-pills {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .spec-pill {
      font-size: 12px;
      padding: 5px 11px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.78);
      border: 1px solid var(--studio-line);
      color: var(--studio-muted);
      font-weight: 500;
    }
    .spec-pill strong { color: var(--studio-accent); font-weight: 600; }

    /* Main Split Stage */
    .workspace {
      display: grid;
      grid-template-columns: minmax(380px, 1.05fr) minmax(360px, 0.95fr);
      gap: 28px;
      align-items: start;
    }
    @media (max-width: 940px) {
      .workspace { grid-template-columns: 1fr; }
    }

    /* Hardware Showcase Stage */
    .stage-card {
      background: linear-gradient(160deg, rgba(255, 255, 255, 0.86) 0%, rgba(248, 247, 242, 0.94) 100%);
      border: 1px solid rgba(255, 255, 255, 0.9);
      border-radius: 28px;
      padding: 24px 24px 22px;
      box-shadow: var(--studio-shadow);
      display: flex;
      flex-direction: column;
      align-items: center;
      position: relative;
      overflow: hidden;
    }
    .stage-card::before {
      content: "";
      position: absolute;
      inset: 0;
      background-image: radial-gradient(rgba(54, 92, 73, 0.07) 1px, transparent 1px);
      background-size: 18px 18px;
      pointer-events: none;
      opacity: 0.6;
    }

    .stage-toolbar {
      position: relative;
      z-index: 2;
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
      margin-bottom: 18px;
    }
    .seg-group {
      display: inline-flex;
      background: rgba(38, 56, 46, 0.06);
      border-radius: 11px;
      padding: 3px;
      gap: 2px;
    }
    .seg-btn {
      border: none;
      background: transparent;
      color: var(--studio-muted);
      font-family: var(--font-body);
      font-size: 11.5px;
      font-weight: 500;
      padding: 5px 8px;
      border-radius: 8px;
      cursor: pointer;
      white-space: nowrap;
      transition: all 180ms ease;
    }
    .seg-btn.active {
      background: #ffffff;
      color: var(--studio-ink);
      font-weight: 600;
      box-shadow: 0 2px 8px rgba(38, 56, 46, 0.1);
    }

    /* Hardware Casing */
    .device-stage {
      position: relative;
      z-index: 2;
      min-height: 540px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 12px 16px 6px;
      width: 100%;
    }
    .device-scale-wrap {
      transition: transform 280ms cubic-bezier(0.22, 1, 0.36, 1);
      transform-origin: center center;
    }
    .device-scale-wrap.zoom-15 { transform: scale(1.36); margin: 58px 0; }
    .device-scale-wrap.zoom-10 { transform: scale(1); margin: 8px 0; }
    @media (max-width: 560px) {
      .device-scale-wrap.zoom-15 { transform: scale(1.06); margin: 14px 0; }
    }

    .hardware-shell {
      position: relative;
      border-radius: 26px;
      padding: 18px 16px 24px;
      transition: all 300ms cubic-bezier(0.22, 1, 0.36, 1);
      user-select: none;
    }
    .hardware-shell.shell-cream {
      background: linear-gradient(155deg, #f6f2e8 0%, #e7e1d4 100%);
      border: 1.5px solid #fdfbf6;
      box-shadow:
        0 26px 46px rgba(38, 50, 42, 0.22),
        0 6px 14px rgba(38, 50, 42, 0.12),
        inset 0 2px 3px rgba(255, 255, 255, 0.9),
        inset 0 -3px 6px rgba(86, 74, 56, 0.12);
    }
    .hardware-shell.shell-charcoal {
      background: linear-gradient(155deg, #323c37 0%, #202824 100%);
      border: 1.5px solid #44514a;
      box-shadow:
        0 28px 50px rgba(14, 22, 18, 0.42),
        0 6px 16px rgba(14, 22, 18, 0.26),
        inset 0 1.5px 2px rgba(255, 255, 255, 0.14),
        inset 0 -3px 6px rgba(0, 0, 0, 0.35);
    }

    /* Top Hardware Camera + Status LED Strip */
    .hw-top-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 6px 10px;
    }
    .hw-lens {
      width: 12px;
      height: 12px;
      border-radius: 50%;
      background: radial-gradient(circle at 38% 35%, #516375 0%, #1a2126 52%, #0c1012 100%);
      box-shadow: inset 0 1px 2px rgba(255, 255, 255, 0.28), 0 0 0 2px rgba(0, 0, 0, 0.12);
    }
    .hw-brand-etch {
      font-family: var(--font-display);
      font-size: 10px;
      letter-spacing: 0.24em;
      opacity: 0.55;
      color: #544b3d;
    }
    .shell-charcoal .hw-brand-etch { color: #b7c4ba; }
    .hw-led {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: #6da483;
      box-shadow: 0 0 8px rgba(109, 164, 131, 0.85);
      transition: all 240ms ease;
    }
    .hw-led.led-listening { background: #46b978; box-shadow: 0 0 10px rgba(70, 185, 120, 0.95); animation: ledPulse 1.1s infinite; }
    .hw-led.led-thinking { background: #e5a68e; box-shadow: 0 0 10px rgba(229, 166, 142, 0.95); animation: ledPulse 0.8s infinite; }
    .hw-led.led-care { background: #df8e72; box-shadow: 0 0 11px rgba(223, 142, 114, 0.95); animation: ledPulse 1.6s infinite; }

    @keyframes ledPulse {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.45; transform: scale(0.84); }
    }

    /* Interactive Physical Side Buttons (matching zhengchen_minicam.cc!) */
    .hw-buttons {
      position: absolute;
      right: -8px;
      top: 66px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .hw-btn {
      width: 8px;
      border: none;
      border-radius: 0 4px 4px 0;
      cursor: pointer;
      position: relative;
      transition: transform 110ms ease, filter 150ms ease;
    }
    .hw-btn:active { transform: translateX(-2px); }
    .hw-btn-boot { height: 34px; background: linear-gradient(180deg, #5c816d 0%, #365c49 100%); box-shadow: 2px 1px 4px rgba(0, 0, 0, 0.18); }
    .hw-btn-vol { height: 22px; background: linear-gradient(180deg, #b8b2a5 0%, #9b9588 100%); box-shadow: 2px 1px 3px rgba(0, 0, 0, 0.15); }
    .shell-charcoal .hw-btn-vol { background: linear-gradient(180deg, #56635c 0%, #3d4842 100%); }
    .hw-btn::after {
      content: attr(data-tip);
      position: absolute;
      left: 14px;
      top: 50%;
      transform: translateY(-50%);
      white-space: nowrap;
      font-size: 10px;
      padding: 3px 7px;
      border-radius: 6px;
      background: rgba(38, 56, 46, 0.9);
      color: #f8f7f2;
      opacity: 0;
      pointer-events: none;
      transition: opacity 150ms ease;
    }
    .hw-btn:hover::after { opacity: 1; }

    /* Bottom Speaker Grille */
    .hw-speaker {
      display: flex;
      justify-content: center;
      gap: 5px;
      margin-top: 12px;
      opacity: 0.42;
    }
    .hw-speaker span {
      width: 4px;
      height: 4px;
      border-radius: 50%;
      background: #4e473c;
    }
    .shell-charcoal .hw-speaker span { background: #0d1210; }

    /* Glass Bezel enclosing the exact 240x320 / 320x240 IPS LCD */
    .lcd-bezel {
      background: #141816;
      padding: 7px;
      border-radius: 14px;
      box-shadow: inset 0 2px 6px rgba(0, 0, 0, 0.65);
      position: relative;
    }
    .lcd-bezel::after {
      content: "";
      position: absolute;
      inset: 7px;
      border-radius: 8px;
      background: linear-gradient(132deg, rgba(255, 255, 255, 0.11) 0%, transparent 32%, transparent 80%, rgba(255, 255, 255, 0.04) 100%);
      pointer-events: none;
      z-index: 30;
    }

    /* ===================================================================
       EXACT 2.0-INCH ST7789 LCD SCREEN (240x320 Portrait / 320x240 Landscape)
       Colors match src/styles/foundation/tokens.css verbatim!
       =================================================================== */
    .lcd-screen {
      --lcd-bg: #f8f7f2;
      --lcd-surface: #ffffff;
      --lcd-subtle: #f1f3ec;
      --lcd-ink: #26382e;
      --lcd-secondary: #526458;
      --lcd-accent: #365c49;
      --lcd-on-accent: #ffffff;
      --lcd-sage-bg: #e5eee5;
      --lcd-sage-ink: #315f47;
      --lcd-apricot-bg: #f9e9df;
      --lcd-apricot-ink: #8a5442;
      --lcd-stamp: #cda78e;
      --lcd-line: #e5e8e1;
      --lcd-aura-1: rgba(229, 238, 229, 0.9);
      --lcd-aura-2: rgba(244, 232, 227, 0.72);
      --lcd-art-plate: transparent;

      width: 240px;
      height: 320px;
      border-radius: 8px;
      overflow: hidden;
      position: relative;
      display: flex;
      flex-direction: column;
      background:
        radial-gradient(115% 58% at 12% 0%, var(--lcd-aura-1) 0%, transparent 62%),
        radial-gradient(95% 48% at 92% 8%, var(--lcd-aura-2) 0%, transparent 56%),
        var(--lcd-bg);
      color: var(--lcd-ink);
      transition: width 260ms ease, height 260ms ease, background 260ms ease, color 220ms ease;
    }

    .lcd-screen.theme-dark {
      --lcd-bg: #1e2925;
      --lcd-surface: #283730;
      --lcd-subtle: #24332c;
      --lcd-ink: #ecede4;
      --lcd-secondary: #bdc9ba;
      --lcd-accent: #afd1b7;
      --lcd-on-accent: #1e3527;
      --lcd-sage-bg: #324739;
      --lcd-sage-ink: #cde6d1;
      --lcd-apricot-bg: #44342e;
      --lcd-apricot-ink: #f1c6b2;
      --lcd-stamp: #af9684;
      --lcd-line: #3c4d43;
      --lcd-aura-1: rgba(56, 84, 68, 0.45);
      --lcd-aura-2: rgba(74, 58, 52, 0.34);
      --lcd-art-plate: #edf0e7;
    }

    .lcd-screen.orient-landscape {
      width: 320px;
      height: 240px;
    }

    /* Layer 1: Top Status Bar (exact height 28px in LVGL) */
    .lcd-topbar {
      height: 28px;
      padding: 6px 10px 0;
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-size: 10px;
      font-weight: 600;
      color: var(--lcd-secondary);
      flex-shrink: 0;
      z-index: 4;
    }
    .lcd-top-left {
      display: flex;
      align-items: center;
      gap: 5px;
    }
    .lcd-mark-dot {
      width: 14px;
      height: 14px;
      border-radius: 4px;
      background: var(--lcd-sage-bg);
      display: grid;
      place-items: center;
    }
    .lcd-mark-dot img { width: 10px; height: 10px; }
    .lcd-status-badge {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 10px;
      font-weight: 600;
      background: var(--lcd-sage-bg);
      color: var(--lcd-sage-ink);
      transition: all 200ms ease;
    }
    .lcd-status-badge.tone-apricot {
      background: var(--lcd-apricot-bg);
      color: var(--lcd-apricot-ink);
    }
    .lcd-status-badge.tone-idle {
      background: transparent;
      color: var(--lcd-secondary);
      padding-left: 0;
    }
    .pulse-dot {
      width: 5px;
      height: 5px;
      border-radius: 50%;
      background: currentColor;
      animation: dotBeat 1.2s ease-in-out infinite;
    }
    @keyframes dotBeat {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.35; transform: scale(0.7); }
    }

    .lcd-top-right {
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .wifi-svg { width: 12px; height: 12px; opacity: 0.85; }
    .bat-pill {
      display: inline-flex;
      align-items: center;
      gap: 2px;
      font-size: 9px;
      opacity: 0.85;
    }
    .bat-shell {
      display: inline-flex;
      align-items: stretch;
      width: 16px;
      height: 9px;
      border: 1.2px solid currentColor;
      border-radius: 2.5px;
      padding: 1px;
      position: relative;
    }
    .bat-shell::after {
      content: "";
      position: absolute;
      right: -2.6px;
      top: 2px;
      width: 1.8px;
      height: 3.4px;
      border-radius: 0 1px 1px 0;
      background: currentColor;
    }
    .bat-fill {
      display: block;
      height: 100%;
      width: 78%;
      border-radius: 1px;
      background: var(--lcd-accent);
    }

    /* Layer 2: Main Stage (adapts cleanly between Portrait 240x320 & Landscape 320x240!) */
    .lcd-body {
      flex: 1;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: space-between;
      padding: 6px 12px 10px;
      position: relative;
      min-height: 0;
    }
    .lcd-screen.orient-landscape .lcd-body {
      flex-direction: row;
      align-items: center;
      justify-content: space-between;
      padding: 4px 12px 10px;
      gap: 10px;
    }

    /* Idle Editorial Clock Header */
    .lcd-clock-block {
      text-align: center;
      transition: all 220ms ease;
    }
    .lcd-clock-time {
      font-family: var(--font-display);
      font-size: 32px;
      line-height: 1.05;
      font-weight: 700;
      letter-spacing: 0.03em;
      color: var(--lcd-ink);
    }
    .lcd-clock-date {
      font-size: 10px;
      color: var(--lcd-secondary);
      margin-top: 2px;
      letter-spacing: 0.06em;
    }
    .lcd-screen.orient-landscape .lcd-clock-block {
      text-align: left;
    }
    .lcd-screen.orient-landscape .lcd-clock-time {
      font-size: 30px;
    }

    /* Center Mango Mascot Stage */
    .mango-stage {
      position: relative;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }
    .lcd-screen:not(.orient-landscape) .lcd-body.mode-active .mango-stage {
      flex: 1;
      width: 100%;
    }
    .mango-halo {
      width: 134px;
      height: 134px;
      border-radius: 50%;
      display: grid;
      place-items: center;
      position: relative;
      background: var(--lcd-art-plate);
      transition: all 260ms cubic-bezier(0.22, 1, 0.36, 1);
    }
    /* In Day mode, give a subtle watercolor aura instead of a hard plate */
    .lcd-screen:not(.theme-dark) .mango-halo {
      background: radial-gradient(circle, rgba(255, 255, 255, 0.72) 0%, rgba(229, 238, 229, 0.35) 64%, transparent 74%);
    }
    .lcd-screen.theme-dark .mango-halo {
      box-shadow: 0 0 28px rgba(175, 209, 183, 0.16), inset 0 0 0 2px rgba(255, 255, 255, 0.35);
    }
    .lcd-screen.orient-landscape .mango-halo {
      width: 122px;
      height: 122px;
    }
    .mango-halo.halo-compact {
      width: 130px;
      height: 130px;
    }
    .lcd-screen.orient-landscape .mango-halo.halo-compact {
      width: 116px;
      height: 116px;
    }

    .mango-sprite {
      width: 114px;
      height: 114px;
      object-fit: contain;
      filter: drop-shadow(0 4px 8px rgba(45, 36, 26, 0.1));
      transition: transform 220ms ease;
    }
    .mango-halo.halo-compact .mango-sprite { width: 110px; height: 110px; }
    .lcd-screen.orient-landscape .mango-sprite { width: 104px; height: 104px; }
    .lcd-screen.orient-landscape .mango-halo.halo-compact .mango-sprite { width: 100px; height: 100px; }

    /* Expressive Idle / Listening / Thinking / Speaking Micro-motion */
    .anim-breathe { animation: mangoBreathe 3.4s ease-in-out infinite; }
    .anim-attentive { animation: mangoHop 1.5s ease-in-out infinite; }
    .anim-think { animation: mangoSway 2.1s ease-in-out infinite; }
    .anim-speak { animation: mangoTalk 0.75s ease-in-out infinite; }
    .anim-celebrate { animation: mangoBounce 1.15s cubic-bezier(0.22, 1, 0.36, 1) infinite; }

    @keyframes mangoBreathe {
      0%, 100% { transform: translateY(0) scale(1); }
      50% { transform: translateY(-2.5px) scale(1.018); }
    }
    @keyframes mangoHop {
      0%, 100% { transform: translateY(0) rotate(0deg); }
      40% { transform: translateY(-4px) rotate(-2deg); }
      75% { transform: translateY(-1px) rotate(1.5deg); }
    }
    @keyframes mangoSway {
      0%, 100% { transform: rotate(-2.5deg) translateY(0); }
      50% { transform: rotate(2.5deg) translateY(-2px); }
    }
    @keyframes mangoTalk {
      0%, 100% { transform: translateY(0) scale(1); }
      50% { transform: translateY(-2px) scale(1.03, 0.98); }
    }
    @keyframes mangoBounce {
      0%, 100% { transform: translateY(0) scale(1); }
      45% { transform: translateY(-6px) scale(1.04); }
    }

    /* Right/Bottom Information Panel inside LCD */
    .lcd-info-col {
      width: 100%;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 7px;
      min-width: 0;
    }
    .lcd-screen.orient-landscape .lcd-info-col {
      flex: 1;
      align-items: stretch;
      justify-content: center;
      height: 100%;
    }

    /* Bottom/Side Cards inside 2.0-inch LCD */
    .lcd-subtitle-card {
      width: 100%;
      background: var(--lcd-surface);
      border: 1px solid var(--lcd-line);
      border-radius: 12px;
      padding: 8px 10px;
      box-shadow: 0 3px 10px rgba(38, 56, 46, 0.06);
      font-size: 12.5px;
      line-height: 1.48;
      color: var(--lcd-ink);
      text-align: left;
    }
    .lcd-subtitle-card .speaker-tag {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-size: 9.5px;
      font-weight: 600;
      color: var(--lcd-accent);
      margin-bottom: 3px;
    }
    .lcd-subtitle-card .subtitle-text {
      display: -webkit-box;
      -webkit-line-clamp: 3;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }

    /* Proactive Care Letter-Stamp Card (exact Zhijian heart-mail motif!) */
    .lcd-care-card {
      width: 100%;
      background: var(--lcd-apricot-bg);
      border: 1.2px dashed var(--lcd-stamp);
      border-radius: 12px;
      padding: 8px 10px;
      text-align: left;
    }
    .lcd-care-card .care-kicker {
      font-size: 9.5px;
      font-weight: 700;
      color: var(--lcd-apricot-ink);
      letter-spacing: 0.04em;
      margin-bottom: 3px;
      display: flex;
      justify-content: space-between;
    }
    .lcd-care-card .care-body {
      font-size: 12px;
      line-height: 1.44;
      color: var(--lcd-ink);
    }

    /* Tool Calling / MCP Memory Chip */
    .lcd-tool-card {
      width: 100%;
      background: var(--lcd-surface);
      border: 1px solid var(--lcd-line);
      border-radius: 12px;
      padding: 8px 10px;
      text-align: left;
    }
    .lcd-tool-row {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 11.5px;
      font-weight: 600;
      color: var(--lcd-ink);
    }
    .tool-spinner {
      width: 12px;
      height: 12px;
      border-radius: 50%;
      border: 2px solid var(--lcd-sage-bg);
      border-top-color: var(--lcd-accent);
      animation: spin 0.85s linear infinite;
      flex-shrink: 0;
    }
    @keyframes spin { to { transform: rotate(360deg); } }
    .tool-tags {
      display: flex;
      gap: 4px;
      margin-top: 6px;
      flex-wrap: wrap;
    }
    .tool-tag {
      font-size: 9.5px;
      padding: 2px 6px;
      border-radius: 6px;
      background: var(--lcd-sage-bg);
      color: var(--lcd-sage-ink);
      font-weight: 500;
    }

    /* Synced Todo Confirmation Card */
    .lcd-done-card {
      width: 100%;
      background: var(--lcd-sage-bg);
      border: 1px solid rgba(54, 92, 73, 0.22);
      border-radius: 12px;
      padding: 8px 10px;
      text-align: left;
    }
    .lcd-done-title {
      font-size: 10px;
      font-weight: 700;
      color: var(--lcd-sage-ink);
      margin-bottom: 2px;
    }
    .lcd-done-body {
      font-size: 12px;
      line-height: 1.4;
      color: var(--lcd-ink);
      font-weight: 500;
    }

    /* Listening Waveform Pill */
    .lcd-listen-pill {
      width: 100%;
      background: var(--lcd-surface);
      border: 1px solid var(--lcd-line);
      border-radius: 12px;
      padding: 8px 10px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 5px;
    }
    .wave-bars {
      display: flex;
      align-items: center;
      gap: 4px;
      height: 22px;
    }
    .wave-bars span {
      width: 3.5px;
      border-radius: 999px;
      background: var(--lcd-accent);
      animation: waveBar 1.05s ease-in-out infinite;
    }
    .wave-bars span:nth-child(1) { height: 7px; animation-delay: 0.0s; }
    .wave-bars span:nth-child(2) { height: 15px; animation-delay: 0.12s; }
    .wave-bars span:nth-child(3) { height: 21px; animation-delay: 0.24s; }
    .wave-bars span:nth-child(4) { height: 12px; animation-delay: 0.36s; }
    .wave-bars span:nth-child(5) { height: 19px; animation-delay: 0.18s; }
    .wave-bars span:nth-child(6) { height: 14px; animation-delay: 0.30s; }
    .wave-bars span:nth-child(7) { height: 8px; animation-delay: 0.42s; }
    @keyframes waveBar {
      0%, 100% { transform: scaleY(0.42); opacity: 0.65; }
      50% { transform: scaleY(1); opacity: 1; }
    }
    .listen-hint {
      font-size: 10.5px;
      color: var(--lcd-secondary);
    }

    /* Idle Quiet Footer Pill */
    .lcd-idle-footer {
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: space-between;
      background: var(--lcd-surface);
      border: 1px solid var(--lcd-line);
      border-radius: 11px;
      padding: 6px 10px;
      font-size: 10.5px;
      color: var(--lcd-secondary);
    }
    .idle-todo-chip {
      font-size: 10px;
      font-weight: 600;
      padding: 2px 6px;
      border-radius: 999px;
      background: var(--lcd-apricot-bg);
      color: var(--lcd-apricot-ink);
    }

    /* Settings Overlay inside 2.0-inch LCD (matches zhengchen_minicam_lcd_display.cc!) */
    .lcd-settings-overlay {
      position: absolute;
      inset: 28px 10px 10px;
      background: var(--lcd-surface);
      border: 1px solid var(--lcd-line);
      border-radius: 13px;
      padding: 8px;
      display: none;
      flex-direction: column;
      gap: 4px;
      z-index: 15;
      box-shadow: 0 8px 20px rgba(24, 38, 30, 0.16);
    }
    .lcd-settings-overlay.open { display: flex; }
    .lcd-settings-title {
      font-family: var(--font-display);
      font-size: 11.5px;
      font-weight: 700;
      color: var(--lcd-accent);
      padding: 2px 4px 5px;
      border-bottom: 1px solid var(--lcd-line);
      display: flex;
      justify-content: space-between;
    }
    .lcd-settings-list {
      display: flex;
      flex-direction: column;
      gap: 3px;
      overflow: hidden;
      flex: 1;
    }
    .lcd-menu-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 5px 8px;
      border-radius: 8px;
      font-size: 11px;
      color: var(--lcd-ink);
      cursor: pointer;
    }
    .lcd-menu-row.selected {
      background: var(--lcd-accent);
      color: var(--lcd-on-accent);
      font-weight: 600;
    }
    .lcd-screen.orient-landscape .lcd-settings-overlay {
      inset: 28px 10px 8px;
      padding: 6px 8px;
    }
    .lcd-screen.orient-landscape .lcd-settings-list {
      gap: 2px;
    }
    .lcd-screen.orient-landscape .lcd-menu-row {
      padding: 3.5px 8px;
      font-size: 10.5px;
    }
    .lcd-menu-val {
      font-size: 10px;
      opacity: 0.85;
    }

    /* Volume HUD Toast inside LCD */
    .lcd-vol-toast {
      position: absolute;
      top: 34px;
      left: 50%;
      transform: translateX(-50%) translateY(-6px);
      background: var(--lcd-ink);
      color: var(--lcd-bg);
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 10px;
      font-weight: 600;
      opacity: 0;
      pointer-events: none;
      transition: all 180ms ease;
      z-index: 25;
      white-space: nowrap;
    }
    .lcd-vol-toast.show {
      opacity: 0.94;
      transform: translateX(-50%) translateY(0);
    }

    .hw-hint {
      position: relative;
      z-index: 2;
      margin-top: 12px;
      font-size: 12px;
      color: var(--studio-muted);
      text-align: center;
    }
    .hw-hint strong { color: var(--studio-ink); }

    /* Controls Sidebar */
    .controls-col {
      display: flex;
      flex-direction: column;
      gap: 16px;
    }
    .panel {
      background: rgba(255, 255, 255, 0.84);
      border: 1px solid rgba(255, 255, 255, 0.95);
      border-radius: 22px;
      padding: 18px 20px;
      box-shadow: 0 12px 30px rgba(38, 56, 46, 0.07);
    }
    .panel-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 12px;
    }
    .panel-title {
      font-family: var(--font-display);
      font-size: 16px;
      font-weight: 700;
      color: var(--studio-ink);
    }
    .panel-sub {
      font-size: 11.5px;
      color: var(--studio-muted);
    }

    /* Play Story Button */
    .demo-btn {
      border: none;
      border-radius: 10px;
      background: var(--studio-accent);
      color: #ffffff;
      font-family: var(--font-body);
      font-size: 12px;
      font-weight: 600;
      padding: 7px 13px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: transform 140ms ease, background 160ms ease;
    }
    .demo-btn:hover { background: #2c4c3c; }
    .demo-btn:active { transform: scale(0.97); }
    .demo-btn.playing { background: #b96a44; }

    /* State Cards Grid */
    .state-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
    }
    .state-btn {
      text-align: left;
      border: 1px solid var(--studio-line);
      background: var(--studio-paper);
      border-radius: 13px;
      padding: 10px 12px;
      cursor: pointer;
      transition: all 160ms ease;
      font-family: var(--font-body);
    }
    .state-btn:hover {
      border-color: rgba(54, 92, 73, 0.42);
      transform: translateY(-1px);
    }
    .state-btn.active {
      background: var(--studio-accent-soft);
      border-color: var(--studio-accent);
      box-shadow: 0 4px 12px rgba(54, 92, 73, 0.12);
    }
    .state-btn .st-name {
      font-size: 13px;
      font-weight: 600;
      color: var(--studio-ink);
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .state-btn .st-tag {
      font-size: 10px;
      padding: 1px 6px;
      border-radius: 999px;
      background: rgba(54, 92, 73, 0.1);
      color: var(--studio-accent);
    }
    .state-btn .st-desc {
      font-size: 11px;
      color: var(--studio-muted);
      margin-top: 3px;
    }

    /* 12-Emotion Mango Gallery */
    .emotion-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 8px;
    }
    .emo-btn {
      border: 1px solid var(--studio-line);
      background: var(--studio-paper);
      border-radius: 12px;
      padding: 7px 4px 6px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 3px;
      cursor: pointer;
      transition: all 150ms ease;
      font-family: var(--font-body);
    }
    .emo-btn:hover {
      border-color: var(--studio-accent);
      transform: translateY(-1px);
    }
    .emo-btn.active {
      background: var(--studio-accent-soft);
      border-color: var(--studio-accent);
    }
    .emo-btn img {
      width: 40px;
      height: 40px;
      object-fit: contain;
    }
    .emo-btn .emo-zh {
      font-size: 11px;
      font-weight: 600;
      color: var(--studio-ink);
    }
    .emo-btn .emo-key {
      font-size: 9.5px;
      color: var(--studio-muted);
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    }

    /* Firmware Porting Mapping Table */
    .spec-list {
      display: grid;
      gap: 8px;
      font-size: 12px;
      color: var(--studio-muted);
      line-height: 1.5;
    }
    .spec-item {
      display: grid;
      grid-template-columns: 92px 1fr;
      gap: 10px;
      padding: 7px 10px;
      border-radius: 10px;
      background: var(--studio-paper);
      border: 1px solid rgba(54, 92, 73, 0.08);
    }
    .spec-item strong {
      color: var(--studio-ink);
      font-weight: 600;
    }
    .spec-item code {
      font-size: 11px;
      padding: 1px 5px;
      border-radius: 5px;
      background: rgba(54, 92, 73, 0.08);
      color: var(--studio-accent);
    }
    .swatch {
      display: inline-block;
      width: 10px;
      height: 10px;
      border-radius: 3px;
      vertical-align: -1px;
      margin-right: 3px;
      border: 1px solid rgba(0, 0, 0, 0.14);
    }
  </style>
</head>
<body>
  <div class="page">
    <header class="masthead">
      <div class="brand-lockup">
        <div class="brand-badge">
          <img src="__MARK_URI__" alt="知间" />
        </div>
        <div>
          <h1>知间 Mango × 小智 2.0 寸专属 IP 屏幕示意</h1>
          <div class="subtitle">暖宣纸桌宠手账风格 · 严格按 <code>zhengchen-minicam</code> ST7789 真实像素与 LVGL 9 组件设计</div>
        </div>
      </div>
      <div class="spec-pills">
        <span class="spec-pill">屏幕 <strong>240×320 / 320×240</strong></span>
        <span class="spec-pill">素材 <strong>12 套 Mango 蜡笔精灵</strong></span>
        <span class="spec-pill">Flash 预算 <strong>~260 KB</strong></span>
      </div>
    </header>

    <main class="workspace">
      <!-- Left: 1:1 Hardware Bezel & Live Screen -->
      <section class="stage-card">
        <div class="stage-toolbar">
          <div class="seg-group" role="group" aria-label="主题">
            <button class="seg-btn active" id="btnDay" onclick="setTheme('light')">浅色宣纸</button>
            <button class="seg-btn" id="btnNight" onclick="setTheme('dark')">深色松夜</button>
          </div>
          <div class="seg-group" role="group" aria-label="方向">
            <button class="seg-btn active" id="btnPortrait" onclick="setOrient('portrait')">竖 240×320</button>
            <button class="seg-btn" id="btnLandscape" onclick="setOrient('landscape')">横 320×240</button>
          </div>
          <div class="seg-group" role="group" aria-label="外壳">
            <button class="seg-btn active" id="btnShellCream" onclick="setShell('cream')">暖白壳</button>
            <button class="seg-btn" id="btnShellDark" onclick="setShell('charcoal')">墨炭壳</button>
          </div>
          <div class="seg-group" role="group" aria-label="缩放">
            <button class="seg-btn active" id="btnZoom15" onclick="setZoom('15')">预览</button>
            <button class="seg-btn" id="btnZoom10" onclick="setZoom('10')">1:1</button>
          </div>
        </div>

        <div class="device-stage">
          <div class="device-scale-wrap zoom-15" id="scaleWrap">
            <div class="hardware-shell shell-cream" id="hwShell">
              <div class="hw-top-bar">
                <div class="hw-lens" title="2.0寸板载摄像头"></div>
                <div class="hw-brand-etch">ZHIJIAN · MANGO</div>
                <div class="hw-led" id="hwLed"></div>
              </div>

              <!-- Tactile right-side buttons matching zhengchen_minicam.cc -->
              <div class="hw-buttons">
                <button class="hw-btn hw-btn-boot" id="hwBootBtn" data-tip="单击对话 · 双击设置" onclick="handleBootClick()" ondblclick="handleBootDblClick()"></button>
                <button class="hw-btn hw-btn-vol" data-tip="音量 + / 菜单上移" onclick="handleVol(+1)"></button>
                <button class="hw-btn hw-btn-vol" data-tip="音量 - / 菜单下移" onclick="handleVol(-1)"></button>
              </div>

              <div class="lcd-bezel">
                <div class="lcd-screen" id="lcdScreen">
                  <!-- Layer 1: Top Status Bar -->
                  <div class="lcd-topbar">
                    <div class="lcd-top-left">
                      <span class="lcd-mark-dot"><img src="__MARK_URI__" alt="" /></span>
                      <span class="lcd-status-badge tone-idle" id="lcdStatusBadge">知间 · 待机</span>
                    </div>
                    <div class="lcd-top-right">
                      <svg class="wifi-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
                        <path d="M5 12.55a11 11 0 0 1 14.08 0" />
                        <path d="M8.53 16.11a6 6 0 0 1 6.95 0" />
                        <circle cx="12" cy="19.5" r="1.2" fill="currentColor" stroke="none" />
                      </svg>
                      <span class="bat-pill">
                        <span class="bat-shell"><span class="bat-fill"></span></span>
                      </span>
                    </div>
                  </div>

                  <!-- Layer 2: Dynamic Body -->
                  <div class="lcd-body" id="lcdBody">
                    <!-- Rendered dynamically by JS -->
                  </div>

                  <!-- Settings Overlay (Double-Click Boot Button) -->
                  <div class="lcd-settings-overlay" id="lcdSettings">
                    <div class="lcd-settings-title">
                      <span>知间设置</span>
                      <span style="font-size:9px;opacity:0.75;">单击确认</span>
                    </div>
                    <div class="lcd-settings-list" id="lcdMenuList"></div>
                  </div>

                  <!-- Volume HUD -->
                  <div class="lcd-vol-toast" id="lcdVolToast">音量 70%</div>
                </div>
              </div>

              <div class="hw-speaker">
                <span></span><span></span><span></span><span></span><span></span><span></span><span></span>
              </div>
            </div>
          </div>
        </div>

        <p class="hw-hint">
          右侧机身实体键可交互：<strong>单击绿键</strong> 切换唤醒/对话，<strong>双击绿键</strong> 呼出知间设置菜单，<strong>灰键</strong> 调音量或切菜单项
        </p>
      </section>

      <!-- Right: States, Emotion Matrix, and LVGL Porting Spec -->
      <section class="controls-col">
        <div class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">交互场景状态</div>
              <div class="panel-sub">对应小智固件状态机 + 知间 MCP 记忆扩展</div>
            </div>
            <button class="demo-btn" id="btnAutoDemo" onclick="toggleAutoDemo()">▶ 演练整轮对话</button>
          </div>
          <div class="state-grid" id="stateGrid"></div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">12 套 Mango 表情映射</div>
              <div class="panel-sub">直接对应小智 <code>SetEmotion(emotion)</code> 协议名</div>
            </div>
          </div>
          <div class="emotion-grid" id="emotionGrid"></div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">固件 LVGL 9 落地规格（下一步改源码直接照做）</div>
            </div>
          </div>
          <div class="spec-list">
            <div class="spec-item">
              <strong>色板主题</strong>
              <div>
                浅色宣纸 <span class="swatch" style="background:#f8f7f2"></span><code>#F8F7F2</code> + 苔绿 <span class="swatch" style="background:#365c49"></span><code>#365C49</code>；
                深色松夜 <span class="swatch" style="background:#1e2925"></span><code>#1E2925</code> + 柔绿 <span class="swatch" style="background:#afd1b7"></span><code>#AFD1B7</code> + 月光圆盘 <span class="swatch" style="background:#edf0e7"></span><code>#EDF0E7</code>（保证深色模式下蜡笔深棕描边依然清透）
              </div>
            </div>
            <div class="spec-item">
              <strong>表情资源</strong>
              <div>将 12 张 <code>crayon-moods/*.webp</code> 裁切缩放为 <code>128×128</code> PNG/RGB565A8（或 2 帧轻呼吸 GIF），打包进 <code>emoji_collection</code>，总占用约 260 KB Flash</div>
            </div>
            <div class="spec-item">
              <strong>改动文件</strong>
              <div>仅改 <code>zhengchen_minicam_lcd_display.cc</code>（待机时钟、圆盘底板、字幕卡片、知间设置菜单）与自定义 <code>LvglTheme</code>，<strong>完全兼容小智官方 <code>xiaozhi.me</code> + 知间 MCP</strong></div>
            </div>
          </div>
        </div>
      </section>
    </main>
  </div>

  <script>
    const STICKERS = __STICKERS_JSON__;

    const STATES = [
      {
        id: "idle",
        name: "待机桌宠",
        tag: "Idle",
        desc: "大字时钟 + Mango 喝茶呼吸 + 待办角标",
        badge: "知间 · 陪伴中",
        badgeTone: "idle",
        led: "",
        sticker: "calm",
        anim: "anim-breathe",
        emotionKey: "neutral"
      },
      {
        id: "listening",
        name: "唤醒聆听",
        tag: "Listening",
        desc: "星星眼期待 + 底部苔绿声波律动",
        badge: "我在听…",
        badgeTone: "sage",
        led: "led-listening",
        sticker: "expectant",
        anim: "anim-attentive",
        emotionKey: "surprised"
      },
      {
        id: "thinking",
        name: "翻看知间记忆",
        tag: "MCP",
        desc: "摸下巴思考 + 杏色进度卡片",
        badge: "查阅记忆",
        badgeTone: "apricot",
        led: "led-thinking",
        sticker: "confused",
        anim: "anim-think",
        emotionKey: "thinking"
      },
      {
        id: "speaking",
        name: "语音回复",
        tag: "Speaking",
        desc: "情感表情联动 + 暖宣纸高可读字幕",
        badge: "Mango 回复中",
        badgeTone: "sage",
        led: "led-listening",
        sticker: "approve",
        anim: "anim-speak",
        emotionKey: "happy",
        subtitle: "先发 Q4 项目复盘最省心，财务分摊留到周末泡壶茶和阿禾慢慢聊。"
      },
      {
        id: "synced",
        name: "待办已同步",
        tag: "MCP 写入",
        desc: "小皇冠披风得意 + 知间 App 同步回执",
        badge: "已写回知间",
        badgeTone: "sage",
        led: "led-listening",
        sticker: "proud",
        anim: "anim-celebrate",
        emotionKey: "confident"
      },
      {
        id: "care",
        name: "主动关怀提醒",
        tag: "下阶段",
        desc: "知间信笺虚线邮票卡 + 轻柔待办/关怀",
        badge: "知间轻提醒",
        badgeTone: "apricot",
        led: "led-care",
        sticker: "missing",
        anim: "anim-breathe",
        emotionKey: "loving"
      },
      {
        id: "settings",
        name: "按键设置菜单",
        tag: "双击绿键",
        desc: "暖宣纸与苔绿高亮重绘板载设置菜单",
        badge: "系统设置",
        badgeTone: "idle",
        led: "",
        sticker: "calm",
        anim: "anim-breathe",
        emotionKey: "neutral"
      }
    ];

    const EMOTIONS = [
      { key: "neutral", zh: "喝茶平静", sticker: "calm", anim: "anim-breathe", line: "这会儿挺安静的，我在书桌边陪着你呢。" },
      { key: "happy", zh: "点赞开心", sticker: "approve", anim: "anim-speak", line: "太棒啦！这条待办已经帮你记进知间 App 了。" },
      { key: "surprised", zh: "星星眼", sticker: "expectant", anim: "anim-attentive", line: "我在呢！今天想先聊哪一件事？" },
      { key: "thinking", zh: "翻找记忆", sticker: "confused", anim: "anim-think", line: "让我想想，我正翻你最近的待办和情绪记录呢…" },
      { key: "loving", zh: "书桌想念", sticker: "missing", anim: "anim-breathe", line: "连续晚归辛苦啦，今晚先泡个热水脚歇会儿吧。" },
      { key: "confident", zh: "皇冠得意", sticker: "proud", anim: "anim-celebrate", line: "搞定！Q4 项目复盘已经在知间帮你勾掉啦。" },
      { key: "winking", zh: "调皮眨眼", sticker: "tease", anim: "anim-attentive", line: "嘿嘿，周三晚上的滨江慢跑我可替你记着呢！" },
      { key: "sleepy", zh: "犯困休眠", sticker: "tired", anim: "anim-breathe", line: "已经过一点啦，早点睡，明天我再叫你处理待办。" },
      { key: "sad", zh: "委屈安慰", sticker: "crying", anim: "anim-think", line: "抱抱你，先不用急着解决，想吐槽的话我都听着。" },
      { key: "cool", zh: "墨镜很酷", sticker: "cool", anim: "anim-breathe", line: "放心交给我，待办和节奏都帮你理得清清楚楚。" },
      { key: "embarrassed", zh: "小尴尬", sticker: "awkward", anim: "anim-think", line: "哎呀刚才没听清后半句，能再跟我说一遍吗？" },
      { key: "shocked", zh: "有点过载", sticker: "overloaded", anim: "anim-think", line: "这周安排排得太满啦，我们挑最急的一件先做。" }
    ];

    let curState = "idle";
    let curTheme = "light";
    let curOrient = "portrait";
    let curEmotion = EMOTIONS[0];
    let curMenuIdx = 0;
    let curVolume = 70;
    let demoTimer = null;
    let volToastTimer = null;
    let bootClickTimer = null;

    const MENU_ITEMS = [
      { label: "屏幕方向", getVal: () => curOrient === "portrait" ? "竖屏" : "横屏", action: () => setOrient(curOrient === "portrait" ? "landscape" : "portrait") },
      { label: "界面主题", getVal: () => curTheme === "light" ? "浅色宣纸" : "深色松夜", action: () => setTheme(curTheme === "light" ? "dark" : "light") },
      { label: "回声消除 AEC", getVal: () => "已开启", action: () => showVolToast("板端 AEC 已开启") },
      { label: "播报音量", getVal: () => curVolume + "%", action: () => { curVolume = curVolume >= 100 ? 40 : curVolume + 15; renderMenu(); showVolToast("音量 " + curVolume + "%"); } },
      { label: "重新配网", getVal: () => "Xiaozhi AP", action: () => showVolToast("已模拟进入配网模式") },
      { label: "返回桌面", getVal: () => "知间 Mango", action: () => setState("idle") }
    ];

    function formatNow() {
      const now = new Date();
      const hh = String(now.getHours()).padStart(2, "0");
      const mm = String(now.getMinutes()).padStart(2, "0");
      const days = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
      return {
        time: `${hh}:${mm}`,
        date: `${now.getMonth() + 1}月${now.getDate()}日 · ${days[now.getDay()]}`
      };
    }

    function renderStateButtons() {
      const grid = document.getElementById("stateGrid");
      grid.innerHTML = STATES.map(st => `
        <button class="state-btn ${st.id === curState ? "active" : ""}" onclick="setState('${st.id}')">
          <div class="st-name">
            <span>${st.name}</span>
            <span class="st-tag">${st.tag}</span>
          </div>
          <div class="st-desc">${st.desc}</div>
        </button>
      `).join("");
    }

    function renderEmotionButtons() {
      const grid = document.getElementById("emotionGrid");
      grid.innerHTML = EMOTIONS.map(em => `
        <button class="emo-btn ${em.key === curEmotion.key ? "active" : ""}" onclick="pickEmotion('${em.key}')">
          <img src="${STICKERS[em.sticker]}" alt="${em.zh}" />
          <span class="emo-zh">${em.zh}</span>
          <span class="emo-key">${em.key}</span>
        </button>
      `).join("");
    }

    function renderMenu() {
      const list = document.getElementById("lcdMenuList");
      list.innerHTML = MENU_ITEMS.map((item, idx) => `
        <div class="lcd-menu-row ${idx === curMenuIdx ? "selected" : ""}" onclick="curMenuIdx=${idx}; MENU_ITEMS[${idx}].action(); renderMenu();">
          <span>${item.label}</span>
          <span class="lcd-menu-val">${item.getVal()}</span>
        </div>
      `).join("");
    }

    function renderLCD() {
      const st = STATES.find(s => s.id === curState) || STATES[0];
      const screen = document.getElementById("lcdScreen");
      const badge = document.getElementById("lcdStatusBadge");
      const body = document.getElementById("lcdBody");
      const led = document.getElementById("hwLed");
      const settingsOverlay = document.getElementById("lcdSettings");

      screen.classList.toggle("theme-dark", curTheme === "dark");
      screen.classList.toggle("orient-landscape", curOrient === "landscape");

      // LED & Status badge
      led.className = "hw-led " + (st.led || "");
      badge.className = "lcd-status-badge " + (
        st.badgeTone === "apricot" ? "tone-apricot" :
        st.badgeTone === "idle" ? "tone-idle" : ""
      );
      badge.innerHTML = st.badgeTone !== "idle"
        ? `<span class="pulse-dot"></span><span>${st.badge}</span>`
        : `<span>${st.badge}</span>`;

      settingsOverlay.classList.toggle("open", curState === "settings");
      if (curState === "settings") renderMenu();

      const clk = formatNow();
      const isIdle = curState === "idle" || curState === "settings";
      body.classList.toggle("mode-active", !isIdle);
      const isSpeakEmotion = curState === "speaking";
      const spriteKey = isSpeakEmotion ? curEmotion.sticker : st.sticker;
      const animClass = isSpeakEmotion ? (curEmotion.anim || "anim-speak") : st.anim;
      const subtitleText = isSpeakEmotion ? curEmotion.line : (st.subtitle || "");

      if (isIdle) {
        body.innerHTML = `
          ${curOrient === "portrait" ? `
            <div class="lcd-clock-block">
              <div class="lcd-clock-time">${clk.time}</div>
              <div class="lcd-clock-date">${clk.date}</div>
            </div>
          ` : ""}
          <div class="mango-stage">
            <div class="mango-halo">
              <img class="mango-sprite ${animClass}" src="${STICKERS[spriteKey]}" alt="Mango" />
            </div>
          </div>
          <div class="lcd-info-col">
            ${curOrient === "landscape" ? `
              <div class="lcd-clock-block">
                <div class="lcd-clock-time">${clk.time}</div>
                <div class="lcd-clock-date">${clk.date}</div>
              </div>
            ` : ""}
            <div class="lcd-idle-footer">
              <span>喊“你好小智”</span>
              <span class="idle-todo-chip">3 项待办</span>
            </div>
          </div>
        `;
      } else if (curState === "listening") {
        body.innerHTML = `
          <div class="mango-stage">
            <div class="mango-halo">
              <img class="mango-sprite ${animClass}" src="${STICKERS[spriteKey]}" alt="Mango" />
            </div>
          </div>
          <div class="lcd-info-col">
            <div class="lcd-listen-pill">
              <div class="wave-bars">
                <span></span><span></span><span></span><span></span><span></span><span></span><span></span>
              </div>
              <div class="listen-hint">我在听，随时可以打断我</div>
            </div>
          </div>
        `;
      } else if (curState === "thinking") {
        body.innerHTML = `
          <div class="mango-stage">
            <div class="mango-halo halo-compact">
              <img class="mango-sprite ${animClass}" src="${STICKERS[spriteKey]}" alt="Mango" />
            </div>
          </div>
          <div class="lcd-info-col">
            <div class="lcd-tool-card">
              <div class="lcd-tool-row">
                <span class="tool-spinner"></span>
                <span>正在翻看知间记忆…</span>
              </div>
              <div class="tool-tags">
                <span class="tool-tag">个人画像</span>
                <span class="tool-tag">未完成待办</span>
                <span class="tool-tag">近期情绪</span>
              </div>
            </div>
          </div>
        `;
      } else if (curState === "speaking") {
        body.innerHTML = `
          <div class="mango-stage">
            <div class="mango-halo halo-compact">
              <img class="mango-sprite ${animClass}" src="${STICKERS[spriteKey]}" alt="Mango" />
            </div>
          </div>
          <div class="lcd-info-col">
            <div class="lcd-subtitle-card">
              <div class="speaker-tag">● Mango · ${curEmotion.zh}</div>
              <div class="subtitle-text">${subtitleText}</div>
            </div>
          </div>
        `;
      } else if (curState === "synced") {
        body.innerHTML = `
          <div class="mango-stage">
            <div class="mango-halo halo-compact">
              <img class="mango-sprite ${animClass}" src="${STICKERS[spriteKey]}" alt="Mango" />
            </div>
          </div>
          <div class="lcd-info-col">
            <div class="lcd-done-card">
              <div class="lcd-done-title">✓ 已同步至知间 App</div>
              <div class="lcd-done-body">已勾选完成「周五下班前发完 Q4 项目复盘」</div>
            </div>
          </div>
        `;
      } else if (curState === "care") {
        body.innerHTML = `
          <div class="mango-stage">
            <div class="mango-halo halo-compact">
              <img class="mango-sprite ${animClass}" src="${STICKERS[spriteKey]}" alt="Mango" />
            </div>
          </div>
          <div class="lcd-info-col">
            <div class="lcd-care-card">
              <div class="care-kicker">
                <span>知间轻关怀</span>
                <span>22:30</span>
              </div>
              <div class="care-body">连续晚归辛苦啦，今晚先泡个热水脚歇会儿，复盘明早再发也来得及。</div>
            </div>
          </div>
        `;
      }

      renderStateButtons();
      renderEmotionButtons();
    }

    function setState(id) {
      curState = id;
      const st = STATES.find(s => s.id === id);
      if (st && st.emotionKey) {
        const found = EMOTIONS.find(e => e.key === st.emotionKey);
        if (found) curEmotion = found;
      }
      renderLCD();
    }

    function pickEmotion(key) {
      stopAutoDemo();
      const found = EMOTIONS.find(e => e.key === key);
      if (!found) return;
      curEmotion = found;
      curState = "speaking";
      renderLCD();
    }

    function setTheme(theme) {
      curTheme = theme;
      document.getElementById("btnDay").classList.toggle("active", theme === "light");
      document.getElementById("btnNight").classList.toggle("active", theme === "dark");
      renderLCD();
    }

    function setOrient(orient) {
      curOrient = orient;
      document.getElementById("btnPortrait").classList.toggle("active", orient === "portrait");
      document.getElementById("btnLandscape").classList.toggle("active", orient === "landscape");
      renderLCD();
    }

    function setShell(shell) {
      const el = document.getElementById("hwShell");
      el.classList.toggle("shell-cream", shell === "cream");
      el.classList.toggle("shell-charcoal", shell === "charcoal");
      document.getElementById("btnShellCream").classList.toggle("active", shell === "cream");
      document.getElementById("btnShellDark").classList.toggle("active", shell === "charcoal");
    }

    function setZoom(z) {
      const wrap = document.getElementById("scaleWrap");
      wrap.classList.toggle("zoom-15", z === "15");
      wrap.classList.toggle("zoom-10", z === "10");
      document.getElementById("btnZoom15").classList.toggle("active", z === "15");
      document.getElementById("btnZoom10").classList.toggle("active", z === "10");
    }

    function showVolToast(msg) {
      const toast = document.getElementById("lcdVolToast");
      toast.textContent = msg;
      toast.classList.add("show");
      clearTimeout(volToastTimer);
      volToastTimer = setTimeout(() => toast.classList.remove("show"), 1300);
    }

    function handleBootClick() {
      clearTimeout(bootClickTimer);
      bootClickTimer = setTimeout(() => {
        stopAutoDemo();
        if (curState === "settings") {
          MENU_ITEMS[curMenuIdx].action();
          renderMenu();
          return;
        }
        const cycle = ["idle", "listening", "thinking", "speaking"];
        const idx = cycle.indexOf(curState);
        setState(cycle[(idx + 1) % cycle.length]);
      }, 210);
    }

    function handleBootDblClick() {
      clearTimeout(bootClickTimer);
      stopAutoDemo();
      setState(curState === "settings" ? "idle" : "settings");
    }

    function handleVol(delta) {
      if (curState === "settings") {
        curMenuIdx = (curMenuIdx - delta + MENU_ITEMS.length) % MENU_ITEMS.length;
        renderMenu();
      } else {
        curVolume = Math.max(0, Math.min(100, curVolume + delta * 10));
        showVolToast("音量 " + curVolume + "%");
      }
    }

    function stopAutoDemo() {
      if (demoTimer) {
        clearTimeout(demoTimer);
        demoTimer = null;
      }
      const btn = document.getElementById("btnAutoDemo");
      btn.classList.remove("playing");
      btn.textContent = "▶ 演练整轮对话";
    }

    function toggleAutoDemo() {
      if (demoTimer) {
        stopAutoDemo();
        return;
      }
      const btn = document.getElementById("btnAutoDemo");
      btn.classList.add("playing");
      btn.textContent = "■ 停止演练";

      const script = [
        { state: "idle", delay: 1600 },
        { state: "listening", delay: 2000 },
        { state: "thinking", delay: 2000 },
        { state: "speaking", emo: "happy", delay: 2800 },
        { state: "synced", delay: 2200 },
        { state: "care", delay: 2800 },
        { state: "idle", delay: 1400 }
      ];
      let step = 0;
      function runStep() {
        const cur = script[step];
        if (cur.emo) {
          curEmotion = EMOTIONS.find(e => e.key === cur.emo) || curEmotion;
        }
        setState(cur.state);
        step += 1;
        if (step < script.length) {
          demoTimer = setTimeout(runStep, cur.delay);
        } else {
          stopAutoDemo();
        }
      }
      runStep();
    }

    renderLCD();
    setInterval(() => {
      if (curState === "idle" || curState === "settings") renderLCD();
    }, 30000);
  </script>
</body>
</html>
"""

if __name__ == "__main__":
    build()
