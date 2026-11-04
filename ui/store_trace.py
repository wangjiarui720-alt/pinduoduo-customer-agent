"""Best-effort trace files for reception store field diagnosis.

These traces sit on the hot path: every inbound event, every baseline, every
pause. Each used to open and write a file unconditionally, which is not free on
a host that is already loaded -- page probes have been measured at 14s there,
and a page that stalls long enough gets its cleanup marked unconfirmed, which
stops the shop receiving until the process restarts.

They stay available for the next field investigation behind
``VUTIDE_STORE_TRACE=1``, so enabling them is one environment variable away and
no code change. Anything that must survive a release goes to the application log
instead; these are scratch files and are never read back by the product.
"""
import os
import time
from pathlib import Path


def store_trace(name, line, stack=False):
    """Append one timestamped line to temp/<name>, or do nothing.

    ``stack`` adds a short caller traceback, which costs more than the line
    itself and is only worth enabling while chasing one specific case.
    """
    if os.environ.get("VUTIDE_STORE_TRACE") != "1":
        return
    try:
        path = Path(__file__).resolve().parents[1] / "temp" / name
        with path.open("a", encoding="utf-8", errors="replace") as handle:
            handle.write("%s %s\n" % (time.strftime("%H:%M:%S"), line))
            if stack:
                import traceback
                handle.write("".join(traceback.format_stack(limit=6)) + "\n")
    except Exception:
        # A diagnostic must never change the path it is observing.
        pass
