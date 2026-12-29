from __future__ import annotations

import hashlib
import tempfile
import urllib.request
import zipfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OCR_URL = "https://download.maafw.xyz/MaaCommonAssets/OCR/ppocr_v6/ppocr_v6-small.zip"
# PP-OCRv6 small, 2026-06-12. Pin the recognizer and its dictionary together.
OCR_SHA256 = {
    "det.onnx": "66c0f34caaf432553710fd9973a7134d8cf924db7109310c3d2562dcc39b209d",
    "rec.onnx": "7dcf6298d77d2a6eb44c1ebeed990826ca895a9c68d955a3eace00763d052949",
    "keys.txt": "b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d",
    "README.md": "b4c28590fb7cd3695c9dab36b1375133689537d8f0fc5e38822cd0c12102b738",
}


def valid_model(folder: Path) -> bool:
    return all((folder / name).is_file() and hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest
               for name, digest in OCR_SHA256.items())


def ensure_ocr_model(project_root: Path = PROJECT_ROOT) -> Path:
    target = project_root / "assets" / "resource" / "model" / "ocr"
    if valid_model(target):
        print(f"OCR model is ready: {target}")
        return target

    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="maasvwb-ocr-", dir=target.parent) as temp_dir:
        archive = Path(temp_dir) / "ocr.zip"
        print(f"Downloading OCR model: {OCR_URL}")
        urllib.request.urlretrieve(OCR_URL, archive)
        with zipfile.ZipFile(archive) as package:
            for name, digest in OCR_SHA256.items():
                content = package.read(name)
                if hashlib.sha256(content).hexdigest() != digest:
                    raise RuntimeError(f"OCR model digest mismatch: {name}")
                (Path(temp_dir) / name).write_bytes(content)
        # Validate the entire set before replacing any previously installed file.
        for name in OCR_SHA256:
            (Path(temp_dir) / name).replace(target / name)
    print(f"OCR model is ready: {target}")
    return target


if __name__ == "__main__":
    ensure_ocr_model()
