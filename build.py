#!/usr/bin/env python3
"""Build the standalone program in dist/.

    pip install pyinstaller pillow
    python build.py
"""
import os
import subprocess
import sys

from PIL import Image

from itempmt_editor import ICON

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "build")


def make_ico(source, target):
    """The .exe file's own icon: trimmed and squared like the window icon."""
    picture = Image.open(source).convert("RGBA")
    picture = picture.crop(picture.getbbox())
    side = max(picture.size)
    square = Image.new("RGBA", (side, side))
    square.paste(picture, ((side - picture.width) // 2, (side - picture.height) // 2))
    sizes = [(n, n) for n in (16, 24, 32, 48, 64, 128, 256)]
    square.resize((256, 256), Image.LANCZOS).save(target, sizes=sizes)


def main():
    os.makedirs(BUILD, exist_ok=True)
    png, ico = os.path.join(HERE, ICON), os.path.join(BUILD, "icon.ico")
    make_ico(png, ico)
    subprocess.check_call(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean"]
        + ["--onefile", "--windowed", "--name", "ItemPMT Editor"]
        + ["--icon", ico, "--add-data", png + os.pathsep + "."]
        + ["--distpath", os.path.join(HERE, "dist"), "--workpath", BUILD, "--specpath", BUILD]
        + [os.path.join(HERE, "itempmt_editor.py")]
    )


if __name__ == "__main__":
    main()
