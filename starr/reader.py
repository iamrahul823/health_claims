"""Read the text on page images with PaddleOCR. The model runs in its own process.

If the model crashes or hangs, only that process stops. It is started again and the claim continues.
STARR_READER_PYTHON can point to another Python that has PaddleOCR installed.
"""
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

try:
    from starr.local_model import CARD
except ImportError:  # the other process needs only serve()
    CARD = None


class ReaderError(Exception):
    pass


class Reader:
    def __init__(self, command=None, page_seconds=180, start_seconds=300):
        self.command = command or [os.environ.get("STARR_READER_PYTHON") or sys.executable, "-P", str(Path(__file__).resolve()), "serve"]
        self.page_seconds, self.start_seconds = page_seconds, start_seconds
        self.process, self.answers, self.lock = None, None, threading.Lock()

    def start(self):
        # -P: our own files must not hide a package with the same name in that Python.
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.answers = queue.Queue()

        def listen(stream, answers):
            for line in stream:
                answers.put(line)
            answers.put(None)  # the process has stopped
        threading.Thread(target=listen, args=(self.process.stdout, self.answers), daemon=True).start()
        self.answer(self.start_seconds)  # "ready"

    def answer(self, seconds) -> dict:
        try:
            line = self.answers.get(timeout=seconds)
        except queue.Empty:
            line = None
        if line is None:
            self.stop()
            raise ReaderError("The page reader stopped or was too slow")
        return json.loads(line)

    def stop(self):
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process = None

    def read(self, image: str) -> list[dict]:
        """Return [{text, score, box}] for one image. Tries a second time with a new process."""
        with self.lock, CARD.use(self):
            for attempt in (1, 2):
                try:
                    if self.process is None or self.process.poll() is not None:
                        self.start()
                    self.process.stdin.write(json.dumps(str(image)) + "\n")
                    self.process.stdin.flush()
                    answer = self.answer(self.page_seconds)
                    if "error" in answer:
                        raise ReaderError(answer["error"])
                    return answer["words"]
                except (ReaderError, OSError) as error:
                    if attempt == 2:
                        raise ReaderError(str(error)) from error


def serve():
    """The other process: one image path per line comes in, one JSON answer per line goes out."""
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)  # messages printed by the model must not mix with the answers
    from paddleocr import PaddleOCR
    options = {"device": os.environ["STARR_OCR_DEVICE"]} if os.environ.get("STARR_OCR_DEVICE") else {}
    if os.environ.get("STARR_OCR_THREADS"):
        options["cpu_threads"] = int(os.environ["STARR_OCR_THREADS"])
    if os.environ.get("STARR_OCR_FAST") == "1":  # for a server without a graphics card
        # A smaller model finds the lines on a smaller copy of the page. The same model as before reads the words, at full size.
        options |= {"text_detection_model_name": "PP-OCRv6_small_det", "text_recognition_model_name": "PP-OCRv6_medium_rec",
                    "text_det_limit_side_len": 1280, "text_det_limit_type": "max"}
    model = PaddleOCR(lang="en", use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False,
                      enable_mkldnn=os.environ.get("STARR_OCR_MKLDNN", "0") == "1", **options)

    def send(answer):
        out.write(json.dumps(answer) + "\n")
        out.flush()
    send({"ready": True})
    for line in sys.stdin:
        try:
            r = model.predict(json.loads(line))[0]
            send({"words": [{"text": t, "score": float(s), "box": [[float(x), float(y)] for x, y in b]}
                            for t, s, b in zip(r["rec_texts"], r["rec_scores"], r["rec_polys"])]})
        except Exception as error:
            send({"error": f"{type(error).__name__}: {error}"})


if __name__ == "__main__":
    serve()
