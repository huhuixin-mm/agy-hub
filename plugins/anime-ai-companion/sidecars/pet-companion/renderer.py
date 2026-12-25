"""使用逻辑坐标绘制桌宠，最后一次性覆盖透明窗口。"""

from __future__ import annotations

import math
from typing import Optional

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPen, QRadialGradient
from PyQt5.QtWidgets import QWidget

from animation import RenderPose


class PetRenderer:
    def __init__(self):
        self._buffer_key = None
        self._backbuf = QImage()

    def paint(self, widget: QWidget, image: Optional[QImage], pose: RenderPose,
              logical_size: int, body_height: int, is_wide_lie: bool,
              persona_active: bool, accent_color: QColor, badge_label: str,
              anim_time: float) -> None:
        dpr = widget.devicePixelRatioF()
        key = (widget.width(), widget.height(), dpr)
        if key != self._buffer_key:
            self._backbuf = QImage(math.ceil(key[0] * dpr), math.ceil(key[1] * dpr),
                                   QImage.Format_ARGB32_Premultiplied)
            self._backbuf.setDevicePixelRatio(dpr)
            self._buffer_key = key
        if self._backbuf.isNull():
            return
        self._backbuf.fill(Qt.transparent)
        painter = QPainter(self._backbuf)
        try:
            painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            x = logical_size * 0.5 + pose.offset_x
            feet = logical_size - 6.0
            if not pose.is_drag_anchor:
                factor = max(0.52, 1.0 - 0.032 * pose.shadow_lift)
                radius = logical_size * (0.28 if is_wide_lie else 0.18)
                painter.save()
                painter.translate(x, feet + 0.5)
                painter.scale(radius * factor, 5.5 * factor)
                shadow = QRadialGradient(0, 0, 1)
                shadow.setColorAt(0, QColor(18, 14, 24, int(105 * factor)))
                shadow.setColorAt(1, QColor(18, 14, 24, 0))
                painter.setPen(Qt.NoPen)
                painter.setBrush(shadow)
                painter.drawEllipse(QRectF(-1, -1, 2, 2))
                painter.restore()

            if image is not None and not image.isNull():
                fit = min((logical_size - 16) / image.width(), body_height / image.height())
                width, height = image.width() * fit, image.height() * fit
                # 拎起时绕衣领转动，未施加变换时两种锚点的脚底位置相同。
                pivot = height * 0.76 if pose.is_drag_anchor else 0.0
                painter.save()
                painter.translate(x, feet - pivot + pose.offset_y)
                painter.rotate(pose.angle_deg)
                painter.scale(max(0.01, pose.scale_x), max(0.01, pose.scale_y))
                painter.drawImage(QRectF(-width / 2, pivot - height, width, height), image)
                painter.restore()
            self._draw_badge(painter, logical_size, persona_active, pose.is_working,
                             accent_color, badge_label, anim_time)
        finally:
            painter.end()

        screen = QPainter(widget)
        try:
            screen.setCompositionMode(QPainter.CompositionMode_Source)
            screen.drawImage(QPointF(0, 0), self._backbuf)
        finally:
            screen.end()

    @staticmethod
    def _draw_badge(painter: QPainter, size: int, active: bool, working: bool,
                    accent: QColor, label: str, now: float) -> None:
        badge = QRectF(size - 30, 8, 22, 22)
        painter.setPen(QPen(QColor(255, 255, 255, 160), 1.0))
        painter.setBrush(accent if active else QColor(42, 46, 58, 210))
        painter.drawEllipse(badge)
        if active and working:
            painter.setPen(Qt.NoPen)
            for i in range(3):
                phase = now * 8 - i * 1.4
                painter.setBrush(QColor(255, 255, 255, int(180 + 75 * math.sin(phase))))
                painter.drawEllipse(badge.center() + QPointF(5 * (i - 1), -1.6 * math.sin(phase)),
                                    1.6, 1.6)
        else:
            painter.setPen(QColor(255, 245, 240))
            font = QFont("Segoe UI")
            font.setBold(True)
            font.setPixelSize(10)
            painter.setFont(font)
            painter.drawText(badge, Qt.AlignCenter, (label or "ON") if active else "Z")
