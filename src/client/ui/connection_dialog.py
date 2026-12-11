from __future__ import annotations

from PySide6.QtCore import QUrl, Qt
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkProxy,
    QNetworkReply,
    QNetworkRequest,
)
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.client.services.settings import (
    HEALTH_PATH,
    REQUEST_TIMEOUT_MS,
    ConnectionSettings,
    SettingsStore,
    validate_host,
    validate_port,
)
from src.client.ui.theme import (
    GRID,
    SPACING_M,
    SPACING_S,
    clear_badge,
    set_badge,
    set_invalid,
)


class ConnectionDialog(QDialog):
    def __init__(self, store: SettingsStore | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store or SettingsStore()
        self._result: ConnectionSettings = self._store.load()
        self._reply: QNetworkReply | None = None

        self._manager = QNetworkAccessManager(self)
        self._manager.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._manager.finished.connect(self._on_check_finished)

        self.setWindowTitle("Параметры подключения")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setModal(True)
        self.setMinimumWidth(GRID * 55)

        self._build_ui()
        self._fill(self._result)

    def _build_ui(self) -> None:
        title = QLabel("Параметры подключения")
        title.setObjectName("Title")
        hint = QLabel("Укажите адрес и порт сервера приложений.")
        hint.setObjectName("Subtitle")

        self._host_edit = QLineEdit()
        self._host_edit.setPlaceholderText("например, 192.168.0.10")
        self._port_edit = QLineEdit()
        self._port_edit.setMaxLength(5)
        self._port_edit.setPlaceholderText("например, 8000")

        form = QFormLayout()
        form.setHorizontalSpacing(SPACING_M)
        form.setVerticalSpacing(SPACING_S)
        form.addRow("Адрес сервера", self._host_edit)
        form.addRow("Порт", self._port_edit)

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.hide()

        self._status_label = QLabel()
        self._status_label.setWordWrap(True)

        self._check_button = QPushButton("Проверить соединение")
        self._save_button = QPushButton("Сохранить")
        self._save_button.setProperty("variant", "primary")
        self._save_button.setDefault(True)
        self._cancel_button = QPushButton("Отмена")

        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING_S)
        buttons.addWidget(self._check_button)
        buttons.addStretch(1)
        buttons.addWidget(self._cancel_button)
        buttons.addWidget(self._save_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING_M * 2, SPACING_M * 2, SPACING_M * 2, SPACING_M * 2)
        layout.setSpacing(SPACING_M)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addLayout(form)
        layout.addWidget(self._error_label)
        layout.addWidget(self._status_label, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(buttons)

        self._host_edit.textChanged.connect(self._on_edited)
        self._port_edit.textChanged.connect(self._on_edited)
        self._check_button.clicked.connect(self._on_check_clicked)
        self._save_button.clicked.connect(self.accept)
        self._cancel_button.clicked.connect(self.reject)

    def _fill(self, settings: ConnectionSettings) -> None:
        self._host_edit.setText(settings.host)
        self._port_edit.setText(str(settings.port))
        self._clear_feedback()

    def result_settings(self) -> ConnectionSettings:
        """Настройки, сохранённые при нажатии «Сохранить»."""
        return self._result

    def _read_form(self) -> ConnectionSettings | None:
        host_error = validate_host(self._host_edit.text())
        port_error = validate_port(self._port_edit.text())
        set_invalid(self._host_edit, host_error is not None)
        set_invalid(self._port_edit, port_error is not None)

        errors = [e for e in (host_error, port_error) if e]
        if errors:
            self._error_label.setText("\n".join(errors))
            self._error_label.show()
            return None
        self._error_label.hide()
        return ConnectionSettings(
            host=self._host_edit.text().strip(),
            port=int(self._port_edit.text().strip()),
        )

    def _clear_feedback(self) -> None:
        set_invalid(self._host_edit, False)
        set_invalid(self._port_edit, False)
        self._error_label.hide()
        clear_badge(self._status_label)

    def _on_edited(self) -> None:
        if self._reply is None:
            self._clear_feedback()

    def _on_check_clicked(self) -> None:
        settings = self._read_form()
        if settings is None:
            return
        clear_badge(self._status_label)
        set_badge(self._status_label, "neutral", "Проверка соединения…")
        self._set_busy(True)

        request = QNetworkRequest(QUrl(settings.url(HEALTH_PATH)))
        request.setTransferTimeout(REQUEST_TIMEOUT_MS)
        self._reply = self._manager.get(request)

    def _set_busy(self, busy: bool) -> None:
        self._check_button.setEnabled(not busy)
        self._save_button.setEnabled(not busy)
        self._host_edit.setEnabled(not busy)
        self._port_edit.setEnabled(not busy)

    def _abort_check(self) -> None:
        reply = self._reply
        if reply is not None:
            self._reply = None  # обработчик finished проигнорирует этот ответ
            reply.abort()

    def _on_check_finished(self, reply: QNetworkReply) -> None:
        if reply is not self._reply:
            reply.deleteLater()
            return
        self._reply = None
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        reply.deleteLater()
        self._set_busy(False)

        NetError = QNetworkReply.NetworkError
        if status == 200 and error == NetError.NoError:
            set_badge(self._status_label, "ok", "Соединение установлено")
        elif status is not None:
            set_badge(self._status_label, "warning", f"Сервер ответил кодом {status}")
        elif error in (NetError.TimeoutError, NetError.OperationCanceledError):
            set_badge(self._status_label, "critical", "Превышено время ожидания ответа")
        elif error == NetError.ConnectionRefusedError:
            set_badge(self._status_label, "critical", "Сервер недоступен: соединение отклонено")
        elif error == NetError.HostNotFoundError:
            set_badge(self._status_label, "critical", "Адрес сервера не найден")
        else:
            set_badge(self._status_label, "critical", "Не удалось подключиться к серверу")

    def accept(self) -> None:
        settings = self._read_form()
        if settings is None:
            return
        self._store.save(settings)
        self._result = settings
        super().accept()

    def done(self, result: int) -> None:
        self._abort_check()
        super().done(result)
