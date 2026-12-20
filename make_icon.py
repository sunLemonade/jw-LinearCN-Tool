"""生成应用图标 assets/icon.ico（256/128/64/48/32/16 多尺寸）。"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

out_dir = Path(__file__).resolve().parent / "assets"
out_dir.mkdir(parents=True, exist_ok=True)

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
# 渐变圆角背景
grad = Image.new("RGBA", (S, S))
px = grad.load()
c1 = (94, 106, 210)
c2 = (128, 108, 240)
for y in range(S):
    for x in range(S):
        t = (x + y) / (2 * S)
        px[x, y] = (
            int(c1[0] + (c2[0] - c1[0]) * t),
            int(c1[1] + (c2[1] - c1[1]) * t),
            int(c1[2] + (c2[2] - c1[2]) * t),
            255,
        )
mask = Image.new("L", (S, S), 0)
d = ImageDraw.Draw(mask)
d.rounded_rectangle([0, 0, S - 1, S - 1], radius=112, fill=255)
img.paste(grad, (0, 0), mask)

draw = ImageDraw.Draw(img)
font = None
for fp in (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
    try:
        font = ImageFont.truetype(fp, 300, index=0)
        break
    except Exception:
        continue
if font is None:
    font = ImageFont.load_default()
text = "文"
bbox = draw.textbbox((0, 0), text, font=font)
tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
# 轻微投影
draw.text(((S - tw) / 2 - bbox[0] + 4, (S - th) / 2 - bbox[1] + 8), text, font=font, fill=(30, 24, 90, 70))
draw.text(((S - tw) / 2 - bbox[0], (S - th) / 2 - bbox[1]), text, font=font, fill=(255, 255, 255, 255))

png_path = out_dir / "icon.png"
img.save(png_path)
ico_path = out_dir / "icon.ico"
img.save(ico_path, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("icon saved", ico_path, png_path)
