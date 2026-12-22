"""
SAARTHI Screen Vision
---------------------
Visual helper for Windows desktop UI automation.

Features:
- Capture the current screen.
- Optional OCR using pytesseract to find visible labels and coordinates.
- Optional OpenCV template matching for known UI icons.
- Prefer Windows UI Automation (pywinauto/UIA) for named buttons.
- Click a visible WhatsApp Voice/Video call button when found.
- Click a visible "Skip ad" button only when that exact label is detected.
- Never reports that a call connected; it only reports whether a button was clicked.

Install optional dependencies:
    pip install pyautogui pillow pywinauto opencv-python pytesseract

For OCR, install the Tesseract OCR Windows application separately and make
sure tesseract.exe is on PATH (or set tesseract_cmd below).

Security/reliability:
- Keep the app window visible and unobstructed.
- UI labels and layouts can change; inspect the target before enabling clicks.
- Destructive or purchase/payment buttons are deliberately not automated.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger("saarthi.screen_vision")

try:
    import pyautogui
except Exception as exc:  # optional dependency
    pyautogui = None
    log.warning("pyautogui unavailable: %s", exc)

try:
    import pytesseract
    from pytesseract import Output
except Exception as exc:  # optional dependency
    pytesseract = None
    Output = None
    log.warning("pytesseract unavailable: %s", exc)

try:
    import cv2
    import numpy as np
except Exception as exc:  # optional dependency
    cv2 = None
    np = None
    log.warning("OpenCV unavailable: %s", exc)

try:
    from pywinauto import Desktop
except Exception as exc:  # optional dependency
    Desktop = None
    log.warning("pywinauto unavailable: %s", exc)


@dataclass
class ScreenMatch:
    text: str
    left: int
    top: int
    width: int
    height: int
    confidence: float = 0.0

    @property
    def center(self) -> tuple[int, int]:
        return (
            self.left + self.width // 2,
            self.top + self.height // 2,
        )


class ScreenVision:
    """Screen capture, OCR and conservative UI-button helper."""

    def __init__(
        self,
        *,
        ocr_enabled: bool = True,
        confidence: float = 55.0,
        click_delay: float = 0.25,
        tesseract_cmd: Optional[str] = None,
    ) -> None:
        self.ocr_enabled = bool(ocr_enabled)
        self.confidence = float(confidence)
        self.click_delay = max(0.0, float(click_delay))
        self.last_error = ""

        if pytesseract is not None and tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

        self.available = pyautogui is not None
        log.debug(
            "ScreenVision initialized: screenshot=%s OCR=%s UIA=%s OpenCV=%s",
            self.available,
            pytesseract is not None,
            Desktop is not None,
            cv2 is not None,
        )

    def screenshot(self):
        """Return a PIL screenshot, or None if screen capture is unavailable."""
        if pyautogui is None:
            self.last_error = "pyautogui is not installed"
            return None
        try:
            return pyautogui.screenshot()
        except Exception as exc:
            self.last_error = str(exc)
            log.exception("Screenshot failed")
            return None

    @staticmethod
    def _normalise(text: str) -> str:
        return " ".join(str(text or "").lower().strip().split())

    def find_text(self, target: str, *, exact: bool = False) -> Optional[ScreenMatch]:
        """
        Find a visible text label via OCR and return its screen rectangle.
        OCR must be installed and configured for this method to work.
        """
        if pytesseract is None or not self.ocr_enabled:
            self.last_error = "OCR unavailable; install pytesseract and Tesseract OCR"
            return None

        image = self.screenshot()
        if image is None:
            return None

        try:
            data = pytesseract.image_to_data(
                image,
                output_type=Output.DICT,
                config="--psm 11",
            )
            target_norm = self._normalise(target)
            words = []
            for i, raw in enumerate(data.get("text", [])):
                word = self._normalise(raw)
                if not word:
                    continue
                try:
                    conf = float(data["conf"][i])
                except (ValueError, TypeError, KeyError):
                    conf = 0.0
                if conf < self.confidence:
                    continue
                words.append(
                    {
                        "text": word,
                        "left": int(data["left"][i]),
                        "top": int(data["top"][i]),
                        "width": int(data["width"][i]),
                        "height": int(data["height"][i]),
                        "conf": conf,
                    }
                )

            # OCR can split "Skip ad" into two word boxes. Build short phrases
            # from words on approximately the same line.
            for start, item in enumerate(words):
                phrase = item["text"]
                left = item["left"]
                top = item["top"]
                right = left + item["width"]
                bottom = top + item["height"]
                confs = [item["conf"]]
                for nxt in words[start + 1 : start + 5]:
                    if abs(nxt["top"] - top) > max(12, item["height"]):
                        continue
                    phrase += " " + nxt["text"]
                    left = min(left, nxt["left"])
                    top = min(top, nxt["top"])
                    right = max(right, nxt["left"] + nxt["width"])
                    bottom = max(bottom, nxt["top"] + nxt["height"])
                    confs.append(nxt["conf"])

                    phrase_norm = self._normalise(phrase)
                    matched = (
                        phrase_norm == target_norm
                        if exact
                        else target_norm in phrase_norm
                    )
                    if matched:
                        return ScreenMatch(
                            text=phrase,
                            left=left,
                            top=top,
                            width=right - left,
                            height=bottom - top,
                            confidence=sum(confs) / len(confs),
                        )

                phrase_norm = self._normalise(item["text"])
                if (phrase_norm == target_norm if exact else target_norm in phrase_norm):
                    return ScreenMatch(
                        text=item["text"],
                        left=item["left"],
                        top=item["top"],
                        width=item["width"],
                        height=item["height"],
                        confidence=item["conf"],
                    )

            self.last_error = f"Visible label not found: {target}"
            return None
        except Exception as exc:
            self.last_error = str(exc)
            log.exception("OCR search failed")
            return None

    def click_match(self, match: ScreenMatch, *, double: bool = False) -> bool:
        """Click the center of an OCR match, with a short settle delay."""
        if pyautogui is None or match is None:
            return False
        try:
            x, y = match.center
            pyautogui.moveTo(x, y, duration=0.12)
            time.sleep(self.click_delay)
            if double:
                pyautogui.doubleClick(x, y)
            else:
                pyautogui.click(x, y)
            time.sleep(self.click_delay)
            log.info("Clicked OCR target %r at (%d, %d)", match.text, x, y)
            return True
        except Exception as exc:
            self.last_error = str(exc)
            log.exception("OCR click failed")
            return False

    def click_visible_label(
        self,
        label: str,
        *,
        exact: bool = False,
        require_confirmation: bool = False,
    ) -> bool:
        """
        Click a label only when OCR finds it. If require_confirmation is True,
        this method only locates the target and returns False; callers should
        display a confirmation dialog and call click_match after approval.
        """
        match = self.find_text(label, exact=exact)
        if match is None:
            log.warning("Cannot click %r: %s", label, self.last_error)
            return False
        if require_confirmation:
            log.info("Found %r at %s; confirmation required", label, match.center)
            return False
        return self.click_match(match)

    def _uia_click_button(self, name_candidates: tuple[str, ...],
                          window_keyword: Optional[str] = None) -> tuple[bool, str]:
        """Find and click an enabled named UIA button."""
        if Desktop is None:
            return False, "pywinauto/UIA is not installed"
        try:
            windows = Desktop(backend="uia").windows()
            for window in windows:
                try:
                    title = window.window_text() or ""
                    if window_keyword and window_keyword.lower() not in title.lower():
                        continue
                    for button in window.descendants(control_type="Button"):
                        try:
                            name = (button.window_text() or "").strip()
                            if not name or not button.is_enabled():
                                continue
                            normalized = self._normalise(name)
                            if any(
                                self._normalise(candidate) == normalized
                                for candidate in name_candidates
                            ):
                                window.set_focus()
                                button.click_input()
                                time.sleep(self.click_delay)
                                log.info("Clicked UIA button %r in %r", name, title)
                                return True, f"Clicked button: {name}"
                        except Exception:
                            continue
                except Exception:
                    continue
            return False, "No matching enabled UI Automation button found"
        except Exception as exc:
            log.exception("UIA button lookup failed")
            return False, str(exc)

    def whatsapp_call_button(self, call_type: str = "voice") -> tuple[bool, str]:
        """
        Click a visible WhatsApp call button if UI Automation exposes it.

        This only initiates the button action. It does not assert that the
        call connected. Contact selection must be completed beforehand.
        """
        kind = self._normalise(call_type)
        if kind not in {"voice", "video"}:
            return False, "call_type must be 'voice' or 'video'"

        candidates = (
            ("Voice call", "Voice call button", "Audio call")
            if kind == "voice"
            else ("Video call", "Video call button")
        )
        ok, detail = self._uia_click_button(
            candidates,
            window_keyword="WhatsApp",
        )

        if ok:
            return True, (
                f"{detail}. Check WhatsApp to confirm the call started; "
                "this does not verify connection."
            )

        # OCR fallback can locate a visible label; do not blindly click an
        # ambiguous icon or assume the call succeeded.
        label = "Voice call" if kind == "voice" else "Video call"
        match = self.find_text(label)
        if match is not None:
            if self.click_match(match):
                return True, (
                    f"Clicked visible {label} label. "
                    "Check WhatsApp to confirm the call started."
                )

        return False, (
            f"Could not safely locate the WhatsApp {label} button. "
            f"{detail}. Open the intended chat/call screen and retry."
        )

    def skip_visible_ad(self) -> tuple[bool, str]:
        """
        Click an explicitly visible 'Skip ad' / 'Skip Ads' label.
        Does not click ad content, purchase buttons, or arbitrary close icons.
        """
        labels = ("Skip ad", "Skip ads", "Skip Ads", "Skip Ad")
        for label in labels:
            match = self.find_text(label, exact=False)
            if match is not None:
                if self.click_match(match):
                    return True, f"Clicked visible '{label}' control."
        return False, (
            "No visible 'Skip ad' button was detected. "
            "Some ads do not offer a skip control or require waiting."
        )

    def click_template(
        self,
        template_path: str,
        *,
        threshold: float = 0.88,
    ) -> tuple[bool, str]:
        """
        Optional OpenCV template matching. Template must be a small screenshot
        crop of the exact button/icon at a similar display scale.
        """
        if cv2 is None or np is None or pyautogui is None:
            return False, "OpenCV or pyautogui is unavailable"

        if not os.path.isfile(template_path):
            return False, f"Template file does not exist: {template_path}"

        try:
            screen = self.screenshot()
            if screen is None:
                return False, self.last_error

            screen_rgb = np.array(screen.convert("RGB"))
            screen_gray = cv2.cvtColor(screen_rgb, cv2.COLOR_RGB2GRAY)
            template = cv2.imread(template_path, cv2.IMREAD_GRAYSCALE)
            if template is None:
                return False, "Could not read template image"

            th, tw = template.shape[:2]
            sh, sw = screen_gray.shape[:2]
            if th > sh or tw > sw:
                return False, "Template is larger than the screen"

            result = cv2.matchTemplate(
                screen_gray, template, cv2.TM_CCOEFF_NORMED
            )
            _, score, _, point = cv2.minMaxLoc(result)
            if score < float(threshold):
                return False, f"Template confidence too low: {score:.2f}"

            match = ScreenMatch(
                text=os.path.basename(template_path),
                left=int(point[0]),
                top=int(point[1]),
                width=int(tw),
                height=int(th),
                confidence=float(score) * 100,
            )
            if self.click_match(match):
                return True, f"Clicked template match (confidence {score:.2f})"
            return False, "Template found but click failed"
        except Exception as exc:
            log.exception("Template matching failed")
            return False, str(exc)
