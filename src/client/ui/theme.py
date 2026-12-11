from __future__ import annotations

from dataclasses import dataclass
from string import Template

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

# Сетка
GRID = 8
SPACING_XS = GRID // 2    # 4
SPACING_S = GRID          # 8
SPACING_M = GRID * 2      # 16
SPACING_L = GRID * 3      # 24
SPACING_XL = GRID * 4     # 32
CONTROL_HEIGHT = GRID * 5  # 40
STRIPE_WIDTH = 4

RADIUS_CARD = 6
RADIUS_CONTROL = 4

# Палитра UI Kit
COLOR_BACKGROUND = "#F4F6F8"
COLOR_SURFACE = "#FFFFFF"
COLOR_TOPBAR = "#1B2B3A"
COLOR_ACCENT = "#1F5FA8"
COLOR_ROW_SELECTED = "#EEF4FB"

COLOR_TEXT = "#1F2933"
COLOR_TEXT_MUTED = "#52606D"
COLOR_BORDER = "#CBD2D9"
COLOR_DISABLED_BG = "#E4E7EB"
COLOR_DISABLED_TEXT = "#52606D"
COLOR_TABLE_HEADER = "#E4E7EB"

COLOR_ACCENT_HOVER = "#194F8C"
COLOR_ACCENT_PRESSED = "#143F70"

# Шрифт
FONT_FAMILY = "Segoe UI"
FONT_SIZE_BASE = 10.0
FONT_SIZE_TITLE = 16.5
FONT_SIZE_SMALL = 9.0

# Светофор и шкала загруженности
LAMP_RED = "#D92D20"
LAMP_YELLOW = "#F5B800"
LAMP_GREEN = "#12B76A"
LAMP_OFF = "#D0D5DD"

LOAD_SCALE = ("#E8F1FB", "#B8D4F0", "#7FAEE0", "#2F6DB5", "#173F73")


# Бейджи
@dataclass(frozen=True)
class BadgeStyle:
    fg: str
    bg: str
    border: str
    icon: str


BADGES: dict[str, BadgeStyle] = {
    # Важность событий
    "info":      BadgeStyle("#175CD3", "#D1E9FF", "#84CAFF", "●"),
    "warning":   BadgeStyle("#93370D", "#FEF0C7", "#F7B267", "▲"),
    "critical":  BadgeStyle("#B42318", "#FEE4E2", "#FDA29B", "■"),
    # Норма / внимание / ошибка
    "ok":        BadgeStyle("#1F2933", COLOR_SURFACE, COLOR_BORDER, "✔"),
    "attention": BadgeStyle("#1F2933", COLOR_SURFACE, COLOR_BORDER, "⚠"),
    "error":     BadgeStyle("#B42318", COLOR_SURFACE, COLOR_BORDER, "✖"),
    "neutral":   BadgeStyle(COLOR_TEXT_MUTED, COLOR_BACKGROUND, COLOR_BORDER, "○"),
    # Состояния управления
    "state_classic":          BadgeStyle("#344054", "#EAECF0", "#CBD2D9", "○"),
    "state_decision_support":  BadgeStyle("#175CD3", "#D1E9FF", "#84CAFF", "◐"),
    "state_automated":        BadgeStyle("#0B5D75", "#CFF9FE", "#67E3F9", "◉"),
    "state_manual":           BadgeStyle("#5925DC", "#EBE9FE", "#C4B5FD", "◆"),
}

CONTROL_STATE_BADGE: dict[str, str] = {
    "CLASSIC": "state_classic",
    "DECISION_SUPPORT": "state_decision_support",
    "AUTOMATED": "state_automated",
    "MANUAL": "state_manual",
}
CONTROL_STATE_LABELS: dict[str, str] = {
    "CLASSIC": "Классический режим",
    "DECISION_SUPPORT": "Поддержка решений",
    "AUTOMATED": "Автоматизированный",
    "MANUAL": "Ручное управление",
}


_QSS = Template(
    """
* {
    font-family: "${font}";
    font-size: ${size}pt;
    color: ${text};
}
QMainWindow, QDialog, QWidget#Page {
    background: ${bg};
}
QToolTip {
    background: ${topbar};
    color: #FFFFFF;
    border: 1px solid ${topbar};
    padding: 4px 8px;
}

/* Верхняя панель */
QFrame#TopBar {
    background: ${topbar};
    border: none;
}
QFrame#TopBar QLabel {
    color: #FFFFFF;
    background: transparent;
}

/* Карточки */
QFrame#Card {
    background: ${surface};
    border: 1px solid ${border};
    border-radius: ${radius_card}px;
}

/* Текст*/
QLabel {
    background: transparent;
}
QLabel#Title {
    font-size: ${size_title}pt;
    font-weight: 600;
}
QLabel#Subtitle, QLabel[role="muted"] {
    color: ${muted};
    font-size: ${size_small}pt;
}
QLabel#ErrorLabel {
    color: ${critical_fg};
    background: ${critical_bg};
    border: 1px solid ${critical_border};
    border-radius: ${radius_control}px;
    padding: 8px;
}

/* Поля ввода */
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background: ${surface};
    border: 1px solid ${border};
    border-radius: ${radius_control}px;
    padding: 4px 8px;
    min-height: 24px;
    selection-background-color: ${accent};
    selection-color: #FFFFFF;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid ${accent};
}
QLineEdit[invalid="true"], QSpinBox[invalid="true"] {
    border: 1px solid ${critical_fg};
}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {
    background: ${disabled_bg};
    color: ${disabled_text};
}

/* Кнопки */
QPushButton {
    background: ${surface};
    color: ${text};
    border: 1px solid ${border};
    border-radius: ${radius_control}px;
    padding: 8px 16px;
    min-height: 24px;
}
QPushButton:hover   { border-color: ${accent}; }
QPushButton:pressed { background: ${row_selected}; }
QPushButton:focus   { border: 1px solid ${accent}; }
QPushButton:disabled {
    background: ${disabled_bg};
    color: ${disabled_text};
    border-color: ${border};
}
QPushButton[variant="primary"] {
    background: ${accent};
    color: #FFFFFF;
    border: 1px solid ${accent};
    font-weight: 600;
}
QPushButton[variant="primary"]:hover   { background: ${accent_hover}; border-color: ${accent_hover}; }
QPushButton[variant="primary"]:pressed { background: ${accent_pressed}; border-color: ${accent_pressed}; }
QPushButton[variant="primary"]:disabled {
    background: ${disabled_bg};
    color: ${disabled_text};
    border-color: ${border};
}
QPushButton[variant="danger"] {
    background: ${surface};
    color: ${critical_fg};
    border: 1px solid ${critical_fg};
}
QPushButton[variant="danger"]:hover { background: ${critical_bg}; }
QPushButton[variant="link"] {
    background: transparent;
    border: none;
    color: ${accent};
    padding: 4px 8px;
    text-decoration: underline;
}
QPushButton[variant="link"]:disabled {
    background: transparent;
    color: ${disabled_text};
}

/* Таблицы и списки */
QTableView, QTreeView, QListView {
    background: ${surface};
    alternate-background-color: ${surface};
    border: 1px solid ${border};
    gridline-color: ${border};
    outline: 0;
}
QTableView::item, QTreeView::item, QListView::item {
    padding: 4px 8px;
}
QTableView::item:selected, QTreeView::item:selected, QListView::item:selected {
    background: ${row_selected};
    color: ${text};
}
QHeaderView::section {
    background: ${table_header};
    color: ${text};
    border: none;
    border-bottom: 1px solid ${border};
    padding: 8px;
    font-weight: 600;
}

/* Вкладки */
QTabWidget::pane { border: 1px solid ${border}; background: ${surface}; }
QTabBar::tab {
    background: ${disabled_bg};
    border: 1px solid ${border};
    border-bottom: none;
    padding: 8px 16px;
}
QTabBar::tab:selected {
    background: ${surface};
    border-top: 2px solid ${accent};
    font-weight: 600;
}

/* Полосы прокрутки */
QScrollBar:vertical   { background: ${bg}; width: 12px; margin: 0; }
QScrollBar:horizontal { background: ${bg}; height: 12px; margin: 0; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: ${border};
    border-radius: ${radius_control}px;
    min-height: 24px;
    min-width: 24px;
}
QScrollBar::handle:hover { background: ${muted}; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }

QStatusBar { background: ${surface}; border-top: 1px solid ${border}; }
QGroupBox {
    border: 1px solid ${border};
    border-radius: ${radius_card}px;
    margin-top: 16px;
    padding: 16px 8px 8px 8px;
}
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }
"""
)


def _badge_rules() -> str:
    rules = [
        f"QLabel[badge] {{ border: 1px solid {COLOR_BORDER}; "
        f"border-radius: {RADIUS_CONTROL}px; padding: 2px 8px; "
        f"font-size: {FONT_SIZE_SMALL}pt; font-weight: 600; }}"
    ]
    for key, style in BADGES.items():
        rules.append(
            f'QLabel[badge="{key}"] {{ color: {style.fg}; '
            f"background: {style.bg}; border: 1px solid {style.border}; }}"
        )
    return "\n".join(rules)


def build_stylesheet() -> str:
    crit = BADGES["critical"]
    values = {
        "font": FONT_FAMILY,
        "size": f"{FONT_SIZE_BASE:g}",
        "size_title": f"{FONT_SIZE_TITLE:g}",
        "size_small": f"{FONT_SIZE_SMALL:g}",
        "bg": COLOR_BACKGROUND,
        "surface": COLOR_SURFACE,
        "topbar": COLOR_TOPBAR,
        "text": COLOR_TEXT,
        "accent": COLOR_ACCENT,
        "accent_hover": COLOR_ACCENT_HOVER,
        "accent_pressed": COLOR_ACCENT_PRESSED,
        "row_selected": COLOR_ROW_SELECTED,
        "muted": COLOR_TEXT_MUTED,
        "border": COLOR_BORDER,
        "disabled_bg": COLOR_DISABLED_BG,
        "disabled_text": COLOR_DISABLED_TEXT,
        "table_header": COLOR_TABLE_HEADER,
        "radius_card": str(RADIUS_CARD),
        "radius_control": str(RADIUS_CONTROL),
        "critical_fg": crit.fg,
        "critical_bg": crit.bg,
        "critical_border": crit.border,
    }
    return _QSS.substitute(values) + "\n" + _badge_rules()


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    font = QFont(FONT_FAMILY)
    font.setPointSizeF(FONT_SIZE_BASE)
    app.setFont(font)
    app.setStyleSheet(build_stylesheet())


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_badge(label: QLabel, kind: str, text: str) -> None:
    if kind not in BADGES:
        kind = "neutral"
    label.setText(f"{BADGES[kind].icon} {text}")
    label.setProperty("badge", kind)
    repolish(label)


def set_control_state_badge(label: QLabel, state_code: str, text: str | None = None) -> None:
    kind = CONTROL_STATE_BADGE.get(state_code, "neutral")
    caption = text or CONTROL_STATE_LABELS.get(state_code, state_code)
    set_badge(label, kind, caption)


def clear_badge(label: QLabel) -> None:
    label.setText("")
    label.setProperty("badge", None)
    repolish(label)


def set_invalid(widget: QWidget, invalid: bool) -> None:
    widget.setProperty("invalid", "true" if invalid else "false")
    repolish(widget)


class SelectionStripeDelegate(QStyledItemDelegate):

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        super().paint(painter, option, index)
        if index.column() != 0:
            return
        if option.state & QStyle.StateFlag.State_Selected:
            rect: QRect = option.rect
            painter.save()
            painter.fillRect(
                QRect(rect.left(), rect.top(), STRIPE_WIDTH, rect.height()),
                QColor(COLOR_ACCENT),
            )
            painter.restore()

    def initStyleOption(self, option: QStyleOptionViewItem, index) -> None:
        super().initStyleOption(option, index)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        option.displayAlignment |= Qt.AlignmentFlag.AlignVCenter
