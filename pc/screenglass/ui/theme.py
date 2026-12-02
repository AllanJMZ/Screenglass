from __future__ import annotations

import ctypes
from pathlib import Path
import sys
from typing import Any

# Paleta Obsidian Studio Dark (grafito mate + LEDs de hardware, sin degradados cliché)
BG_VOID = "#0B0C0F"
BG_SURFACE = "#13151B"
BG_ELEVATED = "#1A1D25"
BG_HOVER = "#232733"
BORDER_SUBTLE = "#252934"
BORDER_STRONG = "#343A49"

TEXT_PRIMARY = "#ECEFF4"
TEXT_SECONDARY = "#8B92A1"
TEXT_DIM = "#5E6573"

ACCENT_IVORY = "#ECEFF4"
LED_LIVE = "#22C55E"     # Verde LED en vivo
LED_USB = "#F59E0B"      # Ámbar LED USB listo
LED_WIFI = "#38BDF8"     # Azul hielo sutil para Wi-Fi
LED_REC = "#EF4444"      # Rojo LED grabando
LED_WARN = "#FBBF24"     # Advertencia


APP_DARK_QSS = f"""
QWidget {{
    background-color: {BG_VOID};
    color: {TEXT_PRIMARY};
    font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
    font-size: 12px;
}}

QMainWindow {{
    background-color: {BG_VOID};
}}

QDialog {{
    background-color: {BG_SURFACE};
}}

QLabel {{
    background-color: transparent;
    color: {TEXT_PRIMARY};
}}

QLineEdit, QSpinBox, QComboBox {{
    background-color: {BG_VOID};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: #343A49;
}}

QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border: 1px solid {BORDER_STRONG};
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QComboBox QAbstractItemView {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    selection-background-color: {BG_HOVER};
    outline: none;
}}

QCheckBox {{
    spacing: 8px;
    color: {TEXT_PRIMARY};
    background: transparent;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {BORDER_STRONG};
    background-color: {BG_VOID};
}}

QCheckBox::indicator:checked {{
    background-color: {LED_LIVE};
    border-color: {LED_LIVE};
}}

QPushButton {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {BG_HOVER};
    border-color: {BORDER_STRONG};
}}

QPushButton:pressed {{
    background-color: {BG_SURFACE};
}}

QPushButton[variant="primary"] {{
    background-color: {ACCENT_IVORY};
    color: {BG_VOID};
    border: none;
    font-weight: 600;
}}

QPushButton[variant="primary"]:hover {{
    background-color: #FFFFFF;
}}

QPushButton[variant="ghost"] {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {TEXT_SECONDARY};
}}

QPushButton[variant="ghost"]:hover {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
}}

QScrollArea {{
    border: none;
    background-color: transparent;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0;
}}

QScrollBar::handle:vertical {{
    background: {BORDER_STRONG};
    border-radius: 3px;
    min-height: 24px;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QStatusBar {{
    background-color: {BG_SURFACE};
    color: {TEXT_SECONDARY};
    border-top: 1px solid {BORDER_SUBTLE};
    font-size: 11px;
}}

QToolTip {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    padding: 4px 8px;
    border-radius: 5px;
}}
"""


def asset_path(filename: str) -> Path:
    """Resuelve rutas a assets empaquetados tanto en desarrollo como dentro de PyInstaller."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "screenglass" / "assets" / filename
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent.parent / "assets" / filename


def set_windows_app_id(app_id: str = "DragonGlass.App.1") -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def enable_windows_dark_titlebar(widget: Any) -> None:
    """Activa la barra de título oscura nativa de Windows 10/11 (DWMWA_USE_IMMERSIVE_DARK_MODE)."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        value = ctypes.c_int(1)
        dwmapi = ctypes.windll.dwmapi
        for attr in (20, 19):  # 20 = Win11/Win10 20H1+, 19 = older Win10
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
    except Exception:
        pass


def make_vector_icon(name: str, color: str = TEXT_PRIMARY, size: int = 16) -> Any:
    """Dibuja íconos vectoriales minimalistas 2x HiDPI con QPainter (sin emojis ni QtSvg)."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

    dpr = 2
    px_size = size * dpr
    pixmap = QPixmap(px_size, px_size)
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    pen = QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    s = float(size)
    c = s / 2.0

    if name == "camera":
        painter.drawRoundedRect(QRectF(2.0, 4.5, s - 4.0, s - 7.5), 2.0, 2.0)
        painter.drawLine(QPointF(5.2, 4.5), QPointF(6.5, 2.6))
        painter.drawLine(QPointF(6.5, 2.6), QPointF(s - 6.5, 2.6))
        painter.drawLine(QPointF(s - 6.5, 2.6), QPointF(s - 5.2, 4.5))
        painter.drawEllipse(QPointF(c, 8.7), 2.3, 2.3)

    elif name == "record":
        painter.drawEllipse(QPointF(c, c), 5.2, 5.2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(c, c), 2.6, 2.6)

    elif name == "stop":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(4.0, 4.0, s - 8.0, s - 8.0), 1.8, 1.8)

    elif name == "pin":
        painter.drawLine(QPointF(5.5, 3.2), QPointF(s - 5.5, 3.2))
        painter.drawLine(QPointF(6.4, 3.2), QPointF(5.2, 8.6))
        painter.drawLine(QPointF(s - 6.4, 3.2), QPointF(s - 5.2, 8.6))
        painter.drawLine(QPointF(4.2, 8.6), QPointF(s - 4.2, 8.6))
        painter.drawLine(QPointF(c, 8.6), QPointF(c, s - 2.4))

    elif name == "vol_down":
        path = QPainterPath()
        path.moveTo(3.0, 6.2)
        path.lineTo(5.6, 6.2)
        path.lineTo(9.0, 3.5)
        path.lineTo(9.0, s - 3.5)
        path.lineTo(5.6, s - 6.2)
        path.lineTo(3.0, s - 6.2)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawArc(QRectF(9.5, 5.6, 3.4, s - 11.2), -55 * 16, 110 * 16)

    elif name == "vol_up":
        path = QPainterPath()
        path.moveTo(2.4, 6.2)
        path.lineTo(4.8, 6.2)
        path.lineTo(8.0, 3.5)
        path.lineTo(8.0, s - 3.5)
        path.lineTo(4.8, s - 6.2)
        path.lineTo(2.4, s - 6.2)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawArc(QRectF(8.6, 5.6, 3.0, s - 11.2), -55 * 16, 110 * 16)
        painter.drawArc(QRectF(9.6, 3.8, 4.4, s - 7.6), -55 * 16, 110 * 16)

    elif name == "fit":
        # 4 esquinas de ajuste
        m, ln = 2.6, 3.4
        painter.drawLine(QPointF(m, m), QPointF(m + ln, m))
        painter.drawLine(QPointF(m, m), QPointF(m, m + ln))
        painter.drawLine(QPointF(s - m, m), QPointF(s - m - ln, m))
        painter.drawLine(QPointF(s - m, m), QPointF(s - m, m + ln))
        painter.drawLine(QPointF(m, s - m), QPointF(m + ln, s - m))
        painter.drawLine(QPointF(m, s - m), QPointF(m, s - m - ln))
        painter.drawLine(QPointF(s - m, s - m), QPointF(s - m - ln, s - m))
        painter.drawLine(QPointF(s - m, s - m), QPointF(s - m, s - m - ln))

    elif name == "power":
        painter.drawArc(QRectF(3.2, 3.6, s - 6.4, s - 6.4), 125 * 16, 290 * 16)
        painter.drawLine(QPointF(c, 2.2), QPointF(c, 7.6))

    elif name == "settings":
        # Sliders minimalistas
        for y, knob_x in ((4.2, 6.0), (8.0, 10.6), (11.8, 7.2)):
            painter.drawLine(QPointF(2.5, y), QPointF(s - 2.5, y))
            painter.setBrush(QColor(BG_SURFACE))
            painter.drawEllipse(QPointF(knob_x, y), 1.8, 1.8)
            painter.setBrush(Qt.BrushStyle.NoBrush)

    elif name == "refresh":
        painter.drawArc(QRectF(3.0, 3.0, s - 6.0, s - 6.0), 40 * 16, 295 * 16)
        painter.drawLine(QPointF(s - 3.6, 3.2), QPointF(s - 3.2, 6.2))
        painter.drawLine(QPointF(s - 3.2, 6.2), QPointF(s - 6.2, 5.8))

    elif name == "copy":
        painter.drawRoundedRect(QRectF(5.5, 5.0, s - 8.0, s - 7.5), 1.5, 1.5)
        painter.drawLine(QPointF(3.2, 10.5), QPointF(3.2, 3.2))
        painter.drawLine(QPointF(3.2, 3.2), QPointF(10.2, 3.2))

    elif name == "back":
        painter.drawLine(QPointF(10.2, 3.6), QPointF(5.6, c))
        painter.drawLine(QPointF(5.6, c), QPointF(10.2, s - 3.6))

    elif name == "home":
        painter.drawEllipse(QPointF(c, c), 4.4, 4.4)

    elif name == "recents":
        painter.drawRoundedRect(QRectF(3.8, 3.8, s - 7.6, s - 7.6), 1.8, 1.8)

    elif name == "usb":
        painter.drawLine(QPointF(c, 3.0), QPointF(c, s - 3.0))
        painter.drawLine(QPointF(c, 3.0), QPointF(c - 2.0, 5.2))
        painter.drawLine(QPointF(c, 3.0), QPointF(c + 2.0, 5.2))
        painter.drawLine(QPointF(c, 10.0), QPointF(4.4, 7.6))
        painter.drawLine(QPointF(c, 8.8), QPointF(s - 4.4, 6.6))
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(c, s - 3.0), 1.5, 1.5)

    elif name == "wifi":
        painter.drawArc(QRectF(2.2, 3.8, s - 4.4, s - 4.4), 45 * 16, 90 * 16)
        painter.drawArc(QRectF(4.6, 6.2, s - 9.2, s - 9.2), 45 * 16, 90 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(c, s - 3.6), 1.4, 1.4)

    painter.end()
    return QIcon(pixmap)

