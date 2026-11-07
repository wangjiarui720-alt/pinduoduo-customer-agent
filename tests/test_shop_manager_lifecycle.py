"""Regression: a nested UI read may destroy the shop-management page."""
import os
import subprocess
import sys
import unittest
from pathlib import Path


def _probe(case):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from unittest.mock import patch
    from PyQt6.QtCore import QCoreApplication, QEvent
    from PyQt6 import sip
    from core.reception_shop_directory import ReceptionShopDirectory
    from tests.test_shop_manager_wide_reception_status import WideReceptionStatusTests

    fixture = WideReceptionStatusTests
    fixture.setUpClass()
    test = fixture('test_each_shop_status_is_visible_with_complete_tooltip')
    test.setUp()
    ui = test.ui
    original_list = test.registry.list_sessions
    original_store = test.host.fleet.store_metadata
    original_report = test.host.fleet.metadata
    original_get = test.registry.get
    original_controls = ui._row_controls
    original_set_widget = ui.table.setCellWidget
    original_display = test.host._receive_display_text

    def destroy():
        ui.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if not sip.isdeleted(ui):
            raise AssertionError('page was not deleted')

    def read_list():
        result = original_list()
        destroy()
        if case.endswith('_raises'):
            raise OSError('fake read failure')
        return result

    def read_store(sid):
        result = original_store(sid)
        destroy()
        if case.endswith('_raises'):
            raise OSError('fake read failure')
        return result

    def read_report():
        result = original_report()
        destroy()
        if case.endswith('_raises'):
            raise OSError('fake read failure')
        return result

    def read_get(sid):
        result = original_get(sid)
        destroy()
        return result

    def recovery_controls(row, sid):
        destroy()
        return original_controls(row, sid)

    def directory_read(_directory, _sessions):
        destroy()
        return {}

    def source_display(sid, base, preserve=False):
        result = original_display(sid, base, preserve=preserve)
        destroy()
        return result

    def set_widget(row, column, widget):
        original_set_widget(row, column, widget)
        destroy()

    try:
        if case.startswith('list'):
            context = patch.object(test.registry, 'list_sessions', side_effect=read_list)
        elif case.startswith('store'):
            context = patch.object(test.host.fleet, 'store_metadata', side_effect=read_store)
        elif case.startswith('report'):
            context = patch.object(test.host.fleet, 'metadata', side_effect=read_report)
        elif case == 'row_get':
            ui._row_snapshot = None
            context = patch.object(test.registry, 'get', side_effect=read_get)
        elif case == 'recovery_controls':
            ui._read_failed = True
            context = patch.object(ui, '_row_controls', side_effect=recovery_controls)
        elif case == 'directory':
            context = patch.object(ReceptionShopDirectory, 'synchronize', new=directory_read)
        elif case == 'source':
            context = patch.object(test.host, '_receive_display_text', side_effect=source_display)
        elif case == 'cell_widget':
            ui._row_snapshot = None
            context = patch.object(ui.table, 'setCellWidget', side_effect=set_widget)
        else:
            raise AssertionError('unknown case')
        with context:
            ui.refresh_sessions()
        if not sip.isdeleted(ui):
            raise AssertionError('probe did not reach the callback')
        print('PASS', case)
    finally:
        test.folder.cleanup()


class ShopManagerLifecycleTests(unittest.TestCase):
    def test_refresh_survives_page_deleted_during_nested_reads(self):
        for case in ('list_returns', 'list_raises', 'store_returns', 'store_raises',
                     'report_returns', 'report_raises', 'row_get', 'recovery_controls',
                     'directory', 'source', 'cell_widget'):
            with self.subTest(case=case):
                result = subprocess.run(
                    [sys.executable, '-X', 'utf8', '-m', 'tests.test_shop_manager_lifecycle', '--probe', case],
                    cwd=str(Path(__file__).resolve().parents[1]), capture_output=True,
                    encoding='utf-8', errors='replace', timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('PASS ' + case, result.stdout)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--probe':
        _probe(sys.argv[2])
    else:
        unittest.main()
