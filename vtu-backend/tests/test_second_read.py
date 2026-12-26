"""The OCR second read (app/ocr/paddle.py): what counts as doubtful, and which reading is used. No model is loaded."""
import pytest

from app.ocr.paddle import is_doubtful, merge_reads


@pytest.mark.parametrize("text,score,doubtful", [
    ("1RV24CS001", 0.97, False), ("RVCE25BCS401", 0.97, False), ("Aarav Sharma", 0.95, False), ("10", 0.99, False),
    ("1RV24CSO01", 0.97, True), ("IRV24CS001", 0.97, True), ("RVCE25BCS4O1", 0.97, True), ("Aarav", 0.7, True),
    ("9876543210", 0.97, False), ("", 0.1, False)])
def test_what_is_read_again(text, score, doubtful):
    assert is_doubtful(text, score) is doubtful


@pytest.mark.parametrize("first,second,used", [
    (("1RV24CS001", 0.7), ("1RV24CS001", 0.96), ("1RV24CS001", 0.96)),      # confirmed by the same reading
    (("1RV24CSO01", 0.92), ("1RV24CS001", 0.97), ("1RV24CS001", 0.97)),     # malformed -> valid
    (("1RV24CSO01", 0.92), ("1RV24CSQ01", 0.97), ("1RV24CSO01", 0.92)),     # still malformed
    (("1RV24CS001", 0.7), ("1RV24CS007", 0.97), ("1RV24CS001", 0.7)),       # two valid IDs disagree: stays doubtful
    (("10", 0.6), ("16", 0.95), ("10", 0.6)),                                # points disagree: stays doubtful
    (("Aarav Sharna", 0.8), ("Aarav Sharma", 0.95), ("Aarav Sharma", 0.95)),
    (("Aarav Sharma", 0.8), ("Aarav Sharna", 0.7), ("Aarav Sharma", 0.8)),
    (("Aarav", 0.8), ("", 0.99), ("Aarav", 0.8))])
def test_which_reading_is_used(first, second, used):
    assert merge_reads(first, second) == used
