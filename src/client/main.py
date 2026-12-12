from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from src.client.ui.login_window import LoginWindow, UserSession
from src.client.ui.main_window import MainWindow
from src.client.ui.theme import apply_theme

class AppController:
    def __init__(self) -> None:
        self._login: LoginWindow | None = None
        self._main: MainWindow | None = None

    def start(self) -> None:
        self._show_login()

    def _show_login(self) -> None:
        login = LoginWindow()
        login.logged_in.connect(self._on_logged_in)
        self._login = login
        login.show()

    def _on_logged_in(self, session: UserSession) -> None:
        main_window = MainWindow(session)
        main_window.logout_requested.connect(self._on_logout)
        self._main = main_window
        main_window.show()

        login, self._login = self._login, None
        if login is not None:
            login.close()
            login.deleteLater()

    def _on_logout(self) -> None:
        self._show_login()
        main_window, self._main = self._main, None
        if main_window is not None:
            main_window.close()
            main_window.deleteLater()

def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("DesktopClient")
    apply_theme(app)

    controller = AppController()
    controller.start()
    return app.exec()

if __name__ == "__main__":
    sys.exit(main())