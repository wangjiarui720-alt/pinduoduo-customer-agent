"""Browser zoom through fake pages/views only; no QApplication/profile/network."""
import ast
import json
from pathlib import Path
import shutil
import subprocess
from types import MethodType, SimpleNamespace
import unittest

from ui.platform_browser import PlatformBrowser, _PAGE_WIDTH_SCRIPT


class FakeTimer:
    def __init__(self):
        self.started, self.stopped = [], 0

    def start(self, interval):
        self.started.append(interval)

    def stop(self):
        self.stopped += 1


class FakePage:
    def __init__(self):
        self.requests = []
        self.size_handlers = []
        self.contentsSizeChanged = SimpleNamespace(connect=self.size_handlers.append)

    def runJavaScript(self, script, callback):
        self.requests.append((script, callback))

    def answer(self, value, index=-1):
        self.requests[index][1](value)


class FakeView:
    def __init__(self):
        self.current, self.width_value, self.factor = FakePage(), 1000, 1.0
        self.applied = []

    def page(self):
        return self.current

    def width(self):
        return self.width_value

    def zoomFactor(self):
        return self.factor

    def setZoomFactor(self, value):
        self.applied.append(value)
        self.factor = value


def browser():
    view = FakeView()
    events = []
    target = SimpleNamespace(view=view, _page=view.current, profile=object(), session={"kept": True},
        _disposed=False, _page_loading=False, _zoom_mode=None, _zoom_factor=1.0,
        _zoom_min_css_width=None, _zoom_location=None, _zoom_generation=0, _zoom_request=0,
        _zoom_timer=FakeTimer(), page_zoom_changed=SimpleNamespace(emit=events.append))
    for name in ("set_page_zoom", "page_zoom_mode", "page_zoom_factor", "_schedule_page_zoom",
                 "_refresh_page_zoom", "_page_width_received", "_apply_page_zoom",
                 "_watch_page_zoom", "_page_content_size_changed"):
        setattr(target, name, MethodType(getattr(PlatformBrowser, name), target))
    target.events = events
    return target


def geometry(scroll=1250, client=1000, inner=1000):
    return {"scroll_width": scroll, "client_width": client, "inner_width": inner}


class PageWidthScriptTests(unittest.TestCase):
    """Execute the production JavaScript against geometry-only DOM fixtures."""

    def measure(self, body):
        node = shutil.which("node")
        if node is None:
            self.fail("Node.js is required to verify the production width script")
        harness = r"""
const fs=require('node:fs'),vm=require('node:vm');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const make=spec=>({scrollWidth:spec.scroll??1203,clientWidth:1203,
 children:(spec.children??[]).map(make),
 getClientRects:()=>spec.shown===false?[]:[{}],
 getBoundingClientRect:()=>({left:spec.left??0,top:spec.top??0,
   width:spec.width??1203,height:spec.height??693}),
 css:{display:spec.display??'block',visibility:spec.visibility??'visible',
   position:spec.position??'static'}});
const context={document:{documentElement:{scrollWidth:1203,clientWidth:1203},
 body:make(input.body)},window:{innerWidth:1203,innerHeight:693},
 getComputedStyle:node=>node.css};
process.stdout.write(JSON.stringify(vm.runInNewContext(input.script,context,{timeout:1000})));
"""
        result = subprocess.run([node, "-e", harness], input=json.dumps(
            {"script": _PAGE_WIDTH_SCRIPT, "body": body}), capture_output=True,
            text=True, encoding="utf-8", timeout=10, check=True)
        return json.loads(result.stdout)

    def test_nested_viewport_shell_reports_its_hidden_document_overflow(self):
        # Live v40: body/4/0/1 is viewport-sized but scrolls to 1280 CSS px.
        body = {"children": [{"shown": False}] * 4 + [{"children": [{"children": [
            {"shown": False}, {"scroll": 1280, "children": [
                {"width": 1280, "height": 64},
                {"width": 1280, "height": 623, "top": 64}]}]}]}]}
        self.assertEqual(self.measure(body), geometry(1280, 1203, 1203))

    def test_message_bubbles_and_horizontal_cards_do_not_define_page_width(self):
        # The shell has no overflow. Local columns may have very wide cards.
        body = {"children": [{"children": [
            {"width": 68, "height": 623, "top": 64},
            {"left": 68, "width": 1135, "height": 623, "top": 64,
             "scroll": 5000, "children": [{"scroll": 5000}]}]}]}
        self.assertEqual(self.measure(body), geometry(1203, 1203, 1203))

    def test_hidden_and_positioned_portals_are_not_shell_candidates(self):
        for hidden in ({"shown": False}, {"display": "none"},
                       {"visibility": "hidden"}, {"visibility": "collapse"},
                       {"position": "fixed"}, {"position": "absolute"}):
            with self.subTest(hidden=hidden):
                body = {"children": [{**hidden, "scroll": 5000}, {"scroll": 1280}]}
                self.assertEqual(self.measure(body), geometry(1280, 1203, 1203))

    def test_ambiguous_shell_branch_stops_and_keeps_prior_measurement(self):
        body = {"children": [{"scroll": 1280, "children": [
            {"scroll": 1500}, {"scroll": 5000}]}]}
        self.assertEqual(self.measure(body), geometry(1280, 1203, 1203))

    def test_shell_traversal_stops_after_eight_levels(self):
        child = {"scroll": 5000}
        for _ in range(8):
            child = {"scroll": 1280, "children": [child]}
        self.assertEqual(self.measure({"children": [child]}), geometry(1280, 1203, 1203))

    def test_overlarge_child_set_is_not_partially_guessed(self):
        body = {"children": [{"shown": False}] * 64 + [{"scroll": 5000}]}
        self.assertEqual(self.measure(body), geometry(1203, 1203, 1203))


class PlatformBrowserZoomTests(unittest.TestCase):
    def setUp(self):
        self.browser = browser()

    def measure(self, value):
        self.browser._refresh_page_zoom()
        self.browser._page.answer(value)

    def test_overflow_uses_actual_view_and_css_width_without_reloading(self):
        b = self.browser
        held = (b.view, b._page, b.profile, b.session)
        self.measure(geometry())
        self.assertAlmostEqual(b.page_zoom_factor(), .8)
        self.assertEqual(b.events, [.8])
        self.assertEqual((b.view, b._page, b.profile, b.session), held)
        self.assertEqual(b._page.requests[0][0], _PAGE_WIDTH_SCRIPT)
        self.assertIsNone(b.page_zoom_mode())

    def test_no_overflow_keeps_one_and_does_not_invent_minimum(self):
        self.measure(geometry(1000))
        self.assertIsNone(self.browser._zoom_min_css_width)
        self.assertEqual(self.browser.page_zoom_factor(), 1.0)
        self.assertEqual(self.browser.view.applied, [])

    def test_expanded_view_restores_one_without_storing_enlarged_viewport(self):
        self.measure(geometry())
        b = self.browser
        self.measure(geometry(1250, 1250, 1250))
        self.assertEqual(b._zoom_min_css_width, 1250)
        self.assertAlmostEqual(b.page_zoom_factor(), .8)
        b.view.width_value = 1600
        self.measure(geometry(2000, 2000, 2000))
        self.assertEqual(b._zoom_min_css_width, 1250)
        self.assertEqual(b.page_zoom_factor(), 1.0)

    def test_auto_lower_bound_and_scrollbar_available_width(self):
        self.measure(geometry(5000))
        self.assertEqual(self.browser.page_zoom_factor(), .5)
        b = self.browser = browser()
        self.measure(geometry(1250, 980, 1000))
        self.assertAlmostEqual(b.page_zoom_factor(), 980 / 1250)

    def test_manual_mode_survives_resize_and_uses_no_geometry_read(self):
        b = self.browser
        self.assertTrue(b.set_page_zoom(1.25))
        b._schedule_page_zoom()
        b.view.width_value = 700
        b._refresh_page_zoom()
        self.assertEqual(b.page_zoom_mode(), 1.25)
        self.assertEqual(b.page_zoom_factor(), 1.25)
        self.assertEqual(b.view.applied, [1.25])
        self.assertEqual(b._page.requests, [])

    def test_invalid_modes_leave_state_unchanged(self):
        b = self.browser
        for value in (True, False, "auto", .49, 1.51, float("nan"), float("inf"), 10 ** 1000, object()):
            with self.subTest(type=type(value).__name__):
                with self.assertRaises(ValueError):
                    b.set_page_zoom(value)
        self.assertIsNone(b.page_zoom_mode())
        self.assertEqual(b.view.applied, [])
        for value in (.5, 1.5):
            self.assertTrue(b.set_page_zoom(value))
            self.assertEqual(b.page_zoom_factor(), value)

    def test_auto_manual_auto_aba_discards_old_read(self):
        b = self.browser
        b._refresh_page_zoom()
        old = b._page.requests[0][1]
        b.set_page_zoom(.75)
        b.set_page_zoom(None)
        old(geometry())
        self.assertEqual(b.page_zoom_factor(), .75)
        self.measure(geometry())
        self.assertAlmostEqual(b.page_zoom_factor(), .8)

    def test_stale_width_page_generation_request_factor_and_disposal_are_ignored(self):
        mutations = (
            lambda b: setattr(b.view, "width_value", 999),
            lambda b: setattr(b.view, "current", FakePage()),
            lambda b: setattr(b, "_page", FakePage()),
            lambda b: setattr(b, "_zoom_generation", 1),
            lambda b: setattr(b, "_zoom_request", b._zoom_request + 1),
            lambda b: setattr(b.view, "factor", .9),
            lambda b: setattr(b, "_disposed", True),
            lambda b: setattr(b, "_page_loading", True),
        )
        for mutation in mutations:
            b = browser()
            b._refresh_page_zoom()
            callback = b._page.requests[0][1]
            mutation(b)
            callback(geometry())
            self.assertEqual(b.view.applied, [])
            self.assertIsNone(b._zoom_min_css_width)

    def test_newest_read_wins_and_invalid_geometry_never_changes_zoom(self):
        b = self.browser
        b._refresh_page_zoom()
        old = b._page.requests[0][1]
        self.measure(geometry(2000))
        old(geometry())
        self.assertEqual(b.page_zoom_factor(), .5)
        malformed = (None, {}, {**geometry(), "private": "ignored"}, geometry(True), geometry(float("nan")),
            geometry(float("inf")), geometry(10 ** 1000), geometry(900), geometry(client=0), geometry(inner=-1))
        for raw in malformed:
            target = browser()
            target._refresh_page_zoom()
            target._page.answer(raw)
            self.assertEqual(target.view.applied, [])

    def test_debounce_resets_only_on_real_location_change(self):
        b = self.browser
        b._zoom_min_css_width = 1500
        b._schedule_page_zoom(location="route-a")
        generation = b._zoom_generation
        b._zoom_min_css_width = 1300
        b._schedule_page_zoom(location="route-a")
        self.assertEqual(b._zoom_generation, generation)
        self.assertEqual(b._zoom_min_css_width, 1300)
        b._schedule_page_zoom(location="route-b")
        self.assertEqual(b._zoom_generation, generation + 1)
        self.assertIsNone(b._zoom_min_css_width)
        self.assertEqual(b._zoom_timer.started, [120, 120, 120])

    def test_loading_or_disposed_browser_issues_no_read_or_signal(self):
        b = self.browser
        b._page_loading = True
        b._refresh_page_zoom()
        self.assertEqual(b._page.requests, [])
        b._disposed = True
        self.assertFalse(b.set_page_zoom(.75))
        b._refresh_page_zoom()
        b._schedule_page_zoom()
        self.assertEqual(b.view.applied, [])
        self.assertEqual(b.events, [])

    def test_epsilon_avoids_duplicate_zoom_and_signal(self):
        b = self.browser
        b.set_page_zoom(.8)
        b.set_page_zoom(.8001)
        self.assertEqual(b.view.applied, [.8])
        self.assertEqual(b.events, [.8])

    def test_deleted_page_or_view_is_ignored(self):
        b = self.browser
        def deleted(*args):
            raise RuntimeError("already deleted")
        b._page.runJavaScript = deleted
        b._refresh_page_zoom()
        b.view.setZoomFactor = deleted
        b.set_page_zoom(.75)
        self.assertEqual(b.events, [])

    def test_content_size_changes_remeasure_current_page_but_ignore_old_page_and_disposal(self):
        b = self.browser
        old = b._page
        b._watch_page_zoom(old)
        old.size_handlers[0](object())
        self.assertEqual(b._zoom_timer.started, [120])
        new = FakePage()
        b._page = b.view.current = new
        b._watch_page_zoom(new)
        old.size_handlers[0](object())
        self.assertEqual(b._zoom_timer.started, [120])
        new.size_handlers[0](object())
        self.assertEqual(b._zoom_timer.started, [120, 120])
        b._disposed = True
        new.size_handlers[0](object())
        self.assertEqual(b._zoom_timer.started, [120, 120])

    def test_lifecycle_hooks_keep_mode_on_promotion_and_cancel_timer_before_delete(self):
        # Static checks cover Qt-only lifecycle wiring without a WebEngine/profile.
        module = ast.parse(Path(__import__("ui.platform_browser", fromlist=["x"]).__file__).read_text("utf-8"))
        cls = next(n for n in module.body if isinstance(n, ast.ClassDef) and n.name == "PlatformBrowser")
        methods = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
        for name in ("_load_started", "_observe_main_location", "_promote_popup_page"):
            calls = [n for n in ast.walk(methods[name]) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute) and n.func.attr == "_schedule_page_zoom"]
            self.assertEqual(len(calls), 1, name)
        dispose = ast.unparse(methods["dispose"])
        self.assertLess(dispose.index("self._zoom_timer.stop()"), dispose.index("sip.delete(self.view)"))
        promotion = ast.unparse(methods["_promote_popup_page"])
        self.assertNotIn("_zoom_mode =", promotion)
        self.assertIn("reset=True", promotion)
        self.assertIn("_watch_page_zoom(self, page)", promotion)
        self.assertIn("self._setup_view()", ast.unparse(methods["__init__"]))
        self.assertIn("self._watch_page_zoom(self._page)", ast.unparse(methods["_setup_view"]))


if __name__ == "__main__":
    unittest.main()
