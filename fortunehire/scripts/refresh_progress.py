"""Stream diagnostic events before the collector writes its final report."""

from contextvars import ContextVar
import json
from threading import Lock
import time


_active_source = ContextVar("refresh_source", default=None)
_output_lock = Lock()


def emit(event, **fields):
    line = json.dumps({"event": event, **fields}, ensure_ascii=True, separators=(",", ":"))
    with _output_lock:
        print("refresh_progress " + line, flush=True)


def request_event(event, **fields):
    source = _active_source.get()
    if source is not None:
        source.emit(event, **fields)


class SourceProgress:
    def __init__(self, company, submitted_at):
        self.company = company
        self.started_at = time.monotonic()
        self.queue_seconds = self.started_at - submitted_at
        self.phase = None
        self.completed = 0
        self.last_checkpoint = self.started_at

    def __enter__(self):
        self.token = _active_source.set(self)
        self.emit("source_started", queueSeconds=round(self.queue_seconds, 3))
        return self

    def __exit__(self, *_):
        _active_source.reset(self.token)

    def emit(self, event, **fields):
        emit(event, source=self.company, phase=self.phase,
             elapsedSeconds=round(time.monotonic() - self.started_at, 3), **fields)

    def begin(self, name, **fields):
        self.end()
        self.phase = name
        self.phase_started_at = self.last_checkpoint = time.monotonic()
        self.completed = 0
        self.emit("phase_started", **fields)

    def end(self):
        if self.phase is not None:
            self.emit("phase_finished", phaseSeconds=round(time.monotonic() - self.phase_started_at, 3),
                      postingsProcessed=self.completed)
            self.phase = None

    def posting_finished(self):
        self.completed += 1
        now = time.monotonic()
        if self.completed % 10 == 0 or now - self.last_checkpoint >= 30:
            self.emit("posting_progress", postingsProcessed=self.completed)
            self.last_checkpoint = now
