"""SAARTHI main dashboard, background workers, settings, and floating widget."""
from __future__ import annotations

import datetime
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QPoint, QRect, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QAction, QCloseEvent, QFont, QIcon, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QSystemTrayIcon,
    QTextEdit, QVBoxLayout, QWidget, QInputDialog,
)

from app.ai import AIBrain
from app.automation import AutomationManager
from app.ui_orbital import MiniPlanetWidget
from app.ui_web import (
    WebDashboard, DashboardChatProxy, DashboardSystemProxy,
    DashboardOrbitalProxy, DashboardLogoProxy, JSButton, JSLineEdit, JSValue,
)
from app.voice import VoiceSystem

log = logging.getLogger(__name__)

THEMES = [
    ("Cyan", 186, "#4bd5ec", "#07111e"),
    ("Violet", 266, "#b28cff", "#100b20"),
    ("Emerald", 151, "#53f0bd", "#071a19"),
    ("Amber", 38, "#ffbd61", "#1c1208"),
    ("Crimson", 350, "#ff6f85", "#1c0912"),
]


class WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(str)
    finished = Signal()


class FunctionWorker(QThread):
    """Generic worker; never invokes widget APIs from its worker thread."""
    def __init__(self, fn: Callable, *args: Any, name: str = "Worker", **kwargs: Any) -> None:
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.name = name
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            log.debug("Worker start: %s", self.name)
            result = self.fn(*self.args, **self.kwargs)
            self.signals.result.emit(result)
        except Exception as exc:
            log.exception("Worker failed: %s", self.name)
            self.signals.error.emit(str(exc))
        finally:
            log.debug("Worker finished: %s", self.name)
            self.signals.finished.emit()


class AIWorker(FunctionWorker):
    def __init__(self, brain: AIBrain, message: str) -> None:
        super().__init__(brain.chat, message, name="AIWorker")


class AutomationWorker(FunctionWorker):
    def __init__(self, manager: AutomationManager, message: str) -> None:
        super().__init__(manager.try_handle, message, name="AutomationWorker")


class VoiceWorker(FunctionWorker):
    def __init__(self, voice: VoiceSystem) -> None:
        super().__init__(voice.listen_and_recognize, name="VoiceWorker")


class TTSWorker(FunctionWorker):
    def __init__(self, voice: VoiceSystem, message: str) -> None:
        super().__init__(voice.speak, message, name="TTSWorker")


class CameraWorker(QThread):
    gesture = Signal(bool, float, float)
    camera_error = Signal(str)
    status = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        cap = None
        try:
            import cv2
            import mediapipe as mp
            hands = mp.solutions.hands.Hands(max_num_hands=1, min_detection_confidence=0.55, min_tracking_confidence=0.5)
            cap = cv2.VideoCapture(0)
            if not cap.isOpened():
                raise RuntimeError("Camera could not be opened. Check Windows camera permissions.")
            self.status.emit("Active")
            last_hue = 0.0
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    self.msleep(80)
                    continue
                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                results = hands.process(rgb)
                present, zoom = False, 1.0
                hue = last_hue
                if results.multi_hand_landmarks:
                    present = True
                    hand = results.multi_hand_landmarks[0]
                    thumb = hand.landmark[4]
                    index = hand.landmark[8]
                    dx, dy = thumb.x - index.x, thumb.y - index.y
                    distance = (dx * dx + dy * dy) ** 0.5
                    zoom = max(0.85, min(1.2, 0.85 + distance * 2.0))
                    palm_x = hand.landmark[9].x
                    hue = max(-65.0, min(65.0, (palm_x - 0.5) * 130.0))
                    last_hue = hue
                self.gesture.emit(present, zoom, hue)
                self.msleep(60)
            try:
                hands.close()
            except Exception:
                pass
            self.status.emit("Off")
        except Exception as exc:
            self.camera_error.emit(str(exc))
            self.status.emit("Unavailable")
        finally:
            try:
                if cap is not None:
                    cap.release()
            except Exception:
                pass


class SettingsDialog(QDialog):
    saved = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SAARTHI Settings")
        self.setMinimumWidth(530)
        self.setStyleSheet("QDialog { background:#0a1524; color:#dceef8; } QLabel { color:#c7dce9; } QLineEdit,QComboBox { background:#101f31; border:1px solid #31566c; border-radius:7px; padding:9px; color:#f0fbff; } QPushButton { background:#17364a; border:1px solid #367d95; border-radius:8px; color:#e5faff; padding:8px 14px; }")
        layout = QVBoxLayout(self)
        title = QLabel("CONNECTIONS & PREFERENCES")
        title.setStyleSheet("font-size:14px; font-weight:700; letter-spacing:1px; color:#73def4;")
        layout.addWidget(title)
        hint = QLabel("Keys are stored in the local .env file. Do not share that file or commit it to Git.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#91aabd; font-size:11px;")
        layout.addWidget(hint)
        grid = QGridLayout()
        grid.setVerticalSpacing(12)
        self.groq = QLineEdit(os.getenv("GROQ_API_KEY", "")); self.groq.setEchoMode(QLineEdit.EchoMode.Password); self.groq.setPlaceholderText("Groq API key")
        self.gemini = QLineEdit(os.getenv("GEMINI_API_KEY", "")); self.gemini.setEchoMode(QLineEdit.EchoMode.Password); self.gemini.setPlaceholderText("Gemini API key")
        self.eleven = QLineEdit(os.getenv("ELEVENLABS_API_KEY", "")); self.eleven.setEchoMode(QLineEdit.EchoMode.Password); self.eleven.setPlaceholderText("ElevenLabs API key")
        self.provider = QComboBox(); self.provider.addItems(["auto", "groq", "gemini"]); self.provider.setCurrentText(os.getenv("AI_PROVIDER", "auto").lower())
        for row, (label, widget) in enumerate((("Groq API key", self.groq), ("Gemini API key", self.gemini), ("ElevenLabs API key", self.eleven), ("AI provider", self.provider))):
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(widget, row, 1)
        layout.addLayout(grid)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self) -> None:
        values = {"GROQ_API_KEY": self.groq.text().strip(), "GEMINI_API_KEY": self.gemini.text().strip(), "ELEVENLABS_API_KEY": self.eleven.text().strip(), "AI_PROVIDER": self.provider.currentText()}
        self.saved.emit(values)
        self.accept()


class FloatingWidget(QWidget):
    """Always-on-top compact widget with right-click options and text/mic input."""
    message_submitted = Signal(str)
    mic_toggled = Signal(bool)
    show_main_requested = Signal()
    exit_requested = Signal()
    startup_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None, hue: float = 186) -> None:
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setObjectName("FloatingWidget")
        self.setWindowTitle("SAARTHI Mini")
        self.setFixedWidth(310)
        self.setStyleSheet("QWidget#FloatingWidget { background: rgba(7,16,28,242); border:1px solid rgba(90,205,231,150); border-radius:16px; } QLabel { color:#dff6ff; } QPushButton { background:rgba(25,68,86,230); border:1px solid rgba(85,203,231,110); border-radius:8px; color:#edfcff; padding:7px; } QLineEdit { background:#0b1928; color:#eaffff; border:1px solid #27576c; border-radius:8px; padding:8px; }")
        self._drag_offset: QPoint | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 11)
        root.setSpacing(8)
        header = QHBoxLayout()
        self.logo = MiniPlanetWidget(hue=hue)
        header.addWidget(self.logo)
        names = QVBoxLayout()
        name = QLabel("SAARTHI")
        name.setStyleSheet("font-size:14px; font-weight:800; letter-spacing:2px;")
        self.status = QLabel("● STANDBY")
        self.status.setStyleSheet("font-size:9px; color:#70dff2; letter-spacing:1px;")
        names.addWidget(name); names.addWidget(self.status)
        header.addLayout(names, 1)
        self.mic = QPushButton("🎙")
        self.mic.setCheckable(True); self.mic.setFixedSize(40, 38)
        self.mic.toggled.connect(self.mic_toggled.emit)
        header.addWidget(self.mic)
        root.addLayout(header)
        self.reply = QLabel("Ready when you are.")
        self.reply.setWordWrap(True)
        self.reply.setMinimumHeight(42)
        self.reply.setStyleSheet("background:rgba(19,42,58,170); border-radius:9px; padding:8px; font-size:11px;")
        root.addWidget(self.reply)
        row = QHBoxLayout()
        self.input = QLineEdit(); self.input.setPlaceholderText("Ask SAARTHI…")
        self.input.returnPressed.connect(self._submit)
        send = QPushButton("➤"); send.setFixedWidth(38); send.clicked.connect(self._submit)
        row.addWidget(self.input, 1); row.addWidget(send)
        root.addLayout(row)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.resize(310, 178)
        self._move_to_corner()

    def _move_to_corner(self) -> None:
        screen = QApplication.primaryScreen()
        if screen:
            geometry = screen.availableGeometry()
            self.move(geometry.right() - self.width() - 24, geometry.bottom() - self.height() - 35)

    def _submit(self) -> None:
        text = self.input.text().strip()
        if text:
            self.input.clear()
            self.message_submitted.emit(text)

    def set_reply(self, text: str) -> None:
        self.reply.setText(text)

    def set_status(self, state: str) -> None:
        self.status.setText("● " + (state or "standby").upper())

    def set_theme_hue(self, hue: float) -> None:
        self.logo.set_theme_hue(hue)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        event.accept()

    def _context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        show_action = menu.addAction("Show main window")
        startup_action = menu.addAction("Disable Windows startup" if self._startup_enabled() else "Enable Windows startup")
        menu.addSeparator()
        hide_action = menu.addAction("Hide widget")
        exit_action = menu.addAction("Exit SAARTHI")
        chosen = menu.exec(self.mapToGlobal(pos))
        if chosen == show_action:
            self.show_main_requested.emit()
        elif chosen == startup_action:
            self.startup_toggled.emit(not self._startup_enabled())
        elif chosen == hide_action:
            self.hide()
        elif chosen == exit_action:
            self.exit_requested.emit()

    @staticmethod
    def _startup_enabled() -> bool:
        if os.name != "nt": return False
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                try:
                    winreg.QueryValueEx(key, "SAARTHI")
                    return True
                except FileNotFoundError:
                    return False
        except Exception:
            log.debug("Could not read startup registry", exc_info=True)
            return False


class MainWindow(QMainWindow):
    power_confirmation_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("SAARTHI | Intelligent Desktop Companion")
        self.setMinimumSize(1000, 620)
        self.resize(1280, 760)
        self._theme_index = 0
        self._hue = THEMES[0][1]
        self._mic_on = False
        self._busy = False
        self._closing = False
        self._speech_generation = 0
        self._workers: set[QThread] = set()
        self._voice_loop_timer = QTimer(self)
        self._voice_loop_timer.setInterval(160)
        self._voice_loop_timer.timeout.connect(self._voice_loop_tick)
        self.brain = AIBrain()
        self.voice = VoiceSystem()
        self.automation = AutomationManager(self.brain)
        self.automation.power_action_callback = lambda intent: self.power_confirmation_requested.emit(intent)
        # Power requests cross a signal so confirmation dialogs are always created on the GUI thread.
        self.camera_worker: CameraWorker | None = None
        self._build_ui()
        self._apply_theme()
        self._connect_signals()
        self.power_confirmation_requested.connect(self._route_power_action)
        self._install_shortcuts()
        self.floating = FloatingWidget(hue=self._hue)
        self._connect_floating()
        self._refresh_provider_status()
        QTimer.singleShot(850, self._startup_greeting)
        log.debug("MainWindow initialized")

    def _build_ui(self) -> None:
        """Render the supplied HTML dashboard inside Qt for a pixel-faithful UI."""
        self.dashboard = WebDashboard(self)
        self.setCentralWidget(self.dashboard.view)
        self.dashboard.view.setMinimumSize(800, 520)

        # Compatibility facades keep the existing Python workers/automation flow
        # intact while rendering all visible controls with the original HTML/CSS.
        self.system_panel = DashboardSystemProxy(self.dashboard)
        self.chat_panel = DashboardChatProxy(self.dashboard)
        self.orbital = DashboardOrbitalProxy(self.dashboard)
        self.mini_logo = DashboardLogoProxy(self.dashboard)

        self.command_input = QLineEdit(self)
        self.command_input.hide()

        self.mode_tag = JSValue(self.dashboard, "noop")
        self.center_state = JSValue(self.dashboard, "setCoreTitle")
        self.live_chip = JSValue(self.dashboard, "noop")
        self.provider_chip = JSValue(self.dashboard, "noop")
        self.voice_chip = JSValue(self.dashboard, "noop")
        self.mic_pill = JSButton(self.dashboard, "mic")
        self.call_button = JSButton(self.dashboard, "call")
        self.camera_action_button = JSButton(self.dashboard, "camera")

        # Forward page events to the same signals consumed by the native UI.
        bridge = self.dashboard.bridge
        bridge.message_submitted.connect(self.chat_panel.message_submitted.emit)
        bridge.mic_toggled.connect(self.chat_panel.mic_toggled.emit)
        bridge.camera_toggled.connect(self.system_panel.camera_toggled.emit)
        bridge.theme_requested.connect(self.system_panel.theme_requested.emit)
        bridge.settings_requested.connect(self.chat_panel.settings_requested.emit)
        bridge.clear_requested.connect(self.chat_panel.clear_requested.emit)
        bridge.exit_requested.connect(self._confirm_exit)

    def _connect_signals(self) -> None:
        self.system_panel.theme_requested.connect(self._cycle_theme)
        self.system_panel.camera_toggled.connect(self._toggle_camera)
        self.chat_panel.message_submitted.connect(self.handle_user_message)
        self.chat_panel.mic_toggled.connect(self._set_mic_state)
        self.chat_panel.clear_requested.connect(self.chat_panel.clear_messages)
        self.chat_panel.settings_requested.connect(self._open_settings)

    def _connect_floating(self) -> None:
        self.floating.message_submitted.connect(self.handle_user_message)
        self.floating.mic_toggled.connect(self._set_mic_state)
        self.floating.show_main_requested.connect(self._show_main_window)
        self.floating.exit_requested.connect(self._confirm_exit)
        self.floating.startup_toggled.connect(self._set_windows_startup)

    def _install_shortcuts(self) -> None:
        self.f9_shortcut = QShortcut(QKeySequence("F9"), self)
        self.f9_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.f9_shortcut.activated.connect(self._toggle_floating)
        self.esc_shortcut = QShortcut(QKeySequence("Escape"), self)
        self.esc_shortcut.activated.connect(self._stop_voice)

    def _apply_theme(self) -> None:
        name, hue, accent, background = THEMES[self._theme_index]
        self._hue = hue
        # The loaded HTML owns the visible styles; this updates its runtime hue.
        self.setStyleSheet("QMainWindow { background: #020a14; }")
        self.mini_logo.set_theme_hue(hue)
        self.orbital.set_theme_hue(hue)
        self.system_panel.theme_button.setText(name)
        self.center_state.setText("CORE ONLINE")

    def _state_text(self) -> str:
        if self._mic_on: return "LISTENING"
        if self._busy: return "PROCESSING"
        return "READY FOR INPUT"

    def _cycle_theme(self) -> None:
        self._theme_index = (self._theme_index + 1) % len(THEMES)
        self._apply_theme()
        if hasattr(self, "floating"):
            self.floating.set_theme_hue(self._hue)
        self.chat_panel.add_message("system", f"Theme changed to {THEMES[self._theme_index][0]}.")

    def _refresh_provider_status(self) -> None:
        provider = self.brain.active_provider.upper()
        self.provider_chip.setText(f"LLM: {provider}")
        if self.voice.recognition_available:
            voice_status = "VOICE: READY"
        else:
            voice_status = "VOICE: NO MIC"
        if not self.voice.synthesis_available:
            voice_status += " / TTS OFF"
        self.voice_chip.setText(voice_status)
        self.mode_tag.setText("AI ONLINE" if provider != "OFFLINE" else "LOCAL MODE")
        self.system_panel.set_voice_state("ready" if self.voice.recognition_available else "unavailable")

    def _startup_greeting(self) -> None:
        greeting = "Namaste! SAARTHI taiyaar hai. Aap bolkar ya type karke command de sakte hain."
        self.floating.set_reply(greeting)
        if self.voice.synthesis_available:
            self._speak(greeting)

    @Slot(str)
    def handle_user_message(self, message: str) -> None:
        message = (message or "").strip()
        if not message:
            return

        # Stop speech immediately without waiting for an AI/automation worker.
        stop_phrases = {
            "stop", "stop speaking", "stop talking", "stop it", "stop now",
            "please stop", "stop please", "be quiet", "bas", "bas karo",
            "chup", "chup ho jao", "bolna band karo", "ruk jao", "ruko",
            "awaaz band", "speech stop", "shant", "quiet",
        }
        normalized = " ".join(message.lower().strip().split()).strip(".!?, ")
        is_stop = normalized in stop_phrases or normalized.startswith(("stop speaking ", "stop talking ", "bas karo ", "bolna band karo "))
        if is_stop:
            self._speech_generation += 1
            self.voice.stop_speaking()
            self._set_mic_state(False)
            self._busy = False
            self.orbital.set_state("idle")
            self.system_panel.set_assistant_state("standby")
            self.chat_panel.add_message("user", message)
            self._display_reply("Theek hai, maine bolna rok diya.", speak=False)
            return

        self._busy = True
        self.chat_panel.add_message("user", message)
        self.floating.set_reply("Processing: " + message[:80])
        self.orbital.set_state("thinking")
        self.system_panel.set_assistant_state("thinking")
        self.center_state.setText("ANALYZING…")
        # Automation parsing may call the cloud LLM; keep it in a worker.
        worker = AutomationWorker(self.automation, message)
        worker.signals.result.connect(lambda result, original=message: self._automation_result(original, result))
        worker.signals.error.connect(lambda err: self._automation_error(message, err))
        self._track_worker(worker)
        worker.start()

    def _automation_result(self, original: str, result: Any) -> None:
        if result:
            self._display_reply(str(result), speak=True)
        else:
            worker = AIWorker(self.brain, original)
            worker.signals.result.connect(lambda value: self._display_reply(str(value), speak=True))
            worker.signals.error.connect(lambda err: self._display_reply("AI request failed: " + err, speak=False))
            self._track_worker(worker)
            worker.start()

    def _automation_error(self, message: str, error: str) -> None:
        log.error("Automation processing error for %r: %s", message, error)
        worker = AIWorker(self.brain, message)
        worker.signals.result.connect(lambda value: self._display_reply(str(value), speak=True))
        worker.signals.error.connect(lambda err: self._display_reply("Maaf kijiye, request process nahi ho payi: " + err, speak=False))
        self._track_worker(worker)
        worker.start()

    def _display_reply(self, reply: str, speak: bool = True) -> None:
        reply = reply or "Done."
        self.chat_panel.add_message("assistant", reply)
        self.floating.set_reply(reply)
        self.orbital.set_state("speaking" if speak and self.voice.synthesis_available else "idle")
        self.system_panel.set_assistant_state("standby")
        self.center_state.setText("CORE ONLINE")
        self._busy = False
        if speak and self.voice.synthesis_available:
            self._speak(reply)
        elif self._mic_on:
            QTimer.singleShot(250, self._queue_voice_listen)

    def _speak(self, text: str) -> None:
        # Generation tokens prevent a queued worker from starting speech again
        # after the user has already said STOP or pressed Escape.
        self.voice.stop_speaking()
        self._speech_generation += 1
        generation = self._speech_generation
        worker = FunctionWorker(self._speak_if_current, text, generation, name="TTSWorker")
        worker.signals.result.connect(lambda _result, g=generation: self._after_tts() if g == self._speech_generation else None)
        worker.signals.error.connect(lambda err: log.debug("TTS worker error: %s", err))
        self._track_worker(worker)
        worker.start()
        # If continuous voice mode is enabled, keep a short listener active
        # during playback so a spoken STOP can interrupt long replies.
        if self._mic_on and self.voice.recognition_available:
            QTimer.singleShot(180, self._queue_voice_listen)

    def _speak_if_current(self, text: str, generation: int) -> bool:
        if generation != self._speech_generation:
            return False
        return self.voice.speak(text)

    def _after_tts(self) -> None:
        self.orbital.set_state("listening" if self._mic_on else "idle")
        if self._mic_on:
            QTimer.singleShot(180, self._queue_voice_listen)

    def _track_worker(self, worker: QThread) -> None:
        self._workers.add(worker)
        worker.finished.connect(lambda w=worker: self._release_worker(w))

    def _release_worker(self, worker: QThread) -> None:
        self._workers.discard(worker)
        try:
            worker.deleteLater()
        except Exception:
            log.debug("Worker cleanup issue", exc_info=True)

    def _submit_header_command(self) -> None:
        value = self.command_input.text().strip()
        self.command_input.clear()
        if value:
            self.handle_user_message(value)

    def _set_mic_state(self, checked: bool) -> None:
        if self._mic_on == checked:
            return
        self._mic_on = checked
        self.chat_panel.set_mic_checked(checked)
        self.mic_pill.blockSignals(True); self.mic_pill.setChecked(checked); self.mic_pill.blockSignals(False)
        if hasattr(self, "call_button"):
            self.call_button.blockSignals(True)
            self.call_button.setChecked(checked)
            self.call_button.setText("END CALL" if checked else "CALL")
            self.call_button.blockSignals(False)
        self.mic_pill.setText("VOICE LIVE" if checked else "VOICE")
        self.floating.mic.blockSignals(True); self.floating.mic.setChecked(checked); self.floating.mic.blockSignals(False)
        self.floating.set_status("live" if checked else "standby")
        self.system_panel.set_voice_state("listening" if checked else "ready")
        self.live_chip.setText("◉ LIVE" if checked else "◉ STANDBY")
        if checked:
            self.orbital.set_state("listening")
            self.center_state.setText("CORE ONLINE")
            self.chat_panel.add_message("system", "Boliye, main sun raha hoon.")
            if self.voice.recognition_available:
                QTimer.singleShot(200, self._queue_voice_listen)
            else:
                self.chat_panel.add_message("system", "Microphone unavailable. Check PyAudio and Windows microphone permissions; typing remains available.")
        else:
            self.orbital.set_state("idle")
            self.center_state.setText("CORE ONLINE")
            self.voice.stop_speaking()
        self.system_panel.set_assistant_state("listening" if checked else "standby")

    def _queue_voice_listen(self) -> None:
        if not self._mic_on or self._closing:
            return
        if any(isinstance(w, VoiceWorker) and w.isRunning() for w in self._workers):
            return
        worker = VoiceWorker(self.voice)
        worker.signals.result.connect(self._voice_result)
        worker.signals.error.connect(lambda err: log.debug("Voice error: %s", err))
        self._track_worker(worker)
        worker.start()

    def _voice_result(self, text: Any) -> None:
        if not self._mic_on:
            return
        if text is None:
            self.system_panel.set_voice_state("error")
            QTimer.singleShot(500, self._queue_voice_listen)
            return
        spoken = str(text or "").strip()
        if self.voice.is_speaking:
            normalized = " ".join(spoken.lower().split()).strip(".!?, ")
            stop_words = {
                "stop", "stop speaking", "stop talking", "stop it", "stop now",
                "please stop", "stop please", "bas", "bas karo", "chup",
                "chup ho jao", "bolna band karo", "ruk jao", "ruko", "awaaz band",
            }
            if normalized in stop_words or normalized.startswith(("stop speaking ", "stop talking ", "bas karo ")):
                self.handle_user_message(spoken)
            else:
                # Ignore speech recognized from SAARTHI's own speaker output.
                QTimer.singleShot(100, self._queue_voice_listen)
            return
        if spoken:
            self.handle_user_message(spoken)
        else:
            QTimer.singleShot(120, self._queue_voice_listen)

    def _voice_loop_tick(self) -> None:
        if self._mic_on:
            self._queue_voice_listen()

    def _stop_voice(self) -> None:
        self._speech_generation += 1
        self.voice.stop_speaking()
        self._set_mic_state(False)
        if hasattr(self, "orbital"):
            self.orbital.set_state("idle")
        if hasattr(self, "system_panel"):
            self.system_panel.set_assistant_state("standby")

    def _toggle_floating(self) -> None:
        if self.floating.isVisible(): self.floating.hide()
        else: self.floating.show()

    def _show_main_window(self) -> None:
        self.showNormal(); self.raise_(); self.activateWindow()

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self)
        dialog.saved.connect(self._save_settings)
        dialog.exec()

    def _save_settings(self, values: dict[str, str]) -> None:
        env_path = Path(__file__).resolve().parents[1] / ".env"
        try:
            current: dict[str, str] = {}
            if env_path.exists():
                for line in env_path.read_text(encoding="utf-8").splitlines():
                    if "=" in line and not line.strip().startswith("#"):
                        key, value = line.split("=", 1); current[key.strip()] = value.strip().strip('"\'')
            current.update(values)
            env_path.write_text("# SAARTHI local configuration. Keep this file private.\n" + "".join(f"{key}={value}\n" for key, value in current.items()), encoding="utf-8")
            for key, value in values.items(): os.environ[key] = value
            self.brain.rebuild()
            # Recreate voice TTS setup to pick up changed ElevenLabs key.
            self.voice.stop_speaking()
            self.voice = VoiceSystem()
            self.automation.brain = self.brain
            self.automation.power_action_callback = lambda intent: self.power_confirmation_requested.emit(intent)
            self._refresh_provider_status()
            self.chat_panel.add_message("system", "Settings saved. AI providers and voice service reloaded.")
            QMessageBox.information(self, "Settings saved", "Settings were saved locally and services reloaded.")
        except Exception as exc:
            log.exception("Could not save settings")
            QMessageBox.critical(self, "Settings error", f"Could not save .env: {exc}")

    def _toggle_camera(self, checked: bool) -> None:
        if hasattr(self, "camera_action_button") and self.camera_action_button.isChecked() != checked:
            self.camera_action_button.blockSignals(True)
            self.camera_action_button.setChecked(checked)
            self.camera_action_button.blockSignals(False)
        if checked:
            if self.camera_worker and self.camera_worker.isRunning(): return
            self.camera_worker = CameraWorker(self)
            self.camera_worker.gesture.connect(self._on_gesture)
            self.camera_worker.camera_error.connect(self._camera_error)
            self.camera_worker.status.connect(self.system_panel.set_gesture_state)
            self.camera_worker.start()
        else:
            if self.camera_worker:
                self.camera_worker.stop()
                self.camera_worker.wait(1200)
            self.orbital.set_gesture(False)
            self.system_panel.set_gesture_state("Off")

    def _on_gesture(self, present: bool, zoom: float, hue: float) -> None:
        self.orbital.set_gesture(present, zoom, hue)
        if present:
            self.system_panel.set_gesture_state("Hand detected")

    def _camera_error(self, error: str) -> None:
        log.warning("Camera feature error: %s", error)
        self.system_panel.camera_button.blockSignals(True); self.system_panel.camera_button.setChecked(False); self.system_panel.camera_button.blockSignals(False)
        if hasattr(self, "camera_action_button"):
            self.camera_action_button.blockSignals(True); self.camera_action_button.setChecked(False); self.camera_action_button.blockSignals(False)
        QMessageBox.information(self, "Gesture camera unavailable", f"Camera gestures are optional and have been disabled.\n\n{error}\n\nInstall opencv-python and mediapipe, and check camera permissions.")

    def _set_windows_startup(self, enabled: bool) -> None:
        if os.name != "nt":
            self.chat_panel.add_message("system", "Windows startup settings are available only on Windows.")
            return
        try:
            import winreg
            run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    executable = sys.executable
                    script = str(Path(__file__).resolve().parents[1] / "main.py")
                    winreg.SetValueEx(key, "SAARTHI", 0, winreg.REG_SZ, f'"{executable}" "{script}"')
                else:
                    try: winreg.DeleteValue(key, "SAARTHI")
                    except FileNotFoundError: pass
            self.chat_panel.add_message("system", "Windows startup " + ("enabled." if enabled else "disabled."))
        except Exception as exc:
            log.exception("Startup registry modification failed")
            self.chat_panel.add_message("system", f"Startup setting could not be changed: {exc}")

    def _confirm_exit(self) -> None:
        answer = QMessageBox.question(self, "Exit SAARTHI", "Do you want to close SAARTHI completely?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._closing = True
            self.voice.stop_speaking()
            if self.camera_worker:
                self.camera_worker.stop(); self.camera_worker.wait(1000)
            self.floating.hide()
            QApplication.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._closing:
            event.accept(); return
        event.ignore()
        self.hide()
        self.floating.show()
        self.floating.set_status("mini mode")
        log.debug("Main window hidden; floating widget shown")

    def _shutdown_confirmed_action(self, intent: str) -> None:
        """UI-thread confirmation callback for OS power controls."""
        labels = {"shutdown": "shut down this computer", "restart": "restart this computer", "sleep": "put this computer to sleep"}
        answer = QMessageBox.warning(self, "Confirm power action", f"Are you sure you want to {labels[intent]}? Save your work first.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            self.chat_panel.add_message("system", "Power action cancelled.")
            return
        def perform() -> None:
            if os.name != "nt": raise RuntimeError("Power actions are Windows-only.")
            if intent == "shutdown": subprocess.run(["shutdown", "/s", "/t", "30"], check=False)
            elif intent == "restart": subprocess.run(["shutdown", "/r", "/t", "30"], check=False)
            else: subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], check=False)
        worker = FunctionWorker(perform, name=f"Power-{intent}")
        worker.signals.error.connect(lambda err: self.chat_panel.add_message("system", "Power request failed: " + err))
        self._track_worker(worker); worker.start()

    # Keep all user-visible power commands confirmable and on the GUI thread.
    def _route_power_action(self, intent: str) -> None:
        self._shutdown_confirmed_action(intent)

