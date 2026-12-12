"""Builds packaging/iris.ico from packaging/iris-512.png.

iris-512.png is iris/web/logo.svg rendered at 512x512 with a transparent background (any SVG
renderer or browser screenshot works). Re-render it after changing the logo, then run this.
"""
from pathlib import Path

from PIL import Image

HERE = Path(__file__).parent

if __name__ == "__main__":
    img = Image.open(HERE / "iris-512.png").convert("RGBA")
    img.save(HERE / "iris.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", HERE / "iris.ico")
