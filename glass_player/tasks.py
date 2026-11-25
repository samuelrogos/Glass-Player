"""Run slow things (network, disk, subprocesses) off the GTK main loop and hand the result back on it."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from gi.repository import GLib

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="gp-thumb")

# Results from worker threads run before GTK repaints (priority 120). With the default idle priority (200) they would
# wait for as long as something animates and the machine is slow to draw.
_PRIORITY = GLib.PRIORITY_DEFAULT


def _deliver(callback: Callable[[Any], Any], value: Any) -> bool:
    try:
        callback(value)
    except Exception:                      # a bug in a callback must not kill the main loop source
        import traceback
        traceback.print_exc()
    return GLib.SOURCE_REMOVE


def bg(fn: Callable[[], Any], done: Optional[Callable[[Any], Any]] = None,
       fail: Optional[Callable[[BaseException], Any]] = None, pooled: bool = False) -> None:
    """Call fn() on a worker thread, then done(result) (or fail(exception)) on the main loop.

    pooled=True uses a small shared pool (thumbnails: many small jobs); otherwise a fresh daemon thread.
    """

    def run() -> None:
        try:
            result = fn()
        except BaseException as exc:       # noqa: BLE001 - everything is reported through `fail`
            if fail is not None:
                GLib.idle_add(_deliver, fail, exc, priority=_PRIORITY)
            return
        if done is not None:
            GLib.idle_add(_deliver, done, result, priority=_PRIORITY)

    if pooled:
        _pool.submit(run)
    else:
        threading.Thread(target=run, daemon=True, name="gp-bg").start()


def on_main(fn: Callable[..., Any], *args: Any) -> None:
    """Schedule fn(*args) on the main loop (from any thread)."""
    GLib.idle_add(lambda: (fn(*args), GLib.SOURCE_REMOVE)[1], priority=_PRIORITY)


class Debounce:
    """Call `fn` once, `delay_ms` after the last poke."""

    def __init__(self, delay_ms: int, fn: Callable[[], Any]):
        self.delay = delay_ms
        self.fn = fn
        self._id = 0

    def poke(self) -> None:
        if self._id:
            GLib.source_remove(self._id)
        self._id = GLib.timeout_add(self.delay, self._fire)

    def _fire(self) -> bool:
        self._id = 0
        self.fn()
        return GLib.SOURCE_REMOVE

    def cancel(self) -> None:
        if self._id:
            GLib.source_remove(self._id)
            self._id = 0
