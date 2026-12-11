from __future__ import annotations

import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.client.ui.login_window import (
    ROLE_LABELS,
    SYSTEM_NAME,
    LoginWindow,
    UserSession,
)
from src.client.ui.theme import (
    GRID,
    SPACING_L,
    SPACING_M,
    SPACING_XS,
    apply_theme,
)


class StubMainWindow(QWidget):
    logout_requested = Signal()

    def __init__(self, session: UserSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session

        self.setObjectName("Page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowTitle(f"{SYSTEM_NAME} — Главное окно (заглушка)")
        self.setMinimumSize(GRID * 70, GRID * 75)
        self._build_ui()

    def _build_ui(self) -> None:
        session = self._session

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(GRID * 7)
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(SPACING_L, 0, SPACING_L, 0)
        system_label = QLabel(SYSTEM_NAME)
        system_label.setStyleSheet("font-weight: 600;")
        top_layout.addWidget(system_label)
        top_layout.addStretch(1)
        root.addWidget(top_bar)

        card = QFrame()
        card.setObjectName("Card")
        card.setFixedWidth(GRID * 60)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        card_layout.setSpacing(SPACING_M)

        title = QLabel("Вход выполнен")
        title.setObjectName("Title")
        card_layout.addWidget(title)

        roles = ", ".join(ROLE_LABELS.get(code, code) for code in session.roles) or "не назначены"
        card_layout.addLayout(self._row("Пользователь", session.full_name))
        card_layout.addLayout(self._row("Логин", session.login))
        card_layout.addLayout(self._row("Роли", roles))
        card_layout.addLayout(self._row("Сервер", session.server.base_url))

        note = QLabel(
            "Это временное окно. Главное окно с экранами системы "
            "будет реализовано на следующем этапе."
        )
        note.setProperty("role", "muted")
        note.setWordWrap(True)
        card_layout.addWidget(note)

        logout_button = QPushButton("Выйти")
        logout_button.clicked.connect(self.logout_requested.emit)
        card_layout.addWidget(logout_button, alignment=Qt.AlignmentFlag.AlignLeft)

        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(card)
        center.addStretch(1)

        root.addStretch(1)
        root.addLayout(center)
        root.addStretch(2)

    @staticmethod
    def _row(caption: str, value: str) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(SPACING_XS)
        caption_label = QLabel(caption)
        caption_label.setProperty("role", "muted")
        value_label = QLabel(value)
        value_label.setWordWrap(True)
        value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(caption_label)
        box.addWidget(value_label)
        return box


class AppController:
    def __init__(self) -> None:
        self._login: LoginWindow | None = None
        self._main: StubMainWindow | None = None

    def start(self) -> None:
        self._show_login()

    def _show_login(self) -> None:
        login = LoginWindow()
        login.logged_in.connect(self._on_logged_in)
        self._login = login
        login.show()

    def _on_logged_in(self, session: UserSession) -> None:
        main_window = StubMainWindow(session)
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
