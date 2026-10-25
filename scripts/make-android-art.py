"""生成「知间」Android 启动图标与闪屏（把品牌素材写进 android/app/src/main/res）。

用法：
    python scripts/make-android-art.py

素材来源：
    public/assets/brand/logo/app-icon-cream-1024.png   圆角方形应用图标（奶油底，1.0.0）
    public/assets/brand/logo/zhijian-mascot-mark.png   仅吉祥物图形（透明底，1.0.0）

生成目标：
    android/app/src/main/res/mipmap-*/ic_launcher.png
    android/app/src/main/res/mipmap-*/ic_launcher_round.png
    android/app/src/main/res/mipmap-*/ic_launcher_foreground.png   （自适应图标前景）
    android/app/src/main/res/values/ic_launcher_background.xml     （自适应图标底色）
    android/app/src/main/res/drawable*/splash.png                  （启动闪屏）

改完素材后重跑本脚本，再执行 npm run android:apk 即可。
"""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "android" / "app" / "src" / "main" / "res"
ICON = Image.open(ROOT / "public/assets/brand/logo/app-icon-cream-1024.png").convert("RGBA")
MARK = Image.open(ROOT / "public/assets/brand/logo/zhijian-mascot-mark.png").convert("RGBA")
MARK = MARK.crop(MARK.getchannel("A").getbbox())

# 品牌底色：取图标四角（避开中心图形）出现最多的颜色
_rgb = ICON.convert("RGB")
_corners = [
    _rgb.getpixel((140, 140)),
    _rgb.getpixel((_rgb.width - 141, 140)),
    _rgb.getpixel((140, _rgb.height - 141)),
    _rgb.getpixel((_rgb.width - 141, _rgb.height - 141)),
]
BG = max(set(_corners), key=_corners.count)
print("corner samples:", _corners)
print("brand background:", BG, "#%02X%02X%02X" % BG)

DENSITIES = {
    "mdpi": (48, 108),
    "hdpi": (72, 162),
    "xhdpi": (96, 216),
    "xxhdpi": (144, 324),
    "xxxhdpi": (192, 432),
}


def circle_mask(size: int) -> Image.Image:
    m = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(m).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    return m.resize((size, size), Image.LANCZOS)


def rounded_mask(size: int) -> Image.Image:
    m = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(m).rounded_rectangle(
        (0, 0, size * 4 - 1, size * 4 - 1), radius=int(size * 4 * 0.176), fill=255
    )
    return m.resize((size, size), Image.LANCZOS)


for density, (legacy, foreground) in DENSITIES.items():
    out = RES / f"mipmap-{density}"
    out.mkdir(parents=True, exist_ok=True)

    # 新素材是白底全出血方形：老式桌面图标加 Material 圆角，避免 Android 7 上生硬直角。
    legacy_icon = ICON.resize((legacy, legacy), Image.LANCZOS)
    legacy_icon.putalpha(
        Image.composite(
            legacy_icon.getchannel("A"), Image.new("L", (legacy, legacy), 0), rounded_mask(legacy)
        )
    )
    legacy_icon.save(out / "ic_launcher.png")

    round_icon = ICON.resize((legacy, legacy), Image.LANCZOS)
    round_icon.putalpha(
        Image.composite(
            round_icon.getchannel("A"), Image.new("L", (legacy, legacy), 0), circle_mask(legacy)
        )
    )
    round_icon.save(out / "ic_launcher_round.png")

    # 自适应图标前景：108dp 画布，图形收在中心 ~60%，避免被启动器遮罩裁切
    canvas = Image.new("RGBA", (foreground, foreground), (0, 0, 0, 0))
    target = int(foreground * 0.60)
    scale = min(target / MARK.width, target / MARK.height)
    mark = MARK.resize(
        (max(1, round(MARK.width * scale)), max(1, round(MARK.height * scale))), Image.LANCZOS
    )
    canvas.alpha_composite(
        mark, ((foreground - mark.width) // 2, (foreground - mark.height) // 2)
    )
    canvas.save(out / "ic_launcher_foreground.png")
    print(f"mipmap-{density}: launcher {legacy}px, foreground {foreground}px")

# 启动闪屏：品牌底色 + 居中图形，尺寸沿用模板里各密度的文件
for splash in sorted(RES.glob("drawable*/splash.png")):
    w, h = Image.open(splash).size
    img = Image.new("RGB", (w, h), BG)
    logo_h = int(min(w, h) * 0.28)
    scale = logo_h / MARK.height
    logo = MARK.resize((max(1, round(MARK.width * scale)), logo_h), Image.LANCZOS)
    img.paste(logo, ((w - logo.width) // 2, (h - logo.height) // 2), logo)
    img.save(splash)
    print(f"{splash.relative_to(RES)}: {w}x{h}")

(RES / "values" / "ic_launcher_background.xml").write_text(
    '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
    f'    <color name="ic_launcher_background">#{"%02X%02X%02X" % BG}</color>\n</resources>\n',
    encoding="utf-8",
)
print("ic_launcher_background ->", "#%02X%02X%02X" % BG)
