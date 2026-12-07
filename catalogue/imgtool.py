#!/usr/bin/env python3
"""Photo conversion that works on the Mac and in the Linux container.

Usage:
  imgtool.py convert <src> <dst.jpg>   HEIC/JPG/PNG -> JPEG, longest side 2400 px, quality 85
  imgtool.py rotate <degrees> <file>   rotate clockwise in place (90, 180, 270), from the picture as shown

A photo is the way up the phone said it was: the phone's rotation (HEIC `irot`, the EXIF orientation tag) is part
of the picture. That's how the model saw the binders when they were first read: the Mac's sips JPEGs keep the
phone's tag, and the first reading tool turned each photo by it before sending it (checked 2026-12-06). Where
the phone got it wrong, as it can for shots taken straight down, reorient.py turns the page.

Uses Pillow (+ pillow-heif for HEIC) when installed: the container has both. Pillow writes the rotation into the
pixels and no tag. Otherwise macOS `sips`, which keeps the stored pixels and the tag (`sips -r` turns the pixels
under the tag, so the picture as shown turns the same way). Either way, anything that reads these JPEGs must apply
a tag when there is one: the Mac's JPEGs carry them.
"""
import subprocess, sys

try:
    from PIL import Image, ImageOps
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:
        pass
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False

MAX_SIDE, QUALITY = 2400, 85


def convert(src, dst):
    if not HAVE_PIL:
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", str(QUALITY), "-Z", str(MAX_SIDE),
                        src, "--out", dst], check=True, capture_output=True)
        return
    with Image.open(src) as im:
        # pillow-heif has applied a HEIC's irot already (and left orientation 1); this applies a JPEG's or PNG's tag
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        im.save(dst, "JPEG", quality=QUALITY)


def rotate(deg, path):
    deg = int(deg) % 360
    if not deg:
        return
    if not HAVE_PIL:
        subprocess.run(["sips", "-r", str(deg), path], check=True, capture_output=True)
        return
    with Image.open(path) as im:
        # a JPEG made on the Mac still carries the phone's tag: turn the picture as shown, and write it untagged
        out = ImageOps.exif_transpose(im).rotate(-deg, expand=True)  # PIL turns counter-clockwise; sips -r clockwise
    out.save(path, "JPEG", quality=QUALITY)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "convert":
        convert(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "rotate":
        rotate(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
