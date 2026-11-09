"""Static empty-page illustration, isolated from store and platform state."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QRectF
from PyQt6.QtWidgets import QApplication, QLabel
from ui.reception_empty import ReceptionEmptyPage, _ReceptionDiagram


class ReceptionEmptyDiagramTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_responsive_illustration_and_existing_add_action(self):
        action = Mock()
        page = ReceptionEmptyPage(action)
        self.addCleanup(page.close)
        for width in (320, 850):
            with self.subTest(width=width):
                page.resize(width, 540)
                page.show()
                self.app.processEvents()
                diagram = page.diagram
                pills = diagram._decorative_pills()
                if width == 320:
                    self.assertEqual(pills, ())
                else:
                    self.assertEqual([p[1] for p in pills], ['AI 匹配', '知识库'])
                    hub = diagram._hub_rect()
                    cards = tuple(card[0] for card in diagram._consultation_cards())
                    for rect, label, _color in pills:
                        self.assertTrue(QRectF(diagram.rect()).contains(rect))
                        self.assertFalse(any(rect.intersects(card) for card in cards))
                        if diagram._reference_spread_enabled() and label == 'AI 匹配':
                            self.assertTrue(rect.intersects(hub))
                        else:
                            self.assertFalse(rect.intersects(hub))
                    self.assertFalse(pills[0][0].intersects(pills[1][0]))
                self.assertIn('示意图', diagram.accessibleName())
                self.assertIn('不表示接待状态', diagram.accessibleName())
                texts = ' '.join(label.text() for label in page.findChildren(QLabel))
                self.assertIn('失效后需要重新登录', texts)
                self.assertNotIn('在线', texts)
                self.assertTrue(page.add_button.isVisible())
        page.add_button.click()
        action.assert_called_once_with(False)

    def test_consultation_cards_fit_and_do_not_cover_hub_or_pills(self):
        diagram = _ReceptionDiagram()
        self.addCleanup(diagram.close)
        for width, count in ((200, 0), (320, 0), (380, 2), (519, 2), (520, 3), (850, 3), (1200, 3)):
            with self.subTest(width=width):
                diagram.resize(width, 280)
                cards = diagram._consultation_cards()
                self.assertEqual(len(cards), count)
                hub = diagram._hub_rect()
                self.assertTrue(QRectF(diagram.rect()).contains(hub))
                self.assertEqual(len({label for _, label, _ in cards}), count)
                for i, (rect, _label, _color) in enumerate(cards):
                    self.assertTrue(QRectF(diagram.rect()).contains(rect))
                    self.assertFalse(rect.intersects(hub))
                    self.assertFalse(any(rect.intersects(other[0]) for other in cards[i + 1:]))
                    self.assertFalse(any(rect.intersects(pill[0]) for pill in diagram._decorative_pills()))
                self.assertIn('不表示接待状态', diagram.accessibleName())

    def test_supported_platform_cards_separate_mark_and_message(self):
        diagram = _ReceptionDiagram()
        self.addCleanup(diagram.close)
        for width in (380, 519, 520, 850, 1200):
            diagram.resize(width, 280)
            cards = diagram._logical_cards()
            for rect, label, _color in cards[:2]:
                mark, caption, mark_rect, caption_rect = diagram._card_text_layout(rect, label)
                self.assertEqual((mark, caption), (('抖', '新消息') if label.startswith('抖音')
                                                   else ('拼', '商品问题')))
                self.assertTrue(rect.contains(mark_rect))
                self.assertTrue(rect.contains(caption_rect))
                self.assertFalse(mark_rect.intersects(caption_rect))
                self.assertGreater(caption_rect.width(), 0)
            if len(cards) == 3:
                self.assertIsNone(diagram._card_text_layout(cards[2][0], cards[2][1]))
        self.assertIn('不表示接待状态', diagram.accessibleName())

    def test_wide_illustration_scales_and_short_windows_remain_compact(self):
        page = ReceptionEmptyPage(Mock())
        self.addCleanup(page.close)
        page.resize(1200, 780); page.show(); self.app.processEvents()
        self.assertEqual(page.diagram.height(), 360)
        self.assertGreater(page.diagram._hub_rect().width(), 200)
        page.resize(320, 400); self.app.processEvents()
        self.assertLess(page.diagram.height(), 280)
        self.assertEqual(page.diagram._hub_rect().width(), 130)
        self.assertEqual(page.verticalScrollBar().maximum(), 0)
        page.resize(1200, 400); self.app.processEvents()
        self.assertLess(page.diagram.height(), 280)
        self.assertEqual(page.verticalScrollBar().maximum(), 0)

    def test_tall_illustration_spreads_outer_cards_without_clipping(self):
        diagram = _ReceptionDiagram()
        self.addCleanup(diagram.close)
        for width in (520, 850, 1200):
            diagram.resize(width, 164)
            compact = diagram._consultation_cards()
            compact_hub = diagram._hub_rect()
            compact_gap = compact[2][0].top() - compact_hub.bottom()
            diagram.resize(width, 360)
            cards = diagram._consultation_cards()
            hub = diagram._hub_rect()
            self.assertGreater(cards[2][0].top() - hub.bottom(), compact_gap)
            for card, _label, _color in cards:
                self.assertTrue(QRectF(diagram.rect()).contains(card))
                self.assertFalse(card.intersects(hub))
                self.assertFalse(any(card.intersects(pill[0]) for pill in diagram._decorative_pills()))

    def test_wide_tall_badges_follow_reference_without_covering_cards(self):
        diagram = _ReceptionDiagram()
        self.addCleanup(diagram.close)
        for width in (700, 850, 1200):
            with self.subTest(width=width):
                diagram.resize(width, 360)
                ai, knowledge = (pill[0] for pill in diagram._decorative_pills())
                hub = diagram._hub_rect()
                cards = tuple(card[0] for card in diagram._consultation_cards())
                self.assertTrue(ai.intersects(hub))
                self.assertLess(ai.top(), hub.top())
                self.assertGreater(knowledge.left(), hub.right())
                self.assertLess(cards[1].top(), hub.center().y())
                self.assertTrue(all(QRectF(diagram.rect()).contains(rect)
                                    for rect in (ai, knowledge, *cards)))
                self.assertFalse(any(pill.intersects(card)
                                     for pill in (ai, knowledge) for card in cards))

        diagram.resize(850, 220)
        self.assertFalse(diagram._reference_spread_enabled())
        self.assertFalse(diagram._decorative_pills()[0][0].intersects(diagram._hub_rect()))


if __name__ == '__main__':
    unittest.main()
