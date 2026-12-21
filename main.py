"""Start ArtSuite."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow


def main() -> int:
    """Open the main window and run until it is closed."""
    app = QApplication(sys.argv)
    app.setApplicationName("ArtSuite")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
