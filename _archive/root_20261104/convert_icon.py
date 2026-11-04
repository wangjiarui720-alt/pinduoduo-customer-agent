# -*- coding: utf-8 -*-
from PIL import Image
src = r"F:\桌面\观潮1.png"
dst = r"C:\Users\Administrator\pinduoduo-customer-agent\icon\观潮1.ico"
img = Image.open(src).convert("RGBA")
img.save(dst, format="ICO", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
print("ico saved", dst)