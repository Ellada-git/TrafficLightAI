from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import (
    ROLE_CODES,
    MockDataProvider,
    UserCreateRequest,
    UserRow,
    UsersProvider,
    UserUpdateRequest,
)
from src.client.ui.login_window import ROLE_LABELS
from src.client.ui.screens.events_screen import format_moment
from src.client.ui.screens.overview_screen import BADGE_ROLE, _card, _item, _make_table
from src.client.ui.theme import SPACING_L, SPACING_M, SPACING_S, apply_theme, set_invalid

FORM_WIDTH = 360
USER_ID_ROLE = Qt.ItemDataRole.UserRole + 3
PASSWORD_MIN = 8

def confirm_action(parent: QWidget, title: str, text: str, ok_text: str) -> bool:
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.NoButton, parent)
    accept = box.addButton(ok_text, QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    return box.clickedButton() is accept

class UsersScreen(QWidget):
    data_updated = Signal(object)
    status_message = Signal(str)

    def __init__(self, provider: UsersProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._provider: UsersProvider = provider or MockDataProvider()
        self._users: dict[int, UserRow] = {}
        self._current_id: int | None = None  # None — режим создания
        self._role_boxes: dict[str, QCheckBox] = {}
        self._object_boxes: dict[int, QCheckBox] = {}

        self._build_ui()
        self._load_objects()
        self.refresh()
        self._start_create()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        root.setSpacing(SPACING_S)
        title = QLabel("Пользователи и роли")
        title.setObjectName("Title")
        subtitle = QLabel("Учётные записи, роли и закреплённые за операторами объекты")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        self._table, self._model = _make_table()
        self._table.selectionModel().selectionChanged.connect(self._on_selected)
        create_button = QPushButton("Создать пользователя")
        create_button.clicked.connect(self._start_create)
        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.addWidget(create_button)
        footer_layout.addStretch(1)

        body = QHBoxLayout()
        body.setSpacing(SPACING_M)
        body.addWidget(_card("Пользователи", self._table, footer=footer), 1)
        body.addWidget(self._build_form())
        root.addSpacing(SPACING_S)
        root.addLayout(body, 1)

    def _build_form(self) -> QFrame:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_S)

        self._login_edit = QLineEdit()
        self._name_edit = QLineEdit()
        self._password_edit = QLineEdit()
        self._password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        for caption, edit in (("Логин", self._login_edit), ("ФИО", self._name_edit),
                              ("Новый пароль", self._password_edit)):
            label = QLabel(caption)
            label.setProperty("role", "muted")
            layout.addWidget(label)
            layout.addWidget(edit)
            edit.textChanged.connect(lambda _text, e=edit: set_invalid(e, False))

        roles_title = QLabel("Роли")
        roles_title.setProperty("role", "muted")
        layout.addWidget(roles_title)
        for code in ROLE_CODES:
            box = QCheckBox(ROLE_LABELS.get(code, code))
            box.toggled.connect(self._update_objects_state)
            layout.addWidget(box)
            self._role_boxes[code] = box

        self._objects_title = QLabel("Закреплённые объекты (для оператора)")
        self._objects_title.setProperty("role", "muted")
        layout.addWidget(self._objects_title)
        self._objects_host = QWidget()
        self._objects_layout = QVBoxLayout(self._objects_host)
        self._objects_layout.setContentsMargins(0, 0, 0, 0)
        self._objects_layout.setSpacing(SPACING_S)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumHeight(96)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; } QScrollArea > QWidget > QWidget { background: transparent; }"
        )
        scroll.setWidget(self._objects_host)
        layout.addWidget(scroll, 1)

        self._error_label = QLabel()
        self._error_label.setObjectName("ErrorLabel")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        layout.addWidget(self._error_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING_S)
        self._save_button = QPushButton("Сохранить")
        self._save_button.setProperty("variant", "primary")
        self._save_button.clicked.connect(self._on_save)
        self._block_button = QPushButton("Заблокировать")
        self._block_button.setProperty("variant", "danger")
        self._block_button.clicked.connect(self._on_block)
        buttons.addWidget(self._save_button)
        buttons.addWidget(self._block_button)
        layout.addLayout(buttons)

        self._form_card = _card("Учётная запись", content)
        self._form_card.setFixedWidth(FORM_WIDTH)
        return self._form_card

    def _load_objects(self) -> None:
        try:
            options = self._provider.object_options()
        except Exception:  # noqa: BLE001
            options = ()
        for option in options:
            box = QCheckBox(option.name)
            self._objects_layout.addWidget(box)
            self._object_boxes[option.object_id] = box
        self._objects_layout.addStretch(1)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        try:
            rows = self._provider.list_users()
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось получить список пользователей: {error}")
            return
        self._users = {row.app_user_id: row for row in rows}
        model = self._model
        selection = self._table.selectionModel()
        selection.blockSignals(True)
        model.clear()
        model.setHorizontalHeaderLabels(["Логин", "ФИО", "Роли", "Статус", "Последний вход"])
        for row in rows:
            login = _item(row.login)
            login.setData(row.app_user_id, USER_ID_ROLE)
            name = _item(row.full_name)
            roles = _item(", ".join(ROLE_LABELS.get(code, code) for code in row.roles))
            roles.setToolTip(roles.text())
            status = _item("Заблокирована" if row.is_blocked else "Активна")
            status.setData("error" if row.is_blocked else "ok", BADGE_ROLE)
            last = _item(format_moment(row.last_login_at) if row.last_login_at else "—")
            model.appendRow([login, name, roles, status, last])
        header = self._table.horizontalHeader()
        for column in range(model.columnCount()):
            mode = (QHeaderView.ResizeMode.Stretch if column in (1, 2)
                    else QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(column, mode)
        for position in range(model.rowCount()):
            if model.item(position, 0).data(USER_ID_ROLE) == self._current_id:
                self._table.selectRow(position)
        selection.blockSignals(False)
        self.data_updated.emit(datetime.now())

    def _show_error(self, message: str | None) -> None:
        self._error_label.setText(message or "")
        self._error_label.setVisible(bool(message))

    def _update_objects_state(self, *_args) -> None:
        is_operator = self._role_boxes["OPERATOR"].isChecked()
        self._objects_title.setEnabled(is_operator)
        for box in self._object_boxes.values():
            box.setEnabled(is_operator)

    def _fill_form(self, user: UserRow | None) -> None:
        creating = user is None
        self._show_error(None)
        for edit in (self._login_edit, self._name_edit, self._password_edit):
            set_invalid(edit, False)
        self._form_card.findChild(QLabel).setText("Новая учётная запись" if creating else "Учётная запись")
        self._login_edit.setReadOnly(not creating)
        self._login_edit.setText("" if creating else user.login)
        self._name_edit.setText("" if creating else user.full_name)
        self._password_edit.clear()
        self._password_edit.setPlaceholderText(
            "Не менее 8 символов" if creating else "Оставьте пустым, чтобы не менять"
        )
        for code, box in self._role_boxes.items():
            box.setChecked(not creating and code in user.roles)
        for object_id, box in self._object_boxes.items():
            box.setChecked(not creating and object_id in user.object_ids)
        self._update_objects_state()
        self._block_button.setVisible(not creating)
        if not creating:
            self._block_button.setText("Разблокировать" if user.is_blocked else "Заблокировать")
            self._block_button.setProperty("variant", "default" if user.is_blocked else "danger")
            self._block_button.style().unpolish(self._block_button)
            self._block_button.style().polish(self._block_button)

    def _start_create(self) -> None:
        self._current_id = None
        self._table.selectionModel().blockSignals(True)
        self._table.clearSelection()
        self._table.selectionModel().blockSignals(False)
        self._fill_form(None)
        self._login_edit.setFocus()

    def _on_selected(self, *_args) -> None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return
        user_id = self._model.item(rows[0].row(), 0).data(USER_ID_ROLE)
        self._current_id = user_id
        self._fill_form(self._users.get(user_id))

    def _form_roles(self) -> tuple[str, ...]:
        return tuple(code for code, box in self._role_boxes.items() if box.isChecked())

    def _form_objects(self) -> tuple[int, ...]:
        if not self._role_boxes["OPERATOR"].isChecked():
            return ()
        return tuple(oid for oid, box in self._object_boxes.items() if box.isChecked())

    def _validate(self) -> str | None:
        creating = self._current_id is None
        password = self._password_edit.text()
        problems = []
        if creating and not self._login_edit.text().strip():
            set_invalid(self._login_edit, True)
            problems.append("укажите логин")
        if not self._name_edit.text().strip():
            set_invalid(self._name_edit, True)
            problems.append("укажите ФИО")
        if (creating or password) and len(password) < PASSWORD_MIN:
            set_invalid(self._password_edit, True)
            problems.append(f"пароль — не менее {PASSWORD_MIN} символов")
        if not self._form_roles():
            problems.append("выберите хотя бы одну роль")
        if not problems:
            return None
        text = "; ".join(problems)
        return text[0].upper() + text[1:] + "."

    def _on_save(self) -> None:
        problem = self._validate()
        if problem:
            self._show_error(problem)
            return
        try:
            if self._current_id is None:
                result = self._provider.create_user(UserCreateRequest(
                    login=self._login_edit.text().strip(),
                    password=self._password_edit.text(),
                    full_name=self._name_edit.text().strip(),
                    roles=self._form_roles(),
                    object_ids=self._form_objects(),
                ))
            else:
                result = self._provider.update_user(self._current_id, UserUpdateRequest(
                    full_name=self._name_edit.text().strip(),
                    roles=self._form_roles(),
                    password=self._password_edit.text() or None,
                    object_ids=self._form_objects(),
                ))
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось сохранить: {error}")
            return
        if not result.ok:
            self._show_error(result.message)
            return
        creating = self._current_id is None
        login = self._login_edit.text().strip().lower()
        self.refresh()
        if creating:
            for user in self._users.values():
                if user.login.lower() == login:
                    self._current_id = user.app_user_id
        self._select_current()
        self.status_message.emit(result.message)

    def _on_block(self) -> None:
        user = self._users.get(self._current_id) if self._current_id is not None else None
        if user is None:
            return
        block = not user.is_blocked
        if block and not confirm_action(
            self, "Блокировка учётной записи",
            f"Заблокировать учётную запись «{user.login}»?\nПользователь не сможет войти в систему.",
            "Заблокировать",
        ):
            return
        try:
            result = self._provider.update_user(user.app_user_id, UserUpdateRequest(is_blocked=block))
        except Exception as error:  # noqa: BLE001
            self._show_error(f"Не удалось изменить учётную запись: {error}")
            return
        if not result.ok:
            self._show_error(result.message)
            return
        self.refresh()
        self._select_current()
        self.status_message.emit(result.message)

    def _select_current(self) -> None:
        user = self._users.get(self._current_id) if self._current_id is not None else None
        if user is not None:
            self._fill_form(user)

def _preview() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    window = QWidget()
    window.setObjectName("Page")
    window.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    window.setWindowTitle("ГИС управления светофорами — Пользователи и роли (проверка)")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(UsersScreen())
    window.resize(1180, 720)
    window.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(_preview())