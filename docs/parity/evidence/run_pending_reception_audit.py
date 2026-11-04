"""Normal integrated startup with redacted lifecycle observations only.

Uses normal all-shop startup, original sender and existing database. No replay,
ledger rewriting, alternate send path or altered acceptance conditions.
"""
import json
import os
from pathlib import Path
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from scripts.run_integrated_reception import main


def application_main(*, store_runtime_factory):
    import app
    def factory(host):
        bundle = store_runtime_factory(host)
        output = ROOT / 'docs/parity/evidence/pending-lifecycle.jsonl'
        def record(kind, sid='', **fields):
            with output.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(dict(at=time.time(), pid=os.getpid(), kind=kind,
                    session_prefix=sid[:8], **fields), ensure_ascii=False) + '\n')
        runtime = bundle.runtime
        original = runtime._pause
        def pause(run, reason):
            if run.enabled:
                record('runtime_pause', run.sid, reason=reason, stack=[
                    dict(file=Path(f.filename).name, line=f.lineno, function=f.name)
                    for f in traceback.extract_stack(limit=9)[:-1]])
            return original(run, reason)
        runtime._pause = pause
        bundle.controller.status_changed.connect(lambda sid, kind, text:
            record('controller_status', sid, status=kind))
        if os.environ.get('PDD_PENDING_ACCEPTANCE_ONLY') == '1':
            from PyQt6.QtCore import QTimer
            def prepare_pdd_only():
                host._fleet_start_timer.stop()
                rows = host.registry.list_sessions()
                host.fleet.pause([row['session_id'] for row in rows])
                candidates = [row for row in rows if row.get('platform') == 'pinduoduo']
                if len(candidates) != 1:
                    record('pdd_scope_unverified')
                    return
                sid = candidates[0]['session_id']
                timer = QTimer(host)
                host._pdd_pending_acceptance_timer = timer
                timer.setInterval(1000)
                started = time.monotonic()
                def ready():
                    if host._disposed or time.monotonic()-started > 600:
                        timer.stop()
                        record('pdd_start_wait_ended', sid)
                        return
                    if (host.account_states.get(sid) != 'verified' or
                            host.page_states.get(sid, ('',))[0] != 'ready'):
                        return
                    timer.stop()
                    host.fleet.start([sid])
                    record('pdd_only_reception_requested', sid)
                timer.timeout.connect(ready)
                timer.start()
                record('other_shops_kept_paused')
            QTimer.singleShot(0, prepare_pdd_only)
        if os.environ.get('ALL_PENDING_ACCEPTANCE') == '1':
            from PyQt6.QtCore import QTimer
            def start_verified_shops():
                host._fleet_start_timer.stop()
                rows = host.registry.list_sessions()
                waiting = {row['session_id'] for row in rows}
                timer = QTimer(host)
                host._all_pending_acceptance_timer = timer
                timer.setInterval(1000)
                started = time.monotonic()
                def ready():
                    if host._disposed or time.monotonic()-started > 600:
                        timer.stop()
                        record('all_start_wait_ended', remaining=len(waiting))
                        return
                    for sid in tuple(waiting):
                        if (host.account_states.get(sid) == 'verified' and
                                host.page_states.get(sid, ('',))[0] == 'ready'):
                            waiting.remove(sid)
                            host.fleet.start([sid])
                            record('verified_shop_reception_requested', sid)
                    if not waiting:
                        timer.stop()
                timer.timeout.connect(ready)
                timer.start()
            QTimer.singleShot(0, start_verified_shops)
        record('normal_startup')
        return bundle
    return app.main(store_runtime_factory=factory)


if __name__ == '__main__':
    raise SystemExit(main(application_main=application_main))
