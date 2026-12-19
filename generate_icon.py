"""生成 ChatKB 应用图标 — 暖色系聊天气泡 + KB 字样"""
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path

SIZE = 256
ICON_PATH = Path(__file__).parent / "icon.ico"


def create_icon():
    # 透明背景画布
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 暖色渐变圆角方形背景（橙->金）
    # 画圆角矩形
    radius = 56
    # 底色：温暖橙色
    draw.rounded_rectangle(
        [(8, 8), (SIZE - 8, SIZE - 8)],
        radius=radius,
        fill=(232, 140, 62, 255),  # 暖橙
    )

    # 叠一层微渐变（用半透明金色覆盖上半部分）
    overlay = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    odraw.rounded_rectangle(
        [(8, 8), (SIZE - 8, SIZE - 8)],
        radius=radius,
        fill=(255, 190, 90, 120),  # 金黄叠加
    )
    # 只保留上半部分
    mask = Image.new("L", (SIZE, SIZE), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rectangle([(0, 0), (SIZE, SIZE // 2 + 30)], fill=255)
    img.paste(overlay, (0, 0), mask)

    draw = ImageDraw.Draw(img)

    # 聊天气泡（白色，在左上）
    bubble_box = [(36, 48), (150, 130)]
    draw.rounded_rectangle(bubble_box, radius=18, fill=(255, 253, 247, 255))
    # 气泡尾巴
    draw.polygon(
        [(58, 130), (78, 130), (58, 148)],
        fill=(255, 253, 247, 255),
    )
    # 气泡里三个点
    dot_y = 89
    for i, x in enumerate([62, 88, 114]):
        draw.ellipse(
            [(x - 7, dot_y - 7), (x + 7, dot_y + 7)],
            fill=(160, 86, 38, 255),  # 深棕点
        )

    # 右下角 "KB" 文字
    text = "KB"
    font = None
    for font_name in ["arialbd.ttf", "Arial Bold.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"]:
        try:
            font = ImageFont.truetype(font_name, 96)
            break
        except (OSError, IOError):
            continue
    if font is None:
        font = ImageFont.load_default()

    # 文字阴影
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = SIZE - tw - 36 - bbox[0]
    ty = SIZE - th - 40 - bbox[1]
    draw.text((tx + 2, ty + 3), text, font=font, fill=(120, 60, 20, 120))
    draw.text((tx, ty), text, font=font, fill=(255, 253, 247, 255))

    # 保存为多尺寸 ico
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    img.save(ICON_PATH, format="ICO", sizes=sizes)
    print(f"[OK] icon saved: {ICON_PATH}")

    # 同时保存 PNG 预览
    preview = ICON_PATH.with_suffix(".png")
    img.save(preview, format="PNG")
    print(f"[OK] preview: {preview}")


if __name__ == "__main__":
    create_icon()
