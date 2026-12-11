from __future__ import annotations

import json
from dataclasses import dataclass, field

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkProxy,
    QNetworkReply,
    QNetworkRequest,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.client.services.settings import (
    LOGIN_PATH,
    REQUEST_TIMEOUT_MS,
    ConnectionSettings,
    SettingsStore,
)
from src.client.ui.connection_dialog import ConnectionDialog
from src.client.ui.theme import (
    GRID,
    SPACING_L,
    SPACING_M,
    SPACING_S,
    SPACING_XS,
    set_invalid,
)

SYSTEM_NAME = "ГИС управления светофорами"

ROLE_LABELS: dict[str, str] = {
    "OPERATOR": "Оператор",
    "ADMIN": "Администратор",
    "RESEARCHER": "Исследователь",
}


@dataclass(frozen=True)
class UserSession:

    app_user_id: int
    login: str
    full_name: str
    roles: tuple[str, ...]
    access_token: str = field(repr=False)
    token_type: str
    server: ConnectionSettings


def parse_login_response(data: object, server: ConnectionSettings) -> UserSession | None:
    if not isinstance(data, dict):
        return None
    token = data.get("access_token")
    user = data.get("user")
    if not isinstance(token, str) or not token or not isinstance(user, dict):
        return None
    user_id = user.get("app_user_id")
    login = user.get("login")
    full_name = user.get("full_name")
    roles = user.get("roles")
    if (
        not isinstance(user_id, int)
        or isinstance(user_id, bool)
        or not isinstance(login, str)
        or not isinstance(full_name, str)
        or not isinstance(roles, list)
        or not all(isinstance(role, str) for role in roles)
    ):
        return None
    token_type = data.get("token_type")
    return UserSession(
        app_user_id=user_id,
        login=login,
        full_name=full_name,
        roles=tuple(roles),
        access_token=token,
        token_type=token_type if isinstance(token_type, str) else "bearer",
        server=server,
    )


def describe_network_error(error: QNetworkReply.NetworkError) -> str:
    net = QNetworkReply.NetworkError
    if error in (net.TimeoutError, net.OperationCanceledError):
        return "Превышено время ожидания ответа сервера."
    if error == net.ConnectionRefusedError:
        return "Сервер недоступен: соединение отклонено. Проверьте параметры подключения."
    if error == net.HostNotFoundError:
        return "Адрес сервера не найден. Проверьте параметры подключения."
    return "Не удалось подключиться к серверу. Проверьте параметры подключения."


class LoginWindow(QWidget):

    logged_in = Signal(object)

    def __init__(self, store: SettingsStore | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store or SettingsStore()
        self._settings = self._store.load()
        self._reply: QNetworkReply | None = None

        self._manager = QNetworkAccessManager(self)
        self._manager.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._manager.finished.connect(self._on_finished)

        self.setObjectName("Page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowTitle(f"{SYSTEM_NAME} — Вход в систему")
        self.setMinimumSize(GRID * 70, GRID * 75)

        self._build_ui()

    def _build_ui(self) -> None:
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
        card.setFixedWidth(GRID * 52)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        card_layout.setSpacing(SPACING_M)

        title = QLabel("Вход в систему")
        title.setObjectName("Title")
        subtitle = QLabel("Введите учётные данные для входа.")
        subtitle.setObjectName("Subtitle")
        card_layout.addWidget(title)
        card_layout.addWidget(subtitle)

        self._login_edit = QLineEdit()
        self._login_edit.setPlaceholderText("Введите логин")
        self._login_edit.setMaxLength(64)
        card_layout.addLayout(self._field("Логин", self._login_edit))

        self._password_edit = QLineEdit()
        self._password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._password_edit.setPlaceholderText("Введите пароль")
        card_layout.addLayout(self._field("Пароль", self._password_edit))

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.hide()
        card_layout.addWidget(self._error_label)

        self._login_button = QPushButton("Войти")
        self._login_button.setProperty("variant", "primary")
        self._login_button.setMinimumHeight(GRID * 5)
        card_layout.addWidget(self._login_button)

        self._server_label = QLabel()
        self._server_label.setProperty("role", "muted")
        self._server_label.setWordWrap(True)
        card_layout.addWidget(self._server_label)

        self._settings_button = QPushButton("Параметры подключения к серверу")
        self._settings_button.setProperty("variant", "link")
        self._settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        card_layout.addWidget(self._settings_button, alignment=Qt.AlignmentFlag.AlignLeft)

        note = QLabel(
            "Учётные записи создаёт администратор. "
            "Самостоятельная регистрация не предусмотрена."
        )
        note.setProperty("role", "muted")
        note.setWordWrap(True)
        card_layout.addWidget(note)

        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(card)
        center.addStretch(1)

        root.addStretch(1)
        root.addLayout(center)
        root.addStretch(2)

        self._refresh_server_label()

        self._login_edit.textChanged.connect(self._on_edited)
        self._password_edit.textChanged.connect(self._on_edited)
        self._login_edit.returnPressed.connect(self._password_edit.setFocus)
        self._password_edit.returnPressed.connect(self._submit)
        self._login_button.clicked.connect(self._submit)
        self._settings_button.clicked.connect(self._open_connection_dialog)

        self.setTabOrder(self._login_edit, self._password_edit)
        self.setTabOrder(self._password_edit, self._login_button)
        self.setTabOrder(self._login_button, self._settings_button)

    @staticmethod
    def _field(caption: str, editor: QLineEdit) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(SPACING_XS)
        box.addWidget(QLabel(caption))
        box.addWidget(editor)
        return box

    def _refresh_server_label(self) -> None:
        self._server_label.setText(f"Сервер: {self._settings.base_url}")

    def _show_error(self, message: str) -> None:
        self._error_label.setText(message)
        self._error_label.show()

    def _on_edited(self) -> None:
        set_invalid(self._login_edit, False)
        set_invalid(self._password_edit, False)
        if self._reply is None:
            self._error_label.hide()

    def _set_busy(self, busy: bool) -> None:
        self._login_edit.setEnabled(not busy)
        self._password_edit.setEnabled(not busy)
        self._settings_button.setEnabled(not busy)
        self._login_button.setEnabled(not busy)
        self._login_button.setText("Вход…" if busy else "Войти")

    def _open_connection_dialog(self) -> None:
        dialog = ConnectionDialog(self._store, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._settings = dialog.result_settings()
            self._refresh_server_label()
            self._error_label.hide()

    def _submit(self) -> None:
        if self._reply is not None:
            return
        login = self._login_edit.text().strip()
        password = self._password_edit.text()

        set_invalid(self._login_edit, not login)
        set_invalid(self._password_edit, not password)
        if not login or not password:
            self._show_error("Введите логин и пароль.")
            (self._login_edit if not login else self._password_edit).setFocus()
            return

        self._error_label.hide()
        self._set_busy(True)

        request = QNetworkRequest(QUrl(self._settings.url(LOGIN_PATH)))
        request.setHeader(
            QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json"
        )
        request.setTransferTimeout(REQUEST_TIMEOUT_MS)
        body = json.dumps({"login": login, "password": password}).encode("utf-8")
        self._reply = self._manager.post(request, body)

    def _abort_request(self) -> None:
        reply = self._reply
        if reply is not None:
            self._reply = None  # обработчик finished проигнорирует этот ответ
            reply.abort()

    def _on_finished(self, reply: QNetworkReply) -> None:
        if reply is not self._reply:
            reply.deleteLater()
            return
        self._reply = None
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        raw = bytes(reply.readAll())
        reply.deleteLater()
        self._set_busy(False)

        if status == 200 and error == QNetworkReply.NetworkError.NoError:
            self._handle_success(raw)
        elif status == 401:
            self._password_edit.clear()
            self._password_edit.setFocus()
            self._show_error("Неверный логин или пароль.")
        elif status == 403:
            self._password_edit.clear()
            self._show_error("Учётная запись заблокирована. Обратитесь к администратору.")
        elif status is not None:
            self._show_error(f"Сервер вернул ошибку (код {status}). Повторите попытку позже.")
        else:
            self._show_error(describe_network_error(error))

    def _handle_success(self, raw: bytes) -> None:
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            payload = None
        session = parse_login_response(payload, self._settings)
        if session is None:
            self._show_error("Сервер вернул ответ в неожиданном формате.")
            return
        self._password_edit.clear()
        self.logged_in.emit(session)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._abort_request()
        super().closeEvent(event)
