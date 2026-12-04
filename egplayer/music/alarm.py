"""The alarm clock: music at a time, once or on chosen days, its sound rising over a few minutes. It rings while Lyrelight runs (in
the notification area too); it can also wake the PC from sleep, where Windows allows wake timers. Snoozing rings it again later.

The alarms are kept as JSON in the settings ("music/alarms"). Alarm, next_time and the rest have no Qt; AlarmClock watches the time."""
from __future__ import annotations

import ctypes
import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
PLAYS = (("everything", "Every song, shuffled"), ("liked", "Liked songs, shuffled"), ("queue", "The queue, where it was"),
         ("book", "The audiobook last listened to"), ("playlist", "A playlist"))
LATE = 30 * 60      # seconds: an alarm missed by more (the PC was off) doesn't ring any more
SNOOZE = 9          # minutes, at first


@dataclass
class Alarm:
    hour: int = 7
    minute: int = 0
    days: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])    # 0 Monday … 6 Sunday; none: once
    on: bool = True
    plays: str = "everything"
    playlist: int = 0
    fade: int = 3            # minutes the sound takes to rise; 0: at once
    volume: int = 60         # percent the player is set to; 0: as it is
    label: str = ""
    once: float = 0.0        # a once-only alarm: when it rings (set as it's switched on)

    def words(self) -> str:
        """When, in words: "7:00, weekdays\""""
        return f"{self.hour}:{self.minute:02d}, {days_words(self.days)}"


def days_words(days: list[int]) -> str:
    d = sorted(set(days))
    if not d:
        return "once"
    if d == list(range(7)):
        return "every day"
    if d == [0, 1, 2, 3, 4]:
        return "weekdays"
    if d == [5, 6]:
        return "weekends"
    return ", ".join(DAYS[i] for i in d)


def next_time(a: Alarm, now: datetime) -> datetime | None:
    """When the alarm rings next, after now; None if it's off (or a once-only alarm that has rung)"""
    if not a.on:
        return None
    if not a.days:
        if a.once:
            t = datetime.fromtimestamp(a.once)
            return t if t > now - timedelta(seconds=LATE) else None
        return _first(a, now, range(7))
    return _first(a, now, a.days)


def _first(a: Alarm, now: datetime, days) -> datetime | None:
    ok = set(int(d) % 7 for d in days)
    for k in range(8):
        day = (now + timedelta(days=k)).date()
        t = datetime(day.year, day.month, day.day, a.hour % 24, a.minute % 60)
        if t > now and t.weekday() in ok:
            return t
    return None


def arm(a: Alarm, now: datetime) -> Alarm:
    """A once-only alarm switched on (or changed): it rings at the next such time"""
    if not a.days:
        t = _first(a, now, range(7))
        a.once = t.timestamp() if t else 0.0
    return a


def load(text: str) -> list[Alarm]:
    try:
        got = json.loads(text) if text else []
    except ValueError:
        return []
    out = []
    names = Alarm.__dataclass_fields__
    for d in got if isinstance(got, list) else []:
        if not isinstance(d, dict):
            continue
        try:
            a = Alarm(**{k: v for k, v in d.items() if k in names})
            a.hour, a.minute = int(a.hour) % 24, int(a.minute) % 60
            a.days = sorted({int(x) % 7 for x in a.days or []})
            a.fade, a.volume = max(0, min(30, int(a.fade))), max(0, min(100, int(a.volume)))
            a.plays = a.plays if a.plays in dict(PLAYS) else "everything"
            out.append(a)
        except (TypeError, ValueError):
            continue
    return out[:50]


def dump(alarms: list[Alarm]) -> str:
    return json.dumps([asdict(a) for a in alarms])


def soonest(alarms: list[Alarm], now: datetime) -> tuple[int, datetime] | None:
    best = None
    for i, a in enumerate(alarms):
        t = next_time(a, now)
        if t is not None and (best is None or t < best[1]):
            best = (i, t)
    return best


def in_words(t: datetime, now: datetime) -> str:
    """"Tomorrow at 7:00", "in 25 minutes\""""
    secs = (t - now).total_seconds()
    if secs < 3600:
        m = max(1, int(secs // 60 + (1 if secs % 60 else 0)))
        return f"in {m} minute{'s' if m != 1 else ''}"
    days = (t.date() - now.date()).days
    when = "today" if days == 0 else "tomorrow" if days == 1 else DAY_NAMES[t.weekday()] if days < 7 else t.strftime("%d %B")
    return f"{when} at {t.hour}:{t.minute:02d}"


def chime_file(folder: str) -> str:
    """A soft chime, every few seconds for two minutes: what rings when there's no music to wake with (made once, kept)"""
    import array
    import math
    import os
    import wave
    path = os.path.join(folder, "alarm-chime.wav")
    if os.path.exists(path):
        return path
    rate, beat = 22050, 4.0
    one = array.array("h", [0]) * int(rate * beat)
    for k, f in enumerate((659.25, 783.99, 1046.5)):           # E5, G5, C6, a quarter of a second apart
        start = int(rate * k * .25)
        for i in range(int(rate * 1.6)):
            env = math.exp(-i / (rate * .45)) * min(1.0, i / (rate * .004))
            j = start + i
            if j < len(one):
                v = one[j] + int(7000 * env * (math.sin(2 * math.pi * f * i / rate) + .3 * math.sin(4 * math.pi * f * i / rate)))
                one[j] = max(-32767, min(32767, v))
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(one.tobytes() * int(120 / beat))
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------- waking the PC (Windows' wake timers, where they're allowed)
def filetime(epoch: float) -> int:
    """A moment as Windows' absolute UTC FILETIME (100 ns since 1601)"""
    return int((epoch + 11644473600) * 10_000_000)


class WakeTimer:
    def __init__(self):
        self.handle = None

    def set(self, epoch: float | None) -> bool:
        """The PC woken at that moment if it's asleep (None: not); says whether Windows took it"""
        self.cancel()
        if epoch is None:
            return False
        try:
            k = ctypes.windll.kernel32
            k.CreateWaitableTimerW.restype = ctypes.c_void_p
            k.SetWaitableTimer.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_longlong), ctypes.c_long, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_int)
            h = k.CreateWaitableTimerW(None, True, None)
            if not h:
                return False
            due = ctypes.c_longlong(filetime(epoch))
            if not k.SetWaitableTimer(ctypes.c_void_p(h), ctypes.byref(due), 0, None, None, 1):
                k.CloseHandle(ctypes.c_void_p(h))
                return False
            self.handle = h
            return True
        except (AttributeError, OSError):
            return False

    def cancel(self):
        if self.handle:
            try:
                k = ctypes.windll.kernel32
                k.CancelWaitableTimer(ctypes.c_void_p(self.handle))
                k.CloseHandle(ctypes.c_void_p(self.handle))
            except (AttributeError, OSError):
                pass
            self.handle = None


class AlarmClock(QObject):
    """Watches the time (every few seconds, nothing else): an alarm that's due rings (`ring`), once."""
    ring = Signal(object)          # the Alarm
    changed = Signal()             # alarms changed, or the next one

    def __init__(self, qs, parent=None):
        super().__init__(parent)
        self.qs = qs
        self.alarms = load(str(qs.value("music/alarms", "") or ""))
        self.snoozed: tuple[float, Alarm] | None = None      # (when, which)
        try:                                                 # the moments rung for, also before a restart
            self._rung: set[int] = {int(x) for x in json.loads(str(qs.value("music/alarm_rung", "") or "[]"))}
        except (ValueError, TypeError):
            self._rung = set()
        self._wake = WakeTimer()
        self._timer = QTimer(self, interval=5000, timeout=self._check)
        self._plan()

    def save(self, alarms: list[Alarm]):
        now = datetime.now()
        self.alarms = [arm(a, now) if not a.days and a.on and not (a.once and next_time(a, now)) else a for a in alarms]
        self.qs.setValue("music/alarms", dump(self.alarms))
        self._plan()
        self.changed.emit()

    def wake_on(self) -> bool:
        return self.qs.value("music/alarm_wake", False, type=bool)

    def snooze_minutes(self) -> int:
        return max(1, min(60, int(self.qs.value("music/alarm_snooze", SNOOZE, type=int))))

    def next(self) -> tuple[Alarm, datetime] | None:
        now = datetime.now()
        best = soonest(self.alarms, now)
        out = (self.alarms[best[0]], best[1]) if best else None
        if self.snoozed is not None:
            t = datetime.fromtimestamp(self.snoozed[0])
            if out is None or t < out[1]:
                out = (self.snoozed[1], t)
        return out

    def snooze(self, a: Alarm):
        self.snoozed = (time.time() + self.snooze_minutes() * 60, a)
        self._plan()
        self.changed.emit()

    def _plan(self):
        """The timer runs while an alarm is on; Windows wakes the PC for the next one, if that's switched on"""
        nxt = self.next()
        if nxt is None:
            self._timer.stop()
            self._wake.cancel()
            return
        if not self._timer.isActive():
            self._timer.start()
        if self.wake_on():
            self._wake.set(nxt[1].timestamp())
        else:
            self._wake.cancel()

    def _check(self):
        now = datetime.now()
        if self.snoozed is not None and time.time() >= self.snoozed[0]:
            (when, a), self.snoozed = self.snoozed, None
            if time.time() - when < LATE:
                self.ring.emit(a)
        for a in self.alarms:
            if not a.on:
                continue
            t = self._due(a, now)
            if t is None or round(t.timestamp()) in self._rung:     # each moment rings once (two alarms at one time: once)
                continue
            self._rung.add(round(t.timestamp()))
            self.qs.setValue("music/alarm_rung", json.dumps(sorted(self._rung)[-20:]))
            if not a.days:              # once: it's off now
                a.on = False
                self.qs.setValue("music/alarms", dump(self.alarms))
            self.ring.emit(a)
            self.changed.emit()
        self._plan()

    @staticmethod
    def _due(a: Alarm, now: datetime) -> datetime | None:
        """The ringing time just passed (within LATE), if there's one"""
        if not a.days:
            if a.once and 0 <= now.timestamp() - a.once < LATE:
                return datetime.fromtimestamp(a.once)
            return None
        for k in (0, 1):
            day = (now - timedelta(days=k)).date()
            t = datetime(day.year, day.month, day.day, a.hour, a.minute)
            if t.weekday() in a.days and 0 <= (now - t).total_seconds() < LATE:
                return t
        return None

    def shutdown(self):
        self._timer.stop()
        self._wake.cancel()
