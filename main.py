"""Start ArtSuite."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow


def main() -> int:
    """Open the main window and run until it is closed."""
    app = QApplication(sys.argv)
    app.setApplicationName("ArtSuite")
    projects_root = Path(__file__).resolve().parent / "projects"
    window = MainWindow(projects_root, QSettings("ArtSuite", "ArtSuite"))
    window.show()
    window.reopen_last_project()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
