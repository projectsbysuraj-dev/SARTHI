"""Windows desktop automation, isolated from the Qt event loop."""
from __future__ import annotations

import datetime as _dt
import logging
import os
import re
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

log = logging.getLogger(__name__)

APP_MAP = {
    "notepad": "notepad.exe", "notepad++": "notepad++.exe", "calculator": "calc.exe",
    "calc": "calc.exe", "chrome": "chrome", "google chrome": "chrome", "edge": "msedge",
    "microsoft edge": "msedge", "brave": "brave", "firefox": "firefox", "file explorer": "explorer.exe",
    "explorer": "explorer.exe", "settings": "ms-settings:", "paint": "mspaint.exe",
    "cmd": "cmd.exe", "command prompt": "cmd.exe", "powershell": "powershell.exe",
    "vscode": "code", "vs code": "code", "visual studio code": "code", "telegram": "telegram.exe",
    "whatsapp": "whatsapp:", "spotify": "spotify:", "task manager": "taskmgr.exe",
}


class AutomationManager:
    """Interpret commands and launch automation in daemon threads.

    The UI calls `try_handle` from a worker thread. All actions that affect desktop UI
    are dispatched to additional daemon threads so a voice/AI worker never stalls.
    """
    def __init__(self, brain: Any | None = None) -> None:
        self.brain = brain
        self.pending_call_name = False
        self.pending_call_type = "voice"
        self._last_action = ""
        self.power_action_callback = None
        self._lock = threading.RLock()

    def try_handle(self, text: str) -> str | None:
        text = (text or "").strip()
        if not text:
            return None
        with self._lock:
            if self.pending_call_name:
                self.pending_call_name = False
                contact = self._clean_contact(text)
                return self._start_async(self._whatsapp_call, contact, self.pending_call_type,
                                         message=f"WhatsApp {self.pending_call_type} call requested for {contact}.")

        # Deterministic local commands run before the LLM so basic file and
        # Notepad requests work even when the API is offline or mis-parses them.
        direct = self._direct_natural_match(text)
        if direct:
            intent, params = direct
            try:
                return self._execute_intent(intent, params)
            except Exception as exc:
                log.exception("Direct command failed: %s", text)
                return f"Action complete nahi hui: {exc}"

        parsed = {"intent": "none", "params": {}}
        if self.brain:
            try:
                parsed = self.brain.parse_command(text)
            except Exception:
                log.exception("AI command parser failed; trying offline command matcher")
        intent = parsed.get("intent", "none") if isinstance(parsed, dict) else "none"
        params = parsed.get("params", {}) if isinstance(parsed, dict) else {}
        if intent and intent != "none":
            try:
                return self._execute_intent(intent, params)
            except Exception as exc:
                log.exception("Intent dispatch failed: %s %s", intent, params)
                return f"Command samajh aaya, lekin action complete nahi hua: {exc}"
        fallback = self._legacy_match(text)
        if fallback:
            intent, params = fallback
            try:
                return self._execute_intent(intent, params)
            except Exception as exc:
                log.exception("Legacy command failed")
                return f"Action failed: {exc}"
        return None

    def _execute_intent(self, intent: str, params: dict[str, Any]) -> str | None:
        log.debug("Executing intent=%s params=%s", intent, params)
        if intent == "notepad_write":
            text = str(params.get("text", "")).strip()
            if not text:
                return "Notepad mein kya likhna hai?"
            return self._start_async(self._notepad_write, text, message="Notepad opened and text entered.")
        if intent == "file_create":
            name = str(params.get("name", "")).strip()
            location = str(params.get("location", "Desktop")).strip() or "Desktop"
            if not name:
                return "File ka naam bataiye."
            return self._start_async(self._file_create, name, location, message="File created.")
        if intent == "file_write":
            name = str(params.get("name", "")).strip()
            location = str(params.get("location", "Documents")).strip() or "Documents"
            content = str(params.get("content", ""))
            if not name or not content.strip():
                return "File ka naam, location aur kya likhna hai bataiye."
            return self._start_async(self._file_write, name, location, content, message="File written.")
        if intent == "folder_delete":
            name = str(params.get("name", "")).strip()
            location = str(params.get("location", "")).strip()
            if not name:
                return "Folder ka naam bataiye."
            if not location:
                return self._start_async(self._folder_delete_anywhere, name, message=f"Folder '{name}' ko common folders mein dhoondh raha hoon.")
            return self._start_async(self._folder_delete, name, location, message="Folder moved to Recycle Bin.")
        if intent == "open_app":
            app = str(params.get("app", "")).strip()
            if not app:
                return "Kaunsa app kholna hai? App ka naam bataiye."
            return self._start_async(self._open_app, app, message=f"Opening {app}.")
        if intent == "whatsapp_message":
            contact, message = str(params.get("contact", "")).strip(), str(params.get("message", "")).strip()
            if not contact or not message:
                return "Message bhejne ke liye contact aur message dono chahiye."
            return self._start_async(self._whatsapp_message, contact, message, message=f"WhatsApp message to {contact} queued. Please verify it was sent.")
        if intent == "whatsapp_call":
            contact = str(params.get("contact", "")).strip()
            call_type = "video" if str(params.get("call_type", "voice")).lower().startswith("v") else "voice"
            if not contact:
                with self._lock:
                    self.pending_call_name = True
                    self.pending_call_type = call_type
                return f"Kisko {call_type} call karna hai? Naam bataiye."
            return self._start_async(self._whatsapp_call, self._clean_contact(contact), call_type, message=f"WhatsApp {call_type} call to {contact} requested. Check WhatsApp to confirm it started.")
        if intent == "youtube_play":
            query = str(params.get("query", "")).strip()
            if not query:
                return "YouTube par kya play karna hai?"
            return self._start_async(self._youtube_play, query, message=f"Searching YouTube for {query}.")
        if intent == "google_search":
            query = str(params.get("query", "")).strip()
            if not query:
                return "Kya search karna hai?"
            return self._start_async(self._google_search, query, message=f"Searching the web for {query}.")
        if intent == "time":
            return f"Abhi { _dt.datetime.now().strftime('%I:%M %p') } ho rahe hain."
        if intent == "date":
            return f"Aaj { _dt.datetime.now().strftime('%A, %d %B %Y') } hai."
        if intent == "weather":
            query = str(params.get("query", "weather near me")).strip() or "weather near me"
            return self._start_async(self._google_search, query, message=f"Opening current weather results for {query}.")
        if intent in {"volume_up", "volume_down", "volume_mute"}:
            return self._start_async(self._change_volume, intent, message={"volume_up":"Volume badha raha hoon.", "volume_down":"Volume kam kar raha hoon.", "volume_mute":"Volume toggle kar raha hoon."}[intent])
        if intent in {"brightness_up", "brightness_down"}:
            return self._start_async(self._change_brightness, intent, message="Brightness adjustment requested.")
        if intent in {"shutdown", "restart", "sleep"}:
            return self._start_async(self._power_action, intent, message=f"{intent.capitalize()} request ready. The app will ask for confirmation before it runs.")
        if intent == "cancel_power":
            return self._start_async(self._cancel_power, message="Pending shutdown/restart cancelled if one was scheduled.")
        if intent == "write_note":
            note = str(params.get("note", "")).strip()
            title = str(params.get("title", "Note")).strip() or "Note"
            if not note:
                return "Note mein kya likhna hai?"
            return self._start_async(self._write_note, note, title, message="Note file banane ki request process ho rahi hai.")
        if intent == "folder_create":
            name = str(params.get("name", "")).strip()
            parent = str(params.get("parent", "")).strip()
            if not name:
                return "Folder ka naam bataiye."
            return self._start_async(self._folder_create, name, parent, message=f"Folder '{name}' create karne ki request.")
        if intent == "folder_open":
            path = str(params.get("path", "")).strip()
            name = str(params.get("name", "")).strip()
            parent = str(params.get("parent", "")).strip()
            return self._start_async(self._folder_open, path, name, parent, message="Folder open karne ki request.")
        if intent == "file_open":
            path = str(params.get("path", "")).strip()
            name = str(params.get("name", "")).strip()
            location = str(params.get("location", "")).strip()
            return self._start_async(self._file_open, path, name, location, message=f"'{name or path}' open karne ki request.")
        if intent == "file_delete":
            name = str(params.get("name", "")).strip()
            location = str(params.get("location", "")).strip()
            if not name:
                return "Kaunsi file delete karni hai? File ka naam batayein."
            if not location:
                return self._start_async(self._file_delete_anywhere, name, message=f"'{name}' ko common folders mein dhoondh raha hoon.")
            return self._start_async(self._file_delete, name, location, message=f"'{name}' ko {location} se Recycle Bin mein bhejne ki request.")
        if intent == "file_rename":
            old_name = str(params.get("old_name", "")).strip()
            new_name = str(params.get("new_name", "")).strip()
            location = str(params.get("location", "")).strip()
            if not old_name or not new_name or not location:
                return "Old name, new name aur folder location batayein."
            return self._start_async(self._file_rename, old_name, new_name, location, message=f"'{old_name}' ka naam '{new_name}' karne ki request.")
        if intent in {"file_copy", "file_move"}:
            name = str(params.get("name", "")).strip()
            source = str(params.get("source", "")).strip()
            destination = str(params.get("destination", "")).strip()
            if not name or not source or not destination:
                return "File name, source aur destination folder tino batayein."
            func = self._file_copy if intent == "file_copy" else self._file_move
            action = "copy" if intent == "file_copy" else "move"
            return self._start_async(func, name, source, destination, message=f"'{name}' ko {source} se {destination} mein {action} karne ki request.")
        if intent == "list_files":
            location = str(params.get("location", "")).strip()
            if not location:
                return "Kis folder ki files dikhani hain? Example: list files in Downloads."
            return self._list_files(location)
        if intent == "search_files":
            keyword = str(params.get("keyword", "")).strip()
            location = str(params.get("location", "")).strip()
            if not keyword or not location:
                return "Search keyword aur folder location batayein. Example: search invoice in Documents."
            return self._search_files(keyword, location)
        if intent == "set_language":
            language = str(params.get("language", "hinglish")).lower()
            language = "english" if language.startswith("en") else "hinglish"
            if self.brain:
                self.brain.set_language(language)
            return "Language set to English." if language == "english" else "Theek hai, ab Hinglish mein baat karenge."
        if intent == "help":
            return "Aap apps khol sakte hain, WhatsApp message/call, YouTube, web search, volume/brightness, notes aur folders control kar sakte hain. Shutdown/restart ke liye confirmation zaroori hai."
        return None

    def _start_async(self, func, *args, message: str = "Action started.") -> str:
        """Run inside the caller's worker thread and return the real result.

        AutomationWorker already runs off the Qt UI thread. Spawning another
        daemon thread here used to discard errors/results, making file commands
        appear successful while silently failing.
        """
        try:
            log.debug("Automation start: %s args=%r", getattr(func, "__name__", func), args)
            result = func(*args)
            log.debug("Automation result: %r", result)
            if isinstance(result, str) and result.strip():
                return result
            return message.replace(" requested.", " attempted.").replace(" request.", " complete.") if result is None else str(result)
        except Exception as exc:
            log.exception("Automation failed in %s", getattr(func, "__name__", func))
            return f"Action failed: {exc}"

    def _direct_natural_match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        """Offline patterns for common English/Hinglish desktop commands."""
        s = re.sub(r"\s+", " ", (text or "").strip())
        low = s.lower().strip(" .!?")

        # Deterministic WhatsApp messages: handle this before the LLM so contact/message
        # are not accidentally swapped or replaced with the assistant's own chat.
        wa_patterns = [
            r"^(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+(?:ko|k[oō])\s+(?:message|msg|text)\s+(?:karo|kar do|bhejo|send karo|likho)\s+(?:ki\s+)?(.+)$",
            r"^(?:whatsapp\s+(?:par|pe)\s+)?(?:message|msg|text)\s+(?:karo|bhejo|send karo)\s+(.+?)\s+(?:ko|to)\s+(?:ki\s+)?(.+)$",
            r"^(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+ko\s+(.+?)\s+(?:message|msg)\s+(?:kar do|kr do|karo|kr|bhejo|send karo)$",
            r"^(?:whatsapp\s+(?:par|pe)\s+)?(.+?)\s+(?:message|msg)\s+(?:kar do|kr do|karo|kr|bhejo|send karo)\s+(.+)$",
            r"^(?:whatsapp\s+(?:par|pe)\s+)?(?:bolta hu ki|bol do ki|message kar do ki)\s*(.+?)\s+(?:ko|ke liye)\s+(.+)$",
        ]
        for pattern in wa_patterns:
            wm = re.match(pattern, s, re.I)
            if wm:
                a, b = wm.group(1).strip(), wm.group(2).strip().strip('\"\'')
                # Pattern 2 reverses the groups; normalize common "message Saurav ko hello" form.
                if re.match(r"^(?:message|msg|text)$", a, re.I):
                    continue
                if a.lower() in {"hello", "hi", "hey", "good morning", "good night"} and b:
                    a, b = b, a
                if a and b and len(a) < 80:
                    return "whatsapp_message", {"contact": a, "message": b}

        # Notepad + writing: prioritize this before generic open-app patterns.
        m = re.match(r"^(?:please )?(?:open|launch|kholo|khol do)\s+notepad\s+(?:and|aur|then|phir)\s+(?:write|type|likho|likh do)\s+(.+)$", s, re.I)
        if not m:
            m = re.match(r"^(?:please )?(?:write|type|likho|likh do)\s+(.+?)\s+(?:in|inside)\s+notepad$", s, re.I)
        if m:
            request = m.group(1).strip().strip('"\'')
            if re.search(r"\b(poem|shayari|kavita|poetry)\b", request, re.I):
                content = ("A Little Poem\n\nThe morning light begins to glow,\n"
                           "A gentle breeze starts to blow.\nWith every step, with every day,\n"
                           "We find a brighter, kinder way.\n")
            elif request.lower() in {"anything", "something", "kuch bhi", "kuch likh do", "anything you want"}:
                content = "Hello! This note was written by SAARTHI.\nHave a wonderful day!\n"
            else:
                content = request + "\n"
            return "notepad_write", {"text": content}

        # File/folder commands in natural English and Hinglish. Resolve the
        # requested destination explicitly (Desktop/Downloads/Documents/etc.).
        location_alias = r"(?:desktop|downloads?|documents?|pictures?|music|videos?|home|[A-Za-z]:\\[^,]+)"

        # Examples: "bot.py file banao desktop pe save kar do",
        # "create file bot.py in Downloads", "desktop par file bot.py banao".
        m = re.match(
            r"^(?:please )?(?:create|make|banao|bana do|new)\s+(?:a )?(?:new )?file\s+(.+?)\s+(?:on|in|inside|at)\s+(desktop|downloads?|documents?|pictures?|music|videos?|home)(?:\s+(?:folder|par|pe|mein|me|mein save kar do|save kar do))?$",
            s, re.I,
        )
        if m:
            return "file_create", {"name": m.group(1).strip().strip('\"\''), "location": m.group(2).strip()}
        m = re.match(
            r"^(?:please )?(?:create|make|banao|bana do)\s+(?:a )?(.+?\.[A-Za-z0-9]{1,10})\s+(?:file )?(?:and )?(?:save|store)\s+(?:it )?(?:on|in|to)\s+(desktop|downloads?|documents?|pictures?|music|videos?|home)(?:\s+(?:folder|par|pe|mein|me))?$",
            s, re.I,
        )
        if m:
            return "file_create", {"name": m.group(1).strip().strip('\"\''), "location": m.group(2).strip()}
        m = re.match(
            r"^(?:please )?(?:create|make|banao|bana do)\s+(?:a )?(?:new )?folder\s+(?:named |called |naam se )?(.+?)\s+(?:on|in|at)\s+(desktop|downloads?|documents?|pictures?|music|videos?|home)(?:\s+(?:par|pe|mein|me))?$",
            s, re.I,
        )
        if m:
            return "folder_create", {"name": m.group(1).strip().strip('\"\''), "parent": m.group(2).strip()}
        # Alternate Hindi order: "folder Projects banao desktop pe".
        m = re.match(
            r"^(?:ek )?(?:new )?folder\s+(.+?)\s+(?:banao|bana do|create karo)\s+(desktop|downloads?|documents?|pictures?|home)\s+(?:par|pe|mein|me)$",
            s, re.I,
        )
        if m:
            return "folder_create", {"name": m.group(1).strip().strip('\"\''), "parent": m.group(2).strip()}
        # Hindi word order: "desktop pe folder Projects banao".
        m = re.match(
            r"^(desktop|downloads?|documents?|pictures?|home)\s+(?:par|pe|mein|me)\s+(?:ek )?(?:new )?folder\s+(.+?)\s+(?:banao|bana do|create kar do|create karo)$",
            s, re.I,
        )
        if m:
            return "folder_create", {"name": m.group(2).strip().strip('\"\''), "parent": m.group(1).strip()}
        # "bot.py file banao desktop pe save kar do".
        m = re.match(
            r"^(?:please )?(?:ek )?([\w .-]+\.[A-Za-z0-9]{1,10})\s+(?:file )?(?:banao|bana do|create karo)(?:\s+(?:desktop|downloads?|documents?)\s+(?:par|pe|mein|me))?(?:\s+(?:save|save krdo|save kar do|save kar dena|save kar dena|krdo|kar do))?$",
            s, re.I,
        )
        if m:
            loc = re.search(r"\b(desktop|downloads?|documents?)\b", low)
            return "file_create", {"name": m.group(1).strip(), "location": loc.group(1) if loc else "Desktop"}

        # Delete folder/file with an optional known location.
        m = re.match(
            r"^(?:please )?(?:delete|remove|hatao|mita do|delete kar do)\s+(?:the )?folder\s+(.+?)\s+(?:from|in|inside|on)\s+(desktop|downloads?|documents?|pictures?|home)$",
            s, re.I,
        )
        if not m:
            m = re.match(
                r"^(?:please )?(?:delete|remove|hatao|mita do|delete kar do)\s+(?:the )?folder\s+(.+?)\s+(desktop|downloads?|documents?|pictures?|home)\s+(?:par|pe|mein|me)$",
                s, re.I,
            )
        if m:
            return "folder_delete", {"name": m.group(1).strip().strip('\\\"\\\''), "location": m.group(2).strip()}
        m = re.match(
            r"^(?:please )?(?:delete|remove|hatao|mita do|delete kar do)\s+(?:the )?folder\s+(.+)$",
            s, re.I,
        )
        if m:
            return "folder_delete", {"name": m.group(1).strip().strip('\\\"\\\''), "location": ""}

        m = re.match(
            r"^(?:please )?(?:delete|remove|hatao|mita do)\s+(?:the )?file\s+(.+?)\s+(?:from|in|inside|on)\s+(desktop|downloads?|documents?|pictures?|home)$",
            s, re.I,
        )
        if not m:
            m = re.match(
                r"^(?:please )?(?:delete|remove|hatao|mita do)\s+(?:the )?file\s+(.+?)\s+(desktop|downloads?|documents?|pictures?|home)\s+(?:par|pe|mein|me)$",
                s, re.I,
            )
        if m:
            return "file_delete", {"name": m.group(1).strip().strip('\\\"\\\''), "location": m.group(2).strip()}
        m = re.match(
            r"^(?:please )?(?:delete|remove|hatao|mita do)\s+(?:the )?file\s+(.+)$",
            s, re.I,
        )
        if m:
            return "file_delete", {"name": m.group(1).strip().strip('\\\"\\\''), "location": ""}

        # Create folder/file, including optional common folder location.
        m = re.match(r"^(?:please )?(?:create|make|banao|bana do)\s+(?:a )?folder\s+(?:named |called |naam se )?(.+?)(?:\s+(?:in|inside|under|at)\s+(.+))?$", s, re.I)
        if m:
            return "folder_create", {"name": m.group(1).strip().strip('"\''), "parent": (m.group(2) or "Documents").strip()}
        m = re.match(r"^(?:please )?(?:create|make|banao|bana do)\s+(?:a )?file\s+(?:named |called |naam se )?(.+?)(?:\s+(?:in|inside|under|at)\s+(.+))?$", s, re.I)
        if m:
            return "file_create", {"name": m.group(1).strip().strip('"\''), "location": (m.group(2) or "Documents").strip()}

        # Natural delete forms; actual deletion goes to Windows Recycle Bin.
        m = re.match(r"^(?:please )?(?:delete|remove|hatao|mita do|delete kar do)\s+(?:the )?file\s+(.+?)\s+(?:from|in|inside|in folder)\s+(.+)$", s, re.I)
        if m:
            return "file_delete", {"name": m.group(1).strip().strip('"\''), "location": m.group(2).strip()}
        m = re.match(r"^(?:please )?(?:delete|remove|hatao|mita do)\s+(?:the )?folder\s+(.+?)(?:\s+(?:from|in|inside)\s+(.+))?$", s, re.I)
        if m:
            return "folder_delete", {"name": m.group(1).strip().strip('"\''), "location": (m.group(2) or "Documents").strip()}

        m = re.match(r"^(?:open|kholo|khol do)\s+(?:the )?file\s+(.+?)\s+(?:from|in|inside)\s+(.+)$", s, re.I)
        if m:
            return "file_open", {"name": m.group(1).strip().strip('"\''), "location": m.group(2).strip()}
        m = re.match(r"^(?:open|kholo|khol do)\s+(?:the )?file\s+(.+?)\s+(?:from|in|inside)\s+(.+)$", s, re.I)
        if m:
            return "file_open", {"name": m.group(1).strip().strip('\"\''), "location": m.group(2).strip()}
        m = re.match(r"^(?:open|kholo|khol do)\s+(?:the )?file\s+(.+)$", s, re.I)
        if m:
            return "file_open", {"name": m.group(1).strip().strip('\"\''), "location": ""}
        m = re.match(r"^(?:open|kholo|khol do)\s+(?:the )?folder\s+(.+?)(?:\s+(?:from|in|inside|on)\s+(.+))?$", s, re.I)
        if m:
            return "folder_open", {"path": "", "name": m.group(1).strip().strip('\"\''), "parent": (m.group(2) or "").strip()}
        m = re.match(r"^(?:list|show|dikhao)\s+(?:the )?files\s+(?:in|inside|of)\s+(.+)$", s, re.I)
        if m:
            return "list_files", {"location": m.group(1).strip()}
        m = re.match(r"^(?:search|find|dhundo|dhoondo)\s+(.+?)\s+(?:in|inside|under)\s+(.+)$", s, re.I)
        if m:
            return "search_files", {"keyword": m.group(1).strip(), "location": m.group(2).strip()}
        m = re.match(r"^rename\s+file\s+(.+?)\s+to\s+(.+?)\s+in\s+(.+)$", s, re.I)
        if m:
            return "file_rename", {"old_name": m.group(1).strip(), "new_name": m.group(2).strip(), "location": m.group(3).strip()}
        m = re.match(r"^(copy|move)\s+file\s+(.+?)\s+from\s+(.+?)\s+to\s+(.+)$", s, re.I)
        if m:
            return ("file_copy" if m.group(1).lower() == "copy" else "file_move"), {"name": m.group(2).strip(), "source": m.group(3).strip(), "destination": m.group(4).strip()}

        # Natural stop phrases are handled by MainWindow, but avoid sending them to AI.
        return None

    @staticmethod
    def _windows() -> bool:
        return os.name == "nt"

    def _open_app(self, app: str) -> None:
        import shutil
        app_norm = app.strip().lower()
        target = APP_MAP.get(app_norm, app)
        log.debug("Open app: %s => %s", app, target)
        if target.endswith(":"):
            try:
                os.startfile(target)  # type: ignore[attr-defined]
                return
            except Exception:
                log.debug("os.startfile URI failed for %s", target, exc_info=True)
                if target == "whatsapp:":
                    webbrowser.open("https://web.whatsapp.com/")
                    return
                if target == "spotify:":
                    webbrowser.open("https://open.spotify.com/")
                    return
        if target in ("chrome", "brave", "msedge", "firefox", "code"):
            executable = shutil.which(target)
            if executable:
                subprocess.Popen([executable], close_fds=True)
                return
        try:
            if self._windows():
                os.startfile(target)  # type: ignore[attr-defined]
                return
        except Exception:
            log.debug("startfile failed for target %s", target, exc_info=True)
        try:
            subprocess.Popen([target], shell=False, close_fds=True)
            return
        except Exception as exc:
            log.debug("Direct app launch failed: %s", exc, exc_info=True)
        if self._windows():
            import pyautogui, pyperclip
            pyautogui.press("win")
            time.sleep(0.4)
            pyperclip.copy(app)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.4)
            pyautogui.press("enter")
            return
        raise RuntimeError(f"Couldn't find or launch '{app}'.")

    @staticmethod
    def _clean_contact(contact: str) -> str:
        return re.sub(r"\s+", " ", contact.strip()).strip(" .,!?")

    def _whatsapp_open(self) -> None:
        try:
            if self._windows():
                os.startfile("whatsapp:")  # type: ignore[attr-defined]
            else:
                webbrowser.open("https://web.whatsapp.com/")
        except Exception:
            log.debug("WhatsApp URI failed; opening WhatsApp Web", exc_info=True)
            webbrowser.open("https://web.whatsapp.com/")
        time.sleep(3.0)

    def _whatsapp_message(self, contact: str, message: str) -> str:
        """Open the actual WhatsApp chat, verify its title, then send the message.

        Never paste into whichever chat happened to be open: that was the cause of
        messages going to the user's own chat. If contact selection cannot be
        verified, stop instead of sending to the wrong person.
        """
        import pyautogui
        import pyperclip
        contact = self._clean_contact(contact)
        if not contact or not message.strip():
            return "Contact aur message dono chahiye."

        # A phone number can be addressed unambiguously by WhatsApp Web. Names are
        # resolved through the in-app new-chat/search flow.
        digits = re.sub(r"\D", "", contact)
        is_phone = len(digits) >= 10 and len(digits) >= len(contact.replace("+", "").replace(" ", "").replace("-", "")) - 1
        if is_phone:
            # Open a direct chat by number; WhatsApp requires country code.
            url = f"https://web.whatsapp.com/send?phone={digits}&text={quote_plus(message)}"
            webbrowser.open(url)
            time.sleep(5.0)
            return f"WhatsApp Web par {contact} ka chat khola hai aur message draft kiya hai. Login/chat verify karke Send karein."

        self._whatsapp_open()
        time.sleep(1.0)
        try:
            from pywinauto import Desktop
            windows = Desktop(backend="uia").windows(title_re=r".*WhatsApp.*")
            win = windows[0] if windows else None
            if win:
                try:
                    win.set_focus()
                except Exception:
                    pass
                # Prefer an accessible search/new-chat control over Ctrl+F (browser find).
                search_control = None
                for control in win.descendants():
                    try:
                        title = (control.window_text() or "").strip().lower()
                        auto_id = (control.element_info.automation_id or "").lower()
                        if ("search" in title or "search" in auto_id or "new chat" in title):
                            if control.is_visible() and control.is_enabled():
                                search_control = control
                                break
                    except Exception:
                        continue
                if search_control:
                    search_control.click_input()
                else:
                    # WhatsApp Desktop's new-chat shortcut; not Ctrl+F/browser find.
                    pyautogui.hotkey("ctrl", "n")
                time.sleep(0.5)
                pyperclip.copy(contact)
                pyautogui.hotkey("ctrl", "a")
                pyautogui.hotkey("ctrl", "v")
                time.sleep(1.5)
                # Select the first matching contact result, not the currently-open chat.
                pyautogui.press("down")
                pyautogui.press("enter")
                time.sleep(1.4)
                # Re-read the active WhatsApp window title before entering any message.
                windows2 = Desktop(backend="uia").windows(title_re=r".*WhatsApp.*")
                titles = [((w.window_text() or "").strip()) for w in windows2]
                title_text = " ".join(titles).lower()
                expected = contact.lower()
                # If title doesn't expose the selected contact, do not risk sending to self.
                if not title_text or (expected not in title_text and not re.sub(r"\s+", "", expected) in re.sub(r"\s+", "", title_text)):
                    return f"WhatsApp khul gaya, lekin '{contact}' ka chat confirm nahi hua. Galat chat mein message bhejne se bachne ke liye message send nahi kiya."
            else:
                # Browser-only fallback: open WhatsApp Web, but do not type blindly.
                return "WhatsApp khul gaya, lekin contact chat ko safely verify nahi kar paya. WhatsApp mein contact kholkar dobara command dein."
        except Exception as exc:
            log.debug("WhatsApp contact selection failed", exc_info=True)
            return f"WhatsApp khul gaya, lekin '{contact}' ka chat select/verify nahi hua; message send nahi kiya."

        pyperclip.copy(message)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.25)
        pyautogui.press("enter")
        return f"WhatsApp par {contact} ko message bhejne ki command execute ki. Chat mein message dikh raha hai, verify kar lein."

    def _whatsapp_call(self, contact: str, call_type: str = "voice") -> None:
        """Best-effort WhatsApp Desktop UIA interaction; UI labels vary by app version."""
        contact = self._clean_contact(contact)
        call_type = "video" if call_type == "video" else "voice"
        log.debug("WhatsApp call flow step 1: open app")
        self._whatsapp_open()
        try:
            from pywinauto import Desktop
            from pywinauto.keyboard import send_keys
            desktop = Desktop(backend="uia")
            windows = desktop.windows(title_re=r".*WhatsApp.*")
            if not windows:
                log.debug("UIA: WhatsApp window not found; trying search shortcut")
                import pyautogui, pyperclip
                pyautogui.hotkey("ctrl", "f")
                time.sleep(0.3)
                pyperclip.copy(contact)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(1)
                pyautogui.press("enter")
            else:
                win = windows[0]
                win.set_focus()
                log.debug("UIA step 2: focused window %s", win.window_text())
                # Find likely contact search / calls / new-call controls by accessible title.
                controls = win.descendants()
                found = False
                for control in controls:
                    try:
                        title = (control.window_text() or "").strip().lower()
                        if title in ("new chat", "search", "search or start new chat") or "search" == title:
                            control.click_input()
                            control.type_keys("^a")
                            control.type_keys(contact, with_spaces=True)
                            found = True
                            log.debug("UIA step 3: used search control title=%r", title)
                            break
                    except Exception:
                        continue
                if not found:
                    import pyautogui, pyperclip
                    pyautogui.hotkey("ctrl", "f")
                    time.sleep(0.3)
                    pyperclip.copy(contact)
                    pyautogui.hotkey("ctrl", "v")
                time.sleep(1.1)
                send_keys("{ENTER}")
            time.sleep(1.3)
            log.debug("UIA step 4: locating %s call button", call_type)
            # Click only a button explicitly named for the requested call.
            windows = Desktop(backend="uia").windows(title_re=r".*WhatsApp.*")
            if windows:
                desired = "video call" if call_type == "video" else "voice call"
                for control in windows[0].descendants(control_type="Button"):
                    try:
                        title = (control.window_text() or "").strip().lower()
                        auto = (control.element_info.automation_id or "").lower()
                        if desired in title or (call_type == "video" and "video" in auto and "call" in auto) or (call_type == "voice" and "voice" in auto and "call" in auto):
                            control.click_input()
                            log.debug("UIA step 5: clicked call button title=%r automation_id=%r", title, auto)
                            return
                    except Exception:
                        continue
            log.debug("UIA call button not found, falling back to keyboard shortcut path")
        except Exception as exc:
            log.debug("WhatsApp UIA failed: %s", exc, exc_info=True)
        log.warning("Unable to safely identify the %s call button for %s; leaving WhatsApp open", call_type, contact)

    def _youtube_play(self, query: str) -> None:
        url = ""
        try:
            from yt_dlp import YoutubeDL
            with YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "default_search": "ytsearch1"}) as ydl:
                data = ydl.extract_info(f"ytsearch1:{query}", download=False)
            entries = (data or {}).get("entries") or []
            if entries:
                entry = entries[0]
                url = entry.get("url", "")
                if url and not url.startswith("http"):
                    url = f"https://www.youtube.com/watch?v={url}"
                if not url:
                    url = entry.get("webpage_url", "")
        except Exception as exc:
            log.debug("yt-dlp search failed; using YouTube results: %s", exc, exc_info=True)
        if not url:
            url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        self._open_url_in_brave(url)

    @staticmethod
    def _open_url_in_brave(url: str) -> None:
        candidates = []
        if os.name == "nt":
            env_paths = [os.getenv("PROGRAMFILES"), os.getenv("PROGRAMFILES(X86)"), os.getenv("LOCALAPPDATA")]
            for base in env_paths:
                if base:
                    candidates.append(Path(base) / "BraveSoftware/Brave-Browser/Application/brave.exe")
        for path in candidates:
            if path.is_file():
                subprocess.Popen([str(path), url], close_fds=True)
                return
        try:
            import shutil
            brave = shutil.which("brave") or shutil.which("brave-browser")
            if brave:
                subprocess.Popen([brave, url], close_fds=True)
                return
        except Exception:
            log.debug("Brave executable lookup failed", exc_info=True)
        webbrowser.open(url)

    @staticmethod
    def _google_search(query: str) -> None:
        webbrowser.open("https://www.google.com/search?q=" + quote_plus(query))

    @staticmethod
    def _change_volume(intent: str) -> None:
        if os.name == "nt":
            import ctypes
            VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
            key = {"volume_up": VK_VOLUME_UP, "volume_down": VK_VOLUME_DOWN, "volume_mute": VK_VOLUME_MUTE}[intent]
            ctypes.windll.user32.keybd_event(key, 0, 0, 0)
            ctypes.windll.user32.keybd_event(key, 0, 2, 0)
        else:
            import pyautogui
            key = {"volume_up": "volumeup", "volume_down": "volumedown", "volume_mute": "volumemute"}[intent]
            pyautogui.press(key)

    @staticmethod
    def _change_brightness(intent: str) -> None:
        if os.name != "nt":
            raise RuntimeError("Brightness control is supported on Windows only.")
        direction = "+10" if intent == "brightness_up" else "-10"
        script = "$b=Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop; foreach($m in $b){$v=(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness; $n=[Math]::Max(0,[Math]::Min(100,$v " + direction + ")); Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{Timeout=1;Brightness=$n} | Out-Null}"
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], timeout=12, check=False, capture_output=True, text=True)

    def _power_action(self, intent: str) -> None:
        """Ask MainWindow to display a confirmation dialog; fail closed without it."""
        callback = self.power_action_callback
        if callback is None:
            log.warning("Power action '%s' requested without a GUI confirmation callback; not executed", intent)
            return
        callback(intent)

    @staticmethod
    def _cancel_power() -> None:
        if os.name == "nt":
            subprocess.run(["shutdown", "/a"], timeout=5, check=False, capture_output=True)

    @staticmethod
    def _notepad_write(text: str) -> str:
        """Launch Notepad, focus its window, then paste the requested text."""
        if os.name != "nt":
            raise RuntimeError("Notepad automation is available on Windows only.")
        import subprocess
        proc = subprocess.Popen(["notepad.exe"])
        try:
            import pyperclip
            import pyautogui
            pyperclip.copy(text)
            focused = False
            try:
                from pywinauto import Application
                app = Application(backend="uia").connect(process=proc.pid, timeout=5)
                window = app.top_window()
                window.wait("visible", timeout=5)
                window.set_focus()
                time.sleep(0.25)
                focused = True
            except Exception:
                log.debug("Could not focus Notepad via UIA; using foreground fallback", exc_info=True)
            if not focused:
                time.sleep(1.2)
                pyautogui.hotkey("alt", "tab")
                time.sleep(0.2)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.15)
            return "Notepad khul gaya aur text paste kar diya hai."
        except Exception as exc:
            log.exception("Could not type into Notepad")
            return f"Notepad khul gaya, lekin text paste nahi hua: {exc}. Text clipboard mein copy karne ki koshish hui thi."

    @classmethod
    def _file_create(cls, name: str, location: str = "Documents") -> str:
        folder = cls._resolve_location(location)
        if not folder.is_dir():
            raise NotADirectoryError(f"Folder not found: {folder}")
        candidate = Path(name)
        if candidate.name != name or name in {".", ".."}:
            raise ValueError("Please provide only a file name, not a path.")
        target = folder / name
        if target.exists():
            raise FileExistsError(f"File already exists: {target}")
        target.write_text("", encoding="utf-8")
        return f"File created successfully: {target}"

    @classmethod
    def _folder_delete(cls, name: str, location: str = "Documents") -> str:
        folder = cls._resolve_location(location)
        target = (folder / name).resolve()
        if target.parent != folder or not target.is_dir():
            raise FileNotFoundError(f"Folder not found in selected location: {target}")
        try:
            from send2trash import send2trash
        except ImportError as exc:
            raise RuntimeError("Install send2trash to safely move folders to Recycle Bin.") from exc
        send2trash(str(target))
        return f"Folder moved to Recycle Bin: {target}"

    @classmethod
    def _folder_delete_anywhere(cls, name: str) -> str:
        target = cls._find_named_item(name, want_directory=True)
        if target is None:
            raise FileNotFoundError(f"Folder nahi mila: '{name}'. Desktop, Documents aur Downloads mein nahi mila.")
        try:
            from send2trash import send2trash
        except ImportError as exc:
            raise RuntimeError("Folder ko Recycle Bin mein bhejne ke liye 'pip install send2trash' karein.") from exc
        send2trash(str(target))
        return f"Folder Recycle Bin mein bhej diya: {target}"

    @classmethod
    def _file_delete_anywhere(cls, name: str) -> str:
        target = cls._find_named_item(name, want_directory=False)
        if target is None:
            raise FileNotFoundError(f"File nahi mili: '{name}'. Desktop, Documents aur Downloads mein nahi mili.")
        try:
            from send2trash import send2trash
        except ImportError as exc:
            raise RuntimeError("File ko Recycle Bin mein bhejne ke liye 'pip install send2trash' karein.") from exc
        send2trash(str(target))
        return f"File Recycle Bin mein bhej di: {target}"

    @staticmethod
    def _write_note(note: str, title: str = "Note") -> None:
        folder = Path.home() / "Documents" / "SAARTHI Notes"
        folder.mkdir(parents=True, exist_ok=True)
        safe_title = re.sub(r"[^\w .-]", "", title, flags=re.UNICODE).strip()[:80] or "Note"
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = folder / f"{safe_title}_{stamp}.txt"
        path.write_text(note + "\n", encoding="utf-8")
        log.debug("Wrote note: %s", path)
        try:
            if os.name == "nt": os.startfile(str(path))  # type: ignore[attr-defined]
            else: webbrowser.open(path.as_uri())
        except Exception:
            log.debug("Could not open saved note", exc_info=True)

    @classmethod
    def _folder_create(cls, name: str, parent: str = "") -> str:
        base = cls._resolve_location(parent or "Documents")
        candidate = Path(name).expanduser()
        target = candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()
        if target.exists() and not target.is_dir():
            raise FileExistsError(f"A file already exists at: {target}")
        target.mkdir(parents=True, exist_ok=True)
        log.debug("Folder created/opened: %s", target)
        return f"Folder ready: {target}"

    @classmethod
    def _folder_open(cls, path: str = "", name: str = "", parent: str = "") -> str:
        if path:
            target = Path(os.path.expandvars(os.path.expanduser(path)))
        elif parent and name:
            target = cls._resolve_location(parent) / name
        elif name:
            target = cls._find_named_item(name, want_directory=True)
            if target is None:
                raise FileNotFoundError(f"Folder nahi mila: '{name}'. Desktop, Documents aur Downloads mein nahi mila.")
        else:
            target = cls._resolve_location("Documents")
        if not target.exists() or not target.is_dir():
            raise FileNotFoundError(f"Folder nahi mila: {target}")
        if os.name == "nt": os.startfile(str(target))  # type: ignore[attr-defined]
        else: webbrowser.open(target.resolve().as_uri())
        return f"Folder open kar diya: {target.resolve()}"

    @staticmethod
    def _search_roots() -> list[Path]:
        """Known user folders; avoid a slow/unbounded scan of the entire drive."""
        home = Path.home()
        candidates = [
            AutomationManager._resolve_location("Desktop"),
            AutomationManager._resolve_location("Documents"),
            AutomationManager._resolve_location("Downloads"),
            home / "OneDrive",
        ]
        roots: list[Path] = []
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
                if resolved.is_dir() and resolved not in roots:
                    roots.append(resolved)
            except OSError:
                continue
        return roots

    @classmethod
    def _find_named_item(cls, name: str, *, want_directory: bool = False) -> Path | None:
        """Find an exact filename/folder name in common user folders."""
        wanted = Path(name).name.casefold()
        if not wanted:
            return None
        for root in cls._search_roots():
            direct = root / Path(name).name
            if direct.exists() and direct.is_dir() == want_directory:
                return direct
            # Bounded recursive search so a voice command cannot scan a whole disk forever.
            count = 0
            try:
                for current, dirs, files in os.walk(root):
                    dirs[:] = [d for d in dirs if d not in {"node_modules", ".git", "__pycache__", "$Recycle.Bin"}]
                    entries = dirs if want_directory else files
                    for entry in entries:
                        count += 1
                        if entry.casefold() == wanted:
                            return Path(current) / entry
                        if count >= 12000:
                            break
                    if count >= 12000:
                        break
            except (PermissionError, OSError):
                continue
        return None

    @classmethod
    def _file_open(cls, path: str = "", name: str = "", location: str = "") -> str:
        candidates: list[Path] = []
        if path:
            candidates.append(Path(os.path.expandvars(os.path.expanduser(path))))
        if name and location:
            candidates.append((cls._resolve_location(location) / name).resolve())
        elif name:
            candidates.append(Path(name).expanduser())
            found = cls._find_named_item(name, want_directory=False)
            if found:
                candidates.append(found)
        target = next((candidate for candidate in candidates if candidate.exists() and candidate.is_file()), None)
        if target is None and name and not location and not path:
            raise FileNotFoundError(f"File nahi mili: '{name}'. Desktop, Documents aur Downloads mein nahi mili.")
        if target is None:
            raise FileNotFoundError(path or name or "File path/name nahi diya gaya")
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            webbrowser.open(target.as_uri())
        return f"File open kar di: {target}"

    @staticmethod
    def _resolve_location(location: str) -> Path:
        """Resolve common Windows folder names and explicit paths safely."""
        raw = (location or "").strip().strip('"\'')
        home = Path.home()
        # Respect common OneDrive redirection when Windows has moved known folders.
        known = {
            "desktop": home / "Desktop", "documents": home / "Documents",
            "downloads": home / "Downloads", "download": home / "Downloads",
            "pictures": home / "Pictures", "music": home / "Music",
            "videos": home / "Videos", "home": home,
        }
        for cloud_root in (home / "OneDrive", home / "OneDrive - Personal"):
            if cloud_root.is_dir():
                for folder_name in ("Desktop", "Documents", "Pictures"):
                    redirected = cloud_root / folder_name
                    if redirected.is_dir():
                        known[folder_name.lower()] = redirected
        expanded = os.path.expandvars(os.path.expanduser(raw))
        target = known.get(raw.lower(), Path(expanded))
        if not target.is_absolute():
            target = home / target
        return target.resolve()

    @classmethod
    def _file_write(cls, name: str, location: str, content: str) -> str:
        """Write text to a named file in the requested folder; never overwrite."""
        folder = cls._resolve_location(location)
        if not folder.is_dir():
            raise NotADirectoryError(f"Folder not found: {folder}")
        candidate = Path(name).expanduser()
        target = candidate.resolve() if candidate.is_absolute() else (folder / candidate).resolve()
        if target.parent != folder and not candidate.is_absolute():
            raise ValueError("Use a file name only, not a nested path.")
        if target.exists():
            raise FileExistsError(f"File already exists; refusing to overwrite: {target}")
        target.write_text(content, encoding="utf-8")
        return f"Text saved to: {target}"

    @classmethod
    def _file_delete(cls, name: str, location: str) -> None:
        folder = cls._resolve_location(location)
        target = (folder / name).resolve()
        if target.parent != folder or not target.is_file():
            raise FileNotFoundError(f"File not found in selected folder: {target}")
        try:
            from send2trash import send2trash
        except ImportError as exc:
            raise RuntimeError("Recycle Bin support missing. Install send2trash; file was not deleted.") from exc
        send2trash(str(target))
        log.debug("Moved file to Recycle Bin: %s", target)
        return f"File moved to Recycle Bin: {target}"

    @classmethod
    def _file_rename(cls, old_name: str, new_name: str, location: str) -> None:
        folder = cls._resolve_location(location)
        source, target = (folder / old_name).resolve(), (folder / new_name).resolve()
        if source.parent != folder or target.parent != folder:
            raise ValueError("Use file names only, not paths, for rename.")
        if not source.is_file():
            raise FileNotFoundError(str(source))
        if target.exists():
            raise FileExistsError(f"Destination already exists: {target}")
        source.rename(target)
        log.debug("Renamed %s to %s", source, target)
        return f"File renamed: {source.name} -> {target.name}"

    @classmethod
    def _file_copy(cls, name: str, source: str, destination: str) -> None:
        import shutil
        src_dir, dst_dir = cls._resolve_location(source), cls._resolve_location(destination)
        src, dst = (src_dir / name).resolve(), (dst_dir / name).resolve()
        if src.parent != src_dir or not src.is_file():
            raise FileNotFoundError(str(src))
        if not dst_dir.is_dir():
            raise FileNotFoundError(f"Destination folder not found: {dst_dir}")
        if dst.exists():
            raise FileExistsError(f"Destination already exists: {dst}")
        shutil.copy2(src, dst)
        log.debug("Copied %s to %s", src, dst)
        return f"File copied to: {dst}"

    @classmethod
    def _file_move(cls, name: str, source: str, destination: str) -> None:
        import shutil
        src_dir, dst_dir = cls._resolve_location(source), cls._resolve_location(destination)
        src, dst = (src_dir / name).resolve(), (dst_dir / name).resolve()
        if src.parent != src_dir or not src.is_file():
            raise FileNotFoundError(str(src))
        if not dst_dir.is_dir():
            raise FileNotFoundError(f"Destination folder not found: {dst_dir}")
        if dst.exists():
            raise FileExistsError(f"Destination already exists: {dst}")
        shutil.move(str(src), str(dst))
        log.debug("Moved %s to %s", src, dst)
        return f"File moved to: {dst}"

    @classmethod
    def _list_files(cls, location: str) -> str:
        folder = cls._resolve_location(location)
        if not folder.is_dir():
            raise NotADirectoryError(str(folder))
        entries = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))
        lines = [f"Folder: {folder}", f"Items: {len(entries)}"]
        lines.extend(("Folder: " if entry.is_dir() else "File: ") + entry.name for entry in entries[:100])
        if len(entries) > 100:
            lines.append(f"Showing first 100 items. {len(entries) - 100} more not shown.")
        log.debug("Listed %d entries in %s", len(entries), folder)
        return "\n".join(lines) if entries else f"Folder: {folder}\nThis folder is empty."

    @classmethod
    def _search_files(cls, keyword: str, location: str) -> str:
        folder = cls._resolve_location(location)
        if not folder.is_dir():
            raise NotADirectoryError(str(folder))
        needle = keyword.casefold()
        matches = []
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__", "$Recycle.Bin"}]
            for entry in dirs + files:
                if needle in entry.casefold():
                    matches.append(Path(root) / entry)
                    if len(matches) >= 200:
                        break
            if len(matches) >= 200:
                break
        log.debug("Search found %d matches for %r in %s", len(matches), keyword, folder)
        if not matches:
            return f"No files or folders matching '{keyword}' found in {folder}."
        lines = [f"Search results for: {keyword}", f"Location: {folder}", f"Matches: {len(matches)}"]
        lines.extend(str(match) for match in matches)
        if len(matches) >= 200:
            lines.append("Showing first 200 matches.")
        return "\n".join(lines)

    def _legacy_match(self, text: str) -> tuple[str, dict[str, Any]] | None:
        """Conservative bilingual fallback for common commands when APIs are offline."""
        s = text.lower().strip()
        if re.search(r"\b(time|samay|kitne baje|waqt)\b", s): return "time", {}
        if re.search(r"\b(date|tareekh|tarikh|aaj ki date)\b", s): return "date", {}
        if re.search(r"\b(volume|awaaz|avaz)\b.*\b(up|increase|badha|tez|down|kam|mute)\b", s) or "volume" in s:
            if re.search(r"\b(mute|chup|band)\b", s): return "volume_mute", {}
            if re.search(r"\b(down|kam|ghata|reduce)\b", s): return "volume_down", {}
            if re.search(r"\b(up|badha|tez|increase)\b", s): return "volume_up", {}
        if re.search(r"\b(brightness|roshni)\b", s): return ("brightness_down" if re.search(r"kam|down|reduce", s) else "brightness_up"), {}
        if re.search(r"\b(shutdown|shut down|band kar do|pc band)\b", s): return "shutdown", {}
        if re.search(r"\b(restart|reboot|dobara chalu)\b", s): return "restart", {}
        if re.search(r"\b(cancel shutdown|shutdown cancel|cancel power)\b", s): return "cancel_power", {}
        m = re.search(r"(?:open|launch| kholo|chalao)\s+(.+)$", s)
        if m: return "open_app", {"app": m.group(1).strip()}
        m = re.search(r"(?:youtube|yt)\s+(?:par|pe)?\s*(?:play|chalao|bajao)?\s*(.+)$", s)
        if m: return "youtube_play", {"query": m.group(1).strip()}
        m = re.search(r"(?:search|google|dhundo|dhoondo)\s+(.+)$", s)
        if m: return "google_search", {"query": m.group(1).strip()}
        m = re.search(r"^list files in (.+)$", s)
        if m: return "list_files", {"location": m.group(1).strip()}
        m = re.search(r"^search (.+?) in (.+)$", s)
        if m: return "search_files", {"keyword": m.group(1).strip(), "location": m.group(2).strip()}
        m = re.search(r"^open file (.+?) from (.+)$", s)
        if m: return "file_open", {"name": m.group(1).strip(), "location": m.group(2).strip()}
        m = re.search(r"^delete file (.+?) from (.+)$", s)
        if m: return "file_delete", {"name": m.group(1).strip(), "location": m.group(2).strip()}
        m = re.search(r"^rename file (.+?) to (.+?) in (.+)$", s)
        if m: return "file_rename", {"old_name": m.group(1).strip(), "new_name": m.group(2).strip(), "location": m.group(3).strip()}
        m = re.search(r"^(copy|move) file (.+?) from (.+?) to (.+)$", s)
        if m: return ("file_copy" if m.group(1) == "copy" else "file_move"), {"name": m.group(2).strip(), "source": m.group(3).strip(), "destination": m.group(4).strip()}
        if re.search(r"\b(help|madad|kya kar sakte)\b", s): return "help", {}
        return None
