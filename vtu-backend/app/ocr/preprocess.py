"""Page preprocessing in front of PaddleOCR: decode / render -> orientation -> skew -> contrast -> despeckle -> size.

What it is for: signed lists arrive as phone photos and flat-bed scans, sometimes sideways, a few degrees crooked,
faded, speckled or at an odd resolution. Each step below fixes one such defect, and only when it measures the defect.

Rules every step follows
  * The uploaded file is never touched: bytes are decoded in memory, and the stored document (the "original") stays as
    uploaded. The page as decoded stays in PagePreprocessing.original, next to the processed page, so both can be
    inspected (see PaddleExtractor, OCR_DEBUG_DIR).
  * A page that is already readable is returned unchanged (the same array object), with an empty `applied` list.
  * A step is skipped, and the reason recorded, whenever its measurement is weak or ambiguous. Nothing is guessed.
  * A step that raises is skipped too: the worst case is the original page, never a failed batch.
  * Photometric steps (contrast, noise, blur) are reverted when they change the amount of ink on the page too much
    (text must not appear or vanish); geometric steps are reverted when the text lines do not end up horizontal.
  * Only pixels change. No text, USN or points value is read, corrected or invented here, and nothing here knows about
    participants, so signatures, dates and footers are treated exactly like any other part of the page.

Everything is measured on a reduced copy of the page (about 1600 px on the long side), which keeps the cost small
next to the OCR engine itself. cv2 and numpy come with the OCR extras (requirements-ocr.txt); without them
AVAILABLE is False and the extractor reads the documents as before.
"""
from __future__ import annotations

import io
import logging
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

try:
    import cv2
    import numpy as np
    AVAILABLE = True
except ImportError:                                           # the OCR extras are not installed
    cv2 = np = None
    AVAILABLE = False

log = logging.getLogger("app.ocr")


@dataclass(frozen=True)
class Config:
    # --- size ---
    pdf_scale: float = 2.0               # PDF render scale (the PaddleOCR default: A4 -> about 1190 x 1684 px)
    pdf_long_side_range: tuple = (1400, 2200)   # a page rendered outside this range is re-rendered to pdf_long_target
    pdf_long_target: int = 1700
    max_long_side: int = 3200            # larger images are shrunk (cost and memory); the engine caps at 4000 anyway
    min_text_height: float = 11.0        # median character height (px) below which the page is enlarged
    target_text_height: float = 15.0
    max_upscale: float = 2.5
    # --- orientation ---
    min_orientation_score: float = 0.75  # classifier confidence needed to turn a page
    axis_margin: float = 0.12            # how much more the text must merge along an axis to call that axis
    # --- skew ---
    max_skew: float = 10.0               # degrees searched either way; the best angle at the edge of this is not trusted
    min_skew: float = 1.0                # below this the page is left alone: the engine read 0.6-1.5 degree skews perfectly
                                         # without help, while resampling a small-text scan for -0.8 degrees lost 3 values
    min_skew_gain: float = 2.0           # sharpness of the line profile must improve at least this much (x)
    # --- contrast ---
    low_contrast: float = 120.0          # paper level minus ink level (0..255) below which the page counts as faded
    min_contrast: float = 22.0           # below this there is no ink to rescue (blank or empty page)
    clahe_below: float = 70.0            # very faded pages additionally get local contrast equalisation
    # --- noise ---
    speck_density: float = 0.005         # isolated specks per pixel (salt-and-pepper) above which a median filter may run
    min_despeckle_height: float = 17.0   # ...but only if characters are at least this tall (px): on smaller text the
                                         # filter thins strokes and the engine read worse (measured), so it is skipped
    noise_sigma: float = 7.0             # estimated Gaussian grain (grey levels) above which it is reported (not filtered)
    # --- blur ---
    min_sharpness: float = 0.20          # normalised edge steepness below which a page counts as blurred (not faded)
    # --- safety ---
    ink_ratio: tuple = (0.6, 1.6)        # photometric steps must keep the amount of ink within this range


DEFAULT = Config()


# --- decoding -----------------------------------------------------------------------------------------------------

def _need_cv():
    if not AVAILABLE:
        raise RuntimeError("OpenCV and numpy are not installed")


def decode_image(data: bytes) -> "np.ndarray":
    """A JPEG/PNG as a BGR array: EXIF orientation applied (phone photos), transparency flattened onto white."""
    _need_cv()
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        flat = Image.new("RGB", img.size, "white")
        flat.paste(img, mask=img.getchannel("A"))
        img = flat
    return cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2BGR)


# pdfium is not thread-safe, and a page picture for the review (app/ocr/evidence.py) may be rendered while a background
# run renders its pages: every pdfium call in this module holds this lock.
_PDFIUM = threading.RLock()


def _render(doc, index: int, config: Config):
    page = doc[index]
    try:
        width, height = page.get_size()
        scale = config.pdf_scale
        lo, hi = config.pdf_long_side_range
        if not lo <= max(width, height) * scale <= hi:
            scale = min(max(config.pdf_long_target / max(width, height), 0.1), 4.0)
        arr = np.asarray(page.render(scale=scale).to_numpy())
        return cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR) if arr.shape[2] == 4 else arr.copy()
    finally:
        page.close()


def iter_pdf(data: bytes, config: Config = DEFAULT):
    """Every page as a BGR array, rendered one at a time (a long list never has all its pages in memory at once).
    Pages of ordinary size are rendered at the engine's own scale (2.0), so a clean A4 scan is read exactly as
    before; unusually small or large pages are rendered to about 1700 px on the long side."""
    _need_cv()
    import pypdfium2 as pdfium
    with _PDFIUM:
        doc = pdfium.PdfDocument(data)
        pages = len(doc)
    try:
        for index in range(pages):
            with _PDFIUM:
                image = _render(doc, index, config)
            yield image
    finally:
        with _PDFIUM:
            doc.close()


def load_page(data: bytes, mime_type: str, number: int, config: Config = DEFAULT):
    """One page (from 1), exactly as iter_pages yields it."""
    _need_cv()
    if mime_type != "application/pdf":
        if number != 1:
            raise IndexError(f"an image has one page, not {number}")
        return decode_image(data)
    import pypdfium2 as pdfium
    with _PDFIUM:
        doc = pdfium.PdfDocument(data)
        try:
            if not 1 <= number <= len(doc):
                raise IndexError(f"page {number} of {len(doc)}")
            return _render(doc, number - 1, config)
        finally:
            doc.close()


def render_pdf(data: bytes, config: Config = DEFAULT) -> list["np.ndarray"]:
    return list(iter_pdf(data, config))


def page_count(data: bytes, mime_type: str) -> int:
    if mime_type != "application/pdf":
        return 1
    import pypdfium2 as pdfium
    with _PDFIUM:
        doc = pdfium.PdfDocument(data)
        try:
            return len(doc)
        finally:
            doc.close()


def iter_pages(data: bytes, mime_type: str, config: Config = DEFAULT):
    if mime_type == "application/pdf":
        yield from iter_pdf(data, config)
    else:
        yield decode_image(data)


def render_page(data: bytes, number: int, width: float):
    """One PDF page (from 1) rendered `width` pixels wide, BGR."""
    import pypdfium2 as pdfium
    with _PDFIUM:
        pdf = pdfium.PdfDocument(data)
        try:
            page = pdf[number - 1]
            return page.render(scale=width / page.get_width()).to_numpy()[:, :, :3].copy()
        finally:
            pdf.close()


def crop(img, box, margin: float = 0.12):
    """The text box plus a little paper around it."""
    x0, y0, x1, y1 = box
    pad = (y1 - y0) * margin
    h, w = img.shape[:2]
    return img[max(0, int(y0 - pad)):min(h, int(y1 + pad) + 1), max(0, int(x0 - pad)):min(w, int(x1 + pad) + 1)]


def load_pages(data: bytes, mime_type: str, config: Config = DEFAULT) -> list["np.ndarray"]:
    return list(iter_pages(data, mime_type, config))


# --- measurements -------------------------------------------------------------------------------------------------

def _gray(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


def _work(gray, long_side: int = 1600):
    """(reduced copy, factor). Never enlarges."""
    f = min(1.0, long_side / max(gray.shape))
    return (cv2.resize(gray, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else gray), f


def ink_mask(gray):
    """Ink as 1, paper as 0 (Otsu on a lightly median-filtered copy, so speckle does not count as ink).
    The threshold itself is ink, as in OpenCV: on a pure black-and-white scan it is 0, the level of the ink."""
    smooth = cv2.medianBlur(gray, 3)
    t, _ = cv2.threshold(smooth, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return (smooth <= t).astype(np.uint8)


def contrast_levels(gray) -> tuple[float, float]:
    """(paper level, ink level) in 0..255: the median and the 0.5th percentile. For an almost empty page both are paper."""
    return float(np.median(gray)), float(np.percentile(gray, 0.5))


def noise_levels(gray) -> tuple[float, float]:
    """(isolated specks per pixel, Gaussian sigma). Specks: tiny ink components that belong to no character (clean text
    has none, even when downscaled). Sigma: Immerkaer's method, taking the median of the response so that text edges
    (a small share of pixels) do not inflate it."""
    t, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    areas = _components((gray <= t).astype(np.uint8))[:, 4]
    speck = float(np.count_nonzero(areas <= 2)) / gray.size
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)
    response = np.abs(cv2.filter2D(gray.astype(np.float32), -1, kernel))
    return speck, float(np.median(response) / (0.6745 * 6.0))


def sharpness(gray) -> float:
    """Steepness of the strongest edges relative to the page contrast: about 1 / (sigma * 2.5) for an edge blurred by
    sigma pixels, so crisp text is high and a blurred scan is low. 0 when there is no contrast to judge."""
    paper, ink = contrast_levels(gray)
    if paper - ink < 20:
        return 1.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3) / 8.0
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3) / 8.0
    return float(np.percentile(np.hypot(gx, gy), 99.5) / (paper - ink))


def _components(mask):
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    return stats[1:] if n > 1 else stats[:0]


def _without_rules(mask):
    """The mask without long horizontal/vertical strokes (table rules), which say nothing about the text direction."""
    h, w = mask.shape
    horizontal = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, w // 8), 1)))
    vertical = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, h // 8))))
    rules = cv2.dilate(cv2.bitwise_or(horizontal, vertical), np.ones((3, 3), np.uint8))
    return cv2.bitwise_and(mask, cv2.bitwise_not(rules))


def text_height(mask) -> float | None:
    """Median height of the characters (px), or None when there is too little text to say."""
    h, w = mask.shape
    stats = _components(_without_rules(mask))
    sizes = [s[3] for s in stats if 3 <= s[3] <= 0.08 * h and s[2] <= 0.08 * w and s[4] >= 6]
    return float(np.median(sizes)) if len(sizes) >= 20 else None


def text_axis(mask, margin: float) -> tuple[str, float]:
    """Which way do the text lines run? Characters merge into words (and lines) when smeared along the line, far
    more than when smeared across it. Returns ("horizontal" | "vertical" | "unclear", merge difference)."""
    plain = _without_rules(mask)
    stats = _components(plain)
    chars = [s for s in stats if s[4] >= 6 and max(s[2], s[3]) <= 0.1 * max(mask.shape)]
    if len(chars) < 20:
        return "unclear", 0.0
    k = max(3, int(round(0.8 * float(np.median([max(s[2], s[3]) for s in chars])))))
    n0 = len(chars)
    across = {}
    for name, kernel in (("h", (k, 1)), ("v", (1, k))):
        merged = cv2.dilate(plain, cv2.getStructuringElement(cv2.MORPH_RECT, kernel))
        across[name] = len(_components(merged)) / n0
    diff = across["v"] - across["h"]             # horizontal text: smearing along x removes many more components
    return ("horizontal" if diff > margin else "vertical" if diff < -margin else "unclear"), float(diff)


# --- geometry -----------------------------------------------------------------------------------------------------

def rotate_quarter(img, degrees: int):
    """Turn the image counter-clockwise by 0/90/180/270 degrees (np.rot90 convention)."""
    return np.ascontiguousarray(np.rot90(img, (degrees // 90) % 4))


def rotate_small(img, angle: float, fill):
    """Rotate counter-clockwise by `angle` degrees on a canvas big enough to keep every pixel, padded with `fill`."""
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(math.ceil(h * sin + w * cos)), int(math.ceil(h * cos + w * sin))
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, m, (nw, nh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=fill)


def _line_sharpness(mask, angle: float) -> float:
    """How sharply the ink rows separate from the gaps once the mask is rotated by `angle`."""
    h, w = mask.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    rotated = cv2.warpAffine(mask, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=0)
    profile = rotated.sum(axis=1, dtype=np.float64)
    return float(np.sum(np.diff(profile) ** 2))


def estimate_skew(mask, max_angle: float) -> tuple[float, float, bool]:
    """(angle that straightens the page, gain over the unrotated page, whether the best angle sits at the search
    limit). Coarse-to-fine search for the angle at which the text rows are sharpest."""
    small, _ = _work(mask * 255, 800)
    small = (small > 127).astype(np.uint8)

    def best(centre, half, step):
        angles = np.arange(centre - half, centre + half + step / 2, step)
        scores = [_line_sharpness(small, a) for a in angles]
        i = int(np.argmax(scores))
        return float(angles[i]), scores[i]

    angle, _ = best(0.0, max_angle, 1.0)
    at_limit = abs(angle) >= max_angle - 1e-6
    angle, _ = best(angle, 1.0, 0.25)
    angle, score = best(angle, 0.25, 0.05)
    base = _line_sharpness(small, 0.0)
    return angle, (score / base if base > 0 else 1.0), at_limit


# --- photometric --------------------------------------------------------------------------------------------------

def stretch_contrast(gray, clahe: bool):
    paper, ink = contrast_levels(gray)
    hi = float(np.percentile(gray, 75))
    out = np.clip((gray.astype(np.float32) - ink) * (255.0 / max(hi - ink, 1.0)), 0, 255).astype(np.uint8)
    if clahe:
        out = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(out)
    return out


def despeckle(gray):
    """A 3x3 median filter: removes salt-and-pepper specks, including ones that touch strokes. It thins strokes about
    2 px wide, so it is only used where the characters are big enough (see Config.min_despeckle_height)."""
    return cv2.medianBlur(gray, 3)


# --- one page -----------------------------------------------------------------------------------------------------

# classifier(image) -> (angle, score): the page looks rotated by `angle` degrees clockwise (0/90/180/270).
Orientation = Callable[["np.ndarray"], tuple[int, float]]


@dataclass
class PagePreprocessing:
    original: "np.ndarray"                     # the page as decoded from the uploaded file
    image: "np.ndarray"                        # what the OCR engine reads (the same array when nothing was applied)
    report: dict = field(default_factory=dict)


def preprocess_page(img, page: int = 1, orientation: Orientation | None = None, config: Config = DEFAULT,
                    *, orientation_note: str | None = None) -> PagePreprocessing:
    """Preprocess one BGR page. Never raises: on any failure the original page is returned and the failure recorded."""
    _need_cv()
    started = time.perf_counter()
    report = {"page": page, "applied": [], "skipped": [], "original_size": [img.shape[1], img.shape[0]],
              "rotation_degrees": 0, "skew_degrees": 0.0, "scale": 1.0, "fallback": None, "metrics": {}}
    current = img
    try:
        current = _run(img, report, orientation, config, orientation_note)
    except Exception as exc:                                       # a bug or odd input must never fail the batch
        log.exception("OCR preprocessing failed on page %s; reading the original page", page)
        current = img
        report.update(applied=[], rotation_degrees=0, skew_degrees=0.0, scale=1.0,
                      fallback=f"preprocessing failed ({type(exc).__name__}); the original page was used")
    report["processed_size"] = [current.shape[1], current.shape[0]]
    report["seconds"] = round(time.perf_counter() - started, 3)
    return PagePreprocessing(img, current, report)


def _skip(report, step, reason):
    report["skipped"].append({"step": step, "reason": reason})


def _run(img, report, orientation, config, orientation_note):
    metrics = report["metrics"]
    current = img

    # 0. Very large images are shrunk first: every later step, and the engine, costs time in proportion to pixels.
    if max(current.shape[:2]) > config.max_long_side:
        f = config.max_long_side / max(current.shape[:2])
        current = cv2.resize(current, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        report["applied"].append("downscale")
        report["scale"] = round(f, 3)

    gray = _gray(current)
    work, f = _work(gray)
    mask = ink_mask(work)
    paper, ink = contrast_levels(work)
    metrics["contrast"] = round(paper - ink, 1)
    if int(mask.sum()) < 200 or paper - ink < config.min_contrast:
        _skip(report, "all", "the page is blank or has too little ink to analyse")
        return current

    # 1. Orientation (0/90/180/270). The classifier proposes; the text-line direction must agree, or nothing is turned.
    axis, merge = text_axis(mask, config.axis_margin)
    metrics["text_axis"], metrics["axis_merge_difference"] = axis, round(merge, 3)
    if orientation is None:
        if axis == "vertical":
            _skip(report, "orientation", orientation_note or "the page looks sideways but no orientation model is "
                  "available to say which way to turn it")
        elif orientation_note:
            _skip(report, "orientation", orientation_note)
    else:
        try:
            angle, score = orientation(current)
        except Exception as exc:
            log.warning("Orientation classification failed: %s", exc)
            angle, score = None, 0.0
            _skip(report, "orientation", f"the orientation model failed ({type(exc).__name__}); left as is")
        report["orientation"] = {"angle": angle, "score": round(float(score), 3)}
        if angle is None:
            pass
        elif angle == 0:
            if axis == "vertical":
                _skip(report, "orientation", "the text runs vertically but the model reports an upright page; left as is")
        elif score < config.min_orientation_score:
            _skip(report, "orientation", f"the model is not sure enough ({score:.2f} < {config.min_orientation_score})")
        elif angle in (90, 270) and axis != "vertical":
            _skip(report, "orientation", f"the model says {angle} degrees but the text lines do not run vertically")
        elif angle == 180 and axis == "vertical":
            _skip(report, "orientation", "the model says upside down but the text lines run vertically")
        else:
            turned = rotate_quarter(current, int(angle))          # restores a page rotated `angle` degrees clockwise
            after, _ = text_axis(ink_mask(_work(_gray(turned))[0]), config.axis_margin)
            if after == "vertical":
                _skip(report, "orientation", "turning the page did not make the text lines horizontal; left as is")
            else:
                current, report["rotation_degrees"] = turned, int(angle)
                report["applied"].append(f"rotate_{int(angle)}")
                gray = _gray(current)
                work, f = _work(gray)
                mask = ink_mask(work)

    # 2. Skew (a few degrees).
    angle, gain, at_limit = estimate_skew(mask, config.max_skew)
    metrics["skew_estimate"], metrics["skew_gain"] = round(angle, 2), round(gain, 3)
    if abs(angle) < config.min_skew:
        pass                                                      # straight enough: no transformation
    elif at_limit:
        _skip(report, "skew", f"the best angle ({angle:.1f}) is at the search limit; not trusted")
    elif gain < config.min_skew_gain:
        _skip(report, "skew", f"the text rows barely sharpen at {angle:.2f} degrees (gain {gain:.3f}); not trusted")
    else:
        fill = int(np.median(gray))
        fill_value = (fill,) * (current.shape[2] if current.ndim == 3 else 1)
        current = rotate_small(current, angle, fill_value)
        report["skew_degrees"] = round(angle, 2)
        report["applied"].append("deskew")
        gray = _gray(current)
        work, f = _work(gray)
        mask = ink_mask(work)

    # 3-4. Contrast and noise, on grey; reverted together if they change the amount of ink too much.
    # Blur is measured, never "fixed": sharpening a blurred scan did not help the engine in testing, and stretching the
    # contrast of a blurred page (whose thin strokes only look pale) made it read worse. So a blurred page is left alone.
    ink_before = float(mask.sum())
    steps, photo = [], gray
    paper, ink = contrast_levels(work)
    contrast = paper - ink
    edge = sharpness(work)
    metrics["contrast"], metrics["sharpness"] = round(contrast, 1), round(edge, 3)
    if contrast < config.low_contrast:
        if edge < config.min_sharpness:
            _skip(report, "contrast", "the page is blurred rather than faded; its contrast is left as scanned")
        else:
            photo = stretch_contrast(photo, clahe=contrast < config.clahe_below)
            steps.append("contrast_clahe" if contrast < config.clahe_below else "contrast")
    speck, sigma = noise_levels(_work(photo)[0])
    metrics["speck_density"], metrics["noise_sigma"] = round(speck, 5), round(sigma, 2)
    height = text_height(mask)
    metrics["text_height_px"] = round(height / f, 1) if height else None
    if speck >= config.speck_density:
        if height and height / f >= config.min_despeckle_height:
            photo = despeckle(photo)
            steps.append("despeckle")
        else:
            _skip(report, "noise", f"specks ({speck:.3f} per pixel) are measured but not filtered: the text is too "
                                   f"small for a median filter not to thin it")
    elif sigma >= config.noise_sigma:
        _skip(report, "noise", f"grain (sigma {sigma:.0f}) is measured but not filtered: smoothing it did not help "
                               f"the engine, and a strong filter lost a character")
    if steps:
        ratio = float(ink_mask(_work(photo)[0]).sum()) / max(ink_before, 1.0)
        metrics["ink_ratio"] = round(ratio, 3)
        if config.ink_ratio[0] <= ratio <= config.ink_ratio[1]:
            current = cv2.cvtColor(photo, cv2.COLOR_GRAY2BGR) if current.ndim == 3 else photo
            report["applied"] += steps
            gray = photo
        else:
            _skip(report, "photometric", f"{'+'.join(steps)} changed the amount of ink by x{ratio:.2f}; reverted")

    # 6. Small text is enlarged so that characters are big enough for the engine.
    work, f = _work(gray)
    height = text_height(ink_mask(work))
    metrics["text_height_px"] = round(height / f, 1) if height else None
    if height and height / f < config.min_text_height:
        factor = min(config.max_upscale, config.target_text_height / (height / f),
                     config.max_long_side / max(current.shape[:2]))
        if factor > 1.05:
            current = cv2.resize(current, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)
            report["scale"] = round(report["scale"] * factor, 3)
            report["applied"].append("upscale")
    return current
