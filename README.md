# SAARTHI (सारथी) — Windows Desktop Assistant

A Python 3.11 + PySide6 Windows desktop assistant with the supplied HTML sci-fi dashboard rendered inside Qt WebEngine, voice input, offline Windows SAPI speech fallback plus optional ElevenLabs speech output, Groq/Gemini conversation and intent parsing, and Windows automation.

## Setup

1. Install **64-bit Python 3.11** and, on Windows, use a terminal in the project folder.
2. Create/activate a virtual environment:
   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and add whichever API keys you have:
   ```powershell
   Copy-Item .env.example .env
   ```
   `GROQ_API_KEY` and/or `GEMINI_API_KEY` enable AI parsing and conversation. `ELEVENLABS_API_KEY` enables premium generated speech. If ElevenLabs is out of quota/paid-plan access (HTTP 401/402), SAARTHI falls back to local Windows speech (pyttsx3/SAPI) so replies still speak without API credits. Groq/Gemini and online speech recognition still require internet/API availability. These services can incur usage charges; check provider plans and quotas. Never share or commit `.env`.
4. Run the app:
   ```powershell
   python main.py
   ```
5. In-app **Settings** lets you change API keys and provider priority without editing the file manually. Speech recognition uses Google's online recognizer through SpeechRecognition, so a microphone and internet connection are required.

## 10 example voice commands

1. “Chrome kholo.”
2. “YouTube pe Arijit Singh ka song chalao.”
3. “Google par Python decorators search karo.”
4. “Abhi kitne baje hain?”
5. “Aaj ki date batao.”
6. “Volume thoda badha do.”
7. “Brightness kam kar do.”
8. “WhatsApp par Rahul ko message bhejo ki main 10 minute mein aa raha hoon.”
9. “WhatsApp par Neha ko video call lagao.”
10. “Documents mein Projects naam ka folder bana do.”

## Notes and safety

- The main window minimizes to a floating widget when closed; press **F9** to toggle the widget from the main application. Use its right-click menu to show the main window, hide it, configure Windows startup, or exit.
- Shutdown/restart/sleep actions require explicit confirmation in the main UI. Cancel scheduled shutdowns with “cancel shutdown”.
- WhatsApp Desktop's UI changes between versions and languages. For messages, SAARTHI now avoids Ctrl+F (which could search the browser or leave the current/self chat selected), attempts to select the requested contact, and checks the WhatsApp window title before sending. If it cannot verify the recipient, it will stop instead of sending to a possibly wrong/self chat. Phone-number commands open a direct WhatsApp Web draft for manual verification. WhatsApp UI changes between versions/languages, so always verify the recipient and delivery in WhatsApp.
- Gesture controls are optional. Install `opencv-python` and `mediapipe` separately if compatible with your local Python build, then enable CAMERA from the dashboard.
- The dashboard is `app/dashboard.html`; the Qt/Python bridge that connects HTML controls to assistant commands is `app/ui_web.py`. Use the original HTML/CSS there to make visual changes. The `QWebEngineView` and `QWebChannel` modules ship with the full `PySide6` package.
- If PyAudio fails to install, use a compatible Windows wheel for your exact Python version; the app still launches and text commands remain available.
- Optional dependencies and APIs fail gracefully where possible. See `logs/saarthi.log` for debugging information.

## Project layout

```text
main.py
requirements.txt
.env.example
README.md
app/
  __init__.py
  ai.py
  voice.py
  automation.py
  ui_main.py
  ui_orbital.py
  ui_panels.py
  ui_web.py
  dashboard.html
```

## Natural file and folder commands

Examples supported by the offline command matcher include:

- `bot.py file banao desktop pe save krdo`
- `create file bot.py in Downloads`
- `desktop pe folder Projects banao`
- `create folder Projects on Desktop`
- `open file report.pdf`
- `open file report.pdf from Downloads`
- `open folder Projects`
- `delete file old.txt from Downloads`
- `delete folder Projects from Desktop`

When no location is specified, file/folder lookup searches common user folders
(Desktop, Documents, Downloads and OneDrive) with a bounded recursive search.
A missing item is reported as not found. Deletions use the Windows Recycle Bin
via `send2trash`; they are not permanent deletes. Existing files are not
silently overwritten.
