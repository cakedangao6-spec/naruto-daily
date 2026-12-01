"""通过现有本地 PaddleOCR 识别装备进阶小图。由清体力脚本按需启动。"""
from base64 import b64decode
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys

import cv2
import numpy as np


def main():
    model_dir = Path(sys.argv[1])
    masks = json.load(sys.stdin)
    images = []
    for encoded in masks:
        mask = cv2.imdecode(np.frombuffer(b64decode(encoded), np.uint8), cv2.IMREAD_GRAYSCALE)
        x, y, w, h = cv2.boundingRect(mask)
        mask = mask[y:y+h, x:x+w]
        padded = cv2.copyMakeBorder(mask, 7, 7, 7, 7, cv2.BORDER_CONSTANT, value=0)
        images.extend(cv2.cvtColor(image, cv2.COLOR_GRAY2BGR) for image in (255-padded, padded))
    os.environ['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK'] = 'True'
    os.environ['PADDLE_PDX_CACHE_HOME'] = str(model_dir.parent.parent)
    with redirect_stdout(sys.stderr):
        from paddleocr import TextRecognition
        reader = TextRecognition(model_name=model_dir.name, model_dir=str(model_dir),
                                 device='cpu', enable_mkldnn=False, cpu_threads=2)
        results = [(r['rec_text'], float(r['rec_score'])) for r in reader.predict(images, batch_size=8)]
    print(json.dumps(results))


if __name__ == '__main__':
    main()
