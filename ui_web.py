"""HTML dashboard host and compatibility proxies for the Python assistant."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QLineEdit, QPushButton


class DashboardBridge(QObject):
    message_submitted = Signal(str)
    mic_toggled = Signal(bool)
    camera_toggled = Signal(bool)
    theme_requested = Signal()
    settings_requested = Signal()
    clear_requested = Signal()
    exit_requested = Signal()

    @Slot(str)
    def submitMessage(self, message: str) -> None:
        self.message_submitted.emit(str(message or ""))

    @Slot(bool)
    def requestMic(self, enabled: bool) -> None:
        self.mic_toggled.emit(bool(enabled))

    @Slot(bool)
    def requestCamera(self, enabled: bool) -> None:
        self.camera_toggled.emit(bool(enabled))

    @Slot()
    def requestTheme(self) -> None:
        self.theme_requested.emit()

    @Slot()
    def requestSettings(self) -> None:
        self.settings_requested.emit()

    @Slot()
    def requestClear(self) -> None:
        self.clear_requested.emit()

    @Slot()
    def requestExit(self) -> None:
        self.exit_requested.emit()


class WebDashboard:
    """Load the supplied HTML UI and safely queue Python-to-JavaScript updates."""
    def __init__(self, parent: QObject | None = None) -> None:
        self.view = QWebEngineView()
        self.view.setObjectName("SaarthiHtmlDashboard")
        self.channel = QWebChannel(self.view.page())
        self.bridge = DashboardBridge(self.view)
        self.channel.registerObject("saarthi", self.bridge)
        self.view.page().setWebChannel(self.channel)
        self._ready = False
        self._pending: list[str] = []
        self.view.loadFinished.connect(self._on_loaded)
        html_file = Path(__file__).resolve().with_name("dashboard.html")
        self.view.load(QUrl.fromLocalFile(str(html_file)))

    def _on_loaded(self, ok: bool) -> None:
        self._ready = bool(ok)
        if not ok:
            return
        pending, self._pending = self._pending, []
        for script in pending:
            self.view.page().runJavaScript(script)

    def call(self, method: str, *args: Any) -> None:
        encoded = ",".join(json.dumps(arg, ensure_ascii=False) for arg in args)
        script = f"if(window.SAARTHI && window.SAARTHI[{json.dumps(method)}]) window.SAARTHI[{json.dumps(method)}]({encoded});"
        if self._ready:
            self.view.page().runJavaScript(script)
        else:
            self._pending.append(script)


class JSValue:
    def __init__(self, dashboard: WebDashboard, method: str) -> None:
        self.dashboard = dashboard
        self.method = method
        self._text = ""

    def setText(self, text: str) -> None:
        self._text = str(text)
        self.dashboard.call(self.method, self._text)

    def text(self) -> str:
        return self._text


class JSButton(QObject):
    """Minimal QPushButton-compatible state object for existing MainWindow logic."""
    toggled = Signal(bool)

    def __init__(self, dashboard: WebDashboard, kind: str = "mic") -> None:
        super().__init__()
        self.dashboard = dashboard
        self.kind = kind
        self._checked = False
        self._text = ""

    def setChecked(self, checked: bool) -> None:
        self._checked = bool(checked)
        if self.kind == "camera":
            self.dashboard.call("setCamera", self._checked)
        elif self.kind == "mic":
            self.dashboard.call("setMic", self._checked)
        elif self.kind == "call":
            self.dashboard.call("setCall", self._checked)

    def isChecked(self) -> bool:
        return self._checked

    def setText(self, text: str) -> None:
        self._text = str(text)
        if self.kind == "mic":
            self.dashboard.call("setMicLabel", self._text)
        elif self.kind == "call":
            self.dashboard.call("setCallLabel", self._text)

    def text(self) -> str:
        return self._text


class JSLineEdit:
    def __init__(self, dashboard: WebDashboard) -> None:
        self.dashboard = dashboard

    def setFocus(self) -> None:
        self.dashboard.call("focusInput")


class DashboardChatProxy(QObject):
    message_submitted = Signal(str)
    mic_toggled = Signal(bool)
    clear_requested = Signal()
    settings_requested = Signal()

    def __init__(self, dashboard: WebDashboard) -> None:
        super().__init__()
        self.dashboard = dashboard
        self.input = JSLineEdit(dashboard)
        self.mic_button = JSButton(dashboard, "mic")
        self.clear_button = QPushButton("Clear")
        self.settings_button = QPushButton("Settings")
        self.status_label = JSValue(dashboard, "setStatus")

    def add_message(self, role: str, message: str) -> None:
        text = str(message or "")
        text = re.sub(r"```(?:[a-zA-Z0-9_+-]+)?", "", text).replace("**", "").replace("__", "")
        text = re.sub(r"(?<!\w)[*_~`]{1,3}(?!\w)", "", text)
        text = re.sub(r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF]", "", text)
        text = re.sub(r"^[ \t]*[>#•●▪◦]+[ \t]*", "", text, flags=re.MULTILINE)
        text = re.sub(r"[ \t]{2,}", " ", text)
        self.dashboard.call("addMessage", str(role), text.strip())

    def clear_messages(self) -> None:
        self.dashboard.call("clearMessages")

    def set_mic_checked(self, checked: bool) -> None:
        self.mic_button._checked = bool(checked)
        self.dashboard.call("setMic", bool(checked))

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)


class DashboardSystemProxy(QObject):
    theme_requested = Signal()
    camera_toggled = Signal(bool)

    def __init__(self, dashboard: WebDashboard) -> None:
        super().__init__()
        self.dashboard = dashboard
        self.theme_button = JSButton(dashboard, "theme")
        self.camera_button = JSButton(dashboard, "camera")
        self._last_network = None
        self._last_time = None
        self._metrics_timer = QTimer(self)
        self._metrics_timer.timeout.connect(self.refresh_metrics)
        self._metrics_timer.start(1000)
        self.refresh_metrics()

    def set_assistant_state(self, state: str) -> None:
        self.dashboard.call("setAssistantStatus", str(state))

    def set_voice_state(self, state: str) -> None:
        self.dashboard.call("setVoice", str(state))

    def set_gesture_state(self, state: str) -> None:
        self.dashboard.call("setGestureStatus", str(state))

    def refresh_metrics(self) -> None:
        import time
        battery_pct = None
        cpu = None
        ram = None
        network_label = "OFFLINE"
        try:
            import psutil
            battery = psutil.sensors_battery()
            battery_pct = int(battery.percent) if battery else 100
            cpu = int(psutil.cpu_percent())
            ram = int(psutil.virtual_memory().percent)
            counters = psutil.net_io_counters()
            current = (int(counters.bytes_sent), int(counters.bytes_recv))
            now = time.monotonic()
            if self._last_network is not None and self._last_time is not None:
                dt = max(0.1, now - self._last_time)
                rate = ((current[0] - self._last_network[0]) + (current[1] - self._last_network[1])) / dt
                if rate >= 1024 * 1024:
                    network_label = f"{rate / (1024 * 1024):.1f} MB/s"
                elif rate >= 1024:
                    network_label = f"{rate / 1024:.0f} KB/s"
                else:
                    network_label = f"{rate:.0f} B/s"
            else:
                network_label = "ONLINE"
            self._last_network, self._last_time = current, now
        except Exception:
            pass
        self.dashboard.call("setMetrics", battery_pct, cpu, ram, network_label)


class DashboardOrbitalProxy:
    def __init__(self, dashboard: WebDashboard) -> None:
        self.dashboard = dashboard

    def set_state(self, state: str) -> None:
        self.dashboard.call("setAssistant", str(state))

    def set_theme_hue(self, hue: float) -> None:
        self.dashboard.call("setTheme", float(hue))

    def set_gesture(self, present: bool, zoom: float = 1.0, hue_shift: float = 0.0) -> None:
        self.dashboard.call("setGesture", bool(present), float(zoom), float(hue_shift))


class DashboardLogoProxy:
    def __init__(self, dashboard: WebDashboard) -> None:
        self.dashboard = dashboard

    def set_theme_hue(self, hue: float) -> None:
        self.dashboard.call("setTheme", float(hue))
