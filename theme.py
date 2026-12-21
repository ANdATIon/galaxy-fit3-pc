"""Renkler, stil sayfası ve Windows 11 yarı saydam (akrilik) arka plan.

Renkler modül değişkenidir: `import theme as th` ile `th.ACCENT` diye okuyun;
`apply()` çağrısı hepsini seçilen temaya göre değiştirir.
"""
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

FONT_FAMILY = "Segoe UI"

# ad: (koyu temadaki ton, açık temadaki ton)
ACCENTS = {
    "lime": ("#C6F24E", "#4F7A00"),
    "mavi": ("#6FB3FF", "#1F6FD6"),
    "mor": ("#B7A2FF", "#6A4CE2"),
    "turkuaz": ("#4FE0CB", "#007F73"),
    "mercan": ("#FF9B7D", "#C2451F"),
}

DARK = dict(
    BG="#101216", POPUP="#22262E", TEXT="#F4F5F7", MUTED="#A3AAB6", FAINT="#6A7280",
    SUCCESS="#4ADE80", DANGER="#FF6B7A", WARN="#FFB454", SLEEP="#A78BFA",
    CARD="rgba(255,255,255,0.055)", CARD_LINE="rgba(255,255,255,0.09)",
    CELL="rgba(255,255,255,0.06)", FIELD="rgba(255,255,255,0.07)",
    HOVER="rgba(255,255,255,0.12)", LINE="rgba(255,255,255,0.10)",
    SIDE="rgba(0,0,0,0.22)", ON_ACCENT="#12160A", GRID=(255, 255, 255, 26),
)
LIGHT = dict(
    BG="#EEF1F6", POPUP="#FFFFFF", TEXT="#14171C", MUTED="#545C69", FAINT="#8A92A0",
    SUCCESS="#0B7A35", DANGER="#C9283A", WARN="#9A5B00", SLEEP="#6A4CE2",
    CARD="rgba(255,255,255,0.66)", CARD_LINE="rgba(255,255,255,0.95)",
    CELL="rgba(20,30,50,0.05)", FIELD="rgba(255,255,255,0.75)",
    HOVER="rgba(20,30,50,0.09)", LINE="rgba(20,30,50,0.13)",
    SIDE="rgba(255,255,255,0.35)", ON_ACCENT="#FFFFFF", GRID=(20, 30, 50, 30),
)
# Takvim kaynakları: sabit sırayla atanan, renk körlüğüne göre sınanmış tonlar.
CAL_DARK = ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263")
CAL_LIGHT = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
# Pencere zemininin örtücülüğü (0–255); okunaklılık için yüksek tutulur.
TINT = {"kapali": 255, "hafif": 225, "belirgin": 178}

dark = True
glass = True      # kullanıcı saydamlık istiyor mu
tint = TINT["belirgin"]
BG = POPUP = TEXT = MUTED = FAINT = SUCCESS = DANGER = WARN = SLEEP = ""
CARD = CARD_LINE = CELL = FIELD = HOVER = LINE = SIDE = ON_ACCENT = ACCENT = ""
GRID: tuple = ()
CALENDAR_COLORS: tuple = CAL_DARK


def rgba(color: str, alpha: float) -> str:
    c = QColor(color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


def qcolor(color: str, alpha: float = 1.0) -> QColor:
    c = QColor(color)
    c.setAlphaF(alpha)
    return c


def apply(mode: str = "koyu", accent: str = "lime", transparency: str = "belirgin") -> None:
    global dark, glass, tint, ACCENT, CALENDAR_COLORS
    dark = mode != "acik"
    globals().update(DARK if dark else LIGHT)
    ACCENT = ACCENTS.get(accent, ACCENTS["lime"])[0 if dark else 1]
    CALENDAR_COLORS = CAL_DARK if dark else CAL_LIGHT
    tint = TINT.get(transparency, 255)
    glass = tint < 255


def enable_backdrop(widget) -> bool:
    """Pencerenin arkasını bulanıklaştırır. Desteklenmiyorsa False (opak zemin kullanın)."""
    if not glass or sys.platform != "win32" or sys.getwindowsversion().build < 22621:
        return False
    try:
        import ctypes
        import winreg
        from ctypes import wintypes

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            if not winreg.QueryValueEx(key, "EnableTransparency")[0]:
                return False
        dwm = ctypes.windll.dwmapi
        hwnd = wintypes.HWND(int(widget.winId()))

        def attribute(number: int, value: int) -> int:
            data = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hwnd, number, ctypes.byref(data), 4)

        attribute(20, 1 if dark else 0)          # DWMWA_USE_IMMERSIVE_DARK_MODE
        c = QColor(BG)                           # DWMWA_CAPTION_COLOR (0x00BBGGRR)
        attribute(35, c.red() | c.green() << 8 | c.blue() << 16)
        margins = (ctypes.c_int * 4)(-1, -1, -1, -1)
        if dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins)) != 0:
            return False
        return attribute(38, 3) == 0             # DWMWA_SYSTEMBACKDROP_TYPE = akrilik
    except (OSError, AttributeError):
        return False


# ---------- İkonlar (kod içi SVG) ----------
ICON_GLOBE = ('<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18'
              'M12 3c-3 3-3 15 0 18"/>')
ICON_HOME = '<path d="M4 11l8-7 8 7M6 10v10h12V10"/>'
ICON_CLOCK = '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l2.5 2.5"/>'
ICON_CALENDAR = '<rect x="3.5" y="5" width="17" height="16" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>'
ICON_WEATHER = ('<circle cx="9" cy="9" r="3"/><path d="M9 2v1.5M5 5L4 4M13 5l1-1M3.5 9H2"/>'
                '<path d="M10 20h7.5a3.5 3.5 0 0 0 .6-6.9A5 5 0 0 0 9.2 14 3 3 0 0 0 10 20z"/>')
ICON_HEALTH = '<path d="M3 12h4l2.5-6 4 12 2.5-6H21"/>'
ICON_LOG = '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>'
ICON_SETTINGS = ('<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/>'
                 '<circle cx="9" cy="17" r="2"/>')
ICON_WATCH = ('<rect x="7" y="7" width="10" height="10" rx="3"/>'
              '<path d="M9.5 7l.7-3h3.6l.7 3M9.5 17l.7 3h3.6l.7-3M12 10v2l1.5 1.5"/>')
ICON_BLUETOOTH = '<path d="M7 7.5L17 16l-5 4v-16l5 4L7 16.5"/>'
ICON_SYNC = '<path d="M20 11a8 8 0 0 0-14.5-3.5L4 9M4 4v5h5M4 13a8 8 0 0 0 14.5 3.5L20 15M20 20v-5h-5"/>'
ICON_MENU = '<path d="M4 7h16M4 12h16M4 17h16"/>'
ICON_LEFT = '<path d="M14.5 6l-6 6 6 6"/>'
ICON_RIGHT = '<path d="M9.5 6l6 6-6 6"/>'
ICON_DOWN = '<path d="M6 9l6 6 6-6"/>'
ICON_CHECK = '<path d="M5.5 12.5l4.5 4.5 9-10" stroke-width="3.2"/>'

_CLOUD = '<path d="M7 18h10a4 4 0 0 0 .6-7.9A5.8 5.8 0 0 0 6.5 11 3.6 3.6 0 0 0 7 18z"/>'
_CLOUD_UP = '<path d="M7 14.5h10a3.7 3.7 0 0 0 .6-7.3A5.6 5.6 0 0 0 6.7 8 3.3 3.3 0 0 0 7 14.5z"/>'


def weather_pixmap(icon: int, size: int) -> QPixmap:
    """fit3_weather'ın ikon numarası (1, 2, 4, 6, 9, 11) için çizim."""
    sun = "#FFC24B" if dark else "#C98200"
    drop = "#6FB3FF" if dark else "#1F6FD6"
    bodies = {
        1: (f'<g stroke="{sun}"><circle cx="12" cy="12" r="4.2"/><path d="M12 3v2M12 19v2M3 12h2'
            'M19 12h2M5.6 5.6L7 7M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4"/></g>'),
        2: (f'<g stroke="{sun}"><circle cx="9" cy="8" r="3"/><path d="M9 1.8v1.4M4.6 3.6l1 1'
            'M13.4 3.6l-1 1M2.8 8h1.4"/></g>'
            '<path d="M9.5 20h8a3.5 3.5 0 0 0 .5-6.9 5 5 0 0 0-9.3.9A3 3 0 0 0 9.5 20z"/>'),
        4: _CLOUD,
        6: _CLOUD_UP + f'<path stroke="{drop}" d="M8.5 17.5l-1 3M12.5 17.5l-1 3M16.5 17.5l-1 3"/>',
        9: _CLOUD_UP + f'<path stroke="{sun}" d="M12.5 15.5l-2.5 3.5h3.5l-2 3"/>',
        11: _CLOUD_UP + f'<path stroke="{drop}" stroke-width="2.6" d="M8 18.5h.01M12 18.5h.01M16 18.5h.01M10 21.5h.01M14 21.5h.01"/>',
    }
    return svg_pixmap(bodies.get(icon, _CLOUD), TEXT, size, 1.5)


def svg_pixmap(body: str, color: str, size: int = 20, stroke: float = 1.8) -> QPixmap:
    scale = 4
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size * scale}" height="{size * scale}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="{stroke}" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pix = QPixmap(size * scale, size * scale)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    renderer.render(painter)
    painter.end()
    pix.setDevicePixelRatio(scale)
    return pix


def svg_icon(body: str, color: str, size: int = 20) -> QIcon:
    return QIcon(svg_pixmap(body, color, size))


def _qss_image(name: str, body: str, color: str) -> str:
    """QSS yalnızca dosyadan resim okur; SVG'yi geçici klasöre PNG olarak yazar."""
    path = Path(tempfile.gettempdir()) / f"fit3_{name}_{color.lstrip('#')}.png"
    if not path.exists():
        svg_pixmap(body, color, 16).save(str(path))
    return path.as_posix()


_QSS = """
QWidget { font-family: "Segoe UI"; font-size: 10pt; color: @TEXT; }
QDialog, QMessageBox { background: @BG; }
QLabel, QCheckBox { background: transparent; }
QFrame#Sidebar { background: @SIDE; border: 0px; border-right: 1px solid @CARD_LINE; }
QFrame#Card { background: @CARD; border: 1px solid @CARD_LINE; border-radius: 18px; }
QFrame#MetricCell { background: @CELL; border: 0px; border-radius: 12px; }
QFrame#LogoBadge { background: @ACCENT; border-radius: 13px; }
QFrame#Notice { background: @ACCENT_SOFT; border: 1px solid @ACCENT_LINE; border-radius: 14px; }
QFrame#Divider { background: @LINE; border: 0px; max-height: 1px; min-height: 1px; }
QScrollArea, QStackedWidget, QWidget#Page, QWidget#Clear { background: transparent; border: 0px; }
QLabel#Eyebrow { color: @MUTED; font-size: 8.5pt; font-weight: 600; }
QLabel#PageTitle { font-size: 19pt; font-weight: 600; }
QLabel#SectionTitle { font-size: 14pt; font-weight: 600; }
QLabel#CardTitle { font-size: 11pt; font-weight: 600; }
QLabel#BigNumber { font-size: 28pt; font-weight: 600; }
QLabel#StatNumber { font-size: 18pt; font-weight: 600; }
QLabel#Muted { color: @MUTED; font-size: 9pt; }
QLabel#SmallMuted { color: @MUTED; font-size: 8.5pt; }
QLabel#CountPill { background: @ACCENT_SOFT; color: @ACCENT; border-radius: 11px;
    padding: 4px 11px; font-weight: 600; font-size: 9pt; }
QPushButton { background: @FIELD; border: 1px solid @LINE; border-radius: 10px;
    padding: 7px 14px; min-height: 20px; }
QPushButton:hover { background: @HOVER; }
QPushButton:disabled { color: @FAINT; }
QPushButton#PrimaryButton { background: @ACCENT; color: @ON_ACCENT; border: 1px solid @ACCENT;
    font-weight: 600; padding: 7px 16px; }
QPushButton#PrimaryButton:hover { background: @ACCENT_HOVER; }
QPushButton#PrimaryButton:disabled { background: @ACCENT_SOFT; color: @MUTED; border-color: transparent; }
QPushButton#DangerButton { color: @DANGER; }
QPushButton:focus { border: 1px solid @ACCENT; }
QPushButton#IconButton { padding: 0px; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; }
QPushButton#NavButton { background: transparent; border: 1px solid transparent; border-radius: 12px;
    text-align: left; padding: 0px 0px 0px 10px; min-height: 42px; max-height: 42px; color: @MUTED; }
QPushButton#NavButton:hover { background: @HOVER; }
QPushButton#NavButton:focus { border: 1px solid @LINE; }
QPushButton#NavButton[active="true"] { background: @ACCENT_SOFT; color: @TEXT; font-weight: 600; }
QFrame#Segment { background: @FIELD; border: 1px solid @LINE; border-radius: 10px; }
QPushButton#SegmentButton { background: transparent; border: 1px solid transparent; border-radius: 8px;
    padding: 4px 13px; color: @MUTED; }
QPushButton#SegmentButton:hover { color: @TEXT; }
QPushButton#SegmentButton:checked { background: @ACCENT_SOFT; color: @TEXT; font-weight: 600; }
QToolTip { background: @POPUP; color: @TEXT; border: 1px solid @LINE; padding: 4px 8px; }
QMenu { background: @POPUP; border: 1px solid @LINE; padding: 4px; }
QMenu::item { padding: 6px 18px; border-radius: 6px; }
QMenu::item:selected, QMenu::item:checked { background: @ACCENT_SOFT; }
QLineEdit, QComboBox, QSpinBox, QDateTimeEdit { background: @FIELD; border: 1px solid @LINE;
    border-radius: 10px; padding: 6px 10px; min-height: 22px;
    selection-background-color: @ACCENT; selection-color: @ON_ACCENT; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDateTimeEdit:focus { border: 1px solid @ACCENT; }
QSpinBox QLineEdit { padding-left: 9px; }
QSpinBox::up-button, QSpinBox::down-button { width: 0px; border: 0px; }
QComboBox::drop-down, QDateTimeEdit::drop-down { border: 0px; width: 28px; background: transparent; }
QComboBox::down-arrow, QDateTimeEdit::down-arrow { image: url(@IMG_DOWN); width: 12px; height: 12px; }
QComboBox QLineEdit, QAbstractSpinBox QLineEdit { background: transparent; border: 0px; padding: 0px; min-height: 0px; }
QComboBox QAbstractItemView { background: @POPUP; border: 1px solid @LINE; padding: 4px;
    selection-background-color: @ACCENT_SOFT; selection-color: @TEXT; outline: 0px; }
QCalendarWidget QWidget { background: @POPUP; alternate-background-color: @POPUP; }
QCalendarWidget QToolButton { background: transparent; border: 0px; border-radius: 6px; padding: 5px 9px; font-weight: 600; }
QCalendarWidget QToolButton:hover { background: @HOVER; }
QCalendarWidget QAbstractItemView { background: @POPUP; outline: 0px;
    selection-background-color: @ACCENT; selection-color: @ON_ACCENT; }
QCalendarWidget QAbstractItemView:disabled { color: @FAINT; }
QCheckBox { spacing: 10px; }
QCheckBox::indicator, QListWidget::indicator { width: 18px; height: 18px; border-radius: 6px;
    border: 1px solid @FAINT; background: @FIELD; }
QCheckBox::indicator:hover { border: 1px solid @ACCENT; }
QCheckBox::indicator:checked, QListWidget::indicator:checked { background: @ACCENT;
    border: 1px solid @ACCENT; image: url(@IMG_CHECK); }
QListWidget { background: transparent; border: 0px; outline: 0px; }
QListWidget::item { padding: 5px 4px; border-radius: 8px; color: @TEXT; }
QListWidget::item:selected { background: @ACCENT_SOFT; }
QTableWidget { background: transparent; border: 0px; gridline-color: transparent; outline: 0px;
    selection-background-color: transparent; selection-color: @TEXT; }
QTableWidget::item { padding: 5px 8px; border-bottom: 1px solid @LINE; }
QTableWidget::item:selected { background: @ACCENT_SOFT; color: @TEXT; }
QHeaderView, QTableCornerButton::section { background: transparent; border: 0px; }
QHeaderView::section { background: transparent; color: @MUTED; border: 0px;
    border-bottom: 1px solid @LINE; padding: 7px 8px; font-size: 8.5pt; font-weight: 600; }
QProgressBar { background: @FIELD; border: 0px; border-radius: 4px; min-height: 8px; max-height: 8px; }
QProgressBar::chunk { background: @ACCENT; border-radius: 4px; }
QPlainTextEdit { background: @CELL; border: 1px solid @LINE; border-radius: 12px; padding: 8px;
    selection-background-color: @ACCENT; selection-color: @ON_ACCENT; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: @LINE; border-radius: 3px; min-height: 28px; }
QScrollBar::handle:hover { background: @FAINT; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: @LINE; border-radius: 3px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


def build_qss() -> str:
    values = {name: globals()[name] for name in (
        "BG", "POPUP", "TEXT", "MUTED", "FAINT", "DANGER", "CARD", "CARD_LINE", "CELL", "FIELD",
        "HOVER", "LINE", "SIDE", "ON_ACCENT", "ACCENT")}
    values["ACCENT_SOFT"] = rgba(ACCENT, 0.17)
    values["ACCENT_LINE"] = rgba(ACCENT, 0.35)
    accent = QColor(ACCENT)
    values["ACCENT_HOVER"] = (accent.lighter(112) if dark else accent.darker(112)).name()
    values["IMG_DOWN"] = _qss_image("asagi", ICON_DOWN, MUTED)
    values["IMG_CHECK"] = _qss_image("tik", ICON_CHECK, ON_ACCENT)
    text = _QSS
    for name in sorted(values, key=len, reverse=True):  # ACCENT_SOFT, ACCENT'ten önce
        text = text.replace("@" + name, values[name])
    return text


apply()
