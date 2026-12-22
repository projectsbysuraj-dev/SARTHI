"""Reusable dashboard cards: live system metrics and conversation panel."""
from __future__ import annotations

import datetime
import logging
import os
import socket
import time
import re
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QTextCursor
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

log = logging.getLogger(__name__)


def _clean_conversation_text(value: str) -> str:
    """Render plain, readable chat text instead of raw Markdown/emoji noise."""
    text = str(value or "")
    text = re.sub(r"```(?:[a-zA-Z0-9_+-]+)?", "", text)
    text = text.replace("```", "").replace("**", "").replace("__", "")
    text = re.sub(r"(?<!\w)[*_~`]{1,3}(?!\w)", "", text)
    text = re.sub(r"^[ \t]*[>#•●▪◦]+[ \t]*", "", text, flags=re.MULTILINE)
    # Remove decorative emoji/symbol noise while preserving Hindi, English, numbers and punctuation.
    text = re.sub(r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF]", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()

PANEL_STYLE = """
QFrame#Panel { background: rgba(10, 20, 34, 225); border: 1px solid rgba(77, 202, 231, 55); border-radius: 16px; }
QLabel { color: #d8e8f5; }
QPushButton { color: #dffaff; background: rgba(31, 62, 83, 170); border: 1px solid rgba(81, 197, 226, 85); border-radius: 9px; padding: 7px 10px; }
QPushButton:hover { background: rgba(32, 112, 142, 190); }
QLineEdit { color: #f0faff; background: rgba(5, 13, 24, 220); border: 1px solid rgba(73, 189, 219, 100); border-radius: 10px; padding: 10px; selection-background-color: #137f9e; }
"""


class SystemInfoPanel(QFrame):
    theme_requested = Signal()
    camera_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self.setMinimumWidth(190)
        self.setStyleSheet(PANEL_STYLE)
        self._camera = False
        self._hue_cycle = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 14)
        layout.setSpacing(9)
        title = QLabel("SYSTEM STATUS")
        title.setStyleSheet("font-size: 11px; font-weight: 700; letter-spacing: 2px; color: #75dff4;")
        layout.addWidget(title)
        self._rows: dict[str, QLabel] = {}
        rows = [("Time", "--:--:--"), ("Date", "---"), ("Battery", "N/A"), ("CPU", "--%"), ("RAM", "--%"), ("Network", "Checking…"), ("Assistant", "Standby"), ("Voice", "Ready"), ("Camera", "Off"), ("Gesture", "Unavailable")]
        for name, value in rows:
            row = QHBoxLayout()
            label = QLabel(name.upper())
            label.setStyleSheet("font-size: 9px; letter-spacing: 0.8px; color: #7692a7;")
            val = QLabel(value)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            val.setStyleSheet("font-size: 11px; color: #d9f4ff;")
            val.setWordWrap(True)
            row.addWidget(label, 1)
            row.addWidget(val, 1)
            layout.addLayout(row)
            self._rows[name] = val
        layout.addStretch(1)
        buttons = QHBoxLayout()
        self.theme_button = QPushButton("◉ Theme")
        self.camera_button = QPushButton("◉ Camera")
        self.camera_button.setCheckable(True)
        self.theme_button.clicked.connect(self.theme_requested.emit)
        self.camera_button.toggled.connect(self._on_camera_toggle)
        buttons.addWidget(self.theme_button)
        buttons.addWidget(self.camera_button)
        layout.addLayout(buttons)
        self._last_net = self._network_snapshot()
        self._last_net_time = time.monotonic()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(1000)
        self.refresh()

    @staticmethod
    def _network_snapshot() -> tuple[int, int] | None:
        try:
            import psutil
            counters = psutil.net_io_counters()
            return int(counters.bytes_sent), int(counters.bytes_recv)
        except Exception:
            log.debug("Network counters unavailable", exc_info=True)
            return None

    def _on_camera_toggle(self, checked: bool) -> None:
        self._camera = checked
        self._rows["Camera"].setText("On" if checked else "Off")
        self.camera_toggled.emit(checked)

    def set_assistant_state(self, state: str) -> None:
        self._rows["Assistant"].setText((state or "Standby").capitalize())

    def set_voice_state(self, state: str) -> None:
        self._rows["Voice"].setText((state or "Ready").capitalize())

    def set_gesture_state(self, state: str) -> None:
        self._rows["Gesture"].setText(state or "Unavailable")

    def refresh(self) -> None:
        now = datetime.datetime.now()
        self._rows["Time"].setText(now.strftime("%I:%M:%S %p"))
        self._rows["Date"].setText(now.strftime("%d %b %Y"))
        try:
            import psutil
            battery = psutil.sensors_battery()
            self._rows["Battery"].setText(f"{battery.percent:.0f}%" + (" ⚡" if battery.power_plugged else "") if battery else "Desktop")
            self._rows["CPU"].setText(f"{psutil.cpu_percent():.0f}%")
            self._rows["RAM"].setText(f"{psutil.virtual_memory().percent:.0f}%")
            snapshot = self._network_snapshot()
            current_time = time.monotonic()
            if snapshot and self._last_net:
                dt = max(0.1, current_time - self._last_net_time)
                rate = ((snapshot[0] - self._last_net[0]) + (snapshot[1] - self._last_net[1])) / dt
                if rate > 1024 * 1024:
                    label = f"{rate / (1024*1024):.1f} MB/s"
                elif rate > 1024:
                    label = f"{rate / 1024:.0f} KB/s"
                else:
                    label = f"{rate:.0f} B/s"
                self._rows["Network"].setText(label)
            else:
                self._rows["Network"].setText("Connected")
            self._last_net, self._last_net_time = snapshot, current_time
        except Exception:
            log.debug("psutil status refresh failed", exc_info=True)
            self._rows["Battery"].setText("N/A")
            self._rows["CPU"].setText("N/A")
            self._rows["RAM"].setText("N/A")


class ChatPanel(QFrame):
    message_submitted = Signal(str)
    mic_toggled = Signal(bool)
    clear_requested = Signal()
    settings_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self.setStyleSheet(PANEL_STYLE)
        self.setMinimumWidth(280)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(9)
        header = QHBoxLayout()
        title = QLabel("CONVERSATION")
        title.setStyleSheet("font-size: 11px; font-weight: 700; letter-spacing: 2px; color: #75dff4;")
        header.addWidget(title)
        header.addStretch(1)
        self.clear_button = QPushButton("Clear")
        self.settings_button = QPushButton("⚙")
        self.settings_button.setFixedWidth(38)
        self.clear_button.clicked.connect(self.clear_requested.emit)
        self.settings_button.clicked.connect(self.settings_requested.emit)
        header.addWidget(self.clear_button)
        header.addWidget(self.settings_button)
        outer.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: rgba(4, 12, 23, 120); border: 1px solid rgba(77, 202, 231, 35); border-radius: 12px; } QScrollBar:vertical { width: 7px; background: transparent; margin: 5px 2px; } QScrollBar::handle:vertical { background: #28566a; border-radius: 3px; min-height: 24px; } QScrollBar::handle:vertical:hover { background: #3b91aa; }")
        self.bubble_host = QWidget()
        self.bubble_layout = QVBoxLayout(self.bubble_host)
        self.bubble_layout.setContentsMargins(7, 8, 7, 8)
        self.bubble_layout.setSpacing(12)
        self.bubble_layout.addStretch(1)
        self.scroll.setWidget(self.bubble_host)
        outer.addWidget(self.scroll, 1)
        input_row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Type a command or ask SAARTHI…")
        self.input.returnPressed.connect(self._submit)
        self.send_button = QPushButton("➤")
        self.send_button.setFixedSize(42, 40)
        self.send_button.clicked.connect(self._submit)
        self.mic_button = QPushButton("🎙")
        self.mic_button.setCheckable(True)
        self.mic_button.setFixedSize(42, 40)
        self.mic_button.toggled.connect(self.mic_toggled.emit)
        input_row.addWidget(self.input, 1)
        input_row.addWidget(self.mic_button)
        input_row.addWidget(self.send_button)
        outer.addLayout(input_row)
        self.add_message("assistant", "Namaste! Main SAARTHI hoon. Aap Hinglish, Hindi ya English mein baat kar sakte hain.")

    def _submit(self) -> None:
        value = self.input.text().strip()
        if value:
            self.input.clear()
            self.message_submitted.emit(value)

    def add_message(self, role: str, message: str) -> None:
        role = role.lower()
        bubble = QFrame()
        bubble.setObjectName("Bubble")
        if role == "user":
            background, border, label = "rgba(19, 89, 119, 145)", "rgba(63, 205, 239, 100)", "YOU"
            alignment = Qt.AlignmentFlag.AlignRight
        elif role == "system":
            background, border, label = "rgba(88, 66, 23, 115)", "rgba(230, 180, 69, 75)", "SYSTEM"
            alignment = Qt.AlignmentFlag.AlignLeft
        else:
            background, border, label = "rgba(20, 40, 57, 190)", "rgba(90, 187, 214, 45)", "SAARTHI"
            alignment = Qt.AlignmentFlag.AlignLeft
        bubble.setStyleSheet(f"QFrame#Bubble {{ background: {background}; border: 1px solid {border}; border-radius: 12px; }} QLabel {{ background: transparent; border: none; }}")
        layout = QVBoxLayout(bubble)
        layout.setContentsMargins(11, 8, 11, 9)
        layout.setSpacing(4)
        speaker = QLabel(label)
        speaker.setStyleSheet("font-size: 9px; letter-spacing: 1px; color: #78d8ed; font-weight: 700;")
        content = QLabel(_clean_conversation_text(message))
        content.setTextFormat(Qt.TextFormat.PlainText)
        content.setWordWrap(True)
        content.setMinimumWidth(40)
        content.setMaximumWidth(390)
        content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content.setStyleSheet("font-size: 13px; color: #e6f1f8; padding: 1px 0; line-height: 1.45;")
        layout.addWidget(speaker)
        layout.addWidget(content)
        bubble.setMaximumWidth(430)
        wrapper = QHBoxLayout()
        wrapper.setContentsMargins(0, 0, 0, 0)
        if role == "user":
            wrapper.addStretch(1)
            wrapper.addWidget(bubble, 0, alignment)
        else:
            wrapper.addWidget(bubble, 0, alignment)
            wrapper.addStretch(1)
        item = QWidget()
        item.setLayout(wrapper)
        # Insert before the terminal stretch.
        self.bubble_layout.insertWidget(max(0, self.bubble_layout.count() - 1), item)
        # Defer until Qt has recalculated the new bubble and scroll-area geometry.
        QTimer.singleShot(0, self._scroll_to_latest)
        QTimer.singleShot(40, self._scroll_to_latest)

    def _scroll_to_latest(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear_messages(self) -> None:
        while self.bubble_layout.count() > 1:
            item = self.bubble_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self.add_message("system", "Conversation cleared.")

    def set_mic_checked(self, checked: bool) -> None:
        self.mic_button.blockSignals(True)
        self.mic_button.setChecked(checked)
        self.mic_button.blockSignals(False)
