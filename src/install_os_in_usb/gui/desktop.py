"""Desktop presentation. Only QtCore, QtGui and QtWidgets are needed at runtime."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QTransform,
)
from PySide6.QtWidgets import QLabel, QWidget


def dark_palette(palette: QPalette) -> bool:
    midpoint = 128
    return palette.color(QPalette.ColorRole.Window).lightness() < midpoint


def label(text: str = "", role: str = "", *, wrap: bool = True) -> QLabel:
    """Treat filenames and device descriptions as plain text, including angle brackets."""
    result = QLabel()
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setObjectName(role)
    result.setWordWrap(wrap)
    result.setText(text)
    return result


def theme(dark: bool) -> str:
    """Keep styling scoped to the program. Native file dialogs retain their own theme."""
    if dark:
        canvas, paper, ink, muted = "#0e1726", "#192639", "#eff5ff", "#b3c5db"
        edge, accent, tint, soft = "#364963", "#a9caff", "#223f67", "#203149"
        amber, warm, green, mint = "#ffda98", "#442f1c", "#8ce4c7", "#163d35"
    else:
        canvas, paper, ink, muted = "#f1f5fa", "#ffffff", "#152741", "#50647e"
        edge, accent, tint, soft = "#d5dfeb", "#124fb8", "#e7f0ff", "#f4f7fc"
        amber, warm, green, mint = "#824300", "#fff3de", "#086345", "#e1f6ed"
    return f"""
    QWidget#canvas, QScrollArea#workspace {{ background: {canvas}; border: 0; }}
    QFrame#card, QDialog#confirmation {{ background: {paper}; border: 1px solid {edge};
        border-radius: 15px; }}
    QFrame#result {{ background: {soft}; border: 1px solid {edge}; border-radius: 9px; }}
    QFrame#header {{ background: {paper}; border-bottom: 1px solid {edge}; }}
    QLabel, QCheckBox, QGroupBox, QPushButton, QLineEdit, QComboBox, QSpinBox,
    QPlainTextEdit, QAbstractItemView {{ color: {ink}; }}
    QLabel#heading {{ font-weight: 700; font-size: 19pt; }}
    QLabel#brand, QLabel#model {{ font-size: 13pt; font-weight: 700; }}
    QLabel#title {{ font-size: 11pt; font-weight: 650; }}
    QLabel#muted, QLabel#detail {{ color: {muted}; }}
    QLabel#number, QLabel#tag {{ color: {accent}; background: {tint};
        border-radius: 7px; padding: 4px 8px; font-weight: 650; }}
    QLabel#notice {{ color: {amber}; background: {warm}; border-radius: 8px; padding: 9px; }}
    QLabel#selected {{ color: {green}; background: {mint}; border-radius: 7px;
        padding: 4px 9px; font-weight: 600; }}
    QLabel#beta {{ color: {amber}; }}
    QFrame#rule {{ background: {edge}; border: 0; }}
    QPushButton, QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {{
        background: {paper}; border: 1px solid {edge}; border-radius: 8px;
        padding: 7px 10px; selection-background-color: #185bcf; selection-color: white;
    }}
    QPushButton {{ font-weight: 600; padding: 8px 14px; }}
    QPushButton#nav {{ color: {muted}; border-color: transparent; background: transparent; }}
    QPushButton#nav:checked {{ color: {accent}; background: {tint}; }}
    QPushButton:hover, QPushButton#nav:hover {{ background: {soft}; border-color: {accent}; }}
    QPushButton#primary {{ background: #185bcf; border-color: #185bcf; color: white;
        min-height: 26px; font-weight: 700; }}
    QPushButton#primary:hover {{ background: #104aa6; }}
    QPushButton#erase {{ background: #b42935; border-color: #b42935; color: white;
        min-height: 26px; font-weight: 700; }}
    QPushButton#erase:hover {{ background: #91212b; }}
    QPushButton:disabled, QPushButton#primary:disabled, QPushButton#erase:disabled,
    QLineEdit:disabled, QComboBox:disabled {{ background: {soft}; color: {muted};
        border-color: {edge}; }}
    QComboBox QAbstractItemView {{ background: {paper}; color: {ink};
        selection-background-color: #185bcf; selection-color: white; }}
    QComboBox:editable QLineEdit {{ border: 0; padding: 0; }}
    QGroupBox {{ border: 0; margin-top: 21px; font-weight: 600; }}
    QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left;
        color: {accent}; }}
    QProgressBar {{ border: 0; background: {edge}; border-radius: 4px; }}
    QProgressBar::chunk {{ background: #3879e7; border-radius: 4px; }}
    QPushButton:focus, QPushButton#nav:focus, QComboBox:focus, QSpinBox:focus,
    QLineEdit:focus, QPlainTextEdit:focus, QGroupBox:focus, QCheckBox:focus {{
        border: 2px solid {accent}; }}
    QPushButton#primary:focus, QPushButton#erase:focus {{ border: 2px solid {ink}; }}
    """


class DriveArt(QWidget):
    """A resolution-independent illustration drawn with the bundled Qt libraries."""

    def __init__(self) -> None:
        super().__init__()
        self.dark = False
        self.setFixedHeight(124)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            field = QLinearGradient(0, 0, self.width(), self.height())
            field.setColorAt(0, QColor("#20395c" if self.dark else "#dceaff"))
            field.setColorAt(1, QColor("#305378" if self.dark else "#eff6ff"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(field)
            painter.drawRoundedRect(self.rect(), 11, 11)
            painter.setPen(QPen(QColor(102, 144, 200, 66), 1.5))
            for y in range(10, self.height(), 13):
                for x in range(10, self.width(), 13):
                    painter.drawPoint(x, y)
            painter.setTransform(
                QTransform.fromTranslate(self.width() / 2, self.height() / 2), True
            )
            scale = min(1.0, self.width() / 235)
            painter.scale(scale, scale)
            painter.setPen(Qt.PenStyle.NoPen)
            for radius in range(12):
                painter.setBrush(QColor(10, 40, 92, 7))
                painter.drawEllipse(QPointF(0, 35), 67 + radius * 2, 6 + radius)
            painter.setTransform(QTransform(0.94, -0.32, 0.56, 0.67, -97, -6), True)
            painter.setBrush(QColor("#102c58"))
            painter.drawRoundedRect(QRectF(-7, 13, 160, 82), 12, 12)
            metal = QLinearGradient(0, 0, 160, 82)
            metal.setColorAt(0, QColor("#5689d6"))
            metal.setColorAt(0.5, QColor("#2255a0"))
            metal.setColorAt(1, QColor("#0e2e69"))
            painter.setBrush(metal)
            painter.setPen(QPen(QColor("#81ade8"), 1.3))
            painter.drawRoundedRect(QRectF(0, 0, 160, 82), 12, 12)
            painter.setBrush(QColor("#061730"))
            painter.drawRoundedRect(QRectF(53, 85, 33, 7), 3, 3)
            painter.drawLine(61, 89, 79, 89)
            painter.setBrush(QColor("#74f7db"))
            painter.drawEllipse(QPointF(125, 89), 2.5, 2.5)
            painter.setPen(QPen(QColor("#c1dfff"), 1.6))
            painter.setBrush(QColor("#c1dfff"))
            painter.drawLine(64, 41, 98, 41)
            painter.drawLine(72, 41, 81, 32)
            painter.drawLine(81, 32, 88, 32)
            painter.drawLine(80, 41, 88, 49)
            painter.drawLine(88, 49, 94, 49)
            painter.drawEllipse(QPointF(64, 41), 3, 3)
            painter.drawEllipse(QPointF(88, 32), 1.7, 1.7)
            painter.drawRect(93, 47, 3, 3)
            painter.drawLine(94, 38, 99, 41)
            painter.drawLine(94, 44, 99, 41)
        finally:
            painter.end()
