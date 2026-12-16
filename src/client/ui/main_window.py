from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkProxy,
    QNetworkReply,
    QNetworkRequest,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.client.services.demo_data import DataProvider, MockDataProvider
from src.client.services.research_data import ResearchMockProvider
from src.client.services.settings import HEALTH_PATH, ConnectionSettings
from src.client.ui.dialogs.decision_dialog import DecisionDialog, select_decision
from src.client.ui.dialogs.manual_control_dialog import ManualControlDialog
from src.client.ui.login_window import ROLE_LABELS, SYSTEM_NAME, UserSession
from src.client.ui.screens.admissions_screen import AdmissionsScreen
from src.client.ui.screens.audit_screen import AuditScreen
from src.client.ui.screens.comparison_screen import ComparisonScreen
from src.client.ui.screens.events_screen import EventsScreen
from src.client.ui.screens.network_screen import NetworkScreen
from src.client.ui.screens.object_screen import ObjectScreen
from src.client.ui.screens.overview_screen import OverviewScreen
from src.client.ui.screens.reports_screen import ReportsScreen
from src.client.ui.screens.runs_screen import RunsScreen
from src.client.ui.screens.safety_screen import SafetyScreen
from src.client.ui.screens.scenarios_screen import ScenariosScreen
from src.client.ui.screens.users_screen import UsersScreen
from src.client.ui.theme import (
    COLOR_BORDER,
    COLOR_SURFACE,
    COLOR_TEXT,
    COLOR_BACKGROUND,
    GRID,
    BADGES,
    SPACING_L,
    SPACING_M,
    SPACING_S,
    SelectionStripeDelegate,
)

TOP_BAR_HEIGHT = 48
NAV_WIDTH = 200
STATUS_BAR_HEIGHT = 28
HEALTH_INTERVAL_MS = 10000
HEALTH_TIMEOUT_MS = 3000

NAV_ACTIVE_BG = "#D1E9FF"

_NOTIFICATIONS = ("notifications", "Уведомления и журнал")
_REPORTS = ("reports", "Отчёты")
_AUDIT = ("audit", "Журнал и аудит")
NAV_BY_ROLE: dict[str, tuple[tuple[str, str], ...]] = {
    "OPERATOR": (("overview", "Обстановка"), _NOTIFICATIONS, _REPORTS),
    "ADMIN": (
        ("users", "Пользователи и роли"),
        ("network_config", "Конфигурация сети"),
        ("safety", "Параметры и ограничения"),
        ("admission", "Режимы и допуск"),
        _AUDIT,
        _REPORTS,
    ),
    "RESEARCHER": (
        ("scenarios", "Сценарии моделирования"),
        ("runs", "Запуски и обучение"),
        ("comparison", "Сравнение методов"),
        _REPORTS,
    ),
}
ROLE_ORDER = ("OPERATOR", "ADMIN", "RESEARCHER")


def sections_for_roles(roles: tuple[str, ...]) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    seen: set[str] = set()
    for role in ROLE_ORDER:
        if role not in roles:
            continue
        for key, title in NAV_BY_ROLE[role]:
            if key not in seen:
                seen.add(key)
                sections.append((key, title))
    return sections


class ServerMonitor(QObject):
    status_changed = Signal(bool)

    def __init__(self, server: ConnectionSettings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server = server
        self._reply: QNetworkReply | None = None

        self._manager = QNetworkAccessManager(self)
        self._manager.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._manager.finished.connect(self._on_finished)

        self._timer = QTimer(self)
        self._timer.setInterval(HEALTH_INTERVAL_MS)
        self._timer.timeout.connect(self.check)

    def start(self) -> None:
        self.check()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        reply, self._reply = self._reply, None
        if reply is not None:
            reply.abort()

    def check(self) -> None:
        if self._reply is not None:
            return
        request = QNetworkRequest(QUrl(self._server.url(HEALTH_PATH)))
        request.setTransferTimeout(HEALTH_TIMEOUT_MS)
        self._reply = self._manager.get(request)

    def _on_finished(self, reply: QNetworkReply) -> None:
        if reply is not self._reply:
            reply.deleteLater()
            return
        self._reply = None
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        reply.deleteLater()
        self.status_changed.emit(status == 200 and error == QNetworkReply.NetworkError.NoError)

class PlaceholderScreen(QWidget):
    def __init__(self, title: str, message: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        layout.setSpacing(SPACING_S)

        title_label = QLabel(title)
        title_label.setObjectName("Title")
        layout.addWidget(title_label)

        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(SPACING_L, SPACING_L, SPACING_L, SPACING_L)
        text = QLabel(message or "Раздел находится в разработке и будет добавлен на следующем этапе.")
        text.setProperty("role", "muted")
        text.setWordWrap(True)
        card_layout.addWidget(text)

        layout.addSpacing(SPACING_S)
        layout.addWidget(card)
        layout.addStretch(1)


def _badge_button_style(fg: str, bg: str, border: str) -> str:
    return (
        f"QPushButton {{ color: {fg}; background: {bg}; border: 1px solid {border}; "
        f"border-radius: 4px; padding: 4px 12px; min-height: 0px; font-size: 9pt; font-weight: 600; }}"
        f"QPushButton:hover {{ border-color: #FFFFFF; }}"
    )


class MainWindow(QMainWindow):
    logout_requested = Signal()
    object_opened = Signal(int, str)  # id объекта, название (для S04)

    def __init__(
        self,
        session: UserSession,
        provider: DataProvider | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._provider = provider or ResearchMockProvider()
        self._section_rows: dict[str, int] = {}
        self._overview: OverviewScreen | None = None
        self._object_screen: ObjectScreen | None = None
        self._events: EventsScreen | None = None
        self._overview_row: int | None = None
        self._reports: ReportsScreen | None = None

        self.setWindowTitle(SYSTEM_NAME)
        self.setMinimumSize(1280, 720)
        self.resize(1366, 768)

        self._build_ui()

        self._monitor = ServerMonitor(session.server, self)
        self._monitor.status_changed.connect(self._set_server_status)
        self._monitor.start()

    def _build_ui(self) -> None:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_top_bar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_navigation())
        self._stack = QStackedWidget()
        body.addWidget(self._stack, 1)
        root.addLayout(body, 1)
        self.setCentralWidget(container)

        self._build_status_bar()
        self._build_screens()

    def _build_top_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(TOP_BAR_HEIGHT)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(SPACING_L, 0, SPACING_L, 0)
        layout.setSpacing(SPACING_M)

        system_label = QLabel(SYSTEM_NAME)
        system_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(system_label)
        layout.addStretch(1)

        self._server_label = QLabel()
        layout.addWidget(self._server_label)

        roles = ", ".join(ROLE_LABELS.get(code, code) for code in self._session.roles)
        user_text = f"{self._session.full_name} · {roles}" if roles else self._session.full_name
        user_label = QLabel(user_text)
        layout.addWidget(user_label)

        self._notification_button = QPushButton()
        self._notification_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._notification_button.clicked.connect(lambda: self.show_section("notifications"))
        layout.addWidget(self._notification_button)

        logout_button = QPushButton("Выйти")
        logout_button.setCursor(Qt.CursorShape.PointingHandCursor)
        logout_button.setStyleSheet(_badge_button_style("#FFFFFF", "transparent", "#52606D"))
        logout_button.clicked.connect(self.logout_requested.emit)
        layout.addWidget(logout_button)

        self._set_unread(0)
        self._set_server_status(None)
        return bar

    def _build_navigation(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("NavPanel")
        panel.setFixedWidth(NAV_WIDTH)
        panel.setStyleSheet(
            f"QFrame#NavPanel {{ background: {COLOR_SURFACE}; border: none; "
            f"border-right: 1px solid {COLOR_BORDER}; }}"
        )
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, SPACING_S, 0, 0)
        layout.setSpacing(0)

        self._nav = QListWidget()
        self._nav.setItemDelegate(SelectionStripeDelegate(self._nav))
        self._nav.setFrameShape(QFrame.Shape.NoFrame)
        self._nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._nav.setStyleSheet(
            f"QListWidget {{ background: transparent; border: none; outline: 0; }}"
            f"QListWidget::item {{ padding: 8px 16px; color: {COLOR_TEXT}; }}"
            f"QListWidget::item:hover {{ background: {COLOR_BACKGROUND}; }}"
            f"QListWidget::item:selected {{ background: {NAV_ACTIVE_BG}; color: {COLOR_TEXT}; }}"
        )
        layout.addWidget(self._nav)
        return panel

    def _build_screens(self) -> None:
        sections = sections_for_roles(self._session.roles)
        if not sections:
            self._stack.addWidget(
                PlaceholderScreen(
                    "Нет доступных разделов",
                    "Для вашей учётной записи не назначены роли. Обратитесь к администратору.",
                )
            )
            return

        for row, (key, title) in enumerate(sections):
            item = QListWidgetItem(title)
            item.setSizeHint(QSize(NAV_WIDTH, GRID * 5))
            self._nav.addItem(item)
            self._section_rows[key] = row

            if key == "overview":
                screen: QWidget = OverviewScreen(self._provider)
                self._overview = screen  # type: ignore[assignment]
                screen.data_updated.connect(self._set_updated_at)
                screen.unread_changed.connect(self._set_unread)
                screen.open_notifications_requested.connect(
                    lambda: self.show_section("notifications")
                )
                screen.object_open_requested.connect(self.open_object)
                self._overview_row = row
                # Первое обновление экран выполнил до подключения сигналов.
                screen.refresh()
            elif key == "notifications":
                events = EventsScreen(self._provider)
                self._events = events
                events.data_updated.connect(self._set_updated_at)
                events.object_open_requested.connect(self.open_object)
                events.events_acknowledged.connect(self._refresh_screens)
                events.status_message.connect(lambda text: self.statusBar().showMessage(text, 5000))
                screen = events
            elif key == "reports":
                reports = ReportsScreen(self._provider)
                self._reports = reports
                reports.status_message.connect(lambda text: self.statusBar().showMessage(text, 5000))
                screen = reports
            elif key == "users":
                screen = UsersScreen(self._provider)
                screen.status_message.connect(self._show_status)
            elif key == "network_config":
                screen = NetworkScreen(self._provider)
                screen.status_message.connect(self._show_status)
                screen.configuration_changed.connect(self._refresh_screens)
            elif key == "safety":
                screen = SafetyScreen(self._provider)
                screen.status_message.connect(self._show_status)
                screen.limits_changed.connect(self._refresh_screens)
            elif key == "admission":
                screen = AdmissionsScreen(self._provider)
                screen.status_message.connect(self._show_status)
                screen.state_changed.connect(self._refresh_screens)
            elif key == "audit":
                screen = AuditScreen(self._provider)
            elif key == "scenarios":
                screen = ScenariosScreen(self._provider)
                screen.status_message.connect(self._show_status)
            elif key == "runs":
                screen = RunsScreen(self._provider)
                screen.status_message.connect(self._show_status)
            elif key == "comparison":
                screen = ComparisonScreen(self._provider)
            else:
                screen = PlaceholderScreen(title)
            self._stack.addWidget(screen)

        if self._overview is not None:
            self._object_screen = ObjectScreen(self._provider)
            self._object_screen.back_requested.connect(self.close_object)
            self._object_screen.data_updated.connect(self._set_updated_at)
            self._object_screen.manual_control_requested.connect(self._on_manual_control_requested)
            self._object_screen.decision_requested.connect(self._on_decision_requested)
            self._stack.addWidget(self._object_screen)

        self._nav.currentRowChanged.connect(self._stack.setCurrentIndex)
        # Повторный клик по текущему пункту возвращает к самому разделу.
        self._nav.itemClicked.connect(lambda item: self._stack.setCurrentIndex(self._nav.row(item)))
        self._nav.setCurrentRow(0)

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        bar.setFixedHeight(STATUS_BAR_HEIGHT)
        bar.setSizeGripEnabled(False)
        self._updated_label = QLabel("Данные ещё не получены")
        self._updated_label.setProperty("role", "muted")
        self._updated_label.setContentsMargins(SPACING_M, 0, 0, 0)
        bar.addWidget(self._updated_label, 1)

    def show_section(self, key: str) -> None:
        row = self._section_rows.get(key)
        if row is not None:
            self._nav.setCurrentRow(row)

    def open_object(self, object_id: int, name: str) -> None:
        if self._object_screen is None:
            return
        self._object_screen.set_object(object_id, name)
        if self._overview_row is not None:
            self._nav.blockSignals(True)
            self._nav.setCurrentRow(self._overview_row)  # в меню остаётся «Обстановка»
            self._nav.blockSignals(False)
        self._stack.setCurrentWidget(self._object_screen)
        self.object_opened.emit(object_id, name)

    def close_object(self) -> None:
        if self._overview_row is not None:
            self._nav.setCurrentRow(self._overview_row)
            self._stack.setCurrentIndex(self._overview_row)

    def _on_manual_control_requested(self, object_id: int) -> None:
        detail = self._provider.object_detail(object_id)
        if detail is None:
            self._show_message("Ручное управление", "Данные по объекту не получены.", QMessageBox.Icon.Warning)
            return
        if not detail.is_controllable:
            self._show_message(
                "Ручное управление",
                "Объект вне зоны покрытия системы: ручное управление недоступно.",
                QMessageBox.Icon.Information,
            )
            return

        if detail.control_state_code != "MANUAL":
            if not self._confirm_takeover(detail.name):
                return
            result = self._provider.take_over(object_id, None)
            self._refresh_screens()
            if not result.ok:
                self._show_message("Ручное управление", result.message, QMessageBox.Icon.Warning)
                return
            detail = self._provider.object_detail(object_id)
            if detail is None:
                return

        dialog = ManualControlDialog(self._provider, detail, self)
        dialog.exec()
        self._refresh_screens()
        if dialog.outcome:
            self.statusBar().showMessage(dialog.result_message, 5000)

    def _confirm_takeover(self, name: str) -> bool:
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            "Переход на ручное управление",
            f"Перейти на ручное управление объектом «{name}»?\n\n"
            "Автоматика для объекта будет остановлена, ожидающие решения системы отменены.",
            QMessageBox.StandardButton.NoButton,
            self,
        )
        go = box.addButton("Перейти", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is go

    def _on_decision_requested(self, object_id: int) -> None:
        detail = self._provider.object_detail(object_id)
        decision = select_decision(detail) if detail is not None else None
        if detail is None or decision is None:
            self._show_message(
                "Решение системы", "По объекту ещё нет решений системы.", QMessageBox.Icon.Information
            )
            return
        dialog = DecisionDialog(self._provider, detail, decision, self)
        dialog.exec()
        self._refresh_screens()
        if dialog.outcome == "confirmed":
            self.statusBar().showMessage("Решение подтверждено и передано контроллеру", 5000)
        elif dialog.outcome == "rejected":
            self.statusBar().showMessage("Решение отклонено", 5000)

    def _refresh_screens(self) -> None:
        if self._object_screen is not None:
            self._object_screen.refresh()
        if self._overview is not None:
            self._overview.refresh()
        if self._events is not None:
            self._events.refresh(force=True)

    def _show_status(self, text: str) -> None:
        self.statusBar().showMessage(text, 5000)

    def _show_message(self, title: str, text: str, icon: QMessageBox.Icon) -> None:
        box = QMessageBox(icon, title, text, QMessageBox.StandardButton.NoButton, self)
        box.addButton("Закрыть", QMessageBox.ButtonRole.AcceptRole)
        box.exec()

    def _set_server_status(self, connected: bool | None) -> None:
        if connected is None:
            text, color = "Сервер: проверка…", "#D0D5DD"
        elif connected:
            text, color = "Сервер: подключено", "#6CE9A6"
        else:
            text, color = "Сервер: не подключено", "#FDA29B"
        self._server_label.setText(text)
        self._server_label.setStyleSheet(f"color: {color}; font-weight: 600;")

    def _set_unread(self, count: int) -> None:
        if count > 0:
            style = BADGES["warning"]
            text = f"{style.icon} Уведомления: {count}"
            css = _badge_button_style(style.fg, style.bg, style.border)
        else:
            text = "Уведомления: 0"
            css = _badge_button_style("#D0D5DD", "#2B3F52", "#52606D")
        self._notification_button.setText(text)
        self._notification_button.setStyleSheet(css)

    def _set_updated_at(self, moment: datetime) -> None:
        self._updated_label.setText(f"Данные обновлены в {moment:%H:%M:%S}")

    def closeEvent(self, event: QCloseEvent) -> None:
        self._monitor.stop()
        if self._overview is not None:
            self._overview.stop()
        if self._object_screen is not None:
            self._object_screen.stop()
        if self._events is not None:
            self._events.stop()
        for index in range(self._stack.count()):
            stop = getattr(self.stack.widget(index), "stop", None)
            if callable(stop):
                stop()
        provider_stop() = getattr(self._provider, "stop", None)
        if callable(provider_stop):
            provider_stop()()
        super().closeEvent(event)