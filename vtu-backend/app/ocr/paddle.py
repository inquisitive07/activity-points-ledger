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

Pages are decoded, preprocessed and recognised one at a time (the same results as one call with every page, which was
checked on the real signed list), and only the recognised text, scores and boxes of a page are kept, so a long list
never holds all its page images in memory. After each page the optional `progress(pages_done, pages_total)` callback
runs; the pipeline uses it to show progress and to stop early when the batch was marked FAILED meanwhile (an exception
raised by the callback ends the extraction and is passed on unchanged).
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
from app.ocr.base import Extraction, ExtractionError, Extractor, Progress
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

    def extract(self, data: bytes, mime_type: str, progress: Progress | None = None) -> Extraction:
        suffix = SUFFIX.get(mime_type)
        if suffix is None:
            raise ExtractionError(f"OCR cannot read files of type {mime_type}.")
        started = time.perf_counter()
        with self._lock:
            if self._engine is None:
                self._engine = self._load()
            if self.preprocess and pp.AVAILABLE:
                pages, report = self._predict_preprocessed(data, mime_type, progress)
            else:
                pages = self._predict_file(data, suffix, mime_type, progress)
                report = {"enabled": False, "reason": "disabled by configuration" if not self.preprocess
                          else "OpenCV is not installed"}
        lines = []
        for number, page in enumerate(pages, 1):
            for text, score, box in zip(page["rec_texts"], page["rec_scores"], page["rec_boxes"]):
                lines.append(TextLine(number, str(text), float(score), tuple(float(v) for v in box)))
        extraction = rows_from_lines(lines, len(pages))
        extraction.metadata["engine"] = self.name
        extraction.metadata["preprocessing"] = report
        seconds = time.perf_counter() - started
        extraction.metadata["timing"] = {"seconds": round(seconds, 1),
                                         "seconds_per_page": round(seconds / max(len(pages), 1), 1)}
        return extraction

    def _recognise(self, source) -> list[dict]:
        """One engine call. Only what the parser uses is kept (a result also holds page images)."""
        try:
            results = list(self._engine.predict(source))
        except Exception as exc:
            log.exception("PaddleOCR failed")
            raise ExtractionError(UNREADABLE) from exc
        return [_texts(page) for page in results]

    def _predict_file(self, data: bytes, suffix: str, mime_type: str, progress: Progress | None) -> list:
        # PaddleOCR reads from a path. The temporary file is private (mode 0600) and removed afterwards.
        with tempfile.TemporaryDirectory(prefix="vtu-ocr-") as tmp:
            path = Path(tmp) / f"document{suffix}"
            path.write_bytes(data)
            if not hasattr(self._engine, "predict_iter"):
                pages = self._recognise(str(path))
                if progress:
                    progress(len(pages), len(pages))
                return pages
            try:
                total = pp.page_count(data, mime_type)
            except Exception:
                total = None
            pages, results = [], self._engine.predict_iter(str(path))
            while True:
                try:
                    page = next(results)
                except StopIteration:
                    break
                except Exception as exc:
                    log.exception("PaddleOCR failed")
                    raise ExtractionError(UNREADABLE) from exc
                pages.append(_texts(page))
                if progress:
                    progress(len(pages), total)
            return pages

    def _predict_preprocessed(self, data: bytes, mime_type: str, progress: Progress | None) -> tuple[list, dict]:
        try:
            total = pp.page_count(data, mime_type)
            originals = pp.iter_pages(data, mime_type, self.config)
        except Exception as exc:
            log.exception("Could not decode the document for OCR")
            raise ExtractionError(UNREADABLE) from exc
        if self._orientation is None and self._orientation_note is None:
            self._orientation = self._load_orientation()
        folder = self._review_folder(data)
        pages, reports, prepared = [], [], 0.0
        for number in range(1, total + 1):
            started = time.perf_counter()
            try:
                original = next(originals)
            except Exception as exc:          # a damaged page (or a document that is not what its type says)
                log.exception("Could not decode page %s for OCR", number)
                raise ExtractionError(UNREADABLE) from exc
            result = pp.preprocess_page(original, number, self._orientation, self.config,
                                        orientation_note=self._orientation_note)
            self._keep_for_review(folder, number, result)
            prepared += time.perf_counter() - started
            found = self._recognise(result.image)
            pages.append(found[0] if found else _texts({"rec_texts": [], "rec_scores": [], "rec_boxes": []}))
            reports.append(result.report)
            del original, result              # the page images are not needed any more
            if progress:
                progress(number, total)
        if not pages:
            raise ExtractionError("The document has no pages.")
        return pages, {"enabled": True,
                       "orientation_model": ORIENTATION_MODEL if self._orientation else self._orientation_note,
                       "operations": sorted({op for r in reports for op in r["applied"]}),
                       "pages_changed": sum(bool(r["applied"]) for r in reports),
                       "seconds": round(prepared, 2), "pages": reports}

    def _review_folder(self, data: bytes) -> Path | None:
        """OCR_DEBUG_DIR: where each page is written as decoded and as processed. Off by default."""
        if not settings.ocr_debug_dir:
            return None
        try:
            folder = Path(settings.ocr_debug_dir) / hashlib.sha256(data).hexdigest()[:16]
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(folder, 0o700)
            return folder
        except Exception:
            log.exception("Could not create the OCR debug folder")
            return None

    def _keep_for_review(self, folder: Path | None, number: int, result) -> None:
        """Write one page as decoded and, if it changed, as processed. Never affects extraction."""
        if folder is None:
            return
        try:
            import cv2
            cv2.imwrite(str(folder / f"page-{number:03d}-original.png"), result.original)
            if result.image is not result.original:
                cv2.imwrite(str(folder / f"page-{number:03d}-processed.png"), result.image)
        except Exception:
            log.exception("Could not write the OCR debug images")


def _texts(page) -> dict:
    return {"rec_texts": list(page["rec_texts"]), "rec_scores": list(page["rec_scores"]),
            "rec_boxes": [list(box) for box in page["rec_boxes"]]}
