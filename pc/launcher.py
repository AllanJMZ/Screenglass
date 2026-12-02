"""Punto de entrada plano para empaquetar Screenglass PC con PyInstaller."""

from __future__ import annotations

import sys

from screenglass.__main__ import main

if __name__ == "__main__":
    sys.exit(main())

