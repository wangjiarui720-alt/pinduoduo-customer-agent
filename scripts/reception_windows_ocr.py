"""Private local-image OCR worker. No browser, network, credentials or sending."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys


async def recognize(path, language):
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapDecoder, BitmapPixelFormat, BitmapAlphaMode
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage import StorageFile, FileAccessMode

    configured = Language(language)
    if not OcrEngine.is_language_supported(configured):
        return {"schema_version": 1, "status": "UNAVAILABLE", "reason": "OCR_LANGUAGE_UNAVAILABLE"}
    engine = OcrEngine.try_create_from_language(configured)
    if engine is None:
        return {"schema_version": 1, "status": "UNAVAILABLE", "reason": "OCR_ENGINE_UNAVAILABLE"}
    file = await StorageFile.get_file_from_path_async(str(path))
    stream = await file.open_async(FileAccessMode.READ)
    bitmap = None
    try:
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_converted_async(BitmapPixelFormat.BGRA8, BitmapAlphaMode.IGNORE)
        if bitmap.pixel_width > OcrEngine.max_image_dimension or bitmap.pixel_height > OcrEngine.max_image_dimension:
            raise ValueError("dimensions")
        found = await engine.recognize_async(bitmap)
        text = "\n".join(line.text for line in found.lines)
        if len(text) > 12000:
            raise ValueError("text_limit")
        return {"schema_version": 1, "status": "RECOGNIZED", "reason": "OCR_RECOGNIZED",
                "text": text, "language": engine.recognizer_language.language_tag,
                "width": bitmap.pixel_width, "height": bitmap.pixel_height}
    finally:
        if bitmap is not None:
            bitmap.close()
        stream.close()


def main():
    try:
        if len(sys.argv) != 3:
            raise ValueError("arguments")
        path = Path(sys.argv[1])
        if not path.is_absolute() or str(path).startswith("\\\\") or not path.is_file():
            raise ValueError("file")
        result = asyncio.run(recognize(path, sys.argv[2]))
    except ImportError:
        result = {"schema_version": 1, "status": "UNAVAILABLE", "reason": "OCR_DEPENDENCY_UNAVAILABLE"}
    except Exception:
        # Exception text can contain paths or image contents; never forward it.
        result = {"schema_version": 1, "status": "ERROR", "reason": "OCR_ENGINE_FAILED"}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
