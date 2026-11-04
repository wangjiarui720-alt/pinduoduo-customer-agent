"""Opt-in static metadata capture while loadFinished is pending; no UI or sends."""
import unittest

from scripts.run_reception_readonly_diagnostics import callback_status, main, sample_page_ready


class ReadonlyLoadingSampleTests(unittest.TestCase):
    def test_loading_is_not_sampled_by_default_and_requires_strict_opt_in(self):
        self.assertFalse(sample_page_ready("loading"))
        self.assertTrue(sample_page_ready("ready"))
        self.assertTrue(sample_page_ready("loading", True))
        for value in (1, "true", None, [], {}):
            self.assertFalse(sample_page_ready("loading", value))
        for state in ("error", "unknown", "not_opened", "login", None):
            self.assertFalse(sample_page_ready(state, True))

    def test_opt_in_does_not_override_route_generation_timeout_or_duration(self):
        parameters = dict(now=12, started=0, duration=30, requested_at=11,
            request_generation=4, current_generation=4,
            page_ready=sample_page_ready("loading", True), official_route=True)
        self.assertEqual(callback_status(**parameters), "current")
        for changes, expected in (({"official_route": False}, "page_not_ready"),
                ({"current_generation": 5}, "stale_document"),
                ({"requested_at": 6}, "sample_timeout"),
                ({"duration": 10}, "duration_complete")):
            self.assertEqual(callback_status(**(parameters | changes)), expected)

    def test_invalid_option_is_rejected_before_any_qt_or_profile_use(self):
        for value in (1, "true", None):
            with self.assertRaisesRegex(ValueError, "sample_while_loading_must_be_bool"):
                main([], sample_while_loading=value)

    def test_actual_callback_can_sample_metadata_without_changing_loading_or_arming(self):
        from tests.test_reception_readonly_completion import ReadonlyCompletionTests
        helper = ReadonlyCompletionTests()
        ctx, functions = helper.context(sample_while_loading=True)
        ctx.ui.page_states[ctx.args.session_id] = ("loading", "")
        functions["poll"]()
        self.assertEqual(len(ctx.queue), 1)
        ctx.queue.pop()[1](helper.raw())
        self.assertEqual(len(ctx.result["samples"]), 1)
        self.assertEqual(ctx.ui.page_states[ctx.args.session_id][0], "loading")
        self.assertEqual(ctx.result["status"], "observing")
        self.assertFalse(hasattr(ctx.ui, "auto_controller"))
        ctx.route = "https://example.invalid/"
        functions["poll"]()
        self.assertEqual(ctx.queue, [])


if __name__ == "__main__":
    unittest.main()
