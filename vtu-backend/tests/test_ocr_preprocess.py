"""Page preprocessing (app/ocr/preprocess.py) and its wiring into PaddleExtractor, without the OCR engine.

Fast: pages are generated with Pillow/numpy (tests/ocr_defects.py), orientation is answered by a stand-in classifier
and the engine by a stub that records what it was given. The real-engine before/after comparison is in
tests/test_ocr_engine_preprocess.py. All names and USNs are fictional.
"""
import hashlib
import json
import os
import stat

import pytest

pytest.importorskip("cv2")

import ocr_defects as dfx                                              # noqa: E402
import ocr_documents as docs                                           # noqa: E402
from app.config import settings                                        # noqa: E402
from app.ocr import ExtractionError, preprocess as pp                  # noqa: E402
from app.ocr.paddle import PaddleExtractor                             # noqa: E402
from test_ocr_table import RVCE, cell, header, rvce_rows               # noqa: E402


@pytest.fixture(scope="module")
def base():
    return dfx.page()


def oracle(angle, score=0.95):
    """A stand-in orientation model that always answers (angle, score)."""
    return lambda img: (angle, score)


def residual_skew(img):
    work, _ = pp._work(pp._gray(img))
    return pp.estimate_skew(pp.ink_mask(work), 10.0)[0]


def components(img):
    work, _ = pp._work(pp._gray(img))
    return len(pp._components(pp.ink_mask(work)))


def run(img, orientation=None, **config):
    cfg = pp.Config(**config) if config else pp.DEFAULT
    return pp.preprocess_page(img, 1, orientation, cfg)


# --- already readable: nothing changes ----------------------------------------------------------------------------

def test_a_readable_page_is_returned_unchanged(base):
    before = base.copy()
    result = run(base, oracle(0))
    assert result.image is base and result.original is base                  # the very same array: no copy, no change
    assert result.report["applied"] == [] and result.report["skipped"] == [] and result.report["fallback"] is None
    assert (result.report["rotation_degrees"], result.report["skew_degrees"], result.report["scale"]) == (0, 0.0, 1.0)
    assert result.report["original_size"] == result.report["processed_size"] == [base.shape[1], base.shape[0]]
    assert (base == before).all()


@pytest.mark.parametrize("angle", [0.2, 0.6, -0.9])
def test_a_skew_the_engine_reads_anyway_is_left_alone(base, angle):
    """Measured with the real engine: skews up to 1.5 degrees read perfectly, and resampling a small-text scan to undo
    -0.8 degrees lost values. So only a skew of at least Config.min_skew is corrected."""
    page = dfx.skewed(base, angle)
    result = run(page, oracle(0))
    assert result.image is page and result.report["applied"] == []


def test_jpeg_compression_alone_triggers_nothing(base):
    page = pp.decode_image(dfx.jpeg(base, quality=80))
    assert run(page, oracle(0)).report["applied"] == []


def test_blank_and_near_blank_pages_are_skipped():
    blank = dfx.np.full((1300, 1000, 3), 255, dfx.np.uint8)
    r = run(blank, oracle(90))
    assert r.image is blank and r.report["applied"] == [] and "blank" in r.report["skipped"][0]["reason"]


def test_the_input_array_is_never_modified(base):
    for page in (dfx.skewed(base, 3), dfx.faded(base, 0.3), dfx.gaussian_noise(base, 35), dfx.speckled(base, 0.03), dfx.turned(base, 90),
                 dfx.rescaled(base, 0.4)):
        fingerprint = hashlib.sha256(page.tobytes()).hexdigest()
        result = run(page, oracle(90))
        assert hashlib.sha256(page.tobytes()).hexdigest() == fingerprint
        assert result.original is page


# --- rotation -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("degrees", [90, 180, 270])
def test_quarter_turns_are_undone_exactly(base, degrees):
    result = run(dfx.turned(base, degrees), oracle(degrees))
    assert result.report["applied"] == [f"rotate_{degrees}"] and result.report["rotation_degrees"] == degrees
    assert (result.image == base).all()                                       # a lossless inverse, not an approximation


def test_a_rotated_page_is_also_straightened(base):
    page = dfx.skewed(dfx.turned(base, 90), 2.0)
    result = run(page, oracle(90))
    assert result.report["applied"][:2] == ["rotate_90", "deskew"]
    assert abs(residual_skew(result.image)) <= 0.3


def test_an_unsure_orientation_model_changes_nothing(base):
    page = dfx.turned(base, 90)
    result = run(page, oracle(90, score=0.5))
    assert result.image is page and "not sure enough" in result.report["skipped"][0]["reason"]


def test_orientation_needs_the_text_lines_to_agree(base):
    # An upright page that the model wrongly calls sideways is not turned: its text lines run horizontally.
    wrong = run(base, oracle(90))
    assert wrong.image is base and "do not run vertically" in wrong.report["skipped"][0]["reason"]
    # A sideways page that the model calls upside down (180) is not turned either: it would stay sideways.
    sideways = dfx.turned(base, 90)
    assert run(sideways, oracle(180)).image is sideways
    # And an upright model answer does not override sideways text.
    assert run(sideways, oracle(0)).image is sideways


def test_without_an_orientation_model_pages_are_not_guessed(base):
    page = dfx.turned(base, 270)
    result = run(page, None)
    assert result.image is page and "no orientation model" in result.report["skipped"][0]["reason"]
    result = pp.preprocess_page(page, 1, None, pp.DEFAULT, orientation_note="the orientation model could not be loaded")
    assert "could not be loaded" in result.report["skipped"][0]["reason"]


def test_a_failing_orientation_model_is_not_fatal(base):
    def broken(img):
        raise RuntimeError("model crashed")
    page = dfx.skewed(base, 2)
    result = run(page, broken)
    assert "deskew" in result.report["applied"]                               # the other steps still run
    assert "RuntimeError" in result.report["skipped"][0]["reason"]


# --- skew ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("angle", [2.0, -2.0, 3.5, 5.0])
def test_small_skew_is_corrected(base, angle):
    page = dfx.skewed(base, angle)
    assert abs(residual_skew(page)) > 1.5                                     # really crooked to begin with
    result = run(page, oracle(0))
    assert result.report["applied"] == ["deskew"]
    assert result.report["skew_degrees"] == pytest.approx(-angle, abs=0.3)
    assert abs(residual_skew(result.image)) <= 0.3
    assert components(result.image) == pytest.approx(components(page), rel=0.05)    # nothing added or lost


def test_skew_beyond_the_search_range_is_not_guessed(base):
    page = dfx.skewed(base, 14)
    result = run(page, oracle(0))
    assert result.image is page and result.report["skipped"]                  # distrusted, page left as scanned


def test_skew_correction_keeps_the_whole_page(base):
    result = run(dfx.skewed(base, 4.0), oracle(0))
    page = dfx.skewed(base, 4.0)
    assert result.image.shape[0] >= page.shape[0] - 2 and result.image.shape[1] >= page.shape[1] - 2   # canvas grows


# --- contrast, noise, blur ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("strength", [0.45, 0.3, 0.18])
def test_faded_scans_get_their_contrast_back(base, strength):
    page = dfx.faded(base, strength)
    before = pp.contrast_levels(pp._gray(page))
    result = run(page, oracle(0))
    assert any(op.startswith("contrast") for op in result.report["applied"])
    paper, ink = pp.contrast_levels(pp._gray(result.image))
    assert paper - ink >= 180 > before[0] - before[1]
    assert components(result.image) == pytest.approx(components(base), rel=0.1)


def test_contrast_is_not_boosted_on_a_page_that_is_fine(base):
    assert not any(op.startswith("contrast") for op in run(dfx.faded(base, 0.9), oracle(0)).report["applied"])


def test_heavy_speckle_on_full_size_text_is_filtered_and_table_lines_survive(base):
    page = dfx.speckled(base, 0.03)
    before = pp.noise_levels(pp._gray(page))[0]
    result = run(page, oracle(0))
    assert result.report["applied"] == ["despeckle"]
    assert pp.noise_levels(pp._gray(result.image))[0] < 0.05 * before
    assert int(pp.ink_mask(pp._gray(result.image)).sum()) == pytest.approx(int(pp.ink_mask(pp._gray(base)).sum()), rel=0.1)
    rule_row = int(round((docs.TOP + docs.ROW_H * 2) + 40))                  # y of the header underline in render_page
    band = pp._gray(result.image)[rule_row - 3:rule_row + 4, 100:1100]
    assert (band.min(axis=0) < 120).mean() > 0.95                              # the table rule is still one clear line
    assert components(result.image) == pytest.approx(components(base), rel=0.1)


def test_speckle_on_small_text_is_left_alone(base):
    """A median filter thins the strokes of small text (it cost a value in the real-engine tests), so there it is skipped."""
    small = dfx.speckled(dfx.rescaled(base, 0.62), 0.03)
    result = run(small, oracle(0))
    assert result.image is small and result.report["applied"] == []
    assert "too small" in result.report["skipped"][0]["reason"]


def test_light_speckle_is_left_alone(base):
    page = dfx.speckled(base, 0.002)
    assert "despeckle" not in run(page, oracle(0)).report["applied"]


def test_gaussian_grain_is_reported_not_filtered(base):
    """Smoothing grain did not help the real engine (a strong filter lost a name), so the page is left as scanned."""
    page = dfx.gaussian_noise(base, 35)
    result = run(page, oracle(0))
    assert result.image is page and result.report["applied"] == []
    assert result.report["metrics"]["noise_sigma"] > pp.DEFAULT.noise_sigma
    assert result.report["skipped"][0]["step"] == "noise"


def test_a_clean_page_is_not_despeckled(base):
    assert "despeckle" not in run(dfx.rescaled(base, 0.6), oracle(0)).report["applied"]   # thin strokes are not noise


def test_a_blurred_page_is_measured_but_left_alone(base):
    """Sharpening, and stretching the contrast of a blurred page, made the real engine read worse (see the
    before/after tests), so blur is only recorded. Its pale strokes must not be mistaken for a faded scan."""
    blurry = dfx.blurred(base, 3.0)
    assert pp.contrast_levels(pp._gray(blurry))[0] - pp.contrast_levels(pp._gray(blurry))[1] < pp.DEFAULT.low_contrast
    result = run(blurry, oracle(0))
    assert result.image is blurry and result.report["applied"] == []
    assert result.report["metrics"]["sharpness"] < pp.DEFAULT.min_sharpness
    assert "blurred rather than faded" in result.report["skipped"][0]["reason"]
    assert run(dfx.blurred(base, 1.0), oracle(0)).image is not None
    assert run(dfx.blurred(base, 1.0), oracle(0)).report["skipped"] == []


# --- resolution ---------------------------------------------------------------------------------------------------

def test_small_text_is_enlarged(base):
    small = dfx.rescaled(base, 0.35)
    result = run(small, oracle(0))
    assert "upscale" in result.report["applied"] and result.report["scale"] > 1.3
    height = pp.text_height(pp.ink_mask(pp._gray(result.image)))
    assert height > pp.text_height(pp.ink_mask(pp._gray(small)))
    assert max(result.image.shape[:2]) <= pp.DEFAULT.max_long_side


def test_very_large_images_are_shrunk(base):
    huge = dfx.rescaled(base, 3.0)                                           # 3900 px on the long side
    result = run(huge, oracle(0))
    assert result.report["applied"] == ["downscale"]
    assert max(result.image.shape[:2]) == pp.DEFAULT.max_long_side


@pytest.mark.parametrize("factor", [1.0, 1.4, 2.0])
def test_ordinary_and_large_text_is_never_resampled_up(base, factor):
    assert "upscale" not in run(dfx.rescaled(base, factor), oracle(0)).report["applied"]


# --- safety nets --------------------------------------------------------------------------------------------------

def test_photometric_steps_that_change_the_ink_are_reverted(base, monkeypatch):
    page = dfx.faded(base, 0.3)
    monkeypatch.setattr(pp, "stretch_contrast", lambda gray, clahe: gray * 0 + 255)      # erases all text
    result = run(page, oracle(0))
    assert result.image is page and result.report["applied"] == []
    assert "reverted" in result.report["skipped"][0]["reason"]


def test_any_failure_falls_back_to_the_original_page(base, monkeypatch):
    page = dfx.skewed(base, 3)

    def boom(*a, **k):
        raise ValueError("unexpected")
    monkeypatch.setattr(pp, "rotate_small", boom)
    result = run(page, oracle(0))
    assert result.image is page and result.report["applied"] == []
    assert "ValueError" in result.report["fallback"]


def test_the_report_is_plain_json(base):
    report = run(dfx.skewed(dfx.faded(dfx.gaussian_noise(base, 20), 0.4), 2), oracle(0)).report
    assert json.loads(json.dumps(report)) == report
    assert report["applied"] and set(report["metrics"]) >= {"contrast", "skew_estimate", "noise_sigma", "sharpness"}


def test_documents_with_signatures_and_footers_keep_their_content(base):
    """The footer date, the signature number and the designation are ordinary page content: still there, nothing new."""
    page = dfx.gaussian_noise(dfx.faded(dfx.skewed(base, 2.5), 0.4), 18)
    result = run(page, oracle(0))
    assert components(result.image) == pytest.approx(components(dfx.skewed(base, 2.5)), rel=0.12)
    footer = result.image[int(result.image.shape[0] * 0.8):, :]               # lower fifth of the page
    assert pp.ink_mask(pp._gray(footer)).sum() > 0


# --- decoding -----------------------------------------------------------------------------------------------------

def test_png_and_jpeg_decode_to_bgr(base):
    for data in (dfx.png(base), dfx.jpeg(base)):
        img = pp.decode_image(data)
        assert img.shape == base.shape and img.dtype == dfx.np.uint8


def test_exif_orientation_of_photos_is_applied(base):
    from PIL import Image
    import io
    sideways = Image.fromarray(dfx.cv2.cvtColor(dfx.turned(base, 90), dfx.cv2.COLOR_BGR2RGB))
    exif = Image.Exif()
    exif[0x0112] = 6                                                         # "rotate 90 CW to display"
    out = io.BytesIO()
    sideways.save(out, "JPEG", exif=exif, quality=95)
    img = pp.decode_image(out.getvalue())
    assert img.shape == base.shape                                           # turned upright by the tag alone


def test_transparent_png_is_flattened_onto_white(base):
    from PIL import Image
    import io
    rgba = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    out = io.BytesIO()
    rgba.save(out, "PNG")
    assert (pp.decode_image(out.getvalue()) == 255).all()


def test_pdf_pages_are_rendered_in_order_at_the_engine_scale(base):
    pages = pp.render_pdf(dfx.pdf([base, dfx.turned(base, 90), base]))
    assert len(pages) == 3
    # 1200x1300 px at 100 dpi = 864x936 pt, rendered at scale 2.0
    assert [p.shape for p in pages] == [(1872, 1728, 3), (1728, 1872, 3), (1872, 1728, 3)]
    assert pages[0].dtype == dfx.np.uint8


@pytest.mark.parametrize("dpi, low, high", [(20, 1600, 1800), (400, 800, 1000), (200, 1650, 1750)])
def test_pdf_page_sizes_are_normalised(base, dpi, low, high):
    page = pp.render_pdf(dfx.pdf([base], resolution=dpi))[0]
    assert low <= max(page.shape[:2]) <= high


def test_a_damaged_file_is_an_extraction_error_not_a_crash():
    ex = PaddleExtractor(preprocess=True)
    ex._engine, ex._orientation_note = object(), "test"
    with pytest.raises(ExtractionError, match="could not read this document"):
        ex.extract(b"%PDF-1.4 not really", "application/pdf")
    with pytest.raises(ExtractionError, match="could not read this document"):
        ex.extract(b"\x89PNG garbage", "image/png")


# --- the extractor: interface and metadata ------------------------------------------------------------------------

class StubEngine:
    """Stands in for PaddleOCR: records what it receives and returns a fixed RVCE table for every page."""

    def __init__(self):
        self.received = []

    def predict(self, source):
        self.received.append(source)
        pages = source if isinstance(source, list) else [source]
        lines = header(RVCE) + rvce_rows([(1, "Neha Patil", "1RV22CD033", "10"), (2, "Ishita Rao", "1RV22EC008", "12")])
        return [{"rec_texts": [l.text for l in lines], "rec_scores": [l.confidence for l in lines],
                 "rec_boxes": [l.box for l in lines]} for _ in pages]


def extractor(preprocess=True):
    ex = PaddleExtractor(preprocess=preprocess)
    ex._engine, ex._orientation, ex._orientation_note = StubEngine(), oracle(0), None
    ex.workers = 1                                             # one page at a time; see the parallel test below
    return ex


def test_pages_read_at_the_same_time_stay_in_order_and_each_engine_does_one_page_at_a_time(base, monkeypatch):
    import threading
    import time

    class SlowEngine:
        """Reads the page's own width back as a name; the first page is the slowest, so later ones finish first."""
        busy = running = most = 0
        lock = threading.Lock()

        def predict(self, image):
            with SlowEngine.lock:
                assert not self.busy
                self.busy = True
                SlowEngine.running += 1
                SlowEngine.most = max(SlowEngine.most, SlowEngine.running)
            time.sleep(0.5 if image.shape[1] > 1700 else 0.05)
            with SlowEngine.lock:
                self.busy = False
                SlowEngine.running -= 1
            return [{"rec_texts": [f"width {image.shape[1]}"], "rec_scores": [0.99], "rec_boxes": [(0, 0, 9, 9)]}]

    ex = extractor()
    ex.workers, ex._engine = 3, SlowEngine()
    monkeypatch.setattr(ex, "_load", SlowEngine)
    sizes = [base, base[:, :900], base[:, :800], base[:, :700], base[:, :600]]
    done = []
    pages, _ = ex._predict_preprocessed(dfx.pdf(sizes), "application/pdf", lambda n, total: done.append((n, total)))
    widths = [int(p["rec_texts"][0].split()[1]) for p in pages]
    assert len(set(widths)) == 5 and widths == sorted(widths, reverse=True)       # page order, not finishing order
    assert done == [(n, 5) for n in range(1, 6)]
    assert 1 < SlowEngine.most <= 3 and len(ex._more_engines) == 2


def test_no_model_gets_more_threads_than_there_are_cpus(monkeypatch):
    from app.ocr import paddle
    monkeypatch.setattr(paddle, "cpus", lambda: 2)
    assert PaddleExtractor().workers == 1 and PaddleExtractor()._threads() == 2
    monkeypatch.setattr(paddle, "cpus", lambda: 8)
    assert PaddleExtractor().workers == 4 and PaddleExtractor()._threads() == 1


def test_the_engine_receives_preprocessed_page_arrays(base):
    ex = extractor()
    data = dfx.png(dfx.skewed(base, 2.5))
    result = ex.extract(data, "image/png")
    (sent,) = ex._engine.received
    assert not isinstance(sent, (list, str)) and sent.ndim == 3          # one processed page array
    assert [(r.usn, r.name, r.points) for r in result.rows] == [("1RV22CD033", "Neha Patil", "10"),
                                                                ("1RV22EC008", "Ishita Rao", "12")]


def test_metadata_keeps_the_existing_keys_and_adds_the_preprocessing_record(base):
    on = extractor().extract(dfx.png(dfx.skewed(base, 2.5)), "image/png")
    off = extractor(preprocess=False).extract(dfx.png(base), "image/png")
    assert set(off.metadata) - {"preprocessing"} == set(on.metadata) - {"preprocessing"}      # parser metadata intact
    assert on.metadata["engine"] == "paddleocr" and "unparsed_lines" in on.metadata
    record = on.metadata["preprocessing"]
    assert record["enabled"] is True and record["operations"] == ["deskew"] and record["pages_changed"] == 1
    assert record["orientation_model"] == "PP-LCNet_x1_0_doc_ori"
    assert [p["page"] for p in record["pages"]] == [1] and record["pages"][0]["skew_degrees"] == pytest.approx(-2.5, abs=0.3)
    assert off.metadata["preprocessing"]["enabled"] is False and off.pages_processed == on.pages_processed == 1
    assert json.loads(json.dumps(on.metadata)) == on.metadata


def test_multi_page_pdf_is_preprocessed_page_by_page(base):
    pages = [base, dfx.skewed(base, 2.5), dfx.faded(base, 0.3)]
    ex = extractor()
    result = ex.extract(dfx.pdf(pages), "application/pdf")
    sent = ex._engine.received
    assert len(sent) == 3 and all(page.ndim == 3 for page in sent)      # one engine call per page
    assert result.pages_processed == 3
    record = result.metadata["preprocessing"]
    assert [p["page"] for p in record["pages"]] == [1, 2, 3]
    assert [bool(p["applied"]) for p in record["pages"]] == [False, True, True]       # the clean page is left alone
    assert "deskew" in record["pages"][1]["applied"] and any(o.startswith("contrast") for o in record["pages"][2]["applied"])


def test_progress_is_reported_after_every_page_and_can_stop_the_run(base):
    pages = [base, dfx.skewed(base, 2.5), base]
    calls = []
    result = extractor().extract(dfx.pdf(pages), "application/pdf", progress=lambda done, total: calls.append((done, total)))
    assert calls == [(1, 3), (2, 3), (3, 3)] and result.pages_processed == 3

    class Stop(Exception):
        pass

    def stop_after_first(done, total):
        raise Stop()

    ex = extractor()
    with pytest.raises(Stop):                                  # passed on unchanged, not turned into ExtractionError
        ex.extract(dfx.pdf(pages), "application/pdf", progress=stop_after_first)
    assert len(ex._engine.received) == 1                       # pages 2 and 3 were never recognised


def test_progress_without_preprocessing(base):
    calls = []
    extractor(preprocess=False).extract(dfx.png(base), "image/png", progress=lambda d, t: calls.append((d, t)))
    assert calls == [(1, 1)]


def test_preprocessing_can_be_switched_off(base):
    ex = extractor(preprocess=False)
    result = ex.extract(dfx.png(base), "image/png")
    assert isinstance(ex._engine.received[0], str)                           # the engine got a file path, as before
    assert result.metadata["preprocessing"] == {"enabled": False, "reason": "disabled by configuration"}


def test_uploaded_bytes_are_untouched(base):
    data = dfx.png(dfx.skewed(base, 3))
    fingerprint = hashlib.sha256(data).hexdigest()
    extractor().extract(data, "image/png")
    assert hashlib.sha256(data).hexdigest() == fingerprint


def test_original_and_processed_pages_can_be_kept_for_review(base, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ocr_debug_dir", str(tmp_path / "review"))
    data = dfx.pdf([base, dfx.skewed(base, 3)])
    extractor().extract(data, "application/pdf")
    (folder,) = (tmp_path / "review").iterdir()
    assert folder.name == hashlib.sha256(data).hexdigest()[:16]
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
    assert sorted(p.name for p in folder.iterdir()) == ["page-001-original.png", "page-002-original.png",
                                                        "page-002-processed.png"]       # page 1 was unchanged
    kept = pp.decode_image((folder / "page-002-original.png").read_bytes())
    assert kept.shape == pp.load_pages(data, "application/pdf")[1].shape


def test_nothing_is_written_unless_asked(base, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ocr_debug_dir", "")
    monkeypatch.chdir(tmp_path)
    extractor().extract(dfx.png(dfx.skewed(base, 3)), "image/png")
    assert list(tmp_path.iterdir()) == []


def test_the_orientation_model_is_optional(base):
    ex = extractor()
    ex._orientation, ex._orientation_note = None, "the orientation model could not be loaded (OSError)"
    result = ex.extract(dfx.png(dfx.turned(base, 90)), "image/png")
    record = result.metadata["preprocessing"]
    assert record["orientation_model"].startswith("the orientation model could not be loaded")
    assert record["operations"] == [] and record["pages"][0]["skipped"][0]["step"] == "orientation"
