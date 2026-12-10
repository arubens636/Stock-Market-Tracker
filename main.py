import sys
from PyQt6.QtWidgets import QApplication
from main_window import MainWindow


def main() -> int:
    """Spin up the Qt app and show the main window."""
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())