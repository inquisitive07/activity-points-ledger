"""The picture of the row a record was read from (app/ocr/evidence.py): it must show the right row, or the unmarked page."""
import io

import pytest

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")

from app.ocr import evidence, preprocess as pp                                     # noqa: E402
from tests.test_ocr import DEAN, api, as_, fake, run                               # noqa: E402,F401
from tests.test_ocr_review import scanned                                          # noqa: E402

ROWS = 12


def sheet(w=1200, h=1600, font=1.0, step=100):
    """A page whose rows are told apart by the width of a black bar next to the text."""
    img = np.full((h, w, 3), 255, np.uint8)
    for i in range(ROWS):
        y = 200 + i * step
        cv2.putText(img, f"{i + 1}  1RV24IS{i:03}  STUDENT NAME {i}  10", (int(w * .1), y), cv2.FONT_HERSHEY_SIMPLEX, font, (0, 0, 0), 2)
        cv2.rectangle(img, (int(w * .8), y - 20), (int(w * .8) + 40 + 10 * i, y), (0, 0, 0), -1)
    return img


def png(img):
    return cv2.imencode(".png", img)[1].tobytes()


def text_rows(img):
    """Boxes of the written rows on the page the engine would see, top to bottom."""
    rows = np.where((pp._gray(img) < 128).sum(1) > 2)[0]
    parts = np.split(rows, np.where(np.diff(rows) > 8)[0] + 1)
    out = []
    for p in parts:
        cols = np.where((pp._gray(img)[p[0]:p[-1] + 1] < 128).any(0))[0]
        cols = cols[cols < img.shape[1] * .7]                                      # the text, not the bar
        out.append([float(cols[0]), float(p[0]), float(cols[-1]), float(p[-1] + 1)])
    return out


def bar(img):
    """The row's number, from the longest run of black in the picture."""
    dark = pp._gray(img) < 100
    best = 0
    for line in dark:
        edges = np.flatnonzero(np.diff(np.concatenate(([0], line.view(np.int8), [0]))))
        if len(edges):
            best = max(best, int((edges[1::2] - edges[::2]).max()))
    return best


def test_rows_of_transformed_pages_are_found():
    upright = lambda _: (0, 0.99)
    cases = {"plain": (sheet(), upright), "sideways": (np.rot90(sheet(), -1).copy(), lambda _: (90, 0.99)),
             "crooked": (pp.rotate_small(sheet(), 3.0, (255, 255, 255)), upright),
             "small": (cv2.resize(sheet(), None, fx=.35, fy=.35, interpolation=cv2.INTER_AREA), upright),
             "huge": (cv2.resize(sheet(), None, fx=2.6, fy=2.6), upright)}
    seen = set()
    for name, (img, orientation) in cases.items():
        done = pp.preprocess_page(img, 1, orientation)
        seen |= {a.split("_")[0] for a in done.report["applied"]}
        page, trusted = evidence.rebuild_page(png(img), "image/png", 1, done.report)
        assert trusted, name
        assert [page.shape[1], page.shape[0]] == done.report["processed_size"], name
        boxes = text_rows(done.image)
        assert len(boxes) == ROWS, name
        scale = np.mean([b[2] - b[0] for b in boxes]) / np.mean([b[2] - b[0] for b in text_rows(sheet())])
        for i in (0, 5, ROWS - 1):
            jpg, shows = evidence.picture(page, trusted, {"cells": [{"box": boxes[i], "confidence": .99}]}, "row", .9)
            assert shows == "row", (name, i)
            pic = cv2.imdecode(np.frombuffer(jpg, np.uint8), 1)
            assert abs(bar(pic) / scale - (41 + 10 * i)) < 5, (name, i)
            assert pic.shape[0] < 5 * (boxes[i][3] - boxes[i][1])                  # the row and its neighbours only
            b, _, r = pic[:, 3].astype(int).T                                      # the blue bar at the left edge
            marked = np.flatnonzero(b - r > 60)
            assert abs(bar(pic[marked[0]:marked[-1] + 1]) / scale - (41 + 10 * i)) < 5, (name, i)     # is beside it
    assert {"rotate", "deskew", "upscale", "downscale"} <= seen                    # every step was exercised


def test_a_doubtful_place_is_never_marked():
    img, box = sheet(), text_rows(sheet())[3]
    raw = {"cells": [{"box": box, "confidence": .5}]}
    report = pp.preprocess_page(img, 1).report
    other = evidence.rebuild_page(png(sheet(w=1000)), "image/png", 1, report)
    assert other[1] is False and evidence.picture(*other, raw, "row", .9)[1] == "page"
    boxes = text_rows(img)
    slipped = [[x0, y0 + 45, x1, y1 + 45] for x0, y0, x1, y1 in boxes]              # between the rows
    assert evidence.boxes_hold_text(img, boxes) and not evidence.boxes_hold_text(img, slipped)
    kept = evidence.page(("t", 1), lambda: png(img), "image/png", 1, report, lambda: slipped)
    assert evidence.picture(*kept, raw, "row", .9)[1] == "page"
    assert evidence.picture(img, True, {"cells": [{"box": [0, 5000, 10, 5030]}]}, "row", .9)[1] == "page"
    assert evidence.picture(img, True, {"text": "x"}, "row", .9)[1] == "page"
    assert evidence.picture(img, True, raw, "page", .9)[1] == "marked-page"


def test_doubtful_cells_are_outlined():
    img, box = sheet(), text_rows(sheet())[3]
    def outlined(confidence):
        pic = cv2.imdecode(np.frombuffer(evidence.picture(img, True, {"cells": [{"box": box, "confidence": confidence}]}, "row", .9)[0], np.uint8), 1).astype(int)
        return int(((pic[:, :, 2] - pic[:, :, 0]) > 120).sum())
    assert outlined(.95) == 0 and outlined(.4) > 500


def test_the_route(api, as_, db, fake):
    fake.rows = [scanned("1RV22CD033", "Neha Patil")]
    fake.rows[0].raw["cells"][0]["box"] = [100, 9000, 300, 9030]
    _, (r,) = run(api, as_, db)
    assert r["has_evidence"]
    for view in ("row", "page"):
        out = api.get(f"/ocr/records/{r['ocr_record_id']}/image", headers=as_(DEAN), params={"view": view})
        assert out.status_code == 200 and out.content[:2] == b"\xff\xd8" and "no-store" in out.headers["cache-control"]
        assert out.headers["x-evidence"] == "page"               # the fake box is off the page
    assert api.get("/ocr/records/999999/image", headers=as_(DEAN)).status_code == 404
    assert api.get(f"/ocr/records/{r['ocr_record_id']}/image?view=all", headers=as_(DEAN)).status_code == 422
