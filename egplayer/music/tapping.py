"""Timing lyrics by tapping: the song plays and a key is pressed as each line begins, or, word by word, as each word does. A tap
counts a little early (the time it takes to react); the last one is taken back with Backspace, a line moved by a tenth of a second
at a time, or tapped again. What's kept is a draft of the listener's own (lyrics.py), which an .lrc file beside the song can be
made from (with each word's time, when they were tapped). No Qt in here."""
from __future__ import annotations

from .lyrics import Line

REACT = 0.15        # seconds a tap comes after the line began, at first
BACK = 2.0          # seconds heard again before a line, played from


class Tapper:
    def __init__(self, texts: list[str], times: list[float | None] | None = None, react: float = REACT,
                 words: list[list[float | None]] | None = None):
        self.texts = [str(t) for t in texts]
        self.times: list[float | None] = list(times) if times else [None] * len(self.texts)
        self.times += [None] * (len(self.texts) - len(self.times))
        self.react = react
        self.at = next((i for i, t in enumerate(self.times) if t is None), len(self.texts))   # the line the next tap is for
        self.changed = False
        self.by_word = False
        self.wat = 0                    # by word: the word of line `at` the next tap is for
        self.wtimes: list[list[float | None]] = []      # when each word of each line begins (None: not tapped)
        for i, x in enumerate(self.texts):
            n = len(x.split())
            got = list(words[i]) if words and i < len(words) and words[i] and len(words[i]) == n else []
            self.wtimes.append(got if got else [None] * n)

    def words(self, i: int) -> list[str]:
        return self.texts[i].split() if 0 <= i < len(self.texts) else []

    def words_timed(self, i: int) -> int:
        return sum(t is not None for t in self.wtimes[i]) if 0 <= i < len(self.wtimes) else 0

    def set_by_word(self, on: bool):
        """By word, each tap times the next word, and a line begins with its first; by line, each tap times a line. Lyrics timed by
        line, then by word: the taps go on from the first line whose words aren't all timed."""
        self.by_word = bool(on)
        self.wat = 0
        if self.by_word and (self.at >= len(self.texts) or self._words_done(self.at)):
            self.at = next((i for i in range(len(self.texts)) if not self._words_done(i)), len(self.texts))

    def _words_done(self, i: int) -> bool:
        """Every word of line i timed (a line without words: the line itself)"""
        ws = self.wtimes[i]
        return all(t is not None for t in ws) if ws else self.times[i] is not None

    def __len__(self):
        return len(self.texts)

    @property
    def done(self) -> bool:
        return all(t is not None for t in self.times)

    def tap(self, pos: float) -> int:
        """The line (or, by word, the word) that's due begins now (pos: seconds into the song). Says which line was timed, -1 if
        none was left."""
        if self.at >= len(self.texts):
            return -1
        i = self.at
        t = max(0.0, pos - self.react)
        by_word = self.by_word and bool(self.wtimes[i])     # a blank line is tapped once, by word too
        j = self.wat if by_word else 0
        before = self.wtimes[i][j - 1] if by_word and j > 0 else self._before(i)
        if before is not None and t < before:     # never before the word or line before it
            t = before + 0.01
        t = round(t, 3)
        if by_word:
            if j == 0:                             # the line tapped anew, from its first word
                self.wtimes[i] = [None] * len(self.wtimes[i])
                self.times[i] = t
            self.wtimes[i][j] = t
            self.wat = j + 1
            if self.wat >= len(self.wtimes[i]):
                self.at, self.wat = i + 1, 0
        else:
            old = self.times[i]
            self.times[i] = t
            if old is not None:                    # its words, if they were timed, move with it
                self.wtimes[i] = [None if w is None else round(max(0.0, w + t - old), 3) for w in self.wtimes[i]]
            self.at, self.wat = i + 1, 0
        self.changed = True
        for k in range(i + 1, len(self.times)):   # lines below it timed earlier than it (an earlier try): due again
            if self.times[k] is not None and self.times[k] < t:
                self.times[k] = None
                self.wtimes[k] = [None] * len(self.wtimes[k])
        return i

    def back(self) -> float:
        """The last line (by word: the last word) tapped, taken back: it's due again. Says where to play from: a little before the
        line (or word) before it."""
        if self.by_word:
            return self._back_word()
        if self.at <= 0:
            return 0.0
        self.at -= 1
        self.wat = 0
        self.times[self.at] = None
        self.wtimes[self.at] = [None] * len(self.wtimes[self.at])
        self.changed = True
        before = self._before(self.at)
        return max(0.0, (before if before is not None else 0.0) - BACK) if self.at else 0.0

    def _back_word(self) -> float:
        if self.wat > 0:
            self.wat -= 1
        elif self.at > 0:
            self.at -= 1
            self.wat = max(0, len(self.wtimes[self.at]) - 1)
        else:
            return 0.0
        i, j = self.at, self.wat
        if self.wtimes[i]:
            self.wtimes[i][j] = None
        if j == 0:
            self.times[i] = None
        self.changed = True
        prev = self.wtimes[i][j - 1] if j > 0 else self._before(i)
        return max(0.0, prev - BACK) if prev is not None else 0.0

    def choose(self, i: int):
        """The next tap is for this line (by word: its first word)"""
        self.at = max(0, min(int(i), len(self.texts)))
        self.wat = 0

    def nudge(self, i: int, dt: float):
        """A line moved, with its words"""
        if 0 <= i < len(self.times) and self.times[i] is not None:
            lo = self._before(i)
            t = self.times[i] + dt
            t = round(max(0.0, t if lo is None else max(lo + 0.01, t)), 3)
            d = t - self.times[i]
            self.times[i] = t
            self.wtimes[i] = [None if w is None else round(max(0.0, w + d), 3) for w in self.wtimes[i]]
            self.changed = True

    def clear(self):
        self.times = [None] * len(self.texts)
        self.wtimes = [[None] * len(w) for w in self.wtimes]
        self.at = self.wat = 0
        self.changed = True

    def from_here(self, i: int) -> float:
        """Where to play from to hear line i begin"""
        t = self.times[i] if 0 <= i < len(self.times) else None
        if t is None:
            t = self._before(i) if i > 0 else 0.0
        return max(0.0, (t or 0.0) - BACK)

    def _before(self, i: int) -> float | None:
        return next((self.times[k] for k in range(i - 1, -1, -1) if self.times[k] is not None), None)

    def wrong(self) -> list[int]:
        """Lines timed before the line above them"""
        out, last = [], -1.0
        for i, t in enumerate(self.times):
            if t is None:
                continue
            if t < last:
                out.append(i)
            last = max(last, t)
        return out

    def lines(self, length: float = 0.0) -> tuple[list[Line], int]:
        """The lines, every one with a time: those not tapped are put evenly between the ones around them (after the last: 3 s
        apart, not past the song's end). Says (the lines, how many were placed so)."""
        times = list(self.times)
        n = len(times)
        if not any(t is not None for t in times):
            return [], 0
        guessed = 0
        i = 0
        while i < n:
            if times[i] is not None:
                i += 1
                continue
            j = i
            while j < n and times[j] is None:
                j += 1
            a = times[i - 1] if i > 0 else 0.0
            if j < n:
                b = times[j]
                step = (b - a) / (j - i + 1)
            else:
                end = length if length > a else a + 3.0 * (j - i + 1)
                step = min(3.0, (end - a) / (j - i + 1))
            for k in range(i, j):
                times[k] = round(a + step * (k - i + 1), 3)
                guessed += 1
            i = j
        out = []
        for k, (t, x) in enumerate(zip(times, self.texts)):
            end = times[k + 1] if k + 1 < n else (length if length > t else t + 3.0)
            out.append(Line(float(t), x, self._timed_words(k, float(t), float(end))))
        return out, guessed

    def _timed_words(self, i: int, start: float, end: float) -> list[tuple[float, str]]:
        """A line's words with their times, if any was tapped: those not tapped put evenly between the ones around them (after
        the last one tapped: half a second apart at most, before the next line)"""
        ws, got = self.words(i), list(self.wtimes[i])
        if not ws or not any(t is not None for t in got):
            return []
        if got[0] is None:
            got[0] = start
        n, k = len(got), 0
        while k < n:
            if got[k] is not None:
                k += 1
                continue
            j = k
            while j < n and got[j] is None:
                j += 1
            a = got[k - 1]
            b = got[j] if j < n else min(max(end, a + 0.1), a + 0.5 * (j - k + 1))
            step = (b - a) / (j - k + 1)
            for m in range(k, j):
                got[m] = round(a + step * (m - k + 1), 3)
            k = j
        return [(float(t), w + (" " if m < n - 1 else "")) for m, (t, w) in enumerate(zip(got, ws))]


def texts_of(text: str) -> list[str]:
    """Pasted words: a line each, the blank lines between verses kept (they're timed too: the screen clears there), but none at
    the beginning or end, and no more than one in a row"""
    out: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = " ".join(raw.split())
        if not line and (not out or not out[-1]):
            continue
        out.append(line[:2000])
    while out and not out[-1]:
        out.pop()
    return out[:4000]
