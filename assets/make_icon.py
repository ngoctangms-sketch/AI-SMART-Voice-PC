"""Vẽ biểu tượng Meo Meo: vuông bo góc xanh Windows 11, mặt mèo trắng. Vẽ 1024px rồi thu nhỏ để khử răng cưa."""
import sys
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(sys.argv[1])
S = 1024
BLUE, DEEP, WHITE = (15, 108, 189, 255), (0, 74, 140, 255), (255, 255, 255, 255)

img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
# nền: vuông bo góc, chuyển màu dọc nhẹ
for y in range(S):
    t = y / S
    color = tuple(int(BLUE[i]*(1-t)+DEEP[i]*t) for i in range(3)) + (255,)
    d.line([(0, y), (S, y)], fill=color)
mask = Image.new('L', (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S-1, S-1], radius=230, fill=255)
img.putalpha(mask)
d = ImageDraw.Draw(img)
# tai mèo
d.polygon([(250, 520), (285, 215), (470, 360)], fill=WHITE)
d.polygon([(774, 520), (739, 215), (554, 360)], fill=WHITE)
# mặt
d.ellipse([215, 330, 809, 830], fill=WHITE)
# mắt nhắm (cung)
for cx in (395, 629):
    d.arc([cx-62, 520, cx+62, 620], start=200, end=340, fill=DEEP, width=34)
# mũi + miệng
d.polygon([(482, 655), (542, 655), (512, 690)], fill=DEEP)
d.arc([440, 660, 515, 730], start=20, end=160, fill=DEEP, width=22)
d.arc([509, 660, 584, 730], start=20, end=160, fill=DEEP, width=22)

sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
img.save(OUT/'meomeo.ico', sizes=[(s, s) for s in sizes])
for s in (40, 80):
    img.resize((s, s), Image.LANCZOS).save(OUT/f'meomeo_{s}.png')
img.resize((256, 256), Image.LANCZOS).save(OUT/'meomeo_preview.png')
print('ok')
