"""Galaxy Fit3 için kalıcı BLE bağlantılı masaüstü arayüzü (PySide6)."""
import asyncio
import json
import subprocess
import sys
import threading
import time
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

from PySide6.QtCore import QDateTime, QEasingCurve, QLocale, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QDateTimeEdit, QDialog,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QSystemTrayIcon, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

import app_settings
import ble_common
import calendar_store
import i18n
from i18n import T
import fit3_calendar as cal
import fit3_health as health
import fit3_sap as sap
import fit3_weather as weather
import health_stats
import theme as th
import week_view
from charts import (
    METRICS, HealthChartWidget, IntradayChart, StepRing, WatchPreview, tr_dec, tr_int,
    tr_percent, weekday_short,
)

BASE_DIR = Path(__file__).resolve().parent
HEALTH_DIR = BASE_DIR / "health_data"
DEVICE_FILE = BASE_DIR / "cihaz_secimi.json"
CALENDAR_FILE = BASE_DIR / "takvim_durumu.json"
SETTINGS_FILE = BASE_DIR / "ayarlar.json"
EVENT_LIMIT = calendar_store.LIMIT
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


TZ_CHOICES = [
    "Europe/Brussels", "Europe/Istanbul", "Europe/Berlin", "Europe/Amsterdam",
    "Europe/Paris", "Europe/London", "Europe/Madrid", "Europe/Rome",
    "America/New_York", "America/Los_Angeles", "Asia/Dubai", "UTC",
]
WEATHER_AUTO_MINUTES = {"Kapalı": 0, "30 dakika": 30, "60 dakika": 60, "120 dakika": 120}


SYNC_STEPS = ("saat", "takvim", "hava", "saglik")
SYNC_AUTO_MINUTES = {"Kapalı": 0, "60 dakika": 60, "3 saat": 180, "6 saat": 360}
SIDE_NARROW, SIDE_WIDE = 68, 214


def sync_names() -> dict[str, str]:
    return {"saat": T('Saat'), "takvim": T('Takvim'), "hava": T('Hava Durumu'), "saglik": T('Sağlık')}


def short_date(iso_day: str) -> str:
    return f"{iso_day[8:10]}.{iso_day[5:7]}"


def app_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(th.ACCENT))
    painter.drawRoundedRect(2, 2, 60, 60, 16, 16)
    painter.drawPixmap(10, 10, th.svg_pixmap(th.ICON_WATCH, th.ON_ACCENT, 44))
    painter.end()
    return QIcon(pix)


def dot_icon(color: str) -> QIcon:
    pix = QPixmap(32, 32)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(6, 6, 20, 20)
    painter.end()
    return QIcon(pix)


class GlassPane(QWidget):
    """Pencere zemini: akrilik üstüne yarı saydam renk ve yumuşak ışık lekeleri."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.live = False  # akrilik etkin mi; değilse zemin tam opak çizilir

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        base = QColor(th.BG)
        base.setAlpha(th.tint if self.live else 255)
        painter.fillRect(self.rect(), base)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        w, h = self.width(), self.height()
        strength = 0.13 if th.dark else 0.16
        for x, y, radius, color in ((w * 0.12, 0, w * 0.55, th.ACCENT),
                                    (w, h * 0.95, w * 0.6, th.SLEEP)):
            glow = QRadialGradient(x, y, radius)
            glow.setColorAt(0, th.qcolor(color, strength))
            glow.setColorAt(1, th.qcolor(color, 0.0))
            painter.fillRect(self.rect(), glow)


def load_device_choice() -> dict:
    """Son seçilen BLE cihazını döndürür (yoksa boş sözlük)."""
    try:
        data = json.loads(DEVICE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    address = str(data.get("address", "")).strip()
    if not address:
        return {}
    return {"address": address, "name": str(data.get("name", "")).strip()}


def save_device_choice(address: str, name: str) -> None:
    try:
        DEVICE_FILE.write_text(
            json.dumps({"address": address, "name": name}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except OSError:
        pass


def format_duration(seconds: float) -> str:
    minutes = int(round(max(0.0, seconds) / 60.0))
    if minutes >= 60:
        return T('{} sa {} dk', minutes // 60, minutes % 60)
    return T('{} dk', minutes)


def clip_text(text: str, limit: int = 60) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def day_label(iso_day: str) -> str:
    day = datetime.fromisoformat(iso_day).date()
    today = datetime.now(cal.TZ).date()
    if day == today:
        return T("Bugün")
    if day == today + timedelta(days=1):
        return T("Yarın")
    name = (T("Pzt"), T("Sal"), T("Çar"), T("Per"), T("Cum"), T("Cmt"), T("Paz"))[day.weekday()]
    return f"{name} {day:%d.%m}"


class BleWorker:
    """Arka plan asyncio döngüsünde tek bir kalıcı BLE bağlantısı tutar."""

    def __init__(self, on_log, on_status, address: str = "", name: str = "") -> None:
        self.on_log = on_log
        self.on_status = on_status
        self.loop = asyncio.new_event_loop()
        self.client: BleakClient | None = None
        self.mtu = 247
        self.reassembler = sap.Reassembler()
        self._send_lock = asyncio.Lock()
        self.cal_events: list[cal.Event] | None = None
        self.cal_by_id: dict[int, cal.Event] = {}
        self.address = address.strip()
        self.name = name.strip()
        self._connecting = False
        self.calendar_activity = 0.0  # bandın son takvim isteğinin yanıtlandığı an
        self.frame_tap: asyncio.Queue | None = None
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro) -> None:
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        fut.add_done_callback(self._on_task_done)

    def _on_task_done(self, fut) -> None:
        try:
            exc = fut.exception()
        except BaseException:
            return
        if exc is not None:
            self.on_log(f"Hata: {type(exc).__name__}: {exc}\n")
            if not self.connected:
                self.on_status(T('Bağlı Değil'), "red")

    @property
    def connected(self) -> bool:
        return self.client is not None and self.client.is_connected

    async def scan_devices(self, timeout: float = 8.0) -> list[dict]:
        """Yakındaki BLE cihazlarını ada, adrese ve sinyale göre listeler."""
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        devices = []
        for dev, adv in found.values():
            name = (getattr(adv, "local_name", None) or dev.name or "").strip()
            devices.append({
                "address": dev.address,
                "name": name or T('İsimsiz cihaz'),
                "rssi": int(getattr(adv, "rssi", -999)),
            })

        def rank(item: dict):
            name = item["name"].lower()
            return (0 if "galaxy fit" in name else 1, -item["rssi"])

        devices.sort(key=rank)
        return devices

    async def connect(self) -> None:
        if self.connected:
            if (self.client is not None
                    and getattr(self.client, "address", "").upper() == self.address.upper()):
                self.on_log("Zaten bağlı.\n")
                return
            await self.disconnect()
        if self._connecting:
            self.on_log("Bağlantı kuruluyor, lütfen bekleyin...\n")
            return
        if not self.address:
            self.on_log("Önce 'Cihaz Seç' ile bir bileklik seçin.\n")
            self.on_status(T('Cihaz seçilmedi'), "orange")
            return
        self._connecting = True
        try:
            self.on_status(T('Bağlanıyor...'), "orange")
            label = self.name or "Galaxy Fit3"
            self.on_log(f"Bağlanıyor: {label} ({self.address})...\n")
            device = BLEDevice(self.address, label, None)
            started = time.monotonic()
            # Önce Windows'un hizmet önbelleğiyle (hızlı), olmazsa baştan keşifle.
            for cached in (True, False):
                client = BleakClient(
                    device,
                    timeout=15.0 if cached else 30.0,
                    winrt={"use_cached_services": cached},
                    disconnected_callback=self._on_disconnect,
                )
                try:
                    await ble_common.connect(client, attempts=1 if cached else 2)
                    self.client = client
                    await self._setup_connection(client)
                    break
                except Exception:
                    self.client = None
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                    if not cached:
                        raise
                    self.on_log("Hızlı bağlantı olmadı, baştan deneniyor...\n")
            self.on_log(f"Bağlantı süresi: {time.monotonic() - started:.1f} sn\n")
            self.on_log(f"Bağlandı: {device.address} (MTU {self.mtu})\n")
            self.on_status(T('Bağlı ({})', device.address), "green")
        finally:
            self._connecting = False

    async def _setup_connection(self, client: BleakClient) -> None:
        handshake = asyncio.Event()
        self.reassembler = sap.Reassembler()

        def on_notify(_char, data: bytearray) -> None:
            raw = bytes(data)
            if sap.is_capability_request(raw):
                self.mtu = sap.transport_mtu(raw)
                self.loop.create_task(
                    client.write_gatt_char(sap.WRITE_UUID, sap.capability_response(raw), response=True)
                )
                handshake.set()
                return
            if self.frame_tap is not None:  # sağlık aktarımı sürüyor
                self.frame_tap.put_nowait(raw)
                return
            try:
                res = self.reassembler.push(raw)
            except ValueError:
                return
            if res and res[0] == cal.CALENDAR and res[1]:
                self.loop.create_task(self._handle_calendar(res[1]))

        await client.start_notify(sap.NOTIFY_UUID, on_notify)
        await asyncio.wait_for(handshake.wait(), timeout=20)
        await asyncio.sleep(0.3)
        await self.send_sap(sap.OOBE, sap.WATCH_INFO_REQUEST, "Saat bilgisi")

    async def _handle_calendar(self, message: bytes) -> None:
        if message[0] & 0x40:
            return
        now = datetime.now(cal.TZ)
        req = message[0] & 0x3F
        if req == cal.SETTINGS:
            await self.send_sap(cal.CALENDAR, cal.settings_message(now), "Takvim ayarları")
        elif req == cal.HOLIDAYS:
            await self.send_sap(cal.CALENDAR, cal.holidays_message(), "Tatiller")
        elif req in (cal.NOW, cal.UPCOMING):
            await self.send_sap(cal.CALENDAR, b"\x43", "Takvim yanıtı")
        elif req in (cal.SYNC, cal.SYNC_DETAIL):
            # Bant her bağlantıda eşitleme ister. Kullanıcı bir liste göndermediyse
            # yanıt verme: boş liste bilekliğin takvimini siler.
            if self.cal_events is None:
                self.on_log("Takvim eşitleme isteği atlandı; bileklikteki takvim korunuyor.\n")
                return
            pages = cal.paginate([e for e in self.cal_events if e.end > now])
            stamp = int(now.timestamp() * 1000)
            for idx, page in enumerate(pages):
                msg = cal.list_message(page, 1, stamp, now, len(pages), idx)
                await self.send_sap(cal.CALENDAR, msg, f"Takvim sayfası {idx + 1}/{len(pages)}")
            self.calendar_activity = time.monotonic()
        elif req == cal.DETAIL:
            wanted = int.from_bytes(message[2:10], "little")
            if ev := self.cal_by_id.get(wanted):
                await self.send_sap(cal.CALENDAR, cal.detail_message(ev, now), f"Detay ({ev.title})")
            self.calendar_activity = time.monotonic()

    def _on_disconnect(self, client=None) -> None:
        if client is not None and client is not self.client:
            return  # terk edilen bir deneme; geçerli bağlantıyı etkilemez
        was_connected = self.client is not None
        self.client = None
        if was_connected:
            self.on_log("BLE bağlantısı kesildi.\n")
        self.on_status(T('Bağlı Değil'), "red")

    async def send_time(self, message: bytes, label: str) -> None:
        await self.send_sap(sap.OOBE, message, label)
        # Dil/saat değişimi bandın takvimini boşaltabilir: son gönderileni geri yükle.
        if self.cal_events:
            await asyncio.sleep(2.0)
            await self.send_sap(cal.CALENDAR, bytes([cal.SYNC]), T("Takvim yeniden eşitleniyor"))

    async def pull_health(self, seconds: int, on_progress) -> int:
        """Açık bağlantıdan sağlık verisini çeker; koparsa bir kez yeniden bağlanır."""
        for attempt in (1, 2):
            await self.connect()
            if not self.connected:
                raise ConnectionError("Bilekliğe bağlanılamadı.")
            self.frame_tap = asyncio.Queue()
            try:
                return await health.run(
                    self.address, seconds, on_progress=on_progress,
                    link=(self.client, self.mtu, self.frame_tap, self._send_lock))
            except Exception:
                if attempt == 2 or self.connected:
                    raise
                self.on_log("Bağlantı koptu, yeniden bağlanılıyor...\n")
            finally:
                self.frame_tap = None
        return 0

    async def disconnect(self) -> None:
        had_client = self.client is not None
        if self.client is not None:
            try:
                await self.client.disconnect()
            finally:
                self.client = None
        self.on_status(T('Bağlı Değil'), "red")
        if had_client:
            self.on_log("Bağlantı kapatıldı.\n")

    def disconnect_sync(self, timeout: float = 8.0) -> None:
        """Başka bir işlem (ör. sağlık aktarımı) BLE'yi kullanacaksa bağlantıyı bekleyerek kapatır."""
        try:
            fut = asyncio.run_coroutine_threadsafe(self.disconnect(), self.loop)
            fut.result(timeout=timeout)
        except Exception:
            pass

    def shutdown(self) -> None:
        self.disconnect_sync(timeout=3.0)
        try:
            self.loop.call_soon_threadsafe(self.loop.stop)
        except RuntimeError:
            pass
        self._thread.join(timeout=2.0)

    async def send_sap(self, service: int, message: bytes, label: str) -> None:
        if not self.connected:
            await self.connect()
        if not self.connected or self.client is None:
            return
        # Parçalı mesajların çerçeveleri başka bir mesajla karışmasın.
        async with self._send_lock:
            for frame in sap.encode_message(service, message, self.mtu):
                await self.client.write_gatt_char(sap.WRITE_UUID, frame, response=True)
        self.on_log(f"✓ {label} gönderildi.\n")

    async def ensure_connected(self, timeout: float = 120.0) -> None:
        """Bağlı değilse bağlanır; süren bir bağlantı denemesi varsa onu bekler."""
        deadline = time.monotonic() + timeout
        while self._connecting and time.monotonic() < deadline:
            await asyncio.sleep(0.2)
        if not self.connected:
            await self.connect()
        if not self.connected:
            raise ConnectionError("Bilekliğe bağlanılamadı.")

    async def sync_calendar(self, timeout: float = 25.0) -> bool:
        """Takvim eşitlemesini başlatır, bant istemeyi bitirene dek bekler.

        Bant hiç istemezse False döner.
        """
        self.calendar_activity = 0.0
        await self.send_sap(cal.CALENDAR, bytes([cal.SYNC]),
                            f"Takvim eşitleme başlatıldı ({len(self.cal_events or [])} etkinlik)")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(0.25)
            if self.calendar_activity and time.monotonic() - self.calendar_activity > 2.5:
                return True
        return bool(self.calendar_activity)


class Fit3App(QMainWindow):
    log_signal = Signal(str)
    status_signal = Signal(str, str)
    call_signal = Signal(object)

    def __init__(self, show_device_dialog: bool = True, worker=None, cfg=None) -> None:
        super().__init__()
        self.cfg = cfg or app_settings.Settings(SETTINGS_FILE)
        th.apply(self.cfg["tema"], self.cfg["vurgu"], self.cfg["saydamlik"])
        self.setWindowTitle("Galaxy Fit3")
        self.setWindowIcon(app_icon())
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        win_w = 1160
        win_h = 840
        if avail is not None:
            win_w = min(win_w, max(900, avail.width() - 60))
            win_h = min(win_h, max(640, avail.height() - 60))
        self.resize(win_w, win_h)
        self.setMinimumSize(820, 520)
        if th.glass:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(th.build_qss())
        self._closing = False
        self._force_quit = False
        self._replaced = False
        self.saved_device = load_device_choice()
        self._nav_buttons: list[tuple[int, QPushButton, str]] = []

        # Arka plan worker sinyalleri (log/durum/çağrı)
        self.log_signal.connect(self._append_log)
        self.status_signal.connect(self._apply_status)
        self.call_signal.connect(self._run_ui_call)
        self.store = calendar_store.CalendarStore(CALENDAR_FILE, BASE_DIR / "takvim.ics")
        if worker is None:
            self.worker = BleWorker(
                self._log_threadsafe, self._status_threadsafe,
                address=self.saved_device.get("address", ""),
                name=self.saved_device.get("name", ""))
            self.worker.cal_events = self.store.sent
            if self.store.sent is not None:
                self.worker.cal_by_id = {e.id: e for e in self.store.sent}
        else:
            self.worker = worker
            worker.on_log, worker.on_status = self._log_threadsafe, self._status_threadsafe
        self._device_dialog: QDialog | None = None
        self._device_tree: QTableWidget | None = None
        self._device_status_lbl: QLabel | None = None
        self._device_scan_btn: QPushButton | None = None
        self._device_connect_btn: QPushButton | None = None
        self._device_scanning = False
        self._device_scan_id = 0
        self._scan_future = None
        self._device_poll_timer = QTimer(self)
        self._device_poll_timer.setInterval(120)
        self._device_poll_timer.timeout.connect(self._poll_scan_future)

        self.languages = {
            "Türkçe (tr)": ("tr", 69),
            "İngilizce (en)": ("en", 13),
            "İngilizce – ABD (en-us)": ("en-us", 100),
            "Felemenkçe (nl)": ("nl", 51),
            "Fransızca (fr)": ("fr", 20),
            "Almanca (de)": ("de", 11),
        }
        self.calendar_events: list[cal.Event] = []
        self._week_monday = week_view.monday_of(datetime.now(cal.TZ).date())
        self._weather_busy = False
        self._weather_summary: dict | None = None
        self._weather_timer = QTimer(self)
        self._weather_timer.setSingleShot(True)
        self._weather_timer.timeout.connect(self._weather_auto_tick)
        self._health_running = False
        self._health_days: list[health_stats.DayStats] = []
        self._intraday: dict[str, dict] = {}
        self._sel_day = ""
        self._chart_count = 7
        self._chart_end = datetime.now(cal.TZ).date()
        self._today = datetime.now(cal.TZ).date()
        self._sync_running = False
        self._sync_timer = QTimer(self)
        self._sync_timer.timeout.connect(lambda: self._start_sync(auto=True))
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(self._show_stale_notice)

        self.backdrop = GlassPane(self)
        self.setCentralWidget(self.backdrop)
        root_layout = QHBoxLayout(self.backdrop)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self._build_sidebar(root_layout)

        content = QWidget(self.backdrop)
        content.setObjectName("Clear")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(22, 16, 20, 14)
        self.stack = QStackedWidget(content)
        self._build_topbar(content_layout)
        content_layout.addWidget(self.stack, 1)
        root_layout.addWidget(content, 1)
        self.pages: dict[str, QWidget] = {}
        for name in ("home", "time", "calendar", "weather", "health", "log", "settings"):
            page = QWidget()
            page.setObjectName("Page")
            scroll = QScrollArea(self.stack)
            scroll.setWidgetResizable(True)
            scroll.viewport().setAutoFillBackground(False)
            scroll.setWidget(page)
            page.setAutoFillBackground(False)
            self.stack.addWidget(scroll)
            self.pages[name] = page
        self._build_sidebar_nav()
        self._build_home_tab(self.pages["home"])
        self._build_time_tab(self.pages["time"])
        self._build_calendar_tab(self.pages["calendar"])
        self._build_weather_tab(self.pages["weather"])
        self._build_health_tab(self.pages["health"])
        self._build_log_tab(self.pages["log"])
        self._build_settings_tab(self.pages["settings"])
        self._build_tray()
        self._sync_sidebar_nav()
        self._update_home_clock()
        if self.worker.connected:
            self._apply_status(T('Bağlı ({})', self.worker.address), "green")
        else:
            self._apply_status(T('Bağlı Değil'), "red")

        self._append_log("Galaxy Fit3 Kontrol Paneli hazır.\n")
        self._load_health_panel(initial=True)
        self._reload_calendar()
        self._reschedule_weather_auto()
        self._reschedule_sync()
        self._show_stale_notice()
        self.backdrop.live = th.enable_backdrop(self)
        self.backdrop.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.backdrop.setFocus()  # açılışta bir düğme seçili görünmesin
        if show_device_dialog:
            if self.cfg["oto_baglan"] and self.worker.address:
                QTimer.singleShot(400, self._connect_worker)
            else:
                QTimer.singleShot(220, lambda: self._open_device_dialog(auto_scan=False))

    # ---------- Ortak yardımcılar ----------
    # ---------- Ortak yardımcılar ----------
    def _card(self, parent=None):
        frame = QFrame(parent)
        frame.setObjectName("Card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(20, 17, 20, 17)
        layout.setSpacing(10)
        return frame, layout

    def _icon_button(self, body: str, tip: str, slot, parent=None) -> QPushButton:
        btn = QPushButton(parent)
        btn.setObjectName("IconButton")
        btn.setIcon(th.svg_icon(body, th.TEXT, 16))
        btn.setToolTip(tip)
        btn.setAccessibleName(tip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _checked=False: slot())
        return btn

    def _segment(self, options, current, slot, parent=None) -> QFrame:
        """Yan yana tek seçimlik düğmeler: options = [(etiket, değer)]."""
        frame = QFrame(parent)
        frame.setObjectName("Segment")
        row = QHBoxLayout(frame)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        group = QButtonGroup(frame)
        for text, value in options:
            btn = QPushButton(text, frame)
            btn.setObjectName("SegmentButton")
            btn.setCheckable(True)
            btn.setChecked(value == current)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, v=value: slot(v))
            group.addButton(btn)
            row.addWidget(btn)
        frame.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        return frame

    def _date_time_edit(self, moment: datetime, parent=None) -> QDateTimeEdit:
        edit = QDateTimeEdit(parent)
        edit.setDisplayFormat("dd.MM.yyyy HH:mm")
        edit.setCalendarPopup(True)
        edit.setDateTime(QDateTime(moment.date(), moment.time().replace(second=0, microsecond=0)))
        return edit

    def _label(self, text: str, object_name: str = "", parent=None) -> QLabel:
        lbl = QLabel(text, parent)
        if object_name:
            lbl.setObjectName(object_name)
        lbl.setWordWrap(True)
        return lbl

    def _primary_button(self, text: str, slot=None, parent=None) -> QPushButton:
        btn = QPushButton(text, parent)
        btn.setObjectName("PrimaryButton")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    def _secondary_button(self, text: str, slot=None, parent=None) -> QPushButton:
        btn = QPushButton(text, parent)
        btn.setObjectName("SecondaryButton")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    def _after_ui(self, callback, *args) -> None:
        if self._closing:
            return
        self.call_signal.emit((callback, args))

    def _run_ui_call(self, payload) -> None:
        if self._closing:
            return
        callback, args = payload
        try:
            callback(*args)
        except Exception as e:
            self._append_log(f"Arayüz hatası: {type(e).__name__}: {e}\n")

    def _log_threadsafe(self, text: str) -> None:
        self.log_signal.emit(text)

    def _status_threadsafe(self, text: str, color: str) -> None:
        self.status_signal.emit(text, color)

    def _apply_status(self, text: str, color: str) -> None:
        if not hasattr(self, "status_lbl"):
            return
        fg = {"green": th.SUCCESS, "red": th.MUTED, "orange": th.WARN}.get(color, th.ACCENT)
        self.status_lbl.setText(f"●  {text}")
        self.status_lbl.setStyleSheet(
            f"background: {th.rgba(fg, 0.15)}; color: {fg}; border-radius: 12px; "
            "padding: 5px 12px; font-weight: 600; font-size: 9pt;")
        connected = color == "green"
        self.connect_btn.setVisible(not connected)
        self.connect_btn.setEnabled(color != "orange" or not self.worker.address)
        self.disconnect_btn.setVisible(connected)

    # ---------- Kenar çubuğu ----------
    def _device_subtitle(self) -> str:
        if self.worker.address:
            return f"SM-R390  •  {self.worker.name or T('Seçili cihaz')}"
        return T("SM-R390  •  Cihaz seçilmedi")

    def _update_device_label(self) -> None:
        if hasattr(self, "device_lbl"):
            self.device_lbl.setText(self._device_subtitle())
            self.device_lbl.setToolTip(self.worker.address)

    # ---------- Kenar çubuğu ----------
    def _build_sidebar(self, root_layout: QHBoxLayout) -> None:
        self.sidebar = QFrame(self.backdrop)
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(SIDE_WIDE if self.cfg["genis_menu"] else SIDE_NARROW)
        layout = QVBoxLayout(self.sidebar)
        layout.setContentsMargins(12, 16, 12, 16)
        layout.setSpacing(16)
        brand = QHBoxLayout()
        brand.setSpacing(12)
        badge = QFrame(self.sidebar)
        badge.setObjectName("LogoBadge")
        badge.setFixedSize(44, 44)
        badge_layout = QVBoxLayout(badge)
        badge_layout.setContentsMargins(0, 0, 0, 0)
        logo_lbl = QLabel(badge)
        logo_lbl.setPixmap(th.svg_pixmap(th.ICON_WATCH, th.ON_ACCENT, 26))
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge_layout.addWidget(logo_lbl)
        brand.addWidget(badge)
        self.brand_lbl = QLabel("Galaxy Fit3", self.sidebar)
        self.brand_lbl.setObjectName("CardTitle")
        self.brand_lbl.setVisible(self.cfg["genis_menu"])
        brand.addWidget(self.brand_lbl, 1)
        layout.addLayout(brand)
        self.nav_box_layout = QVBoxLayout()
        self.nav_box_layout.setSpacing(6)
        layout.addLayout(self.nav_box_layout)
        layout.addStretch(1)
        self.menu_btn = QPushButton(self.sidebar)
        self.menu_btn.setObjectName("NavButton")
        self.menu_btn.setIcon(th.svg_icon(th.ICON_MENU, th.MUTED, 22))
        self.menu_btn.setIconSize(QSize(22, 22))
        self.menu_btn.setToolTip(T('Menüyü genişlet / daralt'))
        self.menu_btn.setAccessibleName(T('Menüyü genişlet / daralt'))
        self.menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_btn.clicked.connect(self._toggle_sidebar)
        layout.addWidget(self.menu_btn)
        self._side_anim = QVariantAnimation(self)
        self._side_anim.setDuration(190)
        self._side_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._side_anim.valueChanged.connect(lambda v: self.sidebar.setFixedWidth(int(v)))
        root_layout.addWidget(self.sidebar)

    def _toggle_sidebar(self) -> None:
        wide = not self.cfg["genis_menu"]
        self.cfg.set("genis_menu", wide)
        self.brand_lbl.setVisible(wide)
        self._sync_sidebar_nav()
        self._side_anim.stop()
        self._side_anim.setStartValue(self.sidebar.width())
        self._side_anim.setEndValue(SIDE_WIDE if wide else SIDE_NARROW)
        self._side_anim.start()

    def _change_language(self, code: str) -> None:
        if code == i18n.lang:
            return
        self._rebuild("dil", code)

    def _rebuild(self, key: str, value) -> None:
        """Ayarı kaydeder ve pencereyi aynı bağlantıyla yeniden kurar."""
        if self._busy():
            QMessageBox.information(self, T('Ayarlar'), T('Süren işlem bitince yeniden deneyin.'))
            return
        self.cfg.set(key, value)
        i18n.set_lang(self.cfg["dil"])
        QLocale.setDefault(QLocale(i18n.lang))
        page = self.stack.currentIndex()
        window = Fit3App(show_device_dialog=False, worker=self.worker, cfg=self.cfg)
        window.setGeometry(self.geometry())
        window.log.setPlainText(self.log.toPlainText())
        window._select_page(page)
        window.stack.currentWidget().verticalScrollBar().setValue(
            self.stack.currentWidget().verticalScrollBar().value())
        if self._weather_summary:
            window._apply_weather_summary(self._weather_summary)
        window.show()
        QApplication.instance().fit3_window = window
        # Bağlantı yeni pencerede sürüyor; eskisi yalnız kendini kapatır.
        self._closing = self._replaced = True
        for timer in (self._weather_timer, self._clock_timer, self._sync_timer, self._notice_timer):
            timer.stop()
        if self.tray is not None:
            self.tray.hide()
        self._close_device_dialog()
        self.close()
        self.deleteLater()

    def _build_topbar(self, content_layout: QVBoxLayout) -> None:
        bar = QHBoxLayout()
        bar.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.page_title_lbl = QLabel(T('Özet'))
        self.page_title_lbl.setObjectName("PageTitle")
        titles.addWidget(self.page_title_lbl)
        self.device_lbl = QLabel(self._device_subtitle())
        self.device_lbl.setObjectName("SmallMuted")
        self.device_lbl.setToolTip(self.worker.address)
        titles.addWidget(self.device_lbl)
        bar.addLayout(titles)
        bar.addStretch(1)
        self.status_lbl = QLabel(T('●  Bağlı Değil'))
        bar.addWidget(self.status_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        self.pick_btn = self._secondary_button("", lambda: self._open_device_dialog())
        self.pick_btn.setIcon(th.svg_icon(th.ICON_BLUETOOTH, th.TEXT, 16))
        self.pick_btn.setToolTip(T('Cihaz Seç'))
        self.pick_btn.setAccessibleName(T('Cihaz Seç'))
        bar.addWidget(self.pick_btn)
        self.connect_btn = self._secondary_button(T('Bağlan'), self._connect_worker)
        bar.addWidget(self.connect_btn)
        self.disconnect_btn = self._secondary_button(
            T('Kes'), lambda: self.worker.submit(self.worker.disconnect()))
        bar.addWidget(self.disconnect_btn)
        self.sync_btn = self._primary_button(T('Eşitle'), lambda: self._start_sync())
        self.sync_btn.setIcon(th.svg_icon(th.ICON_SYNC, th.ON_ACCENT, 16))
        self.sync_btn.setToolTip(T('Saat, takvim, hava durumu ve sağlık verisini tek seferde eşitler'))
        bar.addWidget(self.sync_btn)
        content_layout.addLayout(bar)

        self.notice = QFrame(self.backdrop)
        self.notice.setObjectName("Notice")
        row = QHBoxLayout(self.notice)
        row.setContentsMargins(16, 9, 16, 9)
        self.notice_lbl = self._label("", "", self.notice)
        row.addWidget(self.notice_lbl, 1)
        self.notice_bar = QProgressBar(self.notice)
        self.notice_bar.setTextVisible(False)
        self.notice_bar.setFixedWidth(180)
        row.addWidget(self.notice_bar)
        self.notice.hide()
        content_layout.addSpacing(6)
        content_layout.addWidget(self.notice)
        content_layout.addSpacing(6)

    def _build_sidebar_nav(self) -> None:
        items = (
            (0, th.ICON_HOME, T('Özet')),
            (4, th.ICON_HEALTH, T('Sağlık')),
            (2, th.ICON_CALENDAR, T('Takvim')),
            (3, th.ICON_WEATHER, T('Hava Durumu')),
            (1, th.ICON_CLOCK, T('Saat ve Dil')),
            (5, th.ICON_LOG, T('Günlük')),
            (6, th.ICON_SETTINGS, T('Ayarlar')),
        )
        self._page_titles = {index: label for index, _, label in items}
        for index, icon_body, label in items:
            button = QPushButton(self.sidebar)
            button.setObjectName("NavButton")
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIconSize(QSize(22, 22))
            button.clicked.connect(lambda _checked=False, i=index: self._select_page(i))
            self.nav_box_layout.addWidget(button)
            self._nav_buttons.append((index, button, icon_body))

    # ---------- Özet sekmesi ----------
    def _build_home_tab(self, tab) -> None:
        grid = QGridLayout(tab)
        grid.setContentsMargins(2, 2, 6, 2)
        grid.setSpacing(14)

        ring_card, ring_layout = self._card(tab)
        ring_layout.addWidget(self._label(T('BUGÜN'), "Eyebrow", ring_card))
        self.home_ring = StepRing(ring_card)
        ring_layout.addWidget(self.home_ring, 1)
        self.home_ring_sub = self._label("", "Muted", ring_card)
        self.home_ring_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ring_layout.addWidget(self.home_ring_sub)
        grid.addWidget(ring_card, 0, 0, 2, 1)

        def metric(title: str, col: int, spark: bool = False):
            card, inner = self._card(tab)
            inner.setSpacing(2)
            inner.addWidget(self._label(title, "Eyebrow", card))
            value = QLabel("—", card)
            value.setObjectName("BigNumber")
            chart = IntradayChart(card, compact=True) if spark else None
            line = QHBoxLayout()
            line.setSpacing(18)
            line.addWidget(value)
            if chart is not None:
                line.addWidget(chart, 1)
            inner.addLayout(line)
            sub = self._label("", "Muted", card)
            inner.addWidget(sub)
            inner.addStretch(1)
            grid.addWidget(card, 0, col)
            return value, sub, chart

        self.home_hr_val, self.home_hr_sub, self.home_hr_spark = metric(T('KALP (BPM)'), 1, True)
        self.home_cal_val, self.home_cal_sub, _ = metric(T('KALORİ'), 2)

        chart_card, chart_layout = self._card(tab)
        chart_layout.addWidget(self._label(T('ADIM, SON 7 GÜN'), "Eyebrow", chart_card))
        self.home_chart = HealthChartWidget(chart_card)
        self.home_chart.setMinimumHeight(140)
        self.home_chart.dayClicked.connect(self._open_health_day)
        chart_layout.addWidget(self.home_chart, 1)
        grid.addWidget(chart_card, 1, 1, 1, 2)

        clock_card, clock_layout = self._card(tab)
        clock_layout.setSpacing(2)
        clock_layout.addWidget(self._label(T('SAAT'), "Eyebrow", clock_card))
        self.home_clock = QLabel("--:--", clock_card)
        self.home_clock.setObjectName("BigNumber")
        clock_layout.addWidget(self.home_clock)
        self.home_date = self._label("", "Muted", clock_card)
        clock_layout.addWidget(self.home_date)
        self.home_weather = self._label("", "Muted", clock_card)
        self.home_weather.hide()
        clock_layout.addWidget(self.home_weather)
        grid.addWidget(clock_card, 2, 0)

        next_card, next_layout = self._card(tab)
        next_layout.setSpacing(2)
        next_layout.addWidget(self._label(T('SIRADAKİ ETKİNLİK'), "Eyebrow", next_card))
        self.home_next_title = self._label("—", "SectionTitle", next_card)
        next_layout.addWidget(self.home_next_title)
        self.home_next_sub = self._label("", "Muted", next_card)
        next_layout.addWidget(self.home_next_sub)
        next_layout.addStretch(1)
        grid.addWidget(next_card, 2, 1, 1, 2)

        grid.setColumnStretch(0, 4)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 3)
        grid.setRowStretch(1, 1)

    def _update_home_health(self) -> None:
        days = self._health_days
        today = datetime.now(cal.TZ).date()
        today_iso = today.isoformat()
        now_day = next((d for d in days if d.day == today_iso), None)
        last_steps = next((d for d in reversed(days) if d.steps > 0), None)
        hr_day = next((d for d in reversed(days) if d.has_hr), None)
        cal_day = next((d for d in reversed(days) if d.total_calories > 0), None)
        goal = self.cfg["adim_hedefi"]

        def when(day) -> str:
            return T('bugün') if day.day == today_iso else short_date(day.day)

        self.home_chart.set_days(health_stats.day_window(days, today, 7), "Adım", goal)
        self.home_chart.grow.start()
        # Halka yalnızca bugünü gösterir; eski gün bugünmüş gibi görünmesin.
        self.home_ring.steps = now_day.steps if now_day else None
        self.home_ring.goal = goal
        self.home_ring.grow.start()
        if now_day:
            text = T('{} km • {} dk aktif', tr_dec(now_day.distance_km, 2), now_day.active_minutes)
        elif last_steps:
            text = T('Bugün için kayıt yok • son: {}, {} adım', when(last_steps), tr_int(last_steps.steps))
        else:
            text = T('Henüz veri yok')
        self.home_ring_sub.setText(text)
        self.home_hr_val.setText(tr_int(round(hr_day.hr_avg)) if hr_day else "—")
        self.home_hr_sub.setText(
            f"{hr_day.hr_min}–{hr_day.hr_max} • {when(hr_day)}" if hr_day else T('veri yok'))
        detail = self._intraday.get(hr_day.day) if hr_day else None
        self.home_hr_spark.set_day(detail["heart"] if detail else [], [0] * 24)
        self.home_cal_val.setText(tr_int(round(cal_day.total_calories)) if cal_day else "—")
        self.home_cal_sub.setText(f"kcal • {when(cal_day)}" if cal_day else T('veri yok'))

    def _update_home_event(self) -> None:
        now = datetime.now(cal.TZ)
        event = next((e for e in self.calendar_events if e.end > now), None)
        if event is None:
            self.home_next_title.setText(T('Yaklaşan etkinlik yok'))
            self.home_next_sub.setText(T('Takvim sayfasından .ics dosyası yükleyebilirsiniz.'))
            return
        self.home_next_title.setText(clip_text(event.title, 60))
        wait = (event.start - now).total_seconds()
        if wait <= 0:
            soon = T('şu anda')
        elif wait < 86400:
            soon = T('{} sonra', format_duration(wait))
        else:
            soon = ""
        parts = [day_label(event.start.date().isoformat()),
                 f"{event.start:%H:%M}–{event.end:%H:%M}", event.location, soon]
        self.home_next_sub.setText(" • ".join(p for p in parts if p))

    def _open_health_day(self, day: str) -> None:
        self._select_page(4)
        self._select_day(day)

    def _select_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self._sync_sidebar_nav()
        if index == 0:
            self.home_ring.grow.start()
            self.home_chart.grow.start()
        if index == 4:
            self.health_canvas.grow.start()
        if not self._sync_running and not self._notice_timer.isActive():
            self._show_stale_notice()

    def _sync_sidebar_nav(self) -> None:
        current = self.stack.currentIndex()
        self.page_title_lbl.setText(self._page_titles[current])
        for index, button, icon_body in self._nav_buttons:
            active = index == current
            button.setText(f"   {self._page_titles[index]}" if self.cfg["genis_menu"] else "")
            button.setProperty("active", "true" if active else "false")
            button.style().unpolish(button)
            button.style().polish(button)
            button.setIcon(th.svg_icon(icon_body, th.ACCENT if active else th.MUTED, 22))

    # ---------- Pencereyi yeniden kurma (dil/tema) ----------
    def _busy(self) -> bool:
        return self._health_running or self._weather_busy or self._sync_running

    def _connect_worker(self) -> None:
        if not self.worker.address:
            self._apply_status(T('Cihaz seçilmedi'), "orange")
            self._open_device_dialog()
            return
        self.worker.submit(self.worker.connect())

    # ---------- Cihaz seçimi ----------
    def _open_device_dialog(self, auto_scan: bool = True) -> None:
        if self._closing:
            return
        if self._device_dialog is not None:
            self._device_dialog.show()
            self._device_dialog.raise_()
            self._device_dialog.activateWindow()
            return
        dlg = QDialog(self)
        self._device_dialog = dlg
        dlg.setWindowTitle(T('Cihaz Seç'))
        dlg.setModal(True)
        dlg.resize(660, 600)
        dlg.setMinimumSize(540, 480)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        title = self._label(T('Bilekliğinizi seçin'), "", dlg)
        title.setStyleSheet("font-size: 16pt; font-weight: 600;")
        layout.addWidget(title)
        layout.addWidget(self._label(
            T("Yakındaki BLE cihazlarını tarayın ve bağlanmak istediğiniz Galaxy Fit3'ü seçin. Otomatik bağlantı kurulmaz."), "Muted", dlg))
        tree = QTableWidget(0, 3, dlg)
        tree.setHorizontalHeaderLabels([T('Cihaz'), T('Adres'), T('Sinyal')])
        tree.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tree.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        tree.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        tree.verticalHeader().setVisible(False)
        tree.setShowGrid(False)
        tree.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tree.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        tree.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tree.doubleClicked.connect(lambda _i: self._connect_selected_device())
        layout.addWidget(tree, 1)
        self._device_tree = tree
        self._device_status_lbl = self._label(T('Hazır'), "Muted", dlg)
        layout.addWidget(self._device_status_lbl)
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self._device_scan_btn = self._secondary_button(
            T('Yeniden Tara') if auto_scan else T('Cihazları Tara'), self._refresh_device_list, dlg)
        button_row.addWidget(self._device_scan_btn)
        self._device_connect_btn = self._primary_button(
            T('Seç ve Bağlan'), self._connect_selected_device, dlg)
        button_row.addWidget(self._device_connect_btn)
        close_btn = self._secondary_button(T('Kapat'), self._close_device_dialog, dlg)
        button_row.addWidget(close_btn)
        layout.addLayout(button_row)
        dlg.finished.connect(lambda _r: self._close_device_dialog())

        if self.worker.address:
            self._populate_device_rows([{
                "address": self.worker.address,
                "name": self.worker.name or T('Son seçilen cihaz'),
                "rssi": None,
            }])
            if not auto_scan:
                self._device_status(
                    T('Kayıtlı cihaz hazır. Doğrudan bağlanabilir veya yeniden tarayabilirsiniz.'),
                    th.MUTED)
        elif not auto_scan:
            self._device_status(T("Başlamak için 'Cihazları Tara' düğmesine basın."), th.MUTED)
        dlg.show()
        if auto_scan:
            QTimer.singleShot(150, self._refresh_device_list)

    def _close_device_dialog(self) -> None:
        dlg = self._device_dialog
        self._device_scan_id += 1
        self._device_scanning = False
        self._scan_future = None
        self._device_poll_timer.stop()
        self._device_dialog = None
        self._device_tree = None
        self._device_status_lbl = None
        self._device_scan_btn = None
        self._device_connect_btn = None
        if dlg is not None:
            try:
                dlg.hide()
                dlg.deleteLater()
            except RuntimeError:
                pass

    def _device_status(self, text: str, color: str = "") -> None:
        if self._device_status_lbl is not None:
            self._device_status_lbl.setText(text)
            self._device_status_lbl.setStyleSheet(f"color: {color or th.MUTED};")

    def _refresh_device_list(self) -> None:
        if self._device_dialog is None or self._device_scanning:
            return
        self._device_scan_id += 1
        try:
            self._scan_future = asyncio.run_coroutine_threadsafe(
                self.worker.scan_devices(8.0), self.worker.loop)
        except Exception as exc:
            self._on_scan_done(exc, self._device_scan_id)
            return
        self._device_scanning = True
        if self._device_scan_btn is not None:
            self._device_scan_btn.setEnabled(False)
            self._device_scan_btn.setText(T('Taranıyor...'))
        self._device_status(T('Yakındaki BLE cihazları taranıyor (8 sn)...'), th.ACCENT)
        self._device_poll_timer.start()

    def _poll_scan_future(self) -> None:
        if self._scan_future is None or not self._scan_future.done():
            return
        self._device_poll_timer.stop()
        try:
            result = self._scan_future.result()
        except Exception as exc:
            result = exc
        self._scan_future = None
        self._on_scan_done(result, self._device_scan_id)

    def _on_scan_done(self, result, scan_id: int = 0) -> None:
        if scan_id != self._device_scan_id:
            return
        self._device_scanning = False
        if self._device_dialog is None:
            return
        if self._device_scan_btn is not None:
            self._device_scan_btn.setEnabled(True)
            self._device_scan_btn.setText(T('Yeniden Tara'))
        if isinstance(result, Exception):
            self._device_status(T('Tarama başarısız: {}', result), th.DANGER)
            return
        self._populate_device_rows(result)

    def _populate_device_rows(self, devices: list[dict]) -> None:
        tree = self._device_tree
        if tree is None:
            return
        saved_addr = self.worker.address.strip().upper()
        rows = []
        seen = set()
        for item in devices:
            address = str(item.get("address", "")).strip()
            if not address or address.upper() in seen:
                continue
            seen.add(address.upper())
            rows.append(item)
        if saved_addr and saved_addr not in seen:
            rows.insert(0, {
                "address": self.worker.address,
                "name": self.worker.name or T('Son seçilen cihaz'),
                "rssi": None,
            })
        tree.setRowCount(0)
        selected_row = -1
        for row_idx, item in enumerate(rows):
            address = str(item.get("address", "")).strip()
            name = str(item.get("name", "")).strip() or T('İsimsiz cihaz')
            if address.upper() == saved_addr and self.worker.name:
                name = self.worker.name
            rssi = item.get("rssi")
            rssi_text = "—" if rssi is None else f"{int(rssi)} dBm"
            tree.insertRow(row_idx)
            name_item = QTableWidgetItem(name)
            name_item.setData(Qt.ItemDataRole.UserRole, address)
            if address.upper() == saved_addr:
                name_item.setForeground(QColor(th.SUCCESS))
            elif "galaxy fit" in name.lower():
                name_item.setForeground(QColor(th.ACCENT))
            tree.setItem(row_idx, 0, name_item)
            tree.setItem(row_idx, 1, QTableWidgetItem(address))
            rssi_item = QTableWidgetItem(rssi_text)
            rssi_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            tree.setItem(row_idx, 2, rssi_item)
            if selected_row < 0 or address.upper() == saved_addr:
                selected_row = row_idx
        if selected_row >= 0:
            tree.selectRow(selected_row)
            tree.setCurrentCell(selected_row, 0)
            tree.setCurrentIndex(tree.model().index(selected_row, 0))
            tree.scrollToItem(tree.item(selected_row, 0))
        if rows:
            note = "" if self._device_scanning else T('  •  {} cihaz listelendi', len(rows))
            self._device_status(T('Bağlanmak için bir cihaz seçin.{}', note), th.MUTED)
        else:
            self._device_status(T('Cihaz bulunamadı. Bileklik açık ve yakında mı?'), th.WARN)

    def _connect_selected_device(self) -> None:
        tree = self._device_tree
        if tree is None:
            return
        row = tree.currentRow()
        if row < 0:
            self._device_status(T('Önce listeden bir cihaz seçin.'), th.WARN)
            return
        name_item = tree.item(row, 0)
        address = str(name_item.data(Qt.ItemDataRole.UserRole) or "").strip()
        name = name_item.text().strip()
        if not address:
            self._device_status(T('Önce listeden bir cihaz seçin.'), th.WARN)
            return
        self.worker.address = address
        self.worker.name = name
        self.saved_device = {"address": address, "name": name}
        save_device_choice(address, name)
        self._update_device_label()
        self._append_log(f"Cihaz seçildi: {name or 'İsimsiz'} ({address})\n")
        self._close_device_dialog()
        self.worker.submit(self.worker.connect())

    # ---------- Saat & Dil sekmesi ----------
    def _build_time_tab(self, tab) -> None:
        layout = QHBoxLayout(tab)
        layout.setContentsMargins(2, 2, 6, 2)
        layout.setSpacing(14)
        card, card_layout = self._card(tab)
        layout.addWidget(card, 3, Qt.AlignmentFlag.AlignTop)
        card_layout.addWidget(self._label(T('Saat, Dil ve Saat Dilimi'), "SectionTitle", card))
        card_layout.addWidget(self._label(
            T('Bilekliğin saatini, menü dilini ve 24 saat biçimini güncelleyin.'), "Muted", card))
        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(6)
        form.setColumnStretch(0, 1)
        form.setColumnStretch(1, 1)
        form.addWidget(self._label(T('MENÜ DİLİ'), "Eyebrow", card), 0, 0)
        self.lang_combo = QComboBox(card)
        for name in self.languages:
            self.lang_combo.addItem(T(name), name)
        self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(self.cfg["bant_dili"])))
        self.lang_combo.currentIndexChanged.connect(
            lambda _i: self.cfg.set("bant_dili", self.lang_combo.currentData()))
        form.addWidget(self.lang_combo, 1, 0)
        form.addWidget(self._label(T('SAAT DİLİMİ'), "Eyebrow", card), 0, 1)
        self.tz_combo = QComboBox(card)
        self.tz_combo.setEditable(True)
        self.tz_combo.addItems(TZ_CHOICES)
        self.tz_combo.setCurrentText(self.cfg["saat_dilimi"])
        self.tz_combo.currentTextChanged.connect(self._time_zone_changed)
        form.addWidget(self.tz_combo, 1, 1)
        form.addWidget(self._label(T('TARİH VE SAAT'), "Eyebrow", card), 2, 0)
        clock_row = QHBoxLayout()
        clock_row.setSpacing(8)
        self.clock_edit = self._date_time_edit(datetime.now(self._tz()), card)
        # Alan elle değiştirilmedikçe güncel saati gösterir ve güncel saat gönderilir.
        self._clock_manual = False
        self.clock_edit.dateTimeChanged.connect(lambda _t: setattr(self, "_clock_manual", True))
        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start(1000)
        clock_row.addWidget(self.clock_edit, 1)
        clock_row.addWidget(self._secondary_button(T('Şimdi'), self._fill_now, card))
        form.addLayout(clock_row, 3, 0, 1, 2)
        card_layout.addLayout(form)
        bottom_row = QHBoxLayout()
        self.hour24_check = QCheckBox(T('24 saat biçimi (HH:MM)'), card)
        self.hour24_check.setChecked(self.cfg["saat24"])
        self.hour24_check.toggled.connect(lambda on: (self.cfg.set("saat24", on), self._update_home_clock()))
        bottom_row.addWidget(self.hour24_check)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self._primary_button(T('Saati Gönder'), self._send_time, card))
        card_layout.addLayout(bottom_row)
        card_layout.addWidget(self._label(
            T('Saat, seçilen saat dilimine göre gönderilir. Yaz/kış saati geçişinden sonra saati yeniden gönderin. Bileklik bağlı değilse gönderirken otomatik bağlanılır.'),
            "Muted", card))
        preview_card, preview_layout = self._card(tab)
        preview_layout.addWidget(self._label(T('ÖNİZLEME'), "Eyebrow", preview_card))
        self.watch_preview = WatchPreview(preview_card)
        preview_layout.addWidget(self.watch_preview, 1)
        layout.addWidget(preview_card, 1, Qt.AlignmentFlag.AlignTop)

    def _tz(self) -> ZoneInfo:
        """Seçili saat dilimi; yazım sürerken/geçersizken son geçerli ayar."""
        for name in ((self.tz_combo.currentText().strip() if hasattr(self, "tz_combo") else ""),
                     self.cfg["saat_dilimi"]):
            try:
                return ZoneInfo(name)
            except Exception:
                continue
        return ZoneInfo("Europe/Brussels")

    def _time_zone_changed(self, name: str) -> None:
        try:
            ZoneInfo(name.strip())
        except Exception:
            return
        self.cfg.set("saat_dilimi", name.strip())
        self._tick_clock()

    def _set_clock_edit(self, moment: datetime) -> None:
        self.clock_edit.blockSignals(True)
        self.clock_edit.setDateTime(QDateTime(moment.date(), moment.time().replace(second=0, microsecond=0)))
        self.clock_edit.blockSignals(False)

    def _fill_now(self) -> None:
        self._clock_manual = False
        self._set_clock_edit(datetime.now(self._tz()))
        self._update_home_clock()

    def _update_home_clock(self) -> None:
        now = datetime.now(self._tz())
        day = (T('Pazartesi'), T('Salı'), T('Çarşamba'), T('Perşembe'), T('Cuma'),
               T('Cumartesi'), T('Pazar'))[now.weekday()]
        self.home_clock.setText(f"{now:%H:%M:%S}")
        self.home_date.setText(f"{day}, {now:%d.%m.%Y} • {now.tzinfo.key}")
        shown = self.clock_edit.dateTime().toPython() if self._clock_manual else now
        clock = f"{shown:%H:%M}" if self.hour24_check.isChecked() else f"{shown.hour % 12 or 12}:{shown:%M}"
        self.watch_preview.set_text(clock, f"{weekday_short(shown.date())} {shown:%d.%m}")

    def _tick_clock(self) -> None:
        self._update_home_clock()
        now = datetime.now(cal.TZ)
        if now.second == 0:
            self._update_home_event()
            self.week.update()
        if now.date() != self._today:  # gece yarısı geçti
            self._today = self._chart_end = now.date()
            self._update_health_view()
            self._reload_calendar()
        if not self._clock_manual and not self.clock_edit.hasFocus():
            self._set_clock_edit(datetime.now(self._tz()))

    def _time_payload(self, moment: datetime | None = None) -> tuple[bytes, str]:
        """Bilekliğe gidecek saat mesajı; moment verilmezse şu an."""
        code, locale_id = self.languages.get(self.cfg["bant_dili"], ("en", 13))
        moment = moment or datetime.now(ZoneInfo(self.cfg["saat_dilimi"]))
        return (sap.time_message(moment, locale_id, self.cfg["saat24"]),
                f"Saat/Dil ({code}, {moment.tzinfo.key}, {moment:%Y-%m-%d %H:%M})")

    def _send_time(self) -> None:
        tz_name = self.tz_combo.currentText().strip()
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            QMessageBox.warning(self, T('Geçersiz saat dilimi'),
                                T('Örnek: Europe/Brussels veya Europe/Istanbul'))
            return
        moment = (self.clock_edit.dateTime().toPython().replace(tzinfo=tz)
                  if self._clock_manual else None)
        self.worker.submit(self.worker.send_time(*self._time_payload(moment)))

    # ---------- Takvim sekmesi ----------
    def _build_calendar_tab(self, tab) -> None:
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(2, 2, 6, 2)
        layout.setSpacing(14)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        toolbar.addWidget(self._icon_button(th.ICON_LEFT, T('Önceki hafta'), lambda: self._move_week(-1), tab))
        toolbar.addWidget(self._icon_button(th.ICON_RIGHT, T('Sonraki hafta'), lambda: self._move_week(1), tab))
        self.today_btn = self._secondary_button(T('Bugün'), lambda: self._move_week(0), tab)
        toolbar.addWidget(self.today_btn)
        self.week_lbl = QLabel("", tab)
        self.week_lbl.setObjectName("CardTitle")
        toolbar.addWidget(self.week_lbl)
        toolbar.addStretch(1)
        self.cal_count_lbl = QLabel("", tab)
        self.cal_count_lbl.setObjectName("CountPill")
        toolbar.addWidget(self.cal_count_lbl)
        toolbar.addWidget(self._segment(
            [(T('Hafta'), 0), (T('Liste'), 1)], 0, self._set_calendar_mode, tab))
        toolbar.addWidget(self._secondary_button(T('Etkinlik Ekle'), lambda: self._event_dialog(), tab))
        layout.addLayout(toolbar)

        self.week_card, week_layout = self._card(tab)
        week_layout.setContentsMargins(12, 10, 14, 10)
        self.week = week_view.WeekView(self.week_card)
        self.week.eventClicked.connect(lambda ev: self._event_dialog(ev))
        self.week.slotClicked.connect(lambda start: self._event_dialog(start=start))
        week_layout.addWidget(self.week)
        layout.addWidget(self.week_card)

        self.list_card, list_layout = self._card(tab)
        list_layout.setContentsMargins(12, 10, 12, 12)
        self.cal_tree = QTableWidget(0, 5, self.list_card)
        self.cal_tree.setHorizontalHeaderLabels(
            [T('Başlangıç'), T('Bitiş'), T('Başlık'), T('Konum'), T('Açıklama')])
        header = self.cal_tree.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for col in range(5):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents if col < 2
                                        else QHeaderView.ResizeMode.Stretch)
        self.cal_tree.verticalHeader().setVisible(False)
        self.cal_tree.setShowGrid(False)
        self.cal_tree.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cal_tree.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.cal_tree.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.cal_tree.doubleClicked.connect(lambda _i: self._edit_selected_event())
        self.cal_tree.setMinimumHeight(380)
        list_layout.addWidget(self.cal_tree)
        list_actions = QHBoxLayout()
        list_actions.addWidget(self._secondary_button(T('Seçileni Düzenle'), self._edit_selected_event, self.list_card))
        delete_btn = self._secondary_button(T('Seçileni Sil'), self._delete_selected_events, self.list_card)
        delete_btn.setObjectName("DangerButton")
        list_actions.addWidget(delete_btn)
        list_actions.addStretch(1)
        list_layout.addLayout(list_actions)
        layout.addWidget(self.list_card)
        self.list_card.hide()

        src_card, src_layout = self._card(tab)
        layout.addWidget(src_card)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self._label(T('Takvimlerim'), "CardTitle", src_card), 1)
        head.addWidget(self._secondary_button(T('Takvim Ekle (.ics)'), self._add_calendar, src_card))
        head.addWidget(self._secondary_button(T('Takvimi Kaldır'), self._remove_calendar, src_card))
        head.addWidget(self._secondary_button(T('Yenile'), lambda: self._reload_calendar(), src_card))
        head.addWidget(self._secondary_button(T('Temizle'), self._clear_calendar, src_card))
        src_layout.addLayout(head)
        self.cal_sources = QListWidget(src_card)
        self.cal_sources.itemChanged.connect(self._toggle_calendar)
        src_layout.addWidget(self.cal_sources)
        self.cal_empty_lbl = self._label(
            T('Henüz takvim yok. Bir .ics dosyası ekleyin ya da haftada bir saate çift tıklayın.'),
            "Muted", src_card)
        src_layout.addWidget(self.cal_empty_lbl)

        send_bar = QHBoxLayout()
        send_bar.setSpacing(8)
        hints = QVBoxLayout()
        hints.setSpacing(2)
        hints.addWidget(self._label(
            T('Gönderilen liste, bilekliğin mevcut takvim listesinin yerine geçer.'), "Muted", tab))
        self.cal_form_status = self._label(T('Tarihler Brüksel saatine göredir.'), "Muted", tab)
        hints.addWidget(self.cal_form_status)
        send_bar.addLayout(hints, 1)
        self.cal_send_btn = self._primary_button(T('Bilekliğe Gönder'), self._send_calendar, tab)
        self.cal_send_btn.setEnabled(False)
        send_bar.addWidget(self.cal_send_btn)
        layout.addLayout(send_bar)
        layout.addStretch(1)

    def _set_calendar_mode(self, mode: int) -> None:
        self.week_card.setVisible(mode == 0)
        self.list_card.setVisible(mode == 1)

    def _move_week(self, step: int) -> None:
        self._week_monday = (self._week_monday + timedelta(days=7 * step) if step
                             else week_view.monday_of(datetime.now(cal.TZ).date()))
        self._refresh_week()

    def _refresh_week(self) -> None:
        begin = datetime.combine(self._week_monday, datetime.min.time(), tzinfo=cal.TZ)
        finish = datetime.combine(self._week_monday + timedelta(days=7), datetime.min.time(), tzinfo=cal.TZ)
        last = self._week_monday + timedelta(days=6)
        self.week.set_week(self._week_monday, self.store.between(begin, finish), self.store.color_of)
        self.week_lbl.setText(f"{self._week_monday:%d.%m} – {last:%d.%m.%Y}")

    def _set_calendar_form_status(self, text: str, color: str = "") -> None:
        self.cal_form_status.setText(text)
        self.cal_form_status.setStyleSheet(f"color: {color or th.MUTED};")

    def _event_dialog(self, event: cal.Event | None = None, start: datetime | None = None) -> None:
        """Etkinlik ekleme/düzenleme penceresi."""
        dlg = QDialog(self)
        dlg.setWindowTitle(T('Etkinliği Düzenle') if event else T('Etkinlik Ekle'))
        dlg.setMinimumWidth(460)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(6)
        layout.addWidget(self._label(dlg.windowTitle(), "SectionTitle", dlg))

        def field(label: str, widget: QWidget, target) -> QWidget:
            box = QVBoxLayout()
            box.setSpacing(4)
            box.setContentsMargins(0, 6, 0, 0)
            box.addWidget(self._label(label, "Eyebrow", dlg))
            box.addWidget(widget)
            target.addLayout(box)
            return widget

        title_edit = field(T('Başlık'), QLineEdit(event.title if event else "", dlg), layout)
        row = QHBoxLayout()
        row.setSpacing(12)
        layout.addLayout(row)
        begin = event.start if event else start or (
            datetime.now(cal.TZ).replace(minute=0) + timedelta(hours=1))
        when_edit = field(T('Başlangıç'), self._date_time_edit(begin, dlg), row)
        mins_edit = QSpinBox(dlg)
        mins_edit.setRange(1, 7 * 24 * 60)
        mins_edit.setSingleStep(15)
        mins_edit.setValue(max(1, round((event.end - event.start).total_seconds() / 60)) if event else 60)
        field(T('Süre (dk)'), mins_edit, row)
        location_edit = field(T('Konum'), QLineEdit(event.location if event else "", dlg), layout)
        desc_edit = field(T('Açıklama'), QLineEdit(event.description if event else "", dlg), layout)
        error_lbl = self._label("", "Muted", dlg)
        error_lbl.setStyleSheet(f"color: {th.DANGER};")
        layout.addWidget(error_lbl)

        def save() -> None:
            title = title_edit.text().strip()
            if not title:
                error_lbl.setText(T('Başlık alanını doldurun.'))
                title_edit.setFocus()
                return
            if event is None and len(self.calendar_events) >= EVENT_LIMIT:
                error_lbl.setText(T('En fazla {} etkinlik listelenebilir. Yeni eklemek için önce bazılarını silin.', EVENT_LIMIT))
                return
            moment = when_edit.dateTime().toPython().replace(tzinfo=cal.TZ)
            changed = cal.Event(
                title, moment, moment + timedelta(minutes=mins_edit.value()),
                location_edit.text().strip(), desc_edit.text().strip(),
                id=event.id if event else self._new_event_id(title, moment))
            self.store.put(changed, event.id if event else None)
            self._week_monday = week_view.monday_of(moment.date())
            self._reload_calendar(changed.id)
            self._set_calendar_form_status(T('Kaydedildi: {}', clip_text(title, 30)), th.SUCCESS)
            dlg.accept()

        def remove() -> None:
            self.store.delete({event.id})
            self._reload_calendar()
            self._set_calendar_form_status(T('{} etkinlik kaldırıldı.', 1))
            dlg.accept()

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        if event is not None:
            delete_btn = self._secondary_button(T('Sil'), remove, dlg)
            delete_btn.setObjectName("DangerButton")
            delete_btn.setAutoDefault(False)
            buttons.addWidget(delete_btn)
        buttons.addStretch(1)
        cancel_btn = self._secondary_button(T('Vazgeç'), dlg.reject, dlg)
        cancel_btn.setAutoDefault(False)
        buttons.addWidget(cancel_btn)
        save_btn = self._primary_button(T('Kaydet'), save, dlg)
        save_btn.setDefault(True)
        buttons.addWidget(save_btn)
        layout.addLayout(buttons)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.exec()

    def _new_event_id(self, title: str, start: datetime) -> int:
        used = {e.id for e in self.calendar_events} | {e.id for e in self.store.manual} | self.store.hidden
        value = zlib.crc32(f"{title}|{start.isoformat()}".encode()) or 1
        while value in used:
            value = (value + 1) & 0xFFFFFFFF or 1
        return value

    def _refresh_calendar_tree(self, select_id: int | None = None) -> None:
        self.cal_tree.setRowCount(0)
        for idx, ev in enumerate(self.calendar_events):
            self.cal_tree.insertRow(idx)
            values = (
                ev.start.strftime("%d.%m.%Y %H:%M"),
                ev.end.strftime("%d.%m.%Y %H:%M"),
                ev.title,
                ev.location,
                ev.description,
            )
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.cal_tree.setItem(idx, col, item)
        self._update_home_event()
        count = len(self.calendar_events)
        self.cal_count_lbl.setText(T('{} etkinlik', count))
        self.cal_send_btn.setEnabled(count > 0 or bool(self.store.sent))
        if select_id is not None:
            for idx, ev in enumerate(self.calendar_events):
                if ev.id == select_id:
                    self.cal_tree.selectRow(idx)
                    self.cal_tree.scrollToItem(self.cal_tree.item(idx, 0))
                    break

    def _selected_event_indices(self) -> list[int]:
        rows = {idx.row() for idx in self.cal_tree.selectedIndexes()}
        return sorted(r for r in rows if 0 <= r < len(self.calendar_events))

    def _selected_events(self) -> list[cal.Event]:
        return [self.calendar_events[i] for i in self._selected_event_indices()]

    def _reload_calendar(self, select_id: int | None = None) -> None:
        """Takvim dosyalarını yeniden okuyup listeleri tazeler."""
        self.calendar_events = self.store.events(datetime.now(cal.TZ))
        self.cal_sources.blockSignals(True)
        self.cal_sources.clear()
        for index, source in enumerate(self.store.sources):
            file = Path(source["path"])
            error = self.store.errors.get(source["path"])
            item = QListWidgetItem(f"{file.name}  ⚠" if error else file.name)
            item.setIcon(dot_icon(th.CALENDAR_COLORS[(index + 1) % len(th.CALENDAR_COLORS)]))
            item.setToolTip(f"{file}\n{error}" if error else str(file))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if source.get("enabled", True)
                               else Qt.CheckState.Unchecked)
            self.cal_sources.addItem(item)
            if error:
                self._append_log(f"Takvim okunamadı ({file}): {error}\n")
        self.cal_sources.blockSignals(False)
        count = self.cal_sources.count()
        self.cal_sources.setVisible(count > 0)
        self.cal_empty_lbl.setVisible(count == 0)
        self.cal_sources.setFixedHeight(min(5, max(1, count)) * 34 + 6)
        self._refresh_calendar_tree(select_id if isinstance(select_id, int) else None)
        self._refresh_week()

    def _add_calendar(self) -> None:
        chosen, _ = QFileDialog.getOpenFileNames(
            self, T('Takvim (.ics) Dosyası Seç'), str(BASE_DIR),
            "ICS (*.ics);;* (*)")
        for name in chosen:
            error = self.store.add_source(Path(name))
            if error:
                QMessageBox.critical(self, T('Takvim okunamadı'),
                                     T('{} okunamadı:\n\n{}', Path(name).name, error))
        if chosen:
            self._reload_calendar()

    def _remove_calendar(self) -> None:
        row = self.cal_sources.currentRow()
        if row < 0:
            self._set_calendar_form_status(T('Önce listeden bir takvim seçin.'), th.WARN)
            return
        self.store.remove_source(row)
        self._reload_calendar()

    def _toggle_calendar(self, item) -> None:
        self.store.set_enabled(self.cal_sources.row(item),
                               item.checkState() == Qt.CheckState.Checked)
        # Liste, sinyal işlenirken yeniden kurulmasın.
        QTimer.singleShot(0, self._reload_calendar)

    def _clear_calendar(self) -> None:
        if not self.store.sources and not self.store.manual:
            return
        answer = QMessageBox.question(
            self, T('Listeyi temizle'),
            T('Tüm takvimler ve elle eklenen etkinlikler listeden kaldırılsın mı?\n\nBileklikteki takvim siz gönderene kadar değişmez.'))
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.clear()
        self._reload_calendar()

    def _edit_selected_event(self) -> None:
        selected = self._selected_events()
        if len(selected) != 1:
            QMessageBox.warning(self, T('Etkinlik seçin'),
                                T('Düzenlemek için listeden tek bir etkinlik seçin.') if selected
                                else T('Düzenlemek için listeden bir etkinlik seçin.'))
            return
        self._event_dialog(selected[0])

    def _delete_selected_events(self) -> None:
        indices = self._selected_event_indices()
        if not indices:
            QMessageBox.warning(self, T('Etkinlik seçin'), T('Silmek için listeden etkinlik seçin.'))
            return
        if len(indices) > 1:
            answer = QMessageBox.question(
                self, T('Etkinlikleri sil'),
                T('Seçilen {} etkinlik listeden kaldırılsın mı?\n\nBileklikteki takvim siz gönderene kadar değişmez.', len(indices)))
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.store.delete({self.calendar_events[i].id for i in indices})
        self._reload_calendar()
        self._set_calendar_form_status(T('{} etkinlik kaldırıldı.', len(indices)))

    def _send_calendar(self) -> None:
        count = len(self.calendar_events)
        answer = QMessageBox.question(
            self, T('Takvimi gönder'),
            T('{} etkinlik bilekliğe gönderilecek.\n\nBilekliğin mevcut takvim listesi bu listeyle değiştirilecek. Devam edilsin mi?', count))
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.mark_sent(self.calendar_events)
        self.worker.cal_events = list(self.calendar_events)
        self.worker.cal_by_id = {e.id: e for e in self.calendar_events}
        self.cal_send_btn.setEnabled(count > 0)
        self._set_calendar_form_status(T('Gönderim istendi; işlem günlüğünü kontrol edin.'), th.ACCENT)
        self.worker.submit(self.worker.send_sap(
            cal.CALENDAR, bytes([cal.SYNC]), f"Takvim eşitleme başlatıldı ({count} etkinlik)"))

    # ---------- Hava durumu sekmesi ----------
    def _build_weather_tab(self, tab) -> None:
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(2, 2, 6, 2)
        layout.setSpacing(14)
        ctrl, ctrl_layout = self._card(tab)
        layout.addWidget(ctrl)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.city_edit = QLineEdit(self.cfg["sehir"], ctrl)
        self.city_edit.setPlaceholderText(T('Şehir'))
        self.city_edit.setAccessibleName(T('Şehir'))
        self.city_edit.setMinimumWidth(180)
        self.city_edit.returnPressed.connect(lambda: self._weather_fetch(send=False))
        self.city_edit.editingFinished.connect(
            lambda: self.cfg.set("sehir", self.city_edit.text().strip() or "Brussels"))
        row.addWidget(self.city_edit, 1)
        self.weather_preview_btn = self._secondary_button(
            T('Önizle'), lambda: self._weather_fetch(send=False), ctrl)
        row.addWidget(self.weather_preview_btn)
        self.weather_send_btn = self._primary_button(
            T('Bilekliğe Gönder'), lambda: self._weather_fetch(send=True), ctrl)
        row.addWidget(self.weather_send_btn)
        row.addSpacing(16)
        auto_lbl = QLabel(T('Otomatik yenileme'), ctrl)
        auto_lbl.setObjectName("Muted")
        row.addWidget(auto_lbl)
        self.weather_auto_combo = QComboBox(ctrl)
        for name, minutes in WEATHER_AUTO_MINUTES.items():
            self.weather_auto_combo.addItem(T(name), minutes)
        self.weather_auto_combo.setCurrentIndex(
            max(0, self.weather_auto_combo.findData(self.cfg["hava_oto_dk"])))
        self.weather_auto_combo.currentIndexChanged.connect(lambda _i: (
            self.cfg.set("hava_oto_dk", self.weather_auto_combo.currentData()),
            self._reschedule_weather_auto()))
        row.addWidget(self.weather_auto_combo)
        ctrl_layout.addLayout(row)
        self.weather_status_lbl = self._label(
            T("Tahmini görmek için 'Önizle'ye basın."), "Muted", ctrl)
        ctrl_layout.addWidget(self.weather_status_lbl)

        self.weather_body = QWidget(tab)
        self.weather_body.setObjectName("Clear")
        body = QVBoxLayout(self.weather_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        layout.addWidget(self.weather_body)
        cur, cur_layout = self._card(self.weather_body)
        body.addWidget(cur)
        cur_row = self.weather_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        cur_row.setSpacing(24)
        left = QVBoxLayout()
        left.setSpacing(6)
        top_row = QHBoxLayout()
        top_row.setSpacing(18)
        self.w_symbol_lbl = QLabel(cur)
        top_row.addWidget(self.w_symbol_lbl)
        temp_col = QVBoxLayout()
        temp_col.setSpacing(0)
        self.w_temp_lbl = QLabel("", cur)
        self.w_temp_lbl.setStyleSheet("font-size: 36pt; font-weight: 600;")
        temp_col.addWidget(self.w_temp_lbl)
        self.w_desc_lbl = QLabel("", cur)
        self.w_desc_lbl.setObjectName("CardTitle")
        temp_col.addWidget(self.w_desc_lbl)
        top_row.addLayout(temp_col)
        top_row.addStretch(1)
        left.addLayout(top_row)
        self.w_summary_lbl = self._label("", "", cur)
        left.addWidget(self.w_summary_lbl)
        self.w_sun_lbl = self._label("", "Muted", cur)
        left.addWidget(self.w_sun_lbl)
        self.w_city_lbl = self._label("", "Muted", cur)
        left.addWidget(self.w_city_lbl)
        cur_row.addLayout(left, 1)
        right = QGridLayout()
        right.setSpacing(8)
        self.w_detail_vars: dict[str, QLabel] = {}
        for i, (label, key) in enumerate((
                (T('Nem'), "hum"), (T('Rüzgar'), "wind"), ("UV", "uv"),
                (T('Yağış'), "precip"), (T('Görüş'), "vis"), (T('Basınç'), "press"))):
            cell = QFrame(cur)
            cell.setObjectName("MetricCell")
            cell_layout = QVBoxLayout(cell)
            cell_layout.setContentsMargins(12, 10, 12, 10)
            cell_layout.setSpacing(2)
            cell_layout.addWidget(self._label(label, "Eyebrow", cell))
            value = QLabel("—", cell)
            value.setObjectName("CardTitle")
            cell_layout.addWidget(value)
            right.addWidget(cell, i // 3, i % 3)
            right.setColumnStretch(i % 3, 1)
            self.w_detail_vars[key] = value
        cur_row.addLayout(right, 1)
        cur_layout.addLayout(cur_row)

        for title, name in ((T('Saatlik Tahmin'), "w_hourly_row"), (T('Günlük Tahmin'), "w_daily_row")):
            card, card_layout = self._card(self.weather_body)
            card_layout.addWidget(self._label(title, "CardTitle", card))
            cells = QHBoxLayout()
            cells.setSpacing(8)
            card_layout.addLayout(cells)
            setattr(self, name, cells)
            body.addWidget(card)
        self.weather_body.hide()
        layout.addWidget(self._label(
            T('Anlık durum, yaklaşan 24 saate kadar saatlik tahmin ve 3 günlük tahmin bilekliğe birlikte gönderilir.')
            + " " + T('Saat dilimi Saat sekmesinden alınır.'), "Muted", tab))
        layout.addStretch(1)

    def _set_weather_status(self, text: str, color: str = "") -> None:
        self.weather_status_lbl.setText(text)
        self.weather_status_lbl.setStyleSheet(f"color: {color or th.MUTED};")

    def _forecast_cells(self, row: QHBoxLayout, items: list[tuple]) -> None:
        """Satırı (üst yazı, ikon, ana yazı, alt yazı) hücreleriyle yeniden doldurur."""
        while row.count():
            old = row.takeAt(0).widget()
            if old is not None:
                old.deleteLater()
        for head, icon, main, sub in items:
            cell = QFrame()
            cell.setObjectName("MetricCell")
            box = QVBoxLayout(cell)
            box.setContentsMargins(6, 10, 6, 10)
            box.setSpacing(4)
            picture = QLabel(cell)
            picture.setPixmap(th.weather_pixmap(icon, 32))
            for widget in (self._label(head, "Eyebrow", cell), picture,
                           self._label(main, "CardTitle", cell), self._label(sub, "SmallMuted", cell)):
                widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
                box.addWidget(widget)
            row.addWidget(cell, 1)

    def _apply_weather_summary(self, s: dict) -> None:
        self._weather_summary = s
        self.w_symbol_lbl.setPixmap(th.weather_pixmap(s["icon"], 84))
        self.w_temp_lbl.setText(f"{s['temp_c']}°C")
        self.w_desc_lbl.setText(T(s["description"]))
        self.w_summary_lbl.setText(
            T('Hissedilen {}°C  •  Yüksek {}°C / Düşük {}°C', s['feels_c'], s['high_c'], s['low_c']))
        self.w_city_lbl.setText(T('{}  •  {}  •  {} itibarıyla', s['city'], s['tz'], s['updated']))
        self.w_detail_vars["hum"].setText(tr_percent(s["humidity"]))
        self.w_detail_vars["wind"].setText(f"{s['wind_kmh']} km/sa {s['wind_dir']}".strip())
        self.w_detail_vars["uv"].setText(f"{s['uv']} • {T(s['uv_label_tr'])}")
        self.w_detail_vars["precip"].setText(f"{tr_dec(s['precip_mm'], 1)} mm")
        self.w_detail_vars["vis"].setText(f"{tr_dec(s['visibility_km'], 0)} km")
        self.w_detail_vars["press"].setText(f"{tr_dec(s['pressure_mb'], 0)} hPa")
        self.w_sun_lbl.setText(
            T('Gün doğumu {}  •  Gün batımı {}', s['sunrise'], s['sunset']))
        self._forecast_cells(self.w_hourly_row, [
            (h["time"], h["icon"], f"{h['temp_c']}°", T('yağış %{}', h["precip"]))
            for h in s["hourly"][:8]])
        self._forecast_cells(self.w_daily_row, [
            (day_label(d["day"]), d["icon"], f"{d['high_c']}° / {d['low_c']}°", T(d["desc"]))
            for d in s["daily"]])
        self.weather_body.show()
        self.home_weather.setText(f"{s['temp_c']}°C {T(s['description'])} • {s['city']}")
        self.home_weather.show()

    def _weather_fetch(self, send: bool, auto: bool = False) -> None:
        if self._weather_busy:
            if not auto:
                self._set_weather_status(T('Zaten hava durumu alınıyor...'), th.WARN)
            return
        city = self.city_edit.text().strip() or "Brussels"
        tz_name = self.tz_combo.currentText().strip() or weather.DEFAULT_TZ
        try:
            ZoneInfo(tz_name)
        except Exception:
            if not auto:
                QMessageBox.warning(self, T('Geçersiz saat dilimi'),
                                    T('Saat sekmesindeki saat dilimi geçersiz.\nÖrnek: Europe/Brussels veya Europe/Istanbul'))
            return
        self._weather_busy = True
        for btn in (self.weather_preview_btn, self.weather_send_btn):
            btn.setEnabled(False)
        self._set_weather_status(T('Alınıyor ve gönderiliyor...') if send else T('Hava durumu alınıyor...'), th.MUTED)
        if auto:
            self._append_log(f"Otomatik hava durumu güncelleniyor ({city})...\n")
        threading.Thread(target=self._weather_fetch_worker,
                         args=(city, tz_name, send, auto), daemon=True).start()

    def _weather_fetch_worker(self, city: str, tz_name: str, send: bool, auto: bool) -> None:
        try:
            data = weather.fetch_weather(city)
            now_ts = int(time.time())
            summary = weather.summarize_weather(city, data, tz_name, now_ts)
            msg = weather.build_weather_message(city, data=data, tz_name=tz_name, now_ts=now_ts)
        except Exception as e:
            self._after_ui(self._weather_finished, None, send, auto,
                           f"{type(e).__name__}: {e}")
            return
        self._after_ui(self._apply_weather_summary, summary)
        error = None
        if send:
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    self.worker.send_sap(weather.CH_WEATHER, msg, f"Hava durumu ({city})"),
                    self.worker.loop)
                fut.result(timeout=90)
            except Exception as e:
                error = f"{type(e).__name__}: {e}"
        self._after_ui(self._weather_finished, summary, send, auto, error)

    def _weather_finished(self, summary, send: bool, auto: bool, error: str | None) -> None:
        self._weather_busy = False
        for btn in (self.weather_preview_btn, self.weather_send_btn):
            btn.setEnabled(True)
        now_txt = datetime.now().strftime("%H:%M")
        if error:
            self._set_weather_status(T('Gönderilemedi') if summary else T('Alınamadı'), th.DANGER)
            self._append_log(f"Hava durumu hatası: {error}\n")
            if not auto:
                title = T('Hava durumu gönderilemedi') if summary else T('Hava durumu alınamadı')
                QMessageBox.critical(self, title, error)
            return
        if send:
            self._set_weather_status(T('Bilekliğe gönderildi — {}', now_txt), th.SUCCESS)
        else:
            self._set_weather_status(T('Önizlendi — {}', now_txt), th.SUCCESS)

    def _reschedule_weather_auto(self) -> None:
        self._weather_timer.stop()
        minutes = self.weather_auto_combo.currentData()
        if minutes:
            self._weather_timer.start(minutes * 60 * 1000)

    def _weather_auto_tick(self) -> None:
        self._reschedule_weather_auto()
        if not self.worker.connected:
            self._append_log("Otomatik hava durumu atlandı (bileklik bağlı değil).\n")
            return
        self._weather_fetch(send=True, auto=True)

    # ---------- Sağlık sekmesi ----------
    def _build_health_tab(self, tab) -> None:
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(2, 2, 6, 2)
        layout.setSpacing(14)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.health_pull_btn = self._secondary_button(T('Verileri Çek'), self._pull_health, tab)
        toolbar.addWidget(self.health_pull_btn)
        self.health_refresh_btn = self._secondary_button(
            T('Yenile'), self._refresh_health_from_disk, tab)
        toolbar.addWidget(self.health_refresh_btn)
        secs_lbl = QLabel(T('En fazla (sn):'), tab)
        secs_lbl.setObjectName("Muted")
        toolbar.addWidget(secs_lbl)
        self.health_secs_edit = QSpinBox(tab)
        self.health_secs_edit.setRange(5, 600)
        self.health_secs_edit.setValue(60)
        self.health_secs_edit.setFixedWidth(64)
        toolbar.addWidget(self.health_secs_edit)
        self.health_status_lbl = self._label("", "Muted", tab)
        toolbar.addWidget(self.health_status_lbl, 1)
        self.health_progress = QProgressBar(tab)
        self.health_progress.setRange(0, 0)
        self.health_progress.setFixedWidth(130)
        self.health_progress.hide()
        toolbar.addWidget(self.health_progress)
        layout.addLayout(toolbar)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(14)

        def stat_card(title: str, accent: str):
            card, inner = self._card(tab)
            inner.setSpacing(3)
            title_row = QHBoxLayout()
            title_row.setSpacing(6)
            dot = QLabel("●", card)
            dot.setStyleSheet(f"color: {accent}; font-size: 8pt;")
            title_row.addWidget(dot)
            title_lbl = self._label(title, "Eyebrow", card)
            title_row.addWidget(title_lbl, 1)
            inner.addLayout(title_row)
            value_lbl = QLabel("—", card)
            value_lbl.setObjectName("StatNumber")
            inner.addWidget(value_lbl)
            sub_lbl = self._label("", "SmallMuted", card)
            inner.addWidget(sub_lbl)
            inner.addStretch(1)
            cards_row.addWidget(card, 1)
            return title_lbl, value_lbl, sub_lbl

        self.h_today_title, self.h_today_val, self.h_today_sub = stat_card(T('BUGÜN'), th.ACCENT)
        _, self.h_hr_val, self.h_hr_sub = stat_card(T('KALP ATIMI'), th.DANGER)
        _, self.h_cal_val, self.h_cal_sub = stat_card(T('KALORİ (7 GÜN)'), th.WARN)
        _, self.h_sleep_val, self.h_sleep_sub = stat_card(T('UYKU (SON)'), th.SLEEP)
        layout.addLayout(cards_row)

        chart_card, chart_layout = self._card(tab)
        layout.addWidget(chart_card)
        chart_header = QHBoxLayout()
        chart_header.setSpacing(8)
        self.h_metric = "Adım"
        chart_header.addWidget(self._segment(
            [(T(name), name) for name in METRICS], self.h_metric, self._set_metric, chart_card))
        chart_header.addStretch(1)
        self.h_range_lbl = QLabel("", chart_card)
        self.h_range_lbl.setObjectName("Muted")
        chart_header.addWidget(self.h_range_lbl)
        chart_header.addWidget(self._icon_button(
            th.ICON_LEFT, T('Önceki dönem'), lambda: self._move_chart(-1), chart_card))
        self.h_next_btn = self._icon_button(
            th.ICON_RIGHT, T('Sonraki dönem'), lambda: self._move_chart(1), chart_card)
        chart_header.addWidget(self.h_next_btn)
        chart_header.addWidget(self._segment(
            [(T('7 gün'), 7), (T('30 gün'), 30)], 7, self._set_chart_count, chart_card))
        chart_layout.addLayout(chart_header)
        self.health_canvas = HealthChartWidget(chart_card)
        self.health_canvas.setMinimumHeight(230)
        self.health_canvas.dayClicked.connect(self._select_day)
        chart_layout.addWidget(self.health_canvas)

        day_card, day_layout = self._card(tab)
        layout.addWidget(day_card)
        day_header = QHBoxLayout()
        day_header.setSpacing(8)
        self.h_day_lbl = QLabel("", day_card)
        self.h_day_lbl.setObjectName("CardTitle")
        day_header.addWidget(self.h_day_lbl)
        day_header.addStretch(1)
        self.h_prev_day = self._icon_button(
            th.ICON_LEFT, T('Önceki kayıtlı gün'), lambda: self._step_day(-1), day_card)
        self.h_next_day = self._icon_button(
            th.ICON_RIGHT, T('Sonraki kayıtlı gün'), lambda: self._step_day(1), day_card)
        day_header.addWidget(self.h_prev_day)
        day_header.addWidget(self.h_next_day)
        day_layout.addLayout(day_header)
        self.h_detail_lbl = self._label("", "Muted", day_card)
        day_layout.addWidget(self.h_detail_lbl)
        self.day_chart = IntradayChart(day_card)
        day_layout.addWidget(self.day_chart)

        table_card, table_layout = self._card(tab)
        layout.addWidget(table_card, 1)
        table_layout.setContentsMargins(12, 10, 12, 12)
        self.health_table = QTableWidget(0, 8, table_card)
        self.health_table.setHorizontalHeaderLabels(
            [T('Tarih'), T('Gün'), T('Adım'), T('Mesafe (km)'), T('Kalp (bpm)'), T('Kalori (kcal)'),
             T('Uyku'), T('Antrenman')])
        hheader = self.health_table.horizontalHeader()
        for col in range(8):
            hheader.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
            self.health_table.horizontalHeaderItem(col).setTextAlignment(
                (Qt.AlignmentFlag.AlignLeft if col < 2 else Qt.AlignmentFlag.AlignRight)
                | Qt.AlignmentFlag.AlignVCenter)
        self.health_table.verticalHeader().setVisible(False)
        self.health_table.setShowGrid(False)
        self.health_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.health_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.health_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.health_table.itemSelectionChanged.connect(self._health_tree_selected)
        self.health_table.setMinimumHeight(230)
        hheader.setMinimumSectionSize(100)  # dar pencerede kırpmak yerine kaydır
        table_layout.addWidget(self.health_table, 1)

    def _set_health_status(self, text: str, color: str = "") -> None:
        self.health_status_lbl.setText(text)
        self.health_status_lbl.setStyleSheet(f"color: {color or th.MUTED};")

    def _load_health_panel(self, initial: bool = False) -> None:
        try:
            days = health_stats.load_daily_stats(HEALTH_DIR)
            self._intraday = health_stats.load_intraday(HEALTH_DIR)
        except Exception as e:
            days, self._intraday = [], {}
            self._append_log(f"Sağlık verisi okunamadı: {e}\n")
        if not self._sel_day or (self._health_days and self._sel_day == self._health_days[-1].day):
            self._sel_day = days[-1].day if days else ""  # en son güne bakılıyorsa yeni güne geç
        self._health_days = days
        self._update_health_view()
        if initial:
            if days:
                latest = days[-1]
                date_txt = f"{latest.day[8:10]}.{latest.day[5:7]}.{latest.day[:4]}"
                self._set_health_status(T('{} gün kayıtlı • son gün {}', len(days), date_txt))
            else:
                self._set_health_status(T("Henüz veri yok — 'Verileri Çek'e basın."))

    def _update_health_view(self) -> None:
        self._update_home_health()
        days = self._health_days
        if not days:
            self.h_today_title.setText(T('BUGÜN'))
            for lbl in (self.h_today_val, self.h_hr_val, self.h_cal_val, self.h_sleep_val):
                lbl.setText("—")
            for lbl in (self.h_today_sub, self.h_hr_sub, self.h_cal_sub, self.h_sleep_sub):
                lbl.setText("")
            self.health_table.setRowCount(0)
            self.h_day_lbl.setText("")
            self.h_detail_lbl.setText(T('Gösterilecek sağlık verisi yok.'))
            self.day_chart.set_day([], [0] * 24)
            self._draw_health_chart()
            return

        today_date = datetime.now(cal.TZ).date()
        today_iso = today_date.isoformat()
        today = next((d for d in reversed(days) if d.day == today_iso), None)
        latest = today or days[-1]
        self.h_today_title.setText(T('BUGÜN') if today else T('SON GÜN'))
        self.h_today_val.setText(T('{} adım', tr_int(latest.steps)))
        sub = f"{tr_dec(latest.distance_km, 2)} km • {tr_dec(latest.calories, 0)} kcal"
        self.h_today_sub.setText(sub if today else f"{short_date(latest.day)} • {sub}")

        hr_day = next((d for d in reversed(days) if d.has_hr), None)
        if hr_day is not None:
            self.h_hr_val.setText(f"{tr_int(round(hr_day.hr_avg))} bpm")
            sub = T('ort • {}–{}', hr_day.hr_min, hr_day.hr_max)
            self.h_hr_sub.setText(sub if hr_day.day == today_iso else f"{short_date(hr_day.day)} • {sub}")
        else:
            self.h_hr_val.setText("—")
            self.h_hr_sub.setText(T('veri yok'))

        # Son 7 takvim günü (kayıtlı son 7 gün değil).
        last7 = [d for _, d in health_stats.day_window(days, today_date, 7) if d is not None]
        move_cal = sum(d.calories for d in last7)
        work_cal = sum(d.workout_calories for d in last7)
        self.h_cal_val.setText(f"{tr_int(round(move_cal + work_cal))} kcal" if last7 else "—")
        if not last7:
            self.h_cal_sub.setText(T('veri yok'))
        elif work_cal > 0:
            self.h_cal_sub.setText(T('hareket {} • antrenman {} kcal', tr_int(round(move_cal)), tr_int(round(work_cal))))
        else:
            self.h_cal_sub.setText(T('{} / 7 günün kaydı', len(last7)))

        sleep_day = next((d for d in reversed(days) if d.has_sleep), None)
        if sleep_day is not None:
            self.h_sleep_val.setText(format_duration(sleep_day.sleep_minutes * 60))
            parts = []
            if sleep_day.sleep_score > 0:
                parts.append(T('skor {}', tr_int(round(sleep_day.sleep_score))))
            parts.append(T('{} oturum', sleep_day.sleep_sessions))
            if sleep_day.day != today_iso:
                parts.append(short_date(sleep_day.day))
            self.h_sleep_sub.setText(" • ".join(parts))
        else:
            self.h_sleep_val.setText("—")
            self.h_sleep_sub.setText(T('veri yok'))

        self.health_table.blockSignals(True)
        self.health_table.setRowCount(0)
        for row, d in enumerate(reversed(days)):
            values = (
                f"{d.day[8:10]}.{d.day[5:7]}.{d.day[:4]}",
                T(health_stats.weekday_tr(d.day)),
                tr_int(d.steps),
                tr_dec(d.distance_km, 2),
                tr_int(round(d.hr_avg)) if d.has_hr else "—",
                tr_int(round(d.total_calories)) if d.total_calories else "—",
                T('{} sa', tr_dec(d.sleep_minutes / 60, 1)) if d.has_sleep else "—",
                str(d.workout_count) if d.has_workout else "—",
            )
            self.health_table.insertRow(row)
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, d.day)
                if col >= 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.health_table.setItem(row, col, item)
        self.health_table.blockSignals(False)
        self._select_day(self._sel_day)

    def _select_day(self, day: str) -> None:
        """Seçili günü tabloda, grafikte ve gün içi görünümde birlikte gösterir."""
        index = next((i for i, d in enumerate(self._health_days) if d.day == day), -1)
        if index < 0:
            return
        self._sel_day = day
        row = len(self._health_days) - 1 - index
        if self.health_table.currentRow() != row or not self.health_table.selectedItems():
            self.health_table.blockSignals(True)
            self.health_table.selectRow(row)
            self.health_table.blockSignals(False)
        self._update_health_detail(self._health_days[index])
        self.h_prev_day.setEnabled(index > 0)
        self.h_next_day.setEnabled(index < len(self._health_days) - 1)
        self._draw_health_chart()

    def _step_day(self, step: int) -> None:
        index = next((i for i, d in enumerate(self._health_days) if d.day == self._sel_day), -1)
        if index >= 0 and 0 <= index + step < len(self._health_days):
            self._select_day(self._health_days[index + step].day)

    def _update_health_detail(self, d: health_stats.DayStats) -> None:
        self.h_day_lbl.setText(
            f"{T(health_stats.weekday_tr(d.day))}, {d.day[8:10]}.{d.day[5:7]}.{d.day[:4]}")
        parts = [T('{} adım', tr_int(d.steps)), f"{tr_dec(d.distance_km, 2)} km",
                 f"{tr_dec(d.calories, 0)} kcal"]
        if d.has_hr:
            parts.append(T('kalp ort {} ({}–{}) bpm, {} ölçüm', tr_int(round(d.hr_avg)), d.hr_min, d.hr_max, d.hr_samples))
        if d.has_sleep:
            sleep_txt = T('uyku {}', format_duration(d.sleep_minutes * 60))
            if d.sleep_score > 0:
                sleep_txt += T(' (skor {})', tr_int(round(d.sleep_score)))
            parts.append(sleep_txt)
        if d.has_workout:
            parts.append(T('antrenman {} ({} dk, {} kcal)', d.workout_count, tr_int(round(d.workout_minutes)), tr_dec(d.workout_calories, 0)))
        parts.append(T('{} dk aktif', d.active_minutes))
        self.h_detail_lbl.setText("  •  ".join(parts))
        detail = self._intraday.get(d.day, {"heart": [], "hours": [0] * 24})
        self.day_chart.set_day(detail["heart"], detail["hours"])

    def _health_tree_selected(self) -> None:
        item = self.health_table.item(self.health_table.currentRow(), 0)
        if item is not None:
            self._select_day(item.data(Qt.ItemDataRole.UserRole))

    def _set_metric(self, name: str) -> None:
        self.h_metric = name
        self._draw_health_chart()
        self.health_canvas.grow.start()

    def _set_chart_count(self, count: int) -> None:
        self._chart_count = count
        self._draw_health_chart()
        self.health_canvas.grow.start()

    def _move_chart(self, step: int) -> None:
        today = datetime.now(cal.TZ).date()
        self._chart_end = min(today, self._chart_end + timedelta(days=step * self._chart_count))
        self._draw_health_chart()
        self.health_canvas.grow.start()

    def _draw_health_chart(self) -> None:
        window = health_stats.day_window(self._health_days, self._chart_end, self._chart_count)
        self.health_canvas.set_days(window, self.h_metric, self.cfg["adim_hedefi"], self._sel_day)
        self.h_range_lbl.setText(f"{window[0][0]:%d.%m} – {window[-1][0]:%d.%m.%Y}")
        self.h_next_btn.setEnabled(self._chart_end < datetime.now(cal.TZ).date())

    def _pull_health(self) -> None:
        if self._busy():
            return
        self._health_running = True
        self.health_pull_btn.setEnabled(False)
        self.health_refresh_btn.setEnabled(False)
        self.health_progress.show()
        self._set_health_status(T('Bileklikten veri alınıyor...'), th.WARN)
        self._append_log("\n— Sağlık verisi çekiliyor —\n")
        threading.Thread(target=self._health_pull_worker,
                         args=(self.health_secs_edit.value(),), daemon=True).start()

    def _await_worker(self, coro, timeout: float):
        """BLE döngüsündeki işi iş parçacığından bekler; süre dolarsa işi iptal eder."""
        fut = asyncio.run_coroutine_threadsafe(coro, self.worker.loop)
        try:
            return fut.result(timeout=timeout)
        except TimeoutError:
            fut.cancel()
            raise

    def _pull_and_parse(self, seconds: int, progress) -> str:
        """Sağlık verisini çekip CSV'lere işler; özet metnini döndürür (iş parçacığında)."""
        count = self._await_worker(self.worker.pull_health(seconds, progress), seconds + 120)
        self._log_threadsafe(f"{count} sağlık mesajı alındı.\n")
        code, last = self._run_logged_command([sys.executable, "-u", "fit3_parse.py"])
        if code != 0:
            raise RuntimeError(last or f"fit3_parse.py hata kodu {code}")
        message = last or T('Tamamlandı')
        return message if count else T('Yeni mesaj yok • {}', message)

    def _run_logged_command(self, cmd: list[str]) -> tuple[int, str]:
        self._log_threadsafe(f"\n$ {' '.join(cmd)}\n")
        kwargs = {
            "cwd": str(BASE_DIR),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        if CREATE_NO_WINDOW:
            kwargs["creationflags"] = CREATE_NO_WINDOW
        proc = subprocess.Popen(cmd, **kwargs)
        last = ""
        assert proc.stdout is not None
        for line in proc.stdout:
            self._log_threadsafe(line)
            if line.strip():
                last = line.strip()
        proc.wait()
        return proc.returncode, last

    def _health_pull_worker(self, seconds: int) -> None:
        def progress(count: int) -> None:
            self._after_ui(self._set_health_status, T('{} mesaj alındı...', count), th.WARN)

        try:
            self._after_ui(self._health_pull_done, True, self._pull_and_parse(seconds, progress))
        except Exception as e:
            self._after_ui(self._health_pull_done, False, f"{type(e).__name__}: {e}")

    # ---------- Tek tuşla eşitleme ----------
    def _show_notice(self, text: str, done: int = -1, total: int = 0, seconds: int = 0) -> None:
        self.notice_lbl.setText(text)
        self.notice_bar.setVisible(done >= 0)
        if done >= 0:
            self.notice_bar.setRange(0, total)
            self.notice_bar.setValue(done)
        self.notice.show()
        self._notice_timer.stop()
        if seconds:
            self._notice_timer.start(seconds * 1000)

    def _last_sync(self) -> datetime | None:
        times = [health_stats.last_pull_time(HEALTH_DIR)]
        try:
            times.append(datetime.fromisoformat(self.cfg["son_esitleme"]))
        except ValueError:
            pass
        return max((t for t in times if t is not None), default=None)

    def _show_stale_notice(self) -> None:
        """Özet sayfasında, veriler eskiyse son eşitleme zamanını hatırlatır."""
        last = self._last_sync()
        days = (datetime.now() - last).days if last else 0
        if self.stack.currentIndex() == 0 and days >= 1:
            self._show_notice(T("Son eşitleme: {}. Güncel veriler için 'Eşitle'ye basın.", f"{last:%d.%m %H:%M}"))
        else:
            self.notice.hide()

    def _confirm_sync(self, steps: list[str]) -> bool:
        lines = []
        if "saat" in steps:
            lines.append("•  " + T('Saat ve menü dili: {}, {}', T(self.cfg["bant_dili"]), self.cfg["saat_dilimi"]))
        if "takvim" in steps:
            lines.append("•  " + T('Takvim: {} etkinlik bileklikteki listenin yerine geçer', len(self.calendar_events)))
        if "hava" in steps:
            lines.append("•  " + T('Hava durumu: {}', self.cfg["sehir"]))
        if "saglik" in steps:
            lines.append("•  " + T('Sağlık verisi bileklikten alınır'))
        answer = QMessageBox.question(
            self, T('Tek tuşla eşitleme'),
            T('Eşitle düğmesi şunları yapar:') + "\n\n" + "\n".join(lines) + "\n\n"
            + T('Bu soru bir kez sorulur; kapsamı Ayarlar sayfasından değiştirebilirsiniz. Başlansın mı?'))
        return answer == QMessageBox.StandardButton.Yes

    def _start_sync(self, auto: bool = False) -> None:
        if self._closing or self._busy():
            return
        if not self.worker.address:
            if not auto:
                self._open_device_dialog()
            return
        self.calendar_events = self.store.events(datetime.now(cal.TZ))
        steps = [key for key in SYNC_STEPS if self.cfg["esitle_" + key]]
        if "takvim" in steps and not self.calendar_events:
            steps.remove("takvim")  # boş liste bilekliğin takvimini silerdi
            self._append_log("Eşitleme: takvim listesi boş, takvim adımı atlandı.\n")
        if not steps:
            if not auto:
                self._show_notice(T('Eşitlenecek bir şey seçili değil. Ayarlar sayfasından seçin.'), seconds=8)
            return
        if not self.cfg["esitleme_onayi"]:
            if auto or not self._confirm_sync(steps):
                return
            self.cfg.set("esitleme_onayi", True)
        self._sync_running = True
        for btn in (self.sync_btn, self.health_pull_btn, self.weather_send_btn, self.weather_preview_btn):
            btn.setEnabled(False)
        self._append_log("\n— Eşitleme başladı —\n")
        self._show_notice(T('Bilekliğe bağlanılıyor...'), 0, len(steps))
        plan = {"steps": steps, "events": list(self.calendar_events), "city": self.cfg["sehir"],
                "tz": self.cfg["saat_dilimi"], "seconds": self.health_secs_edit.value(), "auto": auto}
        threading.Thread(target=self._sync_worker, args=(plan,), daemon=True).start()

    def _sync_worker(self, plan: dict) -> None:
        """Adımları sırayla yürütür; bir adımın hatası ötekileri durdurmaz."""
        errors: list[tuple[str, str]] = []
        names = sync_names()
        try:
            self._await_worker(self.worker.ensure_connected(), 130)
        except Exception as e:
            errors.append(("", f"{type(e).__name__}: {e}"))
            self._after_ui(self._sync_finished, plan, errors)
            return
        for number, key in enumerate(plan["steps"]):
            self._after_ui(self._show_notice, T('Eşitleniyor: {}', names[key]), number, len(plan["steps"]))
            try:
                self._sync_step(key, plan)
                if not self.worker.connected:
                    raise ConnectionError(T('bağlantı koptu'))
            except Exception as e:
                errors.append((key, f"{type(e).__name__}: {e}"))
        self._after_ui(self._sync_finished, plan, errors)

    def _sync_step(self, key: str, plan: dict) -> None:
        worker = self.worker
        if key == "saat":
            self._await_worker(worker.send_sap(sap.OOBE, *self._time_payload()), 60)
            time.sleep(2.0)  # bant dil/saat değişimini işlesin
            # Dil/saat değişimi bandın takvimini boşaltabilir. Takvim adımı yoksa son
            # gönderileni geri yükle ve bitmesini bekle (sağlık aktarımıyla çakışmasın).
            if "takvim" not in plan["steps"] and worker.cal_events:
                self._await_worker(worker.sync_calendar(), 60)
        elif key == "takvim":
            events = plan["events"]
            worker.cal_by_id = {e.id: e for e in events}
            worker.cal_events = events
            self._after_ui(self.store.mark_sent, events)
            if not self._await_worker(worker.sync_calendar(), 60):
                raise TimeoutError(T('bileklik takvim isteğine yanıt vermedi'))
        elif key == "hava":
            data = weather.fetch_weather(plan["city"])
            now_ts = int(time.time())
            summary = weather.summarize_weather(plan["city"], data, plan["tz"], now_ts)
            self._after_ui(self._apply_weather_summary, summary)
            message = weather.build_weather_message(
                plan["city"], data=data, tz_name=plan["tz"], now_ts=now_ts)
            self._await_worker(worker.send_sap(
                weather.CH_WEATHER, message, f"Hava durumu ({plan['city']})"), 90)
        elif key == "saglik":
            self._pull_and_parse(plan["seconds"], lambda count: self._after_ui(
                self._set_health_status, T('{} mesaj alındı...', count), th.WARN))

    def _sync_finished(self, plan: dict, errors: list[tuple[str, str]]) -> None:
        self._sync_running = False
        for btn in (self.sync_btn, self.health_pull_btn, self.weather_send_btn, self.weather_preview_btn):
            btn.setEnabled(True)
        names = sync_names()
        for key, error in errors:
            self._append_log(f"Eşitleme hatası ({names.get(key, 'bağlantı')}): {error}\n")
        self._load_health_panel(initial=True)
        total = len(plan["steps"])
        if errors and not errors[0][0]:
            text = T('Bilekliğe bağlanılamadı. Açık ve yakında olduğundan emin olun.')
        elif errors:
            text = T('Eşitleme eksik kaldı: {}. Ayrıntılar Günlük sayfasında.',
                     ", ".join(names[key] for key, _ in errors))
        else:
            self.cfg.set("son_esitleme", datetime.now().isoformat(timespec="seconds"))
            text = T('Eşitleme tamamlandı.')
            today = self._today.isoformat()
            steps = next((d.steps for d in self._health_days if d.day == today), 0)
            if steps:
                text += " " + T('Bugün {} adım.', tr_int(steps))
        self._append_log(f"— Eşitleme bitti: {total - len(errors) if errors and errors[0][0] or not errors else 0}/{total} adım —\n")
        self._show_notice(text, seconds=15 if errors else 7)
        self._notify(text, bool(errors))

    def _reschedule_sync(self) -> None:
        self._sync_timer.stop()
        if self.cfg["oto_esitle_dk"]:
            self._sync_timer.start(self.cfg["oto_esitle_dk"] * 60 * 1000)

    # ---------- Sistem tepsisi ----------
    def _build_tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("Galaxy Fit3")
        menu = QMenu(self)
        menu.addAction(T('Göster'), self._show_from_tray)
        menu.addAction(T('Eşitle'), lambda: self._start_sync())
        menu.addSeparator()
        menu.addAction(T('Çık'), self._quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self._show_from_tray()
                                    if reason != QSystemTrayIcon.ActivationReason.Context else None)
        self.tray.messageClicked.connect(self._show_from_tray)
        self.tray.show()

    def _show_from_tray(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def _notify(self, text: str, warning: bool = False) -> None:
        """Pencere önde değilken Windows bildirimi gösterir."""
        if self.tray is None or not self.cfg["bildirim"] or self.isActiveWindow():
            return
        icon = QSystemTrayIcon.MessageIcon
        self.tray.showMessage("Galaxy Fit3", text, icon.Warning if warning else icon.Information, 8000)

    def _quit(self) -> None:
        self._force_quit = True
        self.close()

    # ---------- Ayarlar sekmesi ----------
    def _build_settings_tab(self, tab) -> None:
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(2, 2, 6, 2)
        layout.setSpacing(14)

        def section(title: str):
            card, inner = self._card(tab)
            inner.addWidget(self._label(title, "SectionTitle", card))
            layout.addWidget(card)

            def row(name: str, hint: str, widget: QWidget) -> None:
                line = QHBoxLayout()
                line.setSpacing(16)
                texts = QVBoxLayout()
                texts.setSpacing(1)
                texts.addWidget(self._label(name, "", card))
                if hint:
                    texts.addWidget(self._label(hint, "Muted", card))
                line.addLayout(texts, 1)
                line.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
                widget.setAccessibleName(name)
                if inner.count() > 1:
                    divider = QFrame(card)
                    divider.setObjectName("Divider")
                    inner.addWidget(divider)
                inner.addLayout(line)
            return card, row

        def check(key: str, parent, after=None) -> QCheckBox:
            box = QCheckBox(parent)
            box.setChecked(self.cfg[key])
            box.toggled.connect(lambda on: (self.cfg.set(key, on), after and after()))
            return box

        def later(key: str):
            # Pencere yeniden kurulurken sinyali gönderen düğme silinmesin.
            return lambda value: QTimer.singleShot(0, lambda: self._rebuild(key, value))

        card, row = section(T('Görünüm'))
        row(T('Tema'), "", self._segment(
            [(T('Koyu'), "koyu"), (T('Aydınlık'), "acik")], self.cfg["tema"], later("tema"), card))
        swatches = QWidget(card)
        swatches.setObjectName("Clear")
        swatch_row = QHBoxLayout(swatches)
        swatch_row.setContentsMargins(0, 0, 0, 0)
        swatch_row.setSpacing(8)
        labels = {"lime": T('Limon'), "mavi": T('Mavi'), "mor": T('Mor'),
                  "turkuaz": T('Turkuaz'), "mercan": T('Mercan')}
        for name, tones in th.ACCENTS.items():
            btn = QPushButton(swatches)
            btn.setToolTip(labels[name])
            btn.setAccessibleName(labels[name])
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            ring = th.TEXT if name == self.cfg["vurgu"] else "transparent"
            btn.setStyleSheet(f"background: {tones[0 if th.dark else 1]}; border: 2px solid {ring}; "
                              "border-radius: 15px; padding: 0px; min-width: 26px; max-width: 26px; "
                              "min-height: 26px; max-height: 26px;")
            pick = later("vurgu")
            btn.clicked.connect(lambda _checked=False, n=name, p=pick: p(n))
            swatch_row.addWidget(btn)
        row(T('Vurgu rengi'), "", swatches)
        row(T('Saydamlık'), T('Pencerenin arkası bulanık görünür. Windows 11 gerekir; saydamlık efektleri kapalıysa zemin düz olur.'),
            self._segment([(T('Kapalı'), "kapali"), (T('Hafif'), "hafif"), (T('Belirgin'), "belirgin")],
                          self.cfg["saydamlik"], later("saydamlik"), card))
        language = QComboBox(card)
        for code, name in i18n.LANGS.items():
            language.addItem(name, code)
        language.setCurrentIndex(language.findData(i18n.lang))
        change_language = later("dil")
        language.activated.connect(lambda _i: change_language(language.currentData()))
        row(T('Arayüz dili'), "", language)

        card, row = section(T('Eşitleme'))
        goal = QSpinBox(card)
        goal.setRange(500, 50000)
        goal.setSingleStep(500)
        goal.setFixedWidth(96)
        goal.setValue(self.cfg["adim_hedefi"])
        goal.editingFinished.connect(
            lambda: (self.cfg.set("adim_hedefi", goal.value()), self._update_health_view()))
        row(T('Günlük adım hedefi'), "", goal)
        parts = QWidget(card)
        parts.setObjectName("Clear")
        part_row = QHBoxLayout(parts)
        part_row.setContentsMargins(0, 0, 0, 0)
        part_row.setSpacing(16)
        for key, name in sync_names().items():
            box = check("esitle_" + key, parts)
            box.setText(name)
            part_row.addWidget(box)
        row(T('Eşitle düğmesinin kapsamı'), "", parts)
        every = QComboBox(card)
        for name, minutes in SYNC_AUTO_MINUTES.items():
            every.addItem(T(name), minutes)
        every.setCurrentIndex(max(0, every.findData(self.cfg["oto_esitle_dk"])))
        every.currentIndexChanged.connect(lambda _i: (
            self.cfg.set("oto_esitle_dk", every.currentData()), self._reschedule_sync()))
        row(T('Otomatik eşitleme'), T("Uygulama açıkken çalışır. Önce 'Eşitle'yi bir kez elle çalıştırın."), every)
        row(T('Açılışta kayıtlı bilekliğe bağlan'), "", check("oto_baglan", card))

        card, row = section(T('Uygulama'))
        row(T('Kapatınca sistem tepsisinde çalış'), T('Tamamen kapatmak için tepsi simgesinden Çık seçin.'),
            check("tepsi", card))
        row(T('Windows bildirimleri'), T('Eşitleme bitince, pencere önde değilse bildirim gösterir.'),
            check("bildirim", card))
        layout.addStretch(1)

    def _health_pull_done(self, ok: bool, message: str) -> None:
        self._health_running = False
        self.health_progress.hide()
        self.health_pull_btn.setEnabled(True)
        self.health_refresh_btn.setEnabled(True)
        if self._closing:
            return
        now_txt = datetime.now().strftime("%H:%M")
        if ok:
            self._load_health_panel(initial=False)
            self._set_health_status(clip_text(T('Son çekim {} • {}', now_txt, message), 64), th.SUCCESS)
        else:
            self._set_health_status(clip_text(T('Hata: {}', message), 64), th.DANGER)
            self._append_log(f"Sağlık verisi alınamadı: {message}\n")
            QMessageBox.critical(self, T('Sağlık verisi alınamadı'), message)

    def _refresh_health_from_disk(self) -> None:
        if self._health_running:
            return
        self._load_health_panel(initial=False)
        now_txt = datetime.now().strftime("%H:%M")
        if self._health_days:
            self._set_health_status(T("CSV'lerden yenilendi — {}", now_txt), th.MUTED)
        else:
            self._set_health_status(T("Veri bulunamadı — 'Verileri Çek'e basın."), th.MUTED)

    # ---------- Günlük sekmesi ----------
    def _build_log_tab(self, tab) -> None:
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(2, 2, 6, 2)
        card, card_layout = self._card(tab)
        layout.addWidget(card, 1)
        header = QHBoxLayout()
        header.addWidget(self._label(T('İşlem günlüğü'), "CardTitle", card), 1)
        header.addWidget(self._secondary_button(T('Temizle'), self._clear_log, card))
        card_layout.addLayout(header)
        self.log = QPlainTextEdit(card)
        self.log.setReadOnly(True)
        self.log.setStyleSheet('font-family: "Consolas"; font-size: 9pt;')
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.log.setMaximumBlockCount(5000)
        card_layout.addWidget(self.log, 1)

    def _append_log(self, text: str) -> None:
        if not hasattr(self, "log") or self._closing:
            return
        cursor = self.log.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertText(text)
        self.log.setTextCursor(cursor)
        self.log.ensureCursorVisible()

    def _clear_log(self) -> None:
        if hasattr(self, "log"):
            self.log.clear()

    def _shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        for timer in (self._weather_timer, self._clock_timer, self._sync_timer, self._notice_timer):
            timer.stop()
        if self.tray is not None:
            self.tray.hide()
        self._close_device_dialog()
        try:
            self.worker.shutdown()
        except Exception:
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        if hasattr(self, "weather_row"):
            self.weather_row.setDirection(
                QBoxLayout.Direction.TopToBottom if self.width() < 980
                else QBoxLayout.Direction.LeftToRight)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self._replaced:
            super().closeEvent(event)
            return
        if self.cfg["tepsi"] and self.tray is not None and not self._force_quit:
            event.ignore()
            self.hide()
            return
        self._shutdown()
        super().closeEvent(event)
        QApplication.quit()


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)  # tepsideyken açık kalabilsin; çıkışı closeEvent yapar
    cfg = app_settings.Settings(SETTINGS_FILE)
    i18n.set_lang(cfg["dil"])
    QLocale.setDefault(QLocale(i18n.lang))
    window = Fit3App(cfg=cfg)
    window.show()
    app.fit3_window = window
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
