from __future__ import annotations

import io
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image


def copy_image_to_clipboard(image: "Image.Image") -> None:
    """Copia una imagen PIL directamente al portapapeles de Windows como CF_DIB."""
    if sys.platform != "win32":
        raise NotImplementedError("La copia de imágenes al portapapeles solo está implementada para Windows.")

    import win32clipboard  # type: ignore[import-untyped]

    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "BMP")
    # El formato CF_DIB omite los primeros 14 bytes del encabezado BITMAPFILEHEADER
    dib_bytes = buffer.getvalue()[14:]

    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib_bytes)
    finally:
        win32clipboard.CloseClipboard()

