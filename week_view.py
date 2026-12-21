"""Haftalık takvim: saat ızgarasında etkinlik blokları."""
from datetime import date, datetime, time, timedelta

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolTip, QWidget

import fit3_calendar as cal
import theme as th
from charts import weekday_short
from i18n import T

HEAD, GUTTER, HOUR = 46, 46, 42


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def place_columns(items: list[tuple[float, float]]) -> list[tuple[int, int]]:
    """Çakışan aralıkları yan yana dizer: her öğe için (sütun, sütun sayısı).

    `items` başlangıca göre sıralı olmalıdır.
    """
    result: list[tuple[int, int]] = [(0, 1)] * len(items)
    group: list[int] = []
    ends: list[float] = []

    def close() -> None:
        for i in group:
            result[i] = (result[i][0], len(ends))

    for i, (start, end) in enumerate(items):
        if ends and start >= max(ends):
            close()
            group, ends = [], []
        column = next((c for c, e in enumerate(ends) if e <= start), len(ends))
        if column == len(ends):
            ends.append(end)
        else:
            ends[column] = end
        result[i] = (column, 1)
        group.append(i)
    close()
    return result


class WeekView(QWidget):
    eventClicked = Signal(object)   # cal.Event
    slotClicked = Signal(object)    # datetime

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.monday = monday_of(datetime.now(cal.TZ).date())
        self.events: list[cal.Event] = []
        self.color_of: dict[int, int] = {}
        self.first_hour, self.last_hour = 8, 18
        self.all_day_rows = 0
        self._boxes: list[tuple[QRectF, cal.Event]] = []
        self.setMouseTracking(True)
        self._fit()

    def set_week(self, monday: date, events: list[cal.Event], color_of: dict[int, int]) -> None:
        self.monday, self.events, self.color_of = monday, events, color_of
        self._fit()
        self.update()

    def _pieces(self, index: int) -> tuple[list, list]:
        """O güne düşen (saatli parçalar, tüm gün etkinlikleri)."""
        day = self.monday + timedelta(days=index)
        begin = datetime.combine(day, time(), tzinfo=cal.TZ)
        finish = datetime.combine(day + timedelta(days=1), time(), tzinfo=cal.TZ)
        timed, whole = [], []
        for ev in self.events:
            if ev.start >= finish or ev.end <= begin:
                continue
            if ev.start <= begin and ev.end >= finish:
                whole.append(ev)
                continue
            start = 0.0 if ev.start < begin else ev.start.hour + ev.start.minute / 60
            end = 24.0 if ev.end >= finish else ev.end.hour + ev.end.minute / 60
            timed.append((start, max(end, start + 0.4), ev))
        timed.sort(key=lambda item: item[:2])
        return timed, whole

    def _fit(self) -> None:
        first, last, rows = 8, 18, 0
        for i in range(7):
            timed, whole = self._pieces(i)
            rows = max(rows, len(whole))
            for start, end, _ in timed:
                first, last = min(first, int(start)), max(last, int(-(-end // 1)))
        self.first_hour, self.last_hour = first, min(24, last)
        self.all_day_rows = min(rows, 3)
        self.setFixedHeight(int(self._top() + (self.last_hour - self.first_hour) * HOUR + 10))

    def _top(self) -> float:
        return HEAD + self.all_day_rows * 22 + 6

    def _column(self) -> float:
        return max(1.0, (self.width() - GUTTER) / 7)

    def _hit(self, pos):
        return next((ev for box, ev in reversed(self._boxes) if box.contains(pos)), None)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        ev = self._hit(event.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if ev else Qt.CursorShape.ArrowCursor)
        if ev is None:
            QToolTip.hideText()
            return
        lines = [ev.title, f"{ev.start:%d.%m %H:%M} – {ev.end:%d.%m %H:%M}", ev.location]
        QToolTip.showText(event.globalPosition().toPoint(), "\n".join(x for x in lines if x), self)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt)
        if event.button() == Qt.MouseButton.LeftButton and (ev := self._hit(event.position())):
            self.eventClicked.emit(ev)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt)
        pos = event.position()
        if self._hit(pos) or pos.x() < GUTTER or pos.y() < self._top():
            return
        day = self.monday + timedelta(days=min(6, int((pos.x() - GUTTER) / self._column())))
        half_hours = int((self.first_hour + (pos.y() - self._top()) / HOUR) * 2)
        half_hours = min(47, half_hours)
        self.slotClicked.emit(datetime.combine(
            day, time(half_hours // 2, 30 * (half_hours % 2)), tzinfo=cal.TZ))

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        now = datetime.now(cal.TZ)
        top, col = self._top(), self._column()
        small, bold = QFont(th.FONT_FAMILY, 8), QFont(th.FONT_FAMILY, 8, QFont.Weight.DemiBold)
        self._boxes = []
        painter.setFont(small)
        for hour in range(self.first_hour, self.last_hour + 1):
            y = top + (hour - self.first_hour) * HOUR
            painter.setPen(QPen(QColor(*th.GRID), 1))
            painter.drawLine(QPointF(GUTTER, y), QPointF(self.width(), y))
            painter.setPen(QColor(th.MUTED))
            painter.drawText(QRectF(0, y - 8, GUTTER - 8, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{hour:02d}:00")
        for i in range(7):
            day = self.monday + timedelta(days=i)
            x = GUTTER + col * i
            today = day == now.date()
            if today:
                shade = QPainterPath()
                shade.addRoundedRect(QRectF(x + 1, 0, col - 2, self.height()), 12, 12)
                painter.fillPath(shade, th.qcolor(th.ACCENT, 0.08))
            painter.setPen(QColor(th.ACCENT if today else th.MUTED))
            painter.setFont(small)
            painter.drawText(QRectF(x, 5, col, 15), Qt.AlignmentFlag.AlignCenter, weekday_short(day))
            painter.setPen(QColor(th.ACCENT if today else th.TEXT))
            painter.setFont(QFont(th.FONT_FAMILY, 11, QFont.Weight.DemiBold))
            painter.drawText(QRectF(x, 20, col, 20), Qt.AlignmentFlag.AlignCenter, str(day.day))
            timed, whole = self._pieces(i)
            for row, ev in enumerate(whole[:self.all_day_rows]):
                self._block(painter, QRectF(x + 2, HEAD + row * 22, col - 4, 20), ev, small, bold)
            columns = place_columns([(s, e) for s, e, _ in timed])
            for (start, end, ev), (index, total) in zip(timed, columns):
                width = (col - 4) / total
                self._block(painter, QRectF(
                    x + 2 + width * index, top + (start - self.first_hour) * HOUR + 1,
                    width - 2, (end - start) * HOUR - 2), ev, small, bold)
            if today and self.first_hour <= now.hour < self.last_hour:
                y = top + (now.hour + now.minute / 60 - self.first_hour) * HOUR
                painter.setPen(QPen(QColor(th.DANGER), 2))
                painter.drawLine(QPointF(x + 2, y), QPointF(x + col - 2, y))
        if not self.events:
            painter.setPen(QColor(th.MUTED))
            painter.setFont(QFont(th.FONT_FAMILY, 10))
            painter.drawText(QRectF(GUTTER, top, self.width() - GUTTER, self.height() - top),
                             Qt.AlignmentFlag.AlignCenter,
                             T("Bu hafta etkinlik yok. Eklemek için bir saate çift tıklayın."))

    def _block(self, painter: QPainter, box: QRectF, ev: cal.Event, small: QFont, bold: QFont) -> None:
        colors = th.CALENDAR_COLORS
        color = colors[self.color_of.get(ev.id, 0) % len(colors)]
        path = QPainterPath()
        path.addRoundedRect(box, 6, 6)
        painter.save()
        painter.fillPath(path, th.qcolor(color, 0.30 if th.dark else 0.22))
        painter.setClipPath(path)
        painter.fillRect(QRectF(box.left(), box.top(), 3, box.height()), QColor(color))
        inner = box.adjusted(8, 2, -3, -2)
        painter.setPen(QColor(th.TEXT))
        painter.setFont(bold)
        line = painter.fontMetrics().lineSpacing()
        lines = int((inner.height() + 2) // line)
        flags = Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        if lines <= 1:
            title = painter.fontMetrics().elidedText(ev.title, Qt.TextElideMode.ElideRight, int(inner.width()))
            painter.drawText(inner, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
        else:
            rows = lines - 1  # son satır saat ve yer için
            box_title = QRectF(inner.left(), inner.top(), inner.width(), rows * line)
            if rows == 1:
                title = painter.fontMetrics().elidedText(ev.title, Qt.TextElideMode.ElideRight, int(inner.width()))
                painter.drawText(box_title, flags, title)
            else:
                painter.save()
                painter.setClipRect(box_title, Qt.ClipOperation.IntersectClip)
                painter.drawText(box_title, int(flags) | int(Qt.TextFlag.TextWordWrap), ev.title)
                painter.restore()
            painter.setFont(small)
            painter.setPen(QColor(th.MUTED))
            info = painter.fontMetrics().elidedText(
                f"{ev.start:%H:%M} {ev.location}".strip(), Qt.TextElideMode.ElideRight, int(inner.width()))
            painter.drawText(QRectF(inner.left(), inner.bottom() - line, inner.width(), line), flags, info)
        painter.restore()
        self._boxes.append((box, ev))
