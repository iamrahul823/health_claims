"""The page reader's settings, with a pretend PaddleOCR that answers with the options it was given."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starr.reader import Reader

PRETEND = '''
import json
class PaddleOCR:
    def __init__(self, **options): self.options = options
    def predict(self, image): return [{"rec_texts": [json.dumps(self.options)], "rec_scores": [1.0], "rec_polys": [[[0, 0], [1, 0], [1, 1], [0, 1]]]}]
'''


class Settings(unittest.TestCase):
    def options(self, **settings) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "paddleocr.py").write_text(PRETEND, encoding="utf-8")
            clean = {k: v for k, v in os.environ.items() if not k.startswith("STARR_")}
            with patch.dict(os.environ, clean | settings | {"PYTHONPATH": folder}, clear=True):
                reader = Reader()
                try:
                    return json.loads(reader.read("page.png")[0]["text"])
                finally:
                    reader.stop()

    def test_without_the_setting_the_models_are_not_changed(self):
        self.assertFalse([k for k in self.options() if k.startswith("text_")])

    def test_fast_changes_who_finds_the_lines_but_not_who_reads_the_words(self):
        o = self.options(STARR_OCR_FAST="1", STARR_OCR_THREADS="4")
        self.assertEqual((o["text_detection_model_name"], o["text_recognition_model_name"]), ("PP-OCRv6_small_det", "PP-OCRv6_medium_rec"))
        self.assertEqual((o["text_det_limit_side_len"], o["text_det_limit_type"], o["cpu_threads"]), (1280, "max", 4))


if __name__ == "__main__":
    unittest.main()
