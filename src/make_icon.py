"""生成托盘图标（纯 Pillow，无外部素材）。

画一个深色圆角方块 + 绿色脉冲波形，代表"本地模型监控"。
输出 icon/monitor.png (256x256) 和 icon/monitor.ico (多尺寸)。
"""
import os
from PIL import Image, ImageDraw

BG = (18, 22, 30)
FG = (34, 197, 94)      # 绿
FG_DIM = (22, 163, 74)
WARN = (234, 179, 8)

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 圆角底板
d.rounded_rectangle([8, 8, S - 8, S - 8], radius=48, fill=BG, outline=(45, 55, 70), width=3)

# 波形：模拟 GPU 负载条
bars = [0.18, 0.30, 0.52, 0.78, 0.44, 0.92, 0.60, 0.35, 0.68, 0.25, 0.50, 0.30]
bw = (S - 96) / len(bars)
x0 = 48
for i, v in enumerate(bars):
    h = int((S - 120) * v)
    x = x0 + i * bw
    col = FG if v > 0.7 else FG_DIM
    d.rounded_rectangle(
        [x, S - 60 - h, x + bw - 6, S - 60],
        radius=4,
        fill=col,
    )

# 顶部小圆点（状态灯）
d.ellipse([S - 62, 26, S - 34, 54], fill=FG)

out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "icon")
os.makedirs(out_dir, exist_ok=True)
png = os.path.join(out_dir, "monitor.png")
ico = os.path.join(out_dir, "monitor.ico")
img.save(png)
img.save(ico, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("png:", os.path.abspath(png))
print("ico:", os.path.abspath(ico))
