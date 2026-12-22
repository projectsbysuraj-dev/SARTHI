"""Animated sci-fi geodesic sphere widgets, drawn natively with Qt."""
from __future__ import annotations

import math
import random
import time
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QConicalGradient, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget


def _hue_color(hue: float, alpha: int = 255) -> QColor:
    color = QColor.fromHsv(int(hue) % 360, 205, 255, max(0, min(255, alpha)))
    return color


def _fibonacci_sphere(n: int) -> list[tuple[float, float, float]]:
    points = []
    golden_angle = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(n):
        y = 1 - (i / float(max(1, n - 1))) * 2
        radius = math.sqrt(max(0.0, 1 - y * y))
        theta = golden_angle * i
        points.append((math.cos(theta) * radius, y, math.sin(theta) * radius))
    return points


class OrbitalWidget(QWidget):
    def __init__(self, parent: QWidget | None = None, point_count: int = 240) -> None:
        super().__init__(parent)
        self.setMinimumSize(240, 240)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._base_points = _fibonacci_sphere(max(40, min(300, point_count)))
        self._edges = self._triangulate_edges(self._base_points)
        self._core_rot = 0.0
        self._orbit_rot = [i * 0.42 for i in range(5)]
        self._hue = 186.0
        self._state = "idle"
        self._gesture_present = False
        self._gesture_zoom = 1.0
        self._gesture_hue = 0.0
        self._phase = 0.0
        self._stars = [(random.random(), random.random(), random.random() * math.tau) for _ in range(38)]
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    @staticmethod
    def _triangulate_edges(points: list[tuple[float, float, float]]) -> list[tuple[int, int]]:
        """Build a dense nearest-neighbour graph with a bounded edge count."""
        edges: set[tuple[int, int]] = set()
        for i, point in enumerate(points):
            distances = []
            for j, other in enumerate(points):
                if i == j:
                    continue
                d = (point[0]-other[0])**2 + (point[1]-other[1])**2 + (point[2]-other[2])**2
                distances.append((d, j))
            for _, j in sorted(distances)[:5]:
                edges.add((min(i, j), max(i, j)))
        return sorted(edges)

    def set_state(self, state: str) -> None:
        self._state = (state or "idle").lower()
        self.update()

    def set_gesture(self, present: bool, zoom: float = 1.0, hue_shift: float = 0.0) -> None:
        self._gesture_present = bool(present)
        self._gesture_zoom = max(0.8, min(1.2, float(zoom))) if present else 1.0
        self._gesture_hue = max(-90.0, min(90.0, float(hue_shift))) if present else 0.0

    def set_theme_hue(self, hue: float) -> None:
        self._hue = float(hue) % 360
        self.update()

    def _tick(self) -> None:
        speed = {"idle": 0.004, "listening": 0.012, "thinking": 0.021, "speaking": 0.016, "error": 0.002}.get(self._state, 0.006)
        self._core_rot += speed
        for i in range(len(self._orbit_rot)):
            self._orbit_rot[i] += (0.0022 + i * 0.00033) * (1.65 if self._state == "thinking" else 1.0)
        self._phase += 0.045
        self.update()

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        min_side = min(w, h)
        breathe = 1.0 + 0.05 * math.sin(self._phase * 0.42)
        scale = min_side * 0.33 * breathe * self._gesture_zoom
        hue = self._hue + self._gesture_hue
        bright = QColor.fromHsv(int(hue) % 360, 190, 255)
        dim = QColor.fromHsv(int(hue) % 360, 225, 105)

        # Background stars: tiny square particles, gently twinkling.
        for idx, (sx, sy, phase) in enumerate(self._stars):
            alpha = int(28 + 45 * (0.5 + 0.5 * math.sin(self._phase + phase)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(100, 205, 245, alpha))
            size = 1.0 + (idx % 3) * 0.45
            painter.drawRect(QRectF(sx * w, sy * h, size, size))

        # Soft atmospheric glow and glassy radial core.
        halo = QRadialGradient(QPointF(cx, cy), scale * 1.44)
        halo.setColorAt(0.0, QColor(bright.red(), bright.green(), bright.blue(), 31))
        halo.setColorAt(0.6, QColor(bright.red(), bright.green(), bright.blue(), 12))
        halo.setColorAt(1.0, QColor(bright.red(), bright.green(), bright.blue(), 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), scale * 1.44, scale * 1.44)

        # Orbit rings. Perspective tilt makes the ellipse feel spatial.
        for i, rotation in enumerate(self._orbit_rot):
            rx = scale * (1.22 + i * 0.085)
            ry = rx * (0.29 + (i % 3) * 0.07)
            tilt = (i - 2) * 0.30
            alpha = 50 + (i % 2) * 27
            color = QColor(bright.red(), bright.green(), bright.blue(), alpha)
            painter.save()
            painter.translate(cx, cy)
            painter.rotate(math.degrees(tilt) + math.sin(rotation) * 12)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, 0.8 + (i % 2) * 0.35))
            # Draw back/front halves separately with different alpha.
            rect = QRectF(-rx, -ry, rx * 2, ry * 2)
            painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), alpha // 3), 0.75, Qt.PenStyle.DashLine))
            painter.drawArc(rect, 0, 180 * 16)
            painter.setPen(QPen(color, 0.95))
            painter.drawArc(rect, 180 * 16, 180 * 16)
            painter.restore()

        # Rotate all sphere vertices in 3D, then project with mild perspective.
        ca, sa = math.cos(self._core_rot), math.sin(self._core_rot)
        cb, sb = math.cos(self._core_rot * 0.63), math.sin(self._core_rot * 0.63)
        projected: list[tuple[float, float, float]] = []
        for x, y, z in self._base_points:
            x1, z1 = x * ca - z * sa, x * sa + z * ca
            y1, z2 = y * cb - z1 * sb, y * sb + z1 * cb
            depth = (z2 + 1.0) / 2.0
            perspective = 0.90 + depth * 0.20
            projected.append((cx + x1 * scale * perspective, cy + y1 * scale * perspective, z2))

        # Edge alpha buckets: rear muted, middle medium, front crisp+glow.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for i, j in self._edges:
            x1, y1, z1 = projected[i]
            x2, y2, z2 = projected[j]
            depth = (z1 + z2) / 2.0
            alpha = 28 if depth < -0.28 else (72 if depth < 0.32 else 168)
            if self._state in ("listening", "thinking", "speaking") and depth > 0.25:
                alpha = min(232, alpha + 30)
            color = QColor(bright.red(), bright.green(), bright.blue(), alpha)
            painter.setPen(QPen(color, 0.65 if depth < 0.25 else 0.95))
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # Vertex nodes, front nodes have a soft glow and sharper point.
        for x, y, z in projected:
            depth = (z + 1.0) / 2.0
            if depth < 0.35:
                alpha = int(40 + depth * 70)
                radius = 1.0
            else:
                alpha = int(95 + depth * 150)
                radius = 1.0 + depth * 1.3
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(bright.red(), bright.green(), bright.blue(), max(0, min(255, alpha // 3))))
            painter.drawEllipse(QPointF(x, y), radius * 2.4, radius * 2.4)
            painter.setBrush(QColor(bright.red(), bright.green(), bright.blue(), alpha))
            painter.drawEllipse(QPointF(x, y), radius * 0.65, radius * 0.65)

        # Core: animated pulse and fine ring outline.
        pulse = 0.78 + 0.22 * (0.5 + 0.5 * math.sin(self._phase * (2.0 if self._state != "idle" else 1.0)))
        core_r = scale * 0.13 * pulse
        core_grad = QRadialGradient(QPointF(cx - core_r * 0.16, cy - core_r * 0.20), core_r * 1.65)
        core_grad.setColorAt(0.0, QColor(240, 255, 255, 240))
        core_grad.setColorAt(0.24, QColor(bright.red(), bright.green(), bright.blue(), 180))
        core_grad.setColorAt(1.0, QColor(bright.red(), bright.green(), bright.blue(), 5))
        painter.setBrush(core_grad)
        painter.setPen(QPen(QColor(220, 255, 255, 180), 1.1))
        painter.drawEllipse(QPointF(cx, cy), core_r, core_r)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(bright.red(), bright.green(), bright.blue(), 145), 0.7))
        painter.drawEllipse(QPointF(cx, cy), scale, scale)
        painter.end()


class MiniPlanetWidget(QWidget):
    """Compact sphere mark for headers and the floating desktop widget."""
    def __init__(self, parent: QWidget | None = None, hue: float = 186.0) -> None:
        super().__init__(parent)
        self.setFixedSize(42, 42)
        self._hue = hue
        self._rotation = 0.0
        self._points = _fibonacci_sphere(48)
        self._edges = OrbitalWidget._triangulate_edges(self._points)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(45)

    def set_theme_hue(self, hue: float) -> None:
        self._hue = hue % 360
        self.update()

    def _tick(self) -> None:
        self._rotation += 0.025
        self.update()

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy, r = self.width()/2, self.height()/2, min(self.width(), self.height()) * 0.39
        hue = QColor.fromHsv(int(self._hue), 200, 255)
        points = []
        c, s = math.cos(self._rotation), math.sin(self._rotation)
        for x, y, z in self._points:
            xx, zz = x*c - z*s, x*s + z*c
            points.append((cx + xx*r, cy + y*r, zz))
        for i, j in self._edges:
            depth = (points[i][2] + points[j][2]) / 2
            painter.setPen(QPen(QColor(hue.red(), hue.green(), hue.blue(), 45 + int((depth+1)*60)), 0.55))
            painter.drawLine(QPointF(points[i][0], points[i][1]), QPointF(points[j][0], points[j][1]))
        painter.setPen(QPen(QColor(220, 255, 255, 190), 0.65))
        painter.setBrush(QColor(hue.red(), hue.green(), hue.blue(), 30))
        painter.drawEllipse(QPointF(cx, cy), r, r)
        painter.end()
