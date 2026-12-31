#!/usr/bin/env python3
"""Download the pinned AI models and check them against known hashes.

python scripts/fetch_models.py FOLDER
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

# The first three are published under Apache-2.0, those for number plates under MIT. See docs/AI_ENGINE.md for what they were trained on.
MODELS = {
    "yolox_s.onnx": (
        "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx",
        "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
    ),
    "yolox_tiny.onnx": (
        "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx",
        "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7",
    ),
    "youtureid.onnx": (
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
        "person_reid_youtureid/person_reid_youtu_2021nov.onnx",
        "0579683334d4b9440221606dcb461656dd0dc64143b18f48faedaced9b4f580d",
    ),
    "plate_finder.onnx": (
        "https://github.com/ankandrew/open-image-models/releases/download/assets/"
        "yolo-v9-t-384-license-plates-end2end.onnx",
        "888397b96d761c89db40bc9c305838e8652660f5e282c2cadebbe8d2951a77a8",
    ),
    "plate_reader.onnx": (
        "https://github.com/ankandrew/cnn-ocr-lp/releases/download/arg-plates/cct_xs_v2_global.onnx",
        "8031afb5fdc6b4d80462c9d542f1284ebd2cfddf5dbacd62609848d7e2855f44",
    ),
}


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in MODELS.items():
        target = folder / name
        if target.exists() and digest(target) == expected:
            continue
        partial = target.with_suffix(".part")
        print(f"Downloading {name}", flush=True)
        with urllib.request.urlopen(url, timeout=60) as source, partial.open("wb") as out:  # noqa: S310
            while chunk := source.read(1 << 20):
                out.write(chunk)
        if digest(partial) != expected:
            partial.unlink()
            sys.exit(f"{name} does not match the expected hash; it was not installed")
        partial.rename(target)
    print(f"Models are ready in {folder}")


if __name__ == "__main__":
    main()
