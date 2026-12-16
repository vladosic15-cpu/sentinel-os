"""
Генератор QSS (Qt Style Sheet) для Sentinel OS.

Использует .replace() с плейсхолдерами __KEY__, чтобы фигурные скобки CSS
не конфликтовали с синтаксисом Python.

Правила, за которые уже спотыкались (см. docs/STATE.md):
  • комментарий /* */ ВНУТРИ правила ломает правило целиком —
    поэтому все комментарии стоят отдельными строками между блоками;
  • 8-значный hex (#rrggbbaa) разбирается как альфа не всегда —
    прозрачность берётся из ключей темы (bg_active, border, ...);
  • иконки галочки и стрелки комбобокса — PNG-файлы в
    %APPDATA%\\SentinelOS\\icons\\, а не data:-URI: SVG через data:
    Qt грузит непредсказуемо.

Что здесь есть, а чего нет:
  QSS отвечает только за ЦВЕТ, ГРАНИЦУ, ОТСТУПЫ и ТИПОГРАФИКУ обычных
  виджетов. Всё, что рисуется QPainter-ом (пункты меню, кнопки окна,
  карточки метрик, тумблеры, знак, иконки), оформляется в своём модуле:
  QSS не умеет менять цвет ИКОНКИ по состоянию :hover / :checked, а
  табличные цифры (OpenType `tnum`) в QSS недоступны в принципе —
  их включает ui/theme/fonts.py.

Проверено на Qt 6.12.1:
  • font-family: "Inter Variable" из QSS резолвится в загруженный
    вариативный Inter, веса 400/500/600 берутся из его осей;
  • letter-spacing в QSS РАБОТАЕТ (Qt его разбирает, хотя в списке
    поддерживаемых свойств он не значится) — разрядка капсовых
    подписей задаётся здесь, а не в коде страниц.
"""

from ui.theme import fonts

# Единые метрики и скругления всей дизайн-системы.
# Радиусы намеренно небольшие: крупное скругление (12–18px) сразу
# превращает интерфейс в «мобильный», а швейцарский стиль держится
# на почти прямых углах и волосяных линиях.
R_CARD = 10
R_CTRL = 7
R_PILL = 8
R_TILE = 8

# ── Размеры каркаса (используются и в коде, чтобы не разъезжались) ──────
TITLEBAR_H = 36
RAIL_W = 216
RAIL_W_COLLAPSED = 64
INSPECTOR_W = 300
STATUSBAR_H = 26
CONTENT_PAD = 24


def build(t: dict) -> str:
    qss = """
    /* ── База ─────────────────────────────────────────────────────── */
    QMainWindow {
        background: __BG_DARK__;
    }
    QWidget#Root {
        background: __BG_DARK__;
    }
    QWidget {
        color: __TEXT_MAIN__;
        font-family: __FAMILY__;
        font-size: __FS_BODY__px;
        font-weight: 400;
    }
    QDialog {
        background: __BG_PANEL__;
    }
    QToolTip {
        background: __BG_HEAD__;
        color: __TEXT_MAIN__;
        border: 1px solid __BORDER__;
        border-radius: __R_CTRL__px;
        padding: 6px 10px;
        font-size: __FS_CAPTION__px;
    }
    QMenu {
        background: __BG_HEAD__;
        color: __TEXT_MAIN__;
        border: 1px solid __BORDER__;
        border-radius: __R_CTRL__px;
        padding: 5px;
    }
    QMenu::item {
        padding: 6px 22px 6px 12px;
        border-radius: 5px;
        font-size: __FS_CAPTION__px;
    }
    QMenu::item:selected {
        background: __BG_ACTIVE__;
        color: __ACCENT_PRIMARY__;
    }
    QMenu::separator {
        height: 1px;
        background: __BORDER_SOFT__;
        margin: 5px 8px;
    }

    /* ══ Титульная полоса ═══════════════════════════════════════════
       Раньше здесь стоял чип «СИСТЕМА АКТИВНА» по центру: он занимал
       место, дублировал статусную строку и делал шапку похожей на
       панель управления. Теперь шапка — только «где я» и кнопки окна. */
    QWidget#TitleBar {
        background: __BG_PANEL__;
        border-bottom: 1px solid __BORDER_SOFT__;
    }
    QLabel#TitleBarPage {
        color: __TEXT_MAIN__;
        font-size: __FS_BODY_STRONG__px;
        font-weight: 600;
        letter-spacing: -0.1px;
    }
    QLabel#TitleBarHint {
        color: __TEXT_DIM__;
        font-size: __FS_CAPTION__px;
    }
    QLabel#TitleBarChipAccent {
        color: __ACCENT_PRIMARY__;
        background: __BG_ACTIVE__;
        border: 1px solid __GLOW_BORDER__;
        border-radius: __R_PILL__px;
        padding: 2px 9px;
        font-size: __FS_MICRO__px;
        font-weight: 600;
        letter-spacing: __TR_MICRO__px;
    }

    /* ══ Рейка навигации ════════════════════════════════════════════ */
    QWidget#Sidebar {
        background: __BG_PANEL__;
        border-right: 1px solid __BORDER_SOFT__;
    }
    QWidget#SidebarNavHost {
        background: transparent;
    }
    QFrame#SidebarDivider {
        background: __BORDER_SOFT__;
        max-height: 1px;
        border: none;
    }
    QLabel#SidebarBrand {
        color: __TEXT_MAIN__;
        font-size: 14px;
        font-weight: 600;
        letter-spacing: -0.2px;
    }
    QLabel#SidebarBrandSub {
        color: __TEXT_DIM__;
        font-size: __FS_MICRO__px;
        font-weight: 600;
        letter-spacing: __TR_MICRO__px;
    }
    QLabel#SidebarGroup {
        color: __TEXT_DIM__;
        font-size: __FS_MICRO__px;
        font-weight: 600;
        letter-spacing: __TR_MICRO__px;
    }

    /* ══ Инспектор ══════════════════════════════════════════════════ */
    QWidget#Inspector {
        background: __BG_PANEL__;
        border-left: 1px solid __BORDER_SOFT__;
    }
    QWidget#InspectorHead {
        background: transparent;
        border-bottom: 1px solid __BORDER_SOFT__;
    }
    QLabel#InspectorTitle {
        color: __TEXT_MAIN__;
        font-size: __FS_LABEL__px;
        font-weight: 600;
        letter-spacing: __TR_LABEL__px;
    }
    QLabel#InspectorSection {
        color: __TEXT_DIM__;
        font-size: __FS_MICRO__px;
        font-weight: 600;
        letter-spacing: __TR_MICRO__px;
    }
    QLabel#InspectorKey {
        color: __TEXT_MUTED__;
        font-size: __FS_CAPTION__px;
    }
    QLabel#InspectorValue {
        color: __TEXT_MAIN__;
        font-size: __FS_CAPTION__px;
        font-weight: 500;
    }
    QFrame#InspectorRow {
        background: transparent;
        border-bottom: 1px solid __BORDER_SOFT__;
    }
    QLabel#InspectorNote {
        color: __TEXT_DIM__;
        font-size: __FS_CAPTION__px;
    }

    /* ══ Статус-строка ══════════════════════════════════════════════
       Полоса 26px по низу окна: единственное место, где живут «живые»
       показатели. Из шапки статус уехал сюда, чтобы шапка не мигала
       цифрами и оставалась спокойной. */
    QWidget#StatusBar {
        background: __BG_PANEL__;
        border-top: 1px solid __BORDER_SOFT__;
    }
    QLabel#StatusKey {
        color: __TEXT_DIM__;
        font-size: __FS_MICRO__px;
        font-weight: 600;
        letter-spacing: __TR_MICRO__px;
    }
    QLabel#StatusValue {
        color: __TEXT_MUTED__;
        font-size: __FS_CAPTION__px;
        font-weight: 500;
    }

    /* ══ Заголовки страниц и секций ═════════════════════════════════ */
    QLabel#PageTitle {
        color: __TEXT_MAIN__;
        font-size: __FS_TITLE__px;
        font-weight: 600;
        letter-spacing: -0.3px;
    }
    QLabel#PageSubtitle {
        color: __TEXT_MUTED__;
        font-size: __FS_SUBTITLE__px;
    }
    QLabel#SectionLabel {
        color: __TEXT_DIM__;
        font-size: __FS_MICRO__px;
        font-weight: 600;
        letter-spacing: __TR_MICRO__px;
    }

    /* ══ Редакционная строка показателя ═════════════════════════════
       Замена «карточки с толстой цветной полосой». Число — крупное и
       табличное, справа; слева — подпись; снизу — волосяная линия.
       Границы и заливка здесь не нужны: строку отделяет воздух. */
    QFrame#Row {
        background: transparent;
        border: none;
        border-bottom: 1px solid __BORDER_SOFT__;
    }
    QFrame#RowLast {
        background: transparent;
        border: none;
    }
    QLabel#RowLabel {
        color: __TEXT_MUTED__;
        font-size: __FS_CAPTION__px;
        font-weight: 500;
    }
    QLabel#RowHint {
        color: __TEXT_DIM__;
        font-size: __FS_CAPTION__px;
    }
    QLabel#RowValue {
        color: __TEXT_MAIN__;
        font-size: __FS_FIGURE__px;
        font-weight: 600;
        letter-spacing: -0.4px;
    }
    QLabel#RowUnit {
        color: __TEXT_MUTED__;
        font-size: __FS_BODY__px;
        font-weight: 500;
    }
    /* Характеристики компьютера — текст, а не число показателя:
       #RowValue (крупная шкала, 24 px) делал строку вроде
       «Intel(R) Core(TM) i3-10105F CPU @ 3.70GHz» во всю карточку. */
    QLabel#SpecValue {
        color: __TEXT_MAIN__;
        font-size: __FS_BODY_MEDIUM__px;
        font-weight: 500;
    }

    /* ══ Карточки (остаются там, где нужна группировка) ═════════════ */
    QFrame#Card {
        background: __BG_CARD__;
        border: 1px solid __BORDER_SOFT__;
        border-radius: __R_CARD__px;
    }
    QFrame#Card:hover {
        border: 1px solid __BORDER__;
    }
    QFrame#CardHead {
        background: transparent;
        border-bottom: 1px solid __BORDER_SOFT__;
    }
    QLabel#CardTitle {
        color: __TEXT_MAIN__;
        font-size: __FS_BODY_MEDIUM__px;
        font-weight: 600;
    }
    QLabel#CardHint {
        color: __TEXT_MUTED__;
        font-size: __FS_CAPTION__px;
    }

    /* ══ Системная карточка и метрики ═══════════════════════════════ */
    QLabel#SysKey {
        color: __TEXT_MUTED__;
        font-size: __FS_CAPTION__px;
    }
    QLabel#SysValue {
        color: __TEXT_MAIN__;
        font-size: __FS_CAPTION__px;
        font-weight: 500;
    }
    QLabel#MetricTitle {
        color: __TEXT_DIM__;
        font-size: __FS_MICRO__px;
        font-weight: 600;
        letter-spacing: __TR_MICRO__px;
    }
    QLabel#MetricValue {
        color: __TEXT_MAIN__;
        font-size: __FS_DISPLAY__px;
        font-weight: 600;
        letter-spacing: -0.6px;
    }
    QLabel#MetricUnit {
        color: __TEXT_MUTED__;
        font-size: __FS_BODY__px;
        font-weight: 500;
    }
    QLabel#MonoValue {
        color: __TEXT_MAIN__;
        font-family: __MONO__;
        font-size: __FS_CODE__px;
        font-weight: 500;
    }

    /* ══ Скелетон загрузки ══════════════════════════════════════════ */
    QFrame#Skeleton {
        background: __BG_CARD__;
        border: none;
        border-radius: __R_TILE__px;
    }

    /* ══ Пустое состояние ════════════════════════════════════════════ */
    QLabel#EmptyTitle {
        color: __TEXT_MAIN__;
        font-size: __FS_SUBTITLE__px;
        font-weight: 500;
    }
    QLabel#EmptyHint {
        color: __TEXT_MUTED__;
        font-size: __FS_CAPTION__px;
    }

    /* ══ Плагины ════════════════════════════════════════════════════ */
    QLabel#PluginName {
        color: __TEXT_MAIN__;
        font-size: __FS_BODY_STRONG__px;
        font-weight: 600;
    }
    QLabel#PluginError {
        color: __ACCENT_DANGER__;
        font-size: __FS_BODY_STRONG__px;
        font-weight: 600;
    }
    QLabel#PluginDisabled {
        color: __TEXT_MUTED__;
        font-size: __FS_BODY_STRONG__px;
        font-weight: 600;
    }
    QLabel#PluginOffHint {
        color: __ACCENT_WARN__;
        font-size: __FS_CAPTION__px;
        font-weight: 500;
    }
    QLabel#FieldLabel {
        color: __TEXT_MAIN__;
        font-weight: 500;
    }
    QLabel#CountPill {
        color: __ACCENT_PRIMARY__;
        background: __BG_ACTIVE__;
        border: 1px solid __BORDER_SOFT__;
        border-radius: __R_PILL__px;
        padding: 3px 10px;
        font-size: __FS_CAPTION__px;
        font-weight: 600;
    }
    QFrame#CatalogRow {
        background: __BG_CARD__;
        border: 1px solid __BORDER_SOFT__;
        border-radius: __R_CARD__px;
    }
    QFrame#CatalogRow:hover {
        border: 1px solid __BORDER__;
    }

    /* ══ Страница «Сведения» ════════════════════════════════════════ */
    QFrame#AboutCard {
        background: __BG_CARD__;
        border: 1px solid __BORDER_SOFT__;
        border-radius: __R_CARD__px;
    }
    QLabel#AboutCardTitle {
        color: __TEXT_MAIN__;
        font-size: __FS_BODY_STRONG__px;
        font-weight: 600;
    }
    QLabel#AboutCardBody {
        color: __TEXT_MUTED__;
        font-size: __FS_BODY__px;
    }

    /* ══ Журнал истории и логи ══════════════════════════════════════ */
    QPlainTextEdit#LogView {
        background: __TERM_BG__;
        color: __TERM_FG__;
        border: 1px solid __BORDER_SOFT__;
        border-radius: __R_CARD__px;
        padding: 10px 14px;
        font-family: __MONO__;
        font-size: __FS_CODE__px;
        selection-background-color: __ACCENT_PRIMARY__;
        selection-color: __TEXT_ON_ACCENT__;
    }

    /* ══ Кнопки ═════════════════════════════════════════════════════ */
    QPushButton {
        background: __BG_RAISE__;
        color: __TEXT_MAIN__;
        border: 1px solid __BORDER_SOFT__;
        border-radius: __R_CTRL__px;
        padding: 6px 14px;
        font-size: __FS_BODY__px;
        font-weight: 500;
        min-height: 18px;
    }
    QPushButton:hover {
        background: __BG_HOVER__;
        border: 1px solid __BORDER__;
    }
    QPushButton:pressed {
        background: __BG_ACTIVE__;
    }
    QPushButton:focus {
        border: 1px solid __ACCENT_PRIMARY__;
        outline: none;
    }
    QPushButton:disabled {
        background: transparent;
        color: __TEXT_DIM__;
        border-color: __BORDER_SOFT__;
    }
    QPushButton#AccentBtn {
        background: __ACCENT_PRIMARY__;
        color: __TEXT_ON_ACCENT__;
        border: 1px solid __ACCENT_PRIMARY__;
        font-weight: 600;
    }
    QPushButton#AccentBtn:hover {
        background: __ACCENT_SECOND__;
        border-color: __ACCENT_SECOND__;
        color: __TEXT_ON_ACCENT__;
    }
    QPushButton#DangerBtn {
        background: transparent;
        color: __ACCENT_DANGER__;
        border: 1px solid __BORDER_SOFT__;
        font-weight: 500;
    }
    QPushButton#DangerBtn:hover {
        background: __ACCENT_DANGER__;
        border-color: __ACCENT_DANGER__;
        color: __TEXT_ON_ACCENT__;
    }
    QPushButton#GhostBtn {
        background: transparent;
        color: __TEXT_MUTED__;
        border: 1px solid transparent;
        font-weight: 500;
    }
    QPushButton#GhostBtn:hover {
        background: __BG_HOVER__;
        color: __TEXT_MAIN__;
        border: 1px solid __BORDER_SOFT__;
    }

    /* ══ Кнопка захвата горячей клавиши ═════════════════════════════ */
    QPushButton#HotkeyBtn {
        background: __BG_RAISE__;
        color: __TEXT_MAIN__;
        border: 1px solid __BORDER__;
        border-radius: __R_CTRL__px;
        padding: 7px 14px;
        font-family: __MONO__;
        font-size: __FS_CODE__px;
        font-weight: 500;
    }
    QPushButton#HotkeyBtn:hover {
        border-color: __ACCENT_PRIMARY__;
        background: __BG_ACTIVE__;
    }
    QPushButton#HotkeyBtnActive {
        background: __ACCENT_PRIMARY__;
        color: __TEXT_ON_ACCENT__;
        border: 1px solid __ACCENT_PRIMARY__;
        border-radius: __R_CTRL__px;
        padding: 7px 14px;
        font-weight: 600;
    }

    /* ══ Терминал ═══════════════════════════════════════════════════ */
    QWidget#TerminalDrawer {
        background: __TERM_BG__;
        border-top: 1px solid __BORDER__;
    }
    QWidget#TerminalHead {
        background: __BG_PANEL__;
        border-bottom: 1px solid __BORDER_SOFT__;
    }
    QPlainTextEdit#TerminalLog {
        background: __TERM_BG__;
        color: __TERM_FG__;
        border: none;
        padding: 10px 14px;
        font-family: __MONO__;
        font-size: __FS_CODE__px;
        selection-background-color: __ACCENT_PRIMARY__;
        selection-color: __TEXT_ON_ACCENT__;
    }
    QLineEdit#TerminalInput {
        background: transparent;
        color: __TEXT_MAIN__;
        border: none;
        padding: 8px 12px;
        font-family: __MONO__;
        font-size: __FS_CODE__px;
    }
    QPushButton#TerminalToggle {
        background: transparent;
        color: __ACCENT_PRIMARY__;
        border: none;
        border-radius: 5px;
        padding: 4px 9px;
        font-family: __MONO__;
        font-size: __FS_CODE_SMALL__px;
        font-weight: 500;
    }
    QPushButton#TerminalToggle:hover {
        background: __BG_ACTIVE__;
    }
    QPushButton#TerminalMini {
        background: transparent;
        color: __TEXT_MUTED__;
        border: 1px solid __BORDER_SOFT__;
        border-radius: 5px;
        padding: 3px 9px;
        font-size: __FS_CAPTION__px;
        font-weight: 500;
    }
    QPushButton#TerminalMini:hover {
        background: __BG_HOVER__;
        color: __TEXT_MAIN__;
        border-color: __BORDER__;
    }

    /* ══ Скролл-бар: полоса 6px, без стрелок ════════════════════════ */
    QScrollBar:vertical {
        background: transparent;
        width: 6px;
        margin: 3px 1px 3px 1px;
        border: none;
    }
    QScrollBar::handle:vertical {
        background: __BORDER__;
        min-height: 32px;
        border-radius: 3px;
    }
    QScrollBar::handle:vertical:hover {
        background: __TEXT_DIM__;
    }
    QScrollBar::add-line:vertical,
    QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical,
    QScrollBar::sub-page:vertical {
        height: 0;
        background: transparent;
    }
    QScrollBar:horizontal {
        background: transparent;
        height: 6px;
        margin: 1px 3px 1px 3px;
        border: none;
    }
    QScrollBar::handle:horizontal {
        background: __BORDER__;
        min-width: 32px;
        border-radius: 3px;
    }
    QScrollBar::handle:horizontal:hover {
        background: __TEXT_DIM__;
    }
    QScrollBar::add-line:horizontal,
    QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal,
    QScrollBar::sub-page:horizontal {
        width: 0;
        background: transparent;
    }

    /* ══ Поля ввода и выпадающие списки ═════════════════════════════ */
    QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {
        background: __BG_RAISE__;
        color: __TEXT_MAIN__;
        border: 1px solid __BORDER_SOFT__;
        border-radius: __R_CTRL__px;
        padding: 6px 11px;
        font-size: __FS_BODY__px;
        font-weight: 500;
        selection-background-color: __ACCENT_PRIMARY__;
        selection-color: __TEXT_ON_ACCENT__;
    }
    QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {
        border: 1px solid __BORDER__;
    }
    QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
        border: 1px solid __ACCENT_PRIMARY__;
        outline: none;
    }
    QComboBox {
        min-width: 110px;
        padding-right: 24px;
    }
    QComboBox::drop-down {
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 22px;
        border: none;
    }
    QComboBox::down-arrow {
        image: url("__ARROW_ICON__");
        width: 12px;
        height: 12px;
    }
    QComboBox QAbstractItemView {
        background: __BG_HEAD__;
        color: __TEXT_MAIN__;
        border: 1px solid __BORDER__;
        border-radius: __R_CTRL__px;
        padding: 4px;
        selection-background-color: __BG_ACTIVE__;
        selection-color: __ACCENT_PRIMARY__;
        outline: none;
    }

    /* ══ Чекбокс ════════════════════════════════════════════════════ */
    QCheckBox {
        color: __TEXT_MAIN__;
        spacing: 8px;
        font-size: __FS_BODY__px;
        font-weight: 400;
    }
    QCheckBox::indicator {
        width: 16px;
        height: 16px;
        border-radius: 4px;
        border: 1px solid __BORDER__;
        background: transparent;
    }
    QCheckBox::indicator:hover {
        border: 1px solid __ACCENT_PRIMARY__;
    }
    QCheckBox::indicator:checked {
        border: 1px solid __ACCENT_PRIMARY__;
        background: __ACCENT_PRIMARY__;
        image: url("__CHECK_ICON__");
    }
    QCheckBox::indicator:checked:hover {
        background: __ACCENT_SECOND__;
        border-color: __ACCENT_SECOND__;
    }
    QCheckBox:disabled {
        color: __TEXT_DIM__;
    }

    /* ══ Слайдер ════════════════════════════════════════════════════ */
    QSlider::groove:horizontal {
        background: __BG_RAISE__;
        border: none;
        height: 4px;
        border-radius: 2px;
    }
    QSlider::sub-page:horizontal {
        background: __ACCENT_PRIMARY__;
        border-radius: 2px;
    }
    QSlider::handle:horizontal {
        background: __TEXT_MAIN__;
        border: none;
        width: 12px;
        height: 12px;
        margin: -4px 0;
        border-radius: 6px;
    }
    QSlider::handle:horizontal:hover {
        background: __ACCENT_PRIMARY__;
    }

    /* ══ Списки ═════════════════════════════════════════════════════ */
    QListWidget {
        background: transparent;
        border: none;
        padding: 0;
        outline: none;
    }
    QListWidget::item {
        background: transparent;
        border: none;
        border-bottom: 1px solid __BORDER_SOFT__;
        padding: 9px 10px;
        margin: 0;
    }
    QListWidget::item:hover {
        background: __BG_HOVER__;
    }
    QListWidget::item:selected {
        background: __BG_ACTIVE__;
        border-bottom: 1px solid __BORDER_SOFT__;
    }

    /* ══ Прокручиваемые области ═════════════════════════════════════ */
    QScrollArea {
        background: transparent;
        border: none;
    }
    QScrollArea > QWidget > QWidget {
        background: transparent;
    }

    /* ══ Список разделов «Настройки» (master–detail) ══════════════════
       Раньше Настройки были колонкой карточек, а правая половина окна
       пустовала. Теперь слева список разделов, справа — его содержимое. */
    QScrollArea#InspectorScroll,
    QScrollArea#PageScroll {
        background: transparent;
        border: none;
    }
    QListWidget#SectionNav {
        background: transparent;
        border: none;
        border-right: 1px solid __BORDER_SOFT__;
        padding: 0 10px 0 0;
        outline: none;
    }
    QListWidget#SectionNav::item {
        background: transparent;
        color: __TEXT_MUTED__;
        border: 1px solid transparent;
        border-radius: __R_CTRL__px;
        padding: 8px 11px;
        margin: 0 0 2px 0;
        font-size: __FS_BODY__px;
        font-weight: 500;
    }
    QListWidget#SectionNav::item:hover {
        background: __BG_HOVER__;
        color: __TEXT_MAIN__;
    }
    QListWidget#SectionNav::item:selected {
        background: __BG_ACTIVE__;
        color: __ACCENT_PRIMARY__;
        border: 1px solid __BORDER_SOFT__;
        font-weight: 600;
    }

    /* ══ Шапка и подвал модального окна плагина ═══════════════════════ */
    QFrame#DialogHead {
        background: transparent;
        border-bottom: 1px solid __BORDER_SOFT__;
    }
    QFrame#DialogFoot {
        background: transparent;
        border-top: 1px solid __BORDER_SOFT__;
    }

    /* ══ Карточка плагина на «Обзор» ══════════════════════════════════
       Плагин возвращает СВОЙ виджет, и старые плагины подписывают
       подписи именами PluginCardTitle / PluginCardValue. Без правил
       они оставались без размеров и цветов: подпись тёрлась
       об основной текст темы. */
    QLabel#PluginCardTitle {
        color: __TEXT_DIM__;
        font-size: __FS_MICRO__px;
        font-weight: 600;
        letter-spacing: __TR_MICRO__px;
    }
    QLabel#PluginCardValue {
        color: __TEXT_MAIN__;
        font-size: __FS_DISPLAY__px;
        font-weight: 600;
        letter-spacing: -0.6px;
    }
    """

    # Подставляем радиусы системы
    qss = (
        qss.replace("__R_CARD__", str(R_CARD))
        .replace("__R_CTRL__", str(R_CTRL))
        .replace("__R_PILL__", str(R_PILL))
        .replace("__R_TILE__", str(R_TILE))
    )

    # ── Типографика из единой шкалы (ui/theme/fonts.py) ─────────────────
    # Размеры берём из SCALE, а не пишем числами в QSS: иначе подпись
    # «13px» в стилях и setPixelSize(13) в виджетах разъедутся при
    # первой же правке шкалы.
    qss = qss.replace("__FAMILY__", fonts.stack_css())
    qss = qss.replace("__MONO__", fonts.mono_stack_css())

    places = {
        "__FS_DISPLAY__": fonts.px("display"),
        "__FS_FIGURE__": fonts.px("figure"),
        "__FS_TITLE__": fonts.px("title"),
        "__FS_SUBTITLE__": fonts.px("subtitle"),
        "__FS_BODY__": fonts.px("body"),
        "__FS_BODY_MEDIUM__": fonts.px("body-medium"),
        "__FS_BODY_STRONG__": fonts.px("body-strong"),
        "__FS_CAPTION__": fonts.px("caption"),
        "__FS_LABEL__": fonts.px("label"),
        "__FS_MICRO__": fonts.px("micro"),
        "__FS_CODE__": fonts.px("code"),
        "__FS_CODE_SMALL__": fonts.px("code-small"),
        "__TR_LABEL__": f"{fonts.tracking('label'):.2f}",
        "__TR_MICRO__": f"{fonts.tracking('micro'):.2f}",
    }
    for placeholder, value in places.items():
        qss = qss.replace(placeholder, str(value))

    # ── Цвета темы ──────────────────────────────────────────────────────
    for key, value in t.items():
        if not isinstance(value, str):
            continue
        qss = qss.replace("__" + key.upper() + "__", value)

    # ── PNG-иконки, которые Qt не даёт нарисовать кодом ──────────────────
    qss = qss.replace(
        "__CHECK_ICON__",
        _check_icon_path(t.get("text_on_accent", "#061019")),
    )
    qss = qss.replace(
        "__ARROW_ICON__",
        _arrow_icon_path(t.get("text_muted", "#9BA1AB")),
    )

    return qss


_ICON_CACHE: dict = {}


def _icons_dir():
    try:
        from core.paths import APP_DATA
        target_dir = APP_DATA / "icons"
    except Exception:
        import tempfile
        from pathlib import Path
        target_dir = Path(tempfile.gettempdir()) / "sentinel_icons"
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def _check_icon_path(stroke: str) -> str:
    """Абсолютный путь к PNG с галочкой цвета stroke."""
    cache_key = f"check_{stroke.lower()}"
    cached = _ICON_CACHE.get(cache_key)
    if cached and cached.exists():
        return cached.as_posix()

    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

    target_dir = _icons_dir()
    size = 16
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(stroke), 2.2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.drawLine(QPointF(3.8, 8.2), QPointF(6.6, 11.2))
    painter.drawLine(QPointF(6.6, 11.2), QPointF(12.1, 4.8))
    painter.end()

    path = target_dir / f"check_{stroke.lstrip('#').lower()}_{size}.png"
    pm.save(str(path), "PNG")
    _ICON_CACHE[cache_key] = path
    return path.as_posix()


def _arrow_icon_path(stroke: str) -> str:
    """Абсолютный путь к PNG со стрелкой вниз для QComboBox."""
    cache_key = f"arrow_{stroke.lower()}"
    cached = _ICON_CACHE.get(cache_key)
    if cached and cached.exists():
        return cached.as_posix()

    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

    target_dir = _icons_dir()
    size = 14
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(stroke), 1.7)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.drawLine(QPointF(3.5, 5.2), QPointF(7.0, 8.8))
    painter.drawLine(QPointF(7.0, 8.8), QPointF(10.5, 5.2))
    painter.end()

    path = target_dir / f"arrow_{stroke.lstrip('#').lower()}_{size}.png"
    pm.save(str(path), "PNG")
    _ICON_CACHE[cache_key] = path
    return path.as_posix()
