"""SAARTHI — Windows desktop voice assistant entry point."""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
load_dotenv(ROOT / ".env")

LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler(LOG_DIR / "saarthi.log", encoding="utf-8")],
)

try:
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtCore import Qt
    from app.ui_main import MainWindow
except Exception:
    logging.exception("SAARTHI could not import the desktop UI. Install requirements.txt")
    raise


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("SAARTHI")
    app.setOrganizationName("SAARTHI")
    app.setStyle("Fusion")
    try:
        window = MainWindow()
        window.show()
        return app.exec()
    except Exception as exc:
        logging.exception("Fatal startup error")
        QMessageBox.critical(None, "SAARTHI startup error", f"Could not start SAARTHI.\n\n{exc}\n\nSee logs/saarthi.log for details.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
