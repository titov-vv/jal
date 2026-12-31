"""Reads the text of receipt images with RapidOCR. Runs as a process of its own, see receipt_ocr.py: it loads hundreds of
megabytes and keeps the processor busy for seconds. Nothing of jal is imported here.

A line of standard input asks for one receipt, {"file": <container>, "pages": [[<page>, <image in it>], ...]}, a line of
standard output answers, {"file", "engine", "fragments"} or {"file", "error"}."""
import json
import os
import sys
import zipfile
from importlib.metadata import version

MAX_SIDE = 2000     # pixels of the longer side that a page is read at
THREADS = 2


# A line of text as the phone's recognizer gives it. Boxes of its words are shares of the line's box, since the engine
# tells none; confidence is the line's.
def fragment(page: int, corners: list, text: str, confidence: float) -> dict:
    left, top = min(x for x, _ in corners), min(y for _, y in corners)
    width, height = max(x for x, _ in corners) - left, max(y for _, y in corners) - top
    words, position = [], 0
    for word in text.split(' '):
        if word:
            words.append({"text": word, "confidence": round(confidence, 3),
                          "bbox": [round(left + width * position / len(text)), round(top),
                                   round(width * len(word) / len(text)), round(height)]})
        position += len(word) + 1
    return {"page": page, "text": text, "corners": [round(x) for point in corners for x in point],
            "bbox": [round(left), round(top), round(width), round(height)], "words": words}


def read_page(engine, page: int, data: bytes) -> list:
    import cv2
    import numpy as np
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"page {page} is not an image")
    scale = min(1.0, MAX_SIDE / max(image.shape))
    if scale < 1.0:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    result = engine(image)
    if not result.txts:
        return []
    return [fragment(page, (box / scale).tolist(), text.strip(), float(score))
            for box, text, score in zip(result.boxes, result.txts, result.scores) if text.strip()]


def main():
    answers = os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='utf-8')
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())     # what the engine prints is no answer
    if hasattr(os, 'nice'):
        os.nice(10)
    from rapidocr import RapidOCR
    engine = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": THREADS,
                              "EngineConfig.onnxruntime.inter_op_num_threads": 1, "Global.log_level": "critical"})
    for line in sys.stdin:
        request = json.loads(line)
        try:
            fragments = []
            with zipfile.ZipFile(request["file"]) as container:
                for page, name in request["pages"]:
                    fragments += read_page(engine, page, container.read(name))
            answer = {"file": request["file"], "engine": f"rapidocr/{version('rapidocr')}", "fragments": fragments}
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            answer = {"file": request["file"], "error": f"{type(e).__name__}: {e}"}
        answers.write(json.dumps(answer, ensure_ascii=False) + "\n")
        answers.flush()


if __name__ == '__main__':
    main()
