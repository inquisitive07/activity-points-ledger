"""The extractor interface. An Extractor turns a document's bytes into raw participant rows; it knows nothing about
students, events or the database. Matching and validation (app/ocr/validation.py) and batch processing
(app/ocr/pipeline.py) work only with the types below, so the OCR engine can be replaced without touching them.
"""
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field

# progress(pages_done, pages_total): called after each page; pages_total is None when it is not known in advance.
# It may raise to stop the extraction (the pipeline does so when the batch has been marked FAILED meanwhile).
Progress = Callable[[int, "int | None"], None]


class ExtractionError(Exception):
    """The document could not be turned into participant rows. The message is shown to the Dean (OCR_BATCH
    .error_message), so it must explain the problem without internal details."""


@dataclass
class ExtractedRow:
    """One participant row exactly as read. Values are raw text: nothing here has been corrected or parsed."""
    page_number: int
    row_number: int | None
    usn: str | None
    name: str | None
    points: str | None
    confidence: float | None                  # lowest confidence of the text the USN/NAME/POINTS were read from, 0..1
    raw: dict = field(default_factory=dict)   # engine output for this row (text, cells, boxes)
    alt_id: str | None = None                 # a second student ID on the same row (USN and admission number), as read
    structure_issue: str | None = None        # set when the row did not have the expected USN / NAME / POINTS shape


@dataclass
class Extraction:
    pages_processed: int
    rows: list[ExtractedRow]
    title_text: str = ""                      # text above the table, where the event and club names are expected
    metadata: dict = field(default_factory=dict)   # engine/document-level details kept in OCR_BATCH.extracted_metadata


class Extractor(ABC):
    name = "extractor"

    @abstractmethod
    def extract(self, data: bytes, mime_type: str, progress: Progress | None = None) -> Extraction:
        """Read `data` (a PDF, JPEG or PNG). Raises ExtractionError when no participant table can be read.
        An exception raised by `progress` ends the extraction and is passed on unchanged."""
