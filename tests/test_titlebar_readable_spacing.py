"""Visible header shortcuts need enough space to read separately."""
import unittest
from PyQt6.QtCore import QPoint
from tests import test_titlebar_responsive_routes as fixture


class TitlebarReadableSpacingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.TitlebarResponsiveRoutesTests.setUpClass()

    def setUp(self):
        self.fx = fixture.TitlebarResponsiveRoutesTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)

    def test_shortcut_text_has_readable_gap_at_compact_width(self):
        fx = self.fx
        for width in (700, 800, 960, 1100, 1280):
            with self.subTest(width=width):
                fx.resize(width)
                buttons = [b for b in fx.bar.shortcut_buttons.values() if not b.isHidden()]
                fx.check_geometry(width)
                if width == 960:
                    self.assertEqual(len(buttons), len(fx.bar.shortcut_buttons))
                for first, second in zip(buttons, buttons[1:]):
                    first_left = first.mapTo(fx.bar, QPoint()).x()
                    second_left = second.mapTo(fx.bar, QPoint()).x()
                    first_text = first.fontMetrics().horizontalAdvance(first.text())
                    second_text = second.fontMetrics().horizontalAdvance(second.text())
                    first_right = first_left + (first.width() + first_text) / 2
                    second_start = second_left + (second.width() - second_text) / 2
                    self.assertGreaterEqual(second_start - first_right, 12)
