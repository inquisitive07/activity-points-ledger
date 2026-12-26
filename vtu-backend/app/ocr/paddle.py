"""PaddleOCR text recognition + table reconstruction (app/ocr/table.py).

PaddleOCR is imported and its models are loaded on first use only, so the API and the test suite start without it
(requirements-ocr.txt is optional). If it is not installed, extraction fails with a clear message and the batch
becomes FAILED; it can be retried once the engine is available.

Each page is decoded (PDF pages rendered at the engine's own scale) and preprocessed (app/ocr/preprocess.py: 90-degree
rotation, small skew, contrast, noise, size) before recognition. The uploaded bytes are only read, never changed, and
the preprocessing record of every page is kept in the extraction metadata. Row boxes in raw_extraction refer to the
processed page: pages[].rotation_degrees / skew_degrees / scale in metadata["preprocessing"] map them back. With
preprocessing off (OCR_PREPROCESS=false) or OpenCV missing, PaddleOCR reads the file itself, as before.

Second read. Text read with low confidence, and text shaped like a student ID but not in a valid format, is cut out of a
sharper rendering of the page and recognised once more (recognition only, so it is cheap). merge_reads() decides:
the same text twice keeps the better confidence; a malformed ID may become a valid one; a name may be replaced by a
more confident reading; but when two readings disagree on digits (points, a valid ID) the first one and its low
confidence stay, so the Dean looks at it. Both readings are kept in raw_extraction. OCR_SECOND_READ=false turns it off.

One PaddleOCR object must not be called from several threads at once, and FastAPI runs background tasks in a thread
pool, so one lock lets a single document through at a time.

Pages are decoded and preprocessed one at a time and recognised a few at once (OCR_PAGE_WORKERS), each by its own
engine; a page's result does not depend on the others. Only as many page images as there are engines are in memory, and
only the recognised text, scores and boxes of a page are kept. Pages are finished in order, and after each one the
optional `progress(pages_done, pages_total)` callback runs; the pipeline uses it to show progress and to stop early when
the batch was marked FAILED meanwhile (an exception raised by the callback ends the extraction and is passed on
unchanged).
"""
import hashlib
import logging
import os
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

from app.config import settings
from app.ocr import preprocess as pp
from app.ocr.base import Extraction, ExtractionError, Extractor, Progress
from app.ocr.table import TextLine, rows_from_lines
from app.ocr.usn_policy import usn_format_ok
from app.student_ids import normalize_id

log = logging.getLogger("app.ocr")
SUFFIX = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}


ORIENTATION_MODEL = "PP-LCNet_x1_0_doc_ori"
RECOGNITION_MODEL = "en_PP-OCRv5_mobile_rec"
DOUBTFUL_BELOW = 0.90                             # the validation's LOW_CONFIDENCE
SECOND_READ_ZOOM = 2.0
MAX_SECOND_READS = 60                             # per page: a page doubtful everywhere is a bad scan, not a few bad cells
UNREADABLE = ("The OCR engine could not read this document (it may be damaged or not a scanned page).")


class PaddleExtractor(Extractor):
    name = "paddleocr"

    def __init__(self, preprocess: bool | None = None, config: pp.Config = pp.DEFAULT):
        self._engine = None
        self._orientation = None                  # classify(image) -> (angle, score), loaded on first use
        self._orientation_note = None             # why there is no orientation model, if there is none
        self._more_engines = []                   # engines 2..n, for reading several pages at once
        self.workers = settings.ocr_page_workers or max(1, min(4, cpus() // 2))
        self._reader = None                       # recognition model of the second read, loaded on first use
        self._lock = threading.Lock()
        self.preprocess = settings.ocr_preprocess if preprocess is None else preprocess
        self.config = config

    def _threads(self) -> int:
        return 1 if self.workers > 1 else min(4, cpus())

    def _engines(self, wanted: int) -> list:
        """The first `wanted` engines (at most self.workers), loading the ones not loaded yet."""
        while 1 + len(self._more_engines) < min(wanted, self.workers):
            self._more_engines.append(self._load())
        return [self._engine, *self._more_engines][:max(1, wanted)]

    def _load(self):
        try:
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise ExtractionError("The OCR engine (PaddleOCR) is not installed on the server.") from exc
        # Same configuration as scripts/ocr_smoke.py: mobile models, no orientation/unwarping stages, and no
        # oneDNN (PaddlePaddle 3.3's oneDNN CPU backend fails on these models).
        return PaddleOCR(text_detection_model_name="PP-OCRv5_mobile_det",
                         text_recognition_model_name=RECOGNITION_MODEL,
                         cpu_threads=self._threads(),
                         use_doc_orientation_classify=False, use_doc_unwarping=False,
                         use_textline_orientation=False, enable_mkldnn=False)

    def warm_up(self) -> None:
        """Load the models now. Failure is only logged: the first document then reports it properly."""
        try:
            with self._lock:
                self._engine = self._engine or self._load()
                self._engines(self.workers)
                if self.preprocess and pp.AVAILABLE and self._orientation is None and self._orientation_note is None:
                    self._orientation = self._load_orientation()
            log.info("OCR models loaded")
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not preload the OCR models: %s", exc)

    def _load_orientation(self):
        """PaddleOCR's document-orientation classifier (0/90/180/270). Optional: without it, pages are not turned."""
        try:
            from paddleocr import DocImgOrientationClassification
            model = DocImgOrientationClassification(model_name=ORIENTATION_MODEL, cpu_threads=min(4, cpus()))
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
            second = page.get("second_reads", {})
            for i, (text, score, box) in enumerate(zip(page["rec_texts"], page["rec_scores"], page["rec_boxes"])):
                lines.append(TextLine(number, str(text), float(score), tuple(float(v) for v in box), second.get(i)))
        extraction = rows_from_lines(lines, len(pages))
        extraction.metadata["engine"] = self.name
        extraction.metadata["preprocessing"] = report
        seconds = time.perf_counter() - started
        extraction.metadata["timing"] = {"seconds": round(seconds, 1),
                                         "seconds_per_page": round(seconds / max(len(pages), 1), 1)}
        return extraction

    def _recognise(self, source, engine=None) -> list[dict]:
        """One engine call. Only what the parser uses is kept (a result also holds page images)."""
        try:
            results = list((engine or self._engine).predict(source))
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
        pages, reports = [], []
        idle: Queue = Queue()
        for engine in self._engines(total):
            idle.put(engine)
        workers, waiting = idle.qsize(), deque()          # waiting: (number, preprocessing result, future), in page order

        def recognise(image):
            engine = idle.get()
            try:
                return self._recognise(image, engine)
            finally:
                idle.put(engine)

        def finish_page():
            number, result, future = waiting.popleft()
            found = future.result()
            page = found[0] if found else _texts({"rec_texts": [], "rec_scores": [], "rec_boxes": []})
            if settings.ocr_second_read:
                self._second_read(page, result, data, mime_type, number)
            pages.append(page)
            reports.append(result.report)
            if progress:
                progress(number, total)

        pool = ThreadPoolExecutor(workers, thread_name_prefix="ocr-page")
        try:
            prepared = self._read_pages(pool, originals, total, folder, waiting, workers, recognise, finish_page)
        finally:
            pool.shutdown(cancel_futures=True)            # also when a page failed or the batch was stopped
        if not pages:
            raise ExtractionError("The document has no pages.")
        return pages, {"enabled": True,
                       "orientation_model": ORIENTATION_MODEL if self._orientation else self._orientation_note,
                       "operations": sorted({op for r in reports for op in r["applied"]}),
                       "pages_changed": sum(bool(r["applied"]) for r in reports),
                       "seconds": round(prepared, 2), "pages": reports}

    def _read_pages(self, pool, originals, total, folder, waiting, workers, recognise, finish_page) -> float:
        """Prepare each page and hand it to the pool, never more than `workers` pages ahead. Returns the seconds spent
        preparing."""
        prepared = 0.0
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
            waiting.append((number, result, pool.submit(recognise, result.image)))
            del original, result
            if len(waiting) >= workers:
                finish_page()
        while waiting:
            finish_page()
        return prepared

    def _second_read(self, page: dict, result, data: bytes, mime_type: str, number: int) -> None:
        """Re-read the doubtful texts of one page in place. Optional: any failure leaves the first reading."""
        doubtful = [i for i, (t, s) in enumerate(zip(page["rec_texts"], page["rec_scores"])) if is_doubtful(t, s)]
        if not doubtful or len(doubtful) > MAX_SECOND_READS:
            return
        try:
            if self._reader is None:
                from paddleocr import TextRecognition
                self._reader = TextRecognition(model_name=RECOGNITION_MODEL, enable_mkldnn=False,
                                               cpu_threads=min(4, cpus()))
            image, zoom = result.image, 1.0
            if mime_type == "application/pdf" and not any(
                    op.startswith(("rotate", "deskew")) for op in result.report["applied"]):        # same layout, only sharper
                image = pp.render_page(data, number, result.image.shape[1] * SECOND_READ_ZOOM)
                zoom = image.shape[1] / result.image.shape[1]
            crops = [pp.crop(image, [v * zoom for v in page["rec_boxes"][i]]) for i in doubtful]
            again = [(str(r["rec_text"]), float(r["rec_score"])) for r in self._reader.predict(crops, batch_size=8)]
        except Exception:
            log.exception("The second read of page %s failed; keeping the first reading", number)
            return
        page["second_reads"] = {}
        for i, second in zip(doubtful, again):
            first = (page["rec_texts"][i], float(page["rec_scores"][i]))
            page["rec_texts"][i], page["rec_scores"][i] = merge_reads(first, second)
            page["second_reads"][i] = [{"text": t, "confidence": round(s, 4)} for t, s in (first, second)]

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


def cpus() -> int:
    """CPUs available to this process. Every model is given a thread count of at most this: PaddleOCR's own default is 10,
    and PaddlePaddle's Linux ARM build crashes (segmentation fault) when asked for more threads than there are CPUs."""
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1


def _id_like(text: str) -> bool:
    core = normalize_id(text) or ""
    return 8 <= len(core) <= 14 and core.isalnum() and core[:3].translate(_LOOKALIKE) in ("1RV", "RVC")


_LOOKALIKE = str.maketrans("IL7", "111")


def is_doubtful(text: str, score: float) -> bool:
    return bool(text.strip()) and (score < DOUBTFUL_BELOW or (_id_like(text) and not usn_format_ok(normalize_id(text))))


def merge_reads(first: tuple[str, float], second: tuple[str, float]) -> tuple[str, float]:
    """The reading to use. See "Second read" in the module docstring."""
    if normalize_id(first[0]) == normalize_id(second[0]):
        return first[0], max(first[1], second[1])
    if not second[0].strip() or second[1] <= first[1]:
        return first
    if _id_like(first[0]) and not usn_format_ok(normalize_id(first[0])):
        return second if usn_format_ok(normalize_id(second[0])) else first
    if any(c.isdigit() for c in first[0] + second[0]):
        return first
    return second


def _texts(page) -> dict:
    return {"rec_texts": list(page["rec_texts"]), "rec_scores": list(page["rec_scores"]),
            "rec_boxes": [list(box) for box in page["rec_boxes"]]}
