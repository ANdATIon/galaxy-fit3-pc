"""QPainter ile çizilen grafikler: adım halkası, günlük çubuklar, gün içi görünüm."""
import math
from datetime import date

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolTip, QWidget

import i18n
import theme as th
from i18n import T


def tr_int(value) -> str:
    text = f"{int(round(float(value))):,}"
    return text if i18n.lang == "en" else text.replace(",", ".")


def tr_dec(value, digits: int = 1) -> str:
    text = f"{float(value):.{digits}f}"
    return text if i18n.lang == "en" else text.replace(".", ",")


def tr_percent(value) -> str:
    return f"%{value}" if i18n.lang == "tr" else f"{value}%"


def weekday_short(day: date) -> str:
    return (T("Pzt"), T("Sal"), T("Çar"), T("Per"), T("Cum"), T("Cmt"), T("Paz"))[day.weekday()]


def nice_axis_max(value: float, ticks: int = 4) -> float:
    if value <= 0:
        return float(ticks)
    raw = value / ticks
    mag = 10 ** math.floor(math.log10(raw))
    step = next((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), mag)
    return step * ticks


def make_grow_animation(widget: QWidget) -> QVariantAnimation:
    """widget.progress değerini 0'dan 1'e götürür."""
    anim = QVariantAnimation(widget)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setDuration(650)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def step(value) -> None:
        widget.progress = float(value)
        widget.update()

    anim.valueChanged.connect(step)
    return anim


def bar_path(x: float, y: float, w: float, h: float, radius: float = 4) -> QPainterPath:
    """Üstü yuvarlak, tabanı düz çubuk."""
    r = min(radius, w / 2, h)
    path = QPainterPath(QPointF(x, y + h))
    path.lineTo(x, y + r)
    path.quadTo(x, y, x + r, y)
    path.lineTo(x + w - r, y)
    path.quadTo(x + w, y, x + w, y + r)
    path.lineTo(x + w, y + h)
    path.closeSubpath()
    return path


# metrik: (renk adı, değer, biçim, var mı)
METRICS = {
    "Adım": ("ACCENT", lambda d: float(d.steps), tr_int, lambda d: d.steps > 0),
    "Kalp Atımı": ("DANGER", lambda d: d.hr_avg, tr_int, lambda d: d.has_hr),
    "Kalori": ("WARN", lambda d: d.total_calories, tr_int, lambda d: d.total_calories > 0),
    "Uyku": ("SLEEP", lambda d: d.sleep_minutes / 60.0, tr_dec, lambda d: d.has_sleep),
}
UNITS = {"Adım": "{} adım", "Kalp Atımı": "{} bpm", "Kalori": "{} kcal", "Uyku": "{} sa"}


class HealthChartWidget(QWidget):
    """Ardışık takvim günlerinin çubuk grafiği; kaydı olmayan gün boş kalır."""
    dayClicked = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.window_days: list = []  # [(date, DayStats | None)]
        self.metric_name = "Adım"
        self.goal = 0
        self.selected = ""
        self.hover = -1
        self.progress = 1.0
        self.grow = make_grow_animation(self)
        self.setMinimumHeight(190)
        self.setMouseTracking(True)

    def set_days(self, window_days: list, metric: str = "Adım", goal: int = 0,
                 selected: str = "") -> None:
        self.window_days, self.metric_name = window_days, metric
        self.goal, self.selected, self.hover = goal, selected, -1
        self.update()

    def _plot(self) -> QRectF:
        return QRectF(52, 24, max(1, self.width() - 62), max(1, self.height() - 66))

    def _index_at(self, pos) -> int:
        plot = self._plot()
        if not self.window_days or not plot.left() <= pos.x() < plot.right():
            return -1
        return int((pos.x() - plot.left()) / (plot.width() / len(self.window_days)))

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        index = self._index_at(event.position())
        if index != self.hover:
            self.hover = index
            self.update()
        if index < 0:
            QToolTip.hideText()
            return
        day, stats = self.window_days[index]
        _, value_of, fmt, has = METRICS[self.metric_name]
        text = (T(UNITS[self.metric_name], fmt(value_of(stats)))
                if stats is not None and has(stats) else T("kayıt yok"))
        self.setCursor(Qt.CursorShape.PointingHandCursor if stats is not None
                       else Qt.CursorShape.ArrowCursor)
        QToolTip.showText(event.globalPosition().toPoint(),
                          f"{weekday_short(day)} {day:%d.%m}  •  {text}", self)

    def leaveEvent(self, _event) -> None:  # noqa: N802 (Qt)
        self.hover = -1
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt)
        index = self._index_at(event.position())
        if index >= 0 and self.window_days[index][1] is not None:
            self.dayClicked.emit(self.window_days[index][0].isoformat())

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color_name, value_of, fmt, has = METRICS[self.metric_name]
        color = getattr(th, color_name)
        painter.setFont(QFont(th.FONT_FAMILY, 8))
        values = [value_of(s) if s is not None and has(s) else None for _, s in self.window_days]
        known = [v for v in values if v is not None]
        if not known:
            painter.setPen(QColor(th.MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, T("Bu dönem için veri yok"))
            return
        plot = self._plot()
        goal = self.goal if self.metric_name == "Adım" else 0
        ticks = 4 if plot.height() > 130 else 2
        top = nice_axis_max(max(known + [goal]), ticks)
        for i in range(ticks + 1):
            y = plot.bottom() - plot.height() * i / ticks
            painter.setPen(QPen(QColor(*th.GRID), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            tick = top * i / ticks
            painter.setPen(QColor(th.MUTED))
            painter.drawText(QRectF(0, y - 8, plot.left() - 8, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             tr_int(tick) if tick == int(tick) else tr_dec(tick))
        count = len(self.window_days)
        slot = plot.width() / count
        bar_w = min(24.0, max(3.0, slot - 4 if count > 14 else slot * 0.5))
        label_step = 1 if count <= 10 else 5
        for i, ((day, _stats), value) in enumerate(zip(self.window_days, values)):
            cx = plot.left() + slot * (i + 0.5)
            chosen = day.isoformat() == self.selected
            if value is not None:
                h = max(2.0, plot.height() * value / top * self.progress)
                y = plot.bottom() - h
                strong = chosen or i == self.hover or not self.selected
                painter.fillPath(bar_path(cx - bar_w / 2, y, bar_w, h),
                                 th.qcolor(color, 1.0 if strong else 0.45))
                if count <= 10:
                    painter.setPen(QColor(th.TEXT))
                    painter.setFont(QFont(th.FONT_FAMILY, 8, QFont.Weight.DemiBold))
                    painter.drawText(QRectF(cx - slot / 2, y - 18, slot, 16),
                                     Qt.AlignmentFlag.AlignCenter, fmt(value))
                    painter.setFont(QFont(th.FONT_FAMILY, 8))
            if (count - 1 - i) % label_step == 0:
                painter.setPen(QColor(th.TEXT if chosen else th.MUTED))
                text = f"{weekday_short(day)}\n{day:%d.%m}" if count <= 10 else f"{day:%d.%m}"
                painter.drawText(QRectF(cx - 30, plot.bottom() + 6, 60, 34),
                                 Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, text)
        if goal:
            y = plot.bottom() - plot.height() * goal / top
            pen = QPen(QColor(th.MUTED), 1.2, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.drawText(QRectF(plot.right() - 160, y - 17, 160, 15),
                             Qt.AlignmentFlag.AlignRight, T("hedef {}", tr_int(goal)))


class StepRing(QWidget):
    """Günlük adımı hedefe oranla gösteren halka."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.steps: int | None = None
        self.goal = 6000
        self.progress = 1.0
        self.grow = make_grow_animation(self)
        self.setMinimumSize(180, 180)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = min(self.width(), self.height(), 330) - 30
        x, y = (self.width() - size) / 2, (self.height() - size) / 2
        box = QRectF(x, y, size, size)
        ratio = min(1.0, (self.steps or 0) / max(1, self.goal)) * self.progress
        track = QPen(th.qcolor(th.ACCENT, 0.14), 16)
        painter.setPen(track)
        painter.drawEllipse(box)
        if ratio > 0:
            for width, alpha in ((28, 0.10), (22, 0.14), (16, 1.0)):  # yumuşak ışıma
                pen = QPen(th.qcolor(th.ACCENT, alpha), width)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawArc(box, 90 * 16, -int(360 * 16 * ratio))
        cy = y + size / 2
        painter.setPen(QColor(th.TEXT))
        painter.setFont(QFont(th.FONT_FAMILY, 28, QFont.Weight.DemiBold))
        value = "—" if self.steps is None else tr_int(self.steps * self.progress)
        painter.drawText(QRectF(x, cy - 44, size, 50), Qt.AlignmentFlag.AlignCenter, value)
        painter.setPen(QColor(th.MUTED))
        painter.setFont(QFont(th.FONT_FAMILY, 10))
        painter.drawText(QRectF(x, cy + 8, size, 22), Qt.AlignmentFlag.AlignCenter,
                         T("/ {} adım", tr_int(self.goal)))
        if self.steps is not None:
            painter.setPen(QColor(th.ACCENT))
            painter.setFont(QFont(th.FONT_FAMILY, 10, QFont.Weight.DemiBold))
            percent = round(100 * self.steps / max(1, self.goal))
            painter.drawText(QRectF(x, cy + 30, size, 22), Qt.AlignmentFlag.AlignCenter, tr_percent(percent))


class IntradayChart(QWidget):
    """Bir günün kalp atımı (çizgi) ve saatlik adımı (çubuk), ortak saat ekseninde.

    `compact` yalnız kalp çizgisini gösterir (Özet kartı).
    """
    GAP_MINUTES = 60  # bundan uzun ölçüm boşluğunda çizgi kesilir

    def __init__(self, parent=None, compact: bool = False) -> None:
        super().__init__(parent)
        self.compact = compact
        self.heart: list = []   # [(dakika, bpm, min, max)]
        self.hours: list = [0] * 24
        self.hover_minute = -1
        self.setMinimumHeight(46 if compact else 290)
        self.setMouseTracking(not compact)

    def set_day(self, heart: list, hours: list) -> None:
        self.heart, self.hours, self.hover_minute = heart, hours, -1
        self.update()

    def _x_range(self) -> tuple[float, float]:
        return (2, self.width() - 4) if self.compact else (52, self.width() - 12)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        left, right = self._x_range()
        x = event.position().x()
        if self.compact or not left <= x < right:
            self.leaveEvent(None)
            QToolTip.hideText()
            return
        minute = int((x - left) / (right - left) * 1440)
        self.hover_minute = minute
        hour = min(23, minute // 60)
        parts = [f"{hour:02d}:00–{hour + 1:02d}:00", T("{} adım", tr_int(self.hours[hour]))]
        near = min(self.heart, key=lambda p: abs(p[0] - minute), default=None)
        if near is not None and abs(near[0] - minute) <= 30:
            parts.append(f"{near[0] // 60:02d}:{near[0] % 60:02d}  {near[1]:.0f} bpm")
        QToolTip.showText(event.globalPosition().toPoint(), "  •  ".join(parts), self)
        self.update()

    def leaveEvent(self, _event) -> None:  # noqa: N802 (Qt)
        self.hover_minute = -1
        self.update()

    def _segments(self) -> list[list]:
        out: list[list] = []
        for point in self.heart:
            if out and point[0] - out[-1][-1][0] <= self.GAP_MINUTES:
                out[-1].append(point)
            else:
                out.append([point])
        return out

    def _draw_heart(self, painter: QPainter, box: QRectF, low: float, high: float) -> None:
        # Küçük görünüm yalnız ölçüm yapılan aralığı kaplar.
        first = self.heart[0][0] if self.compact else 0
        span = max(1, self.heart[-1][0] - first) if self.compact else 1440

        def at(point) -> QPointF:
            return QPointF(box.left() + box.width() * (point[0] - first) / span,
                           box.bottom() - box.height() * (point[1] - low) / (high - low))

        for segment in self._segments():
            points = [at(p) for p in segment]
            if len(points) == 1:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(th.DANGER))
                painter.drawEllipse(points[0], 2.2, 2.2)
                continue
            line = QPainterPath(points[0])
            for p in points[1:]:
                line.lineTo(p)
            area = QPainterPath(line)
            area.lineTo(points[-1].x(), box.bottom())
            area.lineTo(points[0].x(), box.bottom())
            area.closeSubpath()
            fade = QLinearGradient(0, box.top(), 0, box.bottom())
            fade.setColorAt(0, th.qcolor(th.DANGER, 0.28))
            fade.setColorAt(1, th.qcolor(th.DANGER, 0.0))
            painter.fillPath(area, fade)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pen = QPen(QColor(th.DANGER), 1.6 if self.compact else 2)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(line)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(QFont(th.FONT_FAMILY, 8))
        left, right = self._x_range()
        bpm = [p[1] for p in self.heart]
        low = math.floor((min(bpm) - 5) / 20) * 20 if bpm else 40
        high = max(low + 40, math.ceil((max(bpm) + 5) / 20) * 20) if bpm else 120
        if self.compact:
            if bpm:
                self._draw_heart(painter, QRectF(left, 4, right - left, self.height() - 8), low, high)
            return
        if not bpm and not any(self.hours):
            painter.setPen(QColor(th.MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, T("Bu gün için ayrıntılı kayıt yok"))
            return
        usable = self.height() - 24 - 22 - 34
        heart_box = QRectF(left, 22, right - left, usable * 0.58)
        step_box = QRectF(left, heart_box.bottom() + 34, right - left, usable * 0.42)
        grid = QPen(QColor(*th.GRID), 1)

        def axis(box: QRectF, title: str, color: str, ticks: list) -> None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(box.left() + 4, box.top() - 11), 3.5, 3.5)
            painter.setPen(QColor(th.MUTED))
            painter.drawText(QRectF(box.left() + 13, box.top() - 20, 300, 18),
                             Qt.AlignmentFlag.AlignVCenter, title)
            for ratio, text in ticks:
                y = box.bottom() - box.height() * ratio
                painter.setPen(grid)
                painter.drawLine(QPointF(left, y), QPointF(right, y))
                painter.setPen(QColor(th.MUTED))
                painter.drawText(QRectF(0, y - 8, left - 8, 16),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)

        axis(heart_box, T("Kalp Atımı") + " (bpm)", th.DANGER,
             [(0, tr_int(low)), (0.5, tr_int((low + high) / 2)), (1, tr_int(high))])
        if bpm:
            self._draw_heart(painter, heart_box, low, high)
        else:
            painter.drawText(heart_box, Qt.AlignmentFlag.AlignCenter, T("veri yok"))
        top = nice_axis_max(max(self.hours), 2)
        axis(step_box, T("Saatlik adım"), th.ACCENT,
             [(0, "0"), (0.5, tr_int(top / 2)), (1, tr_int(top))])
        slot = (right - left) / 24
        for hour, steps in enumerate(self.hours):
            if steps:
                h = max(2.0, step_box.height() * steps / top)
                painter.fillPath(bar_path(left + slot * hour + slot * 0.2, step_box.bottom() - h,
                                          min(24.0, slot * 0.6), h), QColor(th.ACCENT))
        painter.setPen(QColor(th.MUTED))
        for hour in range(0, 25, 4):
            x = left + slot * hour
            painter.drawText(QRectF(x - 24, step_box.bottom() + 5, 48, 16),
                             Qt.AlignmentFlag.AlignCenter, f"{hour:02d}")
        if self.hover_minute >= 0:
            x = left + (right - left) * self.hover_minute / 1440
            painter.setPen(QPen(QColor(th.MUTED), 1))
            painter.drawLine(QPointF(x, heart_box.top()), QPointF(x, step_box.bottom()))


class WatchPreview(QWidget):
    """Gönderilecek saatin temsili bileklik görünümü."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.time_text, self.date_text = "--:--", ""
        self.setMinimumSize(190, 300)

    def set_text(self, time_text: str, date_text: str) -> None:
        if (time_text, date_text) != (self.time_text, self.date_text):
            self.time_text, self.date_text = time_text, date_text
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = 128.0, 192.0
        x, y = (self.width() - w) / 2, (self.height() - h) / 2
        painter.setPen(Qt.PenStyle.NoPen)
        strap = QLinearGradient(0, 0, 0, self.height())
        edge, mid = th.qcolor("#3A4048", 0.0), th.qcolor("#3A4048", 0.95)
        for stop, color in ((0, edge), (0.2, mid), (0.8, mid), (1, edge)):
            strap.setColorAt(stop, color)
        painter.setBrush(strap)
        painter.drawRoundedRect(QRectF(x + 14, 0, w - 28, self.height()), 18, 18)
        case = QLinearGradient(x, y, x + w, y + h)
        case.setColorAt(0, QColor("#5A616C"))
        case.setColorAt(1, QColor("#262A31"))
        painter.setBrush(case)
        painter.drawRoundedRect(QRectF(x, y, w, h), 30, 30)
        painter.setBrush(QColor("#050608"))
        painter.drawRoundedRect(QRectF(x + 6, y + 6, w - 12, h - 12), 25, 25)
        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(QFont(th.FONT_FAMILY, 25, QFont.Weight.DemiBold))
        painter.drawText(QRectF(x, y + 56, w, 44), Qt.AlignmentFlag.AlignCenter, self.time_text)
        painter.setPen(QColor(th.ACCENTS["lime"][0] if not th.dark else th.ACCENT))
        painter.setFont(QFont(th.FONT_FAMILY, 9))
        painter.drawText(QRectF(x, y + 102, w, 20), Qt.AlignmentFlag.AlignCenter, self.date_text)
