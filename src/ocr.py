"""OCR del sistema (Windows.Media.Ocr, sin instalar nada aparte de `pip install winrt-*`)."""
import asyncio

import cv2
import numpy as np

from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

_engine = OcrEngine.try_create_from_user_profile_languages()


async def _run(img_bgra: np.ndarray):
    h, w = img_bgra.shape[:2]
    wr = DataWriter()
    wr.write_bytes(img_bgra.tobytes())
    sb = SoftwareBitmap.create_copy_from_buffer(wr.detach_buffer(), BitmapPixelFormat.BGRA8, w, h)
    return await _engine.recognize_async(sb)


def read_lines(img_bgr: np.ndarray, scale: float = 1.5) -> list[dict]:
    """Líneas de texto con su caja [{text, x, y, w, h}] en coordenadas de la imagen original."""
    if scale != 1:
        img_bgr = cv2.resize(img_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    bgra = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2BGRA)
    res = asyncio.run(_run(bgra))
    out = []
    for ln in res.lines:
        ws = list(ln.words)
        x0 = min(w.bounding_rect.x for w in ws); y0 = min(w.bounding_rect.y for w in ws)
        x1 = max(w.bounding_rect.x + w.bounding_rect.width for w in ws)
        y1 = max(w.bounding_rect.y + w.bounding_rect.height for w in ws)
        out.append({"text": ln.text, "x": x0 / scale, "y": y0 / scale, "w": (x1 - x0) / scale, "h": (y1 - y0) / scale})
    return out
