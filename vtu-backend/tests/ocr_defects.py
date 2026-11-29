"""Generated scan defects for the preprocessing tests (tests/test_ocr_preprocess.py, tests/test_ocr_engine_preprocess.py).

Each function takes and returns a BGR numpy page. They are written independently of app/ocr/preprocess.py (Pillow and
numpy, not its helpers) so a test cannot pass merely because the code under test undoes its own mistake.
Every document is fictional (tests/ocr_documents.py).
"""
import io

import cv2
import numpy as np
from PIL import Image

import ocr_documents as docs


def bgr(pil: Image.Image) -> np.ndarray:
    return cv2.cvtColor(np.asarray(pil.convert("RGB")), cv2.COLOR_RGB2BGR)


def page(students=None, layout="rvce", title=docs.TITLE, **kw) -> np.ndarray:
    return bgr(docs.render_page(docs.rows_of(students or docs.STUDENTS), layout, title, **kw))


def turned(img, clockwise_degrees: int):
    """A page that was scanned `clockwise_degrees` clockwise (90, 180 or 270)."""
    return np.ascontiguousarray(np.rot90(img, -(clockwise_degrees // 90)))


def skewed(img, degrees: float):
    """The page rotated by `degrees` (positive = counter-clockwise), on a white canvas that keeps every pixel."""
    pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    return bgr(pil.rotate(degrees, resample=Image.BICUBIC, expand=True, fillcolor="white"))


def keystone(img, top_degrees: float, bottom_degrees: float):
    """A photographed page: rows rise to the right by `top_degrees` at the top and `bottom_degrees` at the bottom,
    changing linearly in between (a phone held at an angle; the real RVCE photo had about 1.4 at the top and 0.6 at
    the bottom of one page). Built with an OpenCV remap, not with app/ocr helpers."""
    h, w = img.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    slope = np.tan(np.radians(top_degrees + (bottom_degrees - top_degrees) * ys / max(h - 1, 1)))
    map_y = (ys + slope * (xs - w / 2)).astype(np.float32)
    return cv2.remap(img, xs, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))


def faded(img, strength: float):
    """Ink and paper pulled toward white: strength 1 = unchanged, 0.3 = a 30 % contrast photocopy."""
    return (255 - (255 - img.astype(np.float32)) * strength).clip(0, 255).astype(np.uint8)


def gaussian_noise(img, sigma: float, seed=1):
    noise = np.random.default_rng(seed).normal(0, sigma, img.shape)
    return (img.astype(np.float32) + noise).clip(0, 255).astype(np.uint8)


def speckled(img, share: float, seed=2):
    """Salt-and-pepper: `share` of the pixels set to black or white."""
    out, roll = img.copy(), np.random.default_rng(seed).random(img.shape[:2])
    out[roll < share / 2] = 0
    out[roll > 1 - share / 2] = 255
    return out


def blurred(img, sigma: float):
    return cv2.GaussianBlur(img, (0, 0), sigma)


def rescaled(img, factor: float):
    return cv2.resize(img, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA if factor < 1 else cv2.INTER_CUBIC)


def png(img) -> bytes:
    return cv2.imencode(".png", img)[1].tobytes()


def jpeg(img, quality=60) -> bytes:
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def pdf(pages, resolution=100.0) -> bytes:
    out = io.BytesIO()
    imgs = [Image.fromarray(cv2.cvtColor(p, cv2.COLOR_BGR2RGB)) for p in pages]
    imgs[0].save(out, "PDF", save_all=True, append_images=imgs[1:], resolution=resolution)
    return out.getvalue()
