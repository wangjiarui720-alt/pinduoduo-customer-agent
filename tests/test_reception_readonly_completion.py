"""Run the real read-only main's callback closures with offline dependencies.

Does not call main, construct Qt/WebEngine, open a profile, or write diagnostics.
"""
import ast
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from core.reception_routes import reception_page_kind
from scripts import run_reception_readonly_diagnostics as readonly


def actual_callback_closures():
    source = ast.parse(Path(readonly.__file__).read_text(encoding="utf-8"))
    main = next(node for node in source.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    factory = ast.parse("""
def offline_factory(ctx):
    ui,args,expected=ctx.ui,ctx.args,ctx.expected
    held_browser,held_page=ctx.browser,ctx.page
    app,timer,result=ctx.app,ctx.timer,ctx.result
    complete_when=ctx.complete_when
    sample_while_loading=ctx.sample_while_loading
    observer=ctx.observer
    observer_disposed=False
    finishing=False
    started=0.0
    pending=None
    sequence=0
    document_generation=0
    script='SYNTHETIC_READ_ONLY_METADATA'
    save=ctx.save
""").body[0]
    factory.body.extend(copy.deepcopy(node) for node in main.body
                        if isinstance(node, ast.FunctionDef) and node.name != "save")
    factory.body.extend(ast.parse("return {'poll':poll,'received':received,'document_changed':document_changed,'finish':finish,'dispose_observer_once':dispose_observer_once}").body)
    return ast.fix_missing_locations(ast.Module(body=[factory], type_ignores=[]))


class ReadonlyCompletionTests(unittest.TestCase):
    def context(self, complete_when=None, *, sample_while_loading=False):
        ctx = SimpleNamespace(now=0.0, queue=[], saved=[], complete_when=complete_when,
                              sample_while_loading=sample_while_loading)
        ctx.args = SimpleNamespace(session_id="SYNTHETIC_OWNED_SESSION", seconds=90,
            # received 回调（脚本 L284）按窄布局分流采样阈值；隔离 ctx 覆盖
            # 宽布局分支。
            narrow_layout=False)
        ctx.expected = ("PRIVATE_SHOP", "PRIVATE_OPERATOR")
        ctx.record = {"identity_verified": True, "shop_id": ctx.expected[0], "user_id": ctx.expected[1]}
        ctx.route = "https://im.jinritemai.com/pc_seller_v2/main/workspace"
        ctx.page = SimpleNamespace(runJavaScript=lambda script, callback: ctx.queue.append((script, callback)))
        ctx.pages = [ctx.page]
        ctx.browser = SimpleNamespace(session={"platform": "douyin"}, view=SimpleNamespace(
            page=lambda: ctx.pages[0], url=lambda: SimpleNamespace(toString=lambda: ctx.route)))
        ctx.ui = SimpleNamespace(_disposed=False, current_session_id=ctx.args.session_id,
            registry=SimpleNamespace(get=lambda sid: ctx.record), browsers={ctx.args.session_id: ctx.browser},
            page_states={ctx.args.session_id: ("ready", "")})
        ctx.app, ctx.timer = SimpleNamespace(quit=Mock()), SimpleNamespace(stop=Mock())
        ctx.observer = None
        ctx.result = {"status": "observing", "samples": [], "sample_timeouts": 0,
                      "cleanup_status": "pending", "cleanup_failures": []}
        ctx.save = Mock(side_effect=lambda: ctx.saved.append(copy.deepcopy(ctx.result)))
        namespace = {**readonly.__dict__, "time": SimpleNamespace(monotonic=lambda: ctx.now),
                     "reception_page_kind": reception_page_kind}
        exec(compile(actual_callback_closures(), "<actual-readonly-main-callbacks>", "exec"), namespace)
        return ctx, namespace["offline_factory"](ctx)

    @staticmethod
    def raw(**updates):
        return {"raw_kind": "metadata", "account_identity_verified": True, "binding_matches": True,
            "model_count": 5, "rendered_message_count": 4, "render_pending": True,
            "codes": [], "customer_id": "PRIVATE_CUSTOMER", "text": "PRIVATE_BODY",
            "url": "PRIVATE_URL", **updates}

    def test_valid_owned_frame_is_saved_and_sanitized_before_exact_true_completes_once(self):
        predicate = Mock()
        ctx, functions = self.context(predicate)

        def complete(sample):
            self.assertEqual(len(ctx.result["samples"]), 1)
            self.assertEqual(len(ctx.saved), 1)
            self.assertNotIn("PRIVATE_", json.dumps(sample))
            self.assertTrue(sample["account_identity_verified"])
            self.assertTrue(sample["binding_matches"])
            return True

        predicate.side_effect = complete
        functions["poll"]()
        callback = ctx.queue.pop()[1]
        callback(self.raw())
        self.assertEqual(ctx.result["status"], "sample_complete")
        ctx.timer.stop.assert_called_once()
        ctx.app.quit.assert_called_once()
        predicate.assert_called_once()
        callback(self.raw())  # A duplicate/late callback cannot complete twice.
        predicate.assert_called_once()
        self.assertNotIn("PRIVATE_", json.dumps(ctx.saved))

    def test_unverified_mismatch_expired_and_changed_page_frames_cannot_call_predicate(self):
        cases = ("unverified", "account_unknown", "binding_unknown", "account_mismatch", "expired", "duration",
                 "document_changed", "page_not_ready", "wrong_route", "registry_revoked", "replaced_page")
        for case in cases:
            with self.subTest(case=case):
                predicate = Mock(return_value=True)
                ctx, functions = self.context(predicate)
                functions["poll"]()
                callback = ctx.queue.pop()[1]
                raw = self.raw()
                if case == "unverified":
                    raw["account_identity_verified"] = False
                elif case == "account_unknown":
                    raw.pop("account_identity_verified")
                elif case == "binding_unknown":
                    raw.pop("binding_matches")
                elif case == "account_mismatch":
                    raw["binding_matches"] = False
                elif case == "expired":
                    ctx.now = 5
                elif case == "duration":
                    ctx.now = 90
                elif case == "document_changed":
                    functions["document_changed"]()
                elif case == "page_not_ready":
                    ctx.ui.page_states[ctx.args.session_id] = ("loading", "")
                elif case == "wrong_route":
                    ctx.route = "https://example.invalid/"
                elif case == "registry_revoked":
                    ctx.record["identity_verified"] = False
                elif case == "replaced_page":
                    ctx.pages[0] = object()
                callback(raw)
                predicate.assert_not_called()
                self.assertNotEqual(ctx.result["status"], "sample_complete")
                if case == "account_mismatch" or case == "binding_unknown":
                    self.assertEqual(ctx.result["status"], "verified_account_binding_mismatch")
                elif case in {"unverified", "account_unknown", "expired", "document_changed", "page_not_ready", "wrong_route"}:
                    ctx.app.quit.assert_not_called()

    def test_default_and_truthy_non_boolean_results_preserve_observing_timer(self):
        for complete_when in (None, Mock(return_value=False), Mock(return_value=1), Mock(return_value="true")):
            with self.subTest(default=complete_when is None):
                ctx, functions = self.context(complete_when)
                for _ in range(2):
                    functions["poll"]()
                    ctx.queue.pop()[1](self.raw())
                self.assertEqual(ctx.result["status"], "observing")
                self.assertEqual(len(ctx.result["samples"]), 2)
                ctx.timer.stop.assert_not_called()
                ctx.app.quit.assert_not_called()

    def test_predicate_exception_is_fixed_terminal_without_exception_or_private_values(self):
        predicate = Mock(side_effect=RuntimeError("PRIVATE_EXCEPTION_BODY_URL_TOKEN"))
        ctx, functions = self.context(predicate)
        functions["poll"]()
        ctx.queue.pop()[1](self.raw())
        self.assertEqual(ctx.result["status"], "completion_check_failed")
        ctx.timer.stop.assert_called_once()
        ctx.app.quit.assert_called_once()
        self.assertNotIn("PRIVATE_", json.dumps(ctx.saved))

    def test_old_document_callback_does_not_consume_or_complete_successor_request(self):
        predicate = Mock(return_value=True)
        ctx, functions = self.context(predicate)
        functions["poll"]()
        old_callback = ctx.queue.pop()[1]
        functions["document_changed"]()
        functions["poll"]()
        successor_callback = ctx.queue.pop()[1]
        old_callback(self.raw())
        self.assertEqual(ctx.result["samples"], [])
        predicate.assert_not_called()
        successor_callback(self.raw())
        self.assertEqual(ctx.result["status"], "sample_complete")
        self.assertEqual(len(ctx.result["samples"]), 1)
        predicate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
