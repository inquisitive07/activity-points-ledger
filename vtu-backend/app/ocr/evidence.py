"""The part of a signed list an OCR record was read from, as an image for the Dean's review.

The stored cell boxes (raw_extraction["cells"][].box) refer to the page as the engine saw it: rendered, then possibly
turned, straightened and resized (app/ocr/preprocess.py). The same page is rebuilt here from the original file and the
transformations recorded in extracted_metadata["preprocessing"]["pages"], so nothing extra has to be stored and lists
processed earlier work too. If the rebuilt page cannot be shown to be the one the boxes belong to, the page is
returned without any marking: a wrong marking would be worse than none.
"""
import threading
from collections import OrderedDict

from app.ocr import preprocess as pp

LOW, MARK = (40, 90, 230), (180, 110, 30)       # BGR: a doubtful cell; the row on the full page
MAX_CACHED = 3                                  # recently viewed pages (a few MB each): one-by-one review stays on a page
SIZE_TOLERANCE = 3                              # px: the recorded angle and scale are rounded
_cache: OrderedDict = OrderedDict()
_lock = threading.Lock()


def row_cells(raw: dict | None) -> list[dict]:
    """The cells the row's values came from: those with a role when roles were stored, else every cell."""
    cells = [c for c in (raw or {}).get("cells") or [] if len(c.get("box") or []) == 4]
    valued = [c for c in cells if c.get("role") in ("usn", "admission", "name", "points")]
    return valued or cells


def rebuild_page(data: bytes, mime_type: str, number: int, report: dict | None):
    """(page image as the engine saw it, whether the boxes can be trusted on it)."""
    img = pp.load_page(data, mime_type, number)
    if not report:                              # processed before preprocessing existed: the rendered page was read
        return img, True
    original = report.get("original_size")
    if original and list(original) != [img.shape[1], img.shape[0]]:
        return img, False
    cv2, target = pp.cv2, report.get("processed_size")
    if "downscale" in (report.get("applied") or []):
        f = pp.DEFAULT.max_long_side / max(img.shape[:2])
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    if report.get("rotation_degrees"):
        img = pp.rotate_quarter(img, int(report["rotation_degrees"]))
    if report.get("skew_degrees"):
        img = pp.rotate_small(img, float(report["skew_degrees"]), (255, 255, 255))
    if not target:
        return img, not report.get("applied")
    w, h = target
    if "upscale" in (report.get("applied") or []):
        # the aspect ratio must agree, then the exact recorded size is used
        if abs(img.shape[1] * h / img.shape[0] - w) > SIZE_TOLERANCE * 2:
            return img, False
    elif abs(img.shape[1] - w) > SIZE_TOLERANCE or abs(img.shape[0] - h) > SIZE_TOLERANCE:
        return img, False
    if (img.shape[1], img.shape[0]) != (w, h):
        img = cv2.resize(img, (w, h), interpolation=cv2.INTER_CUBIC)
    return img, True


def boxes_hold_text(img, boxes: list) -> bool:
    """Whether the boxes lie on the written lines: moved up or down a little, their middles would hold less ink. A page
    rebuilt wrongly, or boxes that slipped by part of a row, have their most ink at another offset."""
    import numpy as np
    h, w = img.shape[:2]
    mask = pp.ink_mask(pp._gray(img)) > 0
    bands = []
    for x0, y0, x1, y1 in boxes:
        x0, x1, third = max(0, int(x0)), min(w, int(x1)), (y1 - y0) / 3
        if y1 - y0 >= 6 and x1 - x0 >= 4 and y0 >= -2 and y1 <= h + 2:
            bands.append((x0, x1, int(y0 + third), int(y1 - third) + 1, y1 - y0))
    if not bands:
        return False
    reach = max(4, int(np.median([b[4] for b in bands]) * 0.75))

    def ink(offset):
        cut = [mask[max(0, top + offset):max(0, bottom + offset), x0:x1] for x0, x1, top, bottom, _ in bands]
        return float(np.mean([c.mean() if c.size else 0.0 for c in cut]))

    here, around = ink(0), [ink(o) for o in range(-reach, reach + 1, max(1, reach // 12))]
    return here > 0.04 and here >= 0.8 * max(around) and here >= 1.5 * min(around)


def page(key, read, mime_type: str, number: int, report: dict | None, boxes):
    """(page image, whether the boxes can be trusted on it), keeping the last few pages. `read` returns the file's bytes
    and `boxes` every stored cell box of the page; both are called only when needed. All rows of the page are judged
    together: a page is aligned or it is not, and one faint or crowded row proves nothing."""
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    img, trusted = rebuild_page(read(), mime_type, number, report)
    built = img, trusted and boxes_hold_text(img, boxes())
    with _lock:
        _cache[key] = built
        while len(_cache) > MAX_CACHED:
            _cache.popitem(last=False)
    return built


def picture(img, trusted: bool, raw: dict | None, view: str, low: float) -> tuple[bytes, str]:
    """(JPEG, what it shows): "row" the cut-out row with doubtful cells outlined, "marked-page" the page with the row
    outlined, or "page" the unmarked page when the row's place on it is unknown."""
    cv2 = pp.cv2
    cells = row_cells(raw)
    boxes = [c["box"] for c in cells]
    out = img.copy()
    h, w = out.shape[:2]
    if not (boxes and trusted and all(b[0] >= -2 and b[1] >= -2 and b[2] <= w + 2 and b[3] <= h + 2 for b in boxes)):
        return _jpeg(img), "page"
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    if view == "page":
        cv2.rectangle(out, (max(0, int(x0) - 10), max(0, int(y0) - 6)), (min(w - 1, int(x1) + 10), min(h - 1, int(y1) + 6)), MARK, 3)
        return _jpeg(out), "marked-page"
    for c in cells:
        if (c.get("confidence") if c.get("confidence") is not None else 1) < low:
            a, b, c_, d = (int(v) for v in c["box"])
            cv2.rectangle(out, (max(0, a - 4), max(0, b - 3)), (min(w - 1, c_ + 4), min(h - 1, d + 3)), LOW, 2)
    # most of the page width, so the serial number and signature are visible, and a little of the rows around it
    pad = max(20.0, (y1 - y0) * 1.5)
    left, right = max(0, int(min(x0 - 60, w * 0.04))), min(w, int(max(x1 + 60, w * 0.96)))
    cv2.rectangle(out, (left, max(0, int(y0) - 2)), (min(w - 1, left + 7), min(h - 1, int(y1) + 2)), MARK, -1)    # "this row"
    out = out[max(0, int(y0 - pad)):min(h, int(y1 + pad) + 1), left:right]
    return _jpeg(out), "row"


def _jpeg(img) -> bytes:
    ok, buf = pp.cv2.imencode(".jpg", img, [pp.cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise RuntimeError("The image could not be encoded")
    return buf.tobytes()
