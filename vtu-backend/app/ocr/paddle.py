"""PaddleOCR text recognition + table reconstruction (app/ocr/table.py).

PaddleOCR is imported and its models are loaded on first use only, so the API and the test suite start without it
(requirements-ocr.txt is optional). If it is not installed, extraction fails with a clear message and the batch
becomes FAILED; it can be retried once the engine is available.

Each page is decoded (PDF pages rendered at the engine's own scale) and preprocessed (app/ocr/preprocess.py: 90-degree
rotation, small skew, contrast, noise, size) before recognition. The uploaded bytes are only read, never changed, and
the preprocessing record of every page is kept in the extraction metadata. Row boxes in raw_extraction refer to the
processed page: pages[].rotation_degrees / skew_degrees / scale in metadata["preprocessing"] map them back. With
preprocessing off (OCR_PREPROCESS=false) or OpenCV missing, PaddleOCR reads the file itself, as before.

PaddleOCR is not safe to call from several threads at once, and FastAPI runs background tasks in a thread pool, so
one lock serialises recognition.
"""
import hashlib
import logging
import os
import tempfile
import threading
import time
from pathlib import Path

from app.config import settings
from app.ocr import preprocess as pp
from app.ocr.base import Extraction, ExtractionError, Extractor
from app.ocr.table import TextLine, rows_from_lines

log = logging.getLogger("app.ocr")
SUFFIX = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}


ORIENTATION_MODEL = "PP-LCNet_x1_0_doc_ori"
UNREADABLE = ("The OCR engine could not read this document (it may be damaged or not a scanned page).")


class PaddleExtractor(Extractor):
    name = "paddleocr"

    def __init__(self, preprocess: bool | None = None, config: pp.Config = pp.DEFAULT):
        self._engine = None
        self._orientation = None                  # classify(image) -> (angle, score), loaded on first use
        self._orientation_note = None             # why there is no orientation model, if there is none
        self._lock = threading.Lock()
        self.preprocess = settings.ocr_preprocess if preprocess is None else preprocess
        self.config = config

    def _load(self):
        try:
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise ExtractionError("The OCR engine (PaddleOCR) is not installed on the server.") from exc
        # Same configuration as scripts/ocr_smoke.py: mobile models, no orientation/unwarping stages, and no
        # oneDNN (PaddlePaddle 3.3's oneDNN CPU backend fails on these models).
        return PaddleOCR(text_detection_model_name="PP-OCRv5_mobile_det",
                         text_recognition_model_name="en_PP-OCRv5_mobile_rec",
                         use_doc_orientation_classify=False, use_doc_unwarping=False,
                         use_textline_orientation=False, enable_mkldnn=False)

    def _load_orientation(self):
        """PaddleOCR's document-orientation classifier (0/90/180/270). Optional: without it, pages are not turned."""
        try:
            from paddleocr import DocImgOrientationClassification
            model = DocImgOrientationClassification(model_name=ORIENTATION_MODEL)
        except Exception as exc:
            log.warning("Page orientation model unavailable: %s", exc)
            self._orientation_note = f"the orientation model could not be loaded ({type(exc).__name__})"
            return None

        def classify(image):
            result = next(iter(model.predict(image)))
            return int(result["label_names"][0]), float(result["scores"][0])
        return classify

    def extract(self, data: bytes, mime_type: str) -> Extraction:
        suffix = SUFFIX.get(mime_type)
        if suffix is None:
            raise ExtractionError(f"OCR cannot read files of type {mime_type}.")
        with self._lock:
            if self._engine is None:
                self._engine = self._load()
            if self.preprocess and pp.AVAILABLE:
                pages, report = self._predict_preprocessed(data, mime_type)
            else:
                pages = self._predict_file(data, suffix)
                report = {"enabled": False, "reason": "disabled by configuration" if not self.preprocess
                          else "OpenCV is not installed"}
        lines = []
        for number, page in enumerate(pages, 1):
            for text, score, box in zip(page["rec_texts"], page["rec_scores"], page["rec_boxes"]):
                lines.append(TextLine(number, str(text), float(score), tuple(float(v) for v in box)))
        extraction = rows_from_lines(lines, len(pages))
        extraction.metadata["engine"] = self.name
        extraction.metadata["preprocessing"] = report
        return extraction

    def _predict_file(self, data: bytes, suffix: str) -> list:
        # PaddleOCR reads from a path. The temporary file is private (mode 0600) and removed afterwards.
        with tempfile.TemporaryDirectory(prefix="vtu-ocr-") as tmp:
            path = Path(tmp) / f"document{suffix}"
            path.write_bytes(data)
            try:
                return list(self._engine.predict(str(path)))
            except Exception as exc:
                log.exception("PaddleOCR failed")
                raise ExtractionError(UNREADABLE) from exc

    def _predict_preprocessed(self, data: bytes, mime_type: str) -> tuple[list, dict]:
        started = time.perf_counter()
        try:
            originals = pp.load_pages(data, mime_type, self.config)
        except Exception as exc:
            log.exception("Could not decode the document for OCR")
            raise ExtractionError(UNREADABLE) from exc
        if not originals:
            raise ExtractionError("The document has no pages.")
        if self._orientation is None and self._orientation_note is None:
            self._orientation = self._load_orientation()
        results = [pp.preprocess_page(img, n, self._orientation, self.config, orientation_note=self._orientation_note)
                   for n, img in enumerate(originals, 1)]
        self._keep_for_review(data, results)
        prepared = time.perf_counter() - started
        try:
            pages = list(self._engine.predict([r.image for r in results]))
        except Exception as exc:
            log.exception("PaddleOCR failed")
            raise ExtractionError(UNREADABLE) from exc
        return pages, {"enabled": True,
                       "orientation_model": ORIENTATION_MODEL if self._orientation else self._orientation_note,
                       "operations": sorted({op for r in results for op in r.report["applied"]}),
                       "pages_changed": sum(bool(r.report["applied"]) for r in results),
                       "seconds": round(prepared, 2), "pages": [r.report for r in results]}

    def _keep_for_review(self, data: bytes, results: list) -> None:
        """OCR_DEBUG_DIR: write each page as decoded and as processed. Off by default; never affects extraction."""
        if not settings.ocr_debug_dir:
            return
        try:
            import cv2
            folder = Path(settings.ocr_debug_dir) / hashlib.sha256(data).hexdigest()[:16]
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(folder, 0o700)
            for number, r in enumerate(results, 1):
                cv2.imwrite(str(folder / f"page-{number:03d}-original.png"), r.original)
                if r.image is not r.original:
                    cv2.imwrite(str(folder / f"page-{number:03d}-processed.png"), r.image)
        except Exception:
            log.exception("Could not write the OCR debug images")
