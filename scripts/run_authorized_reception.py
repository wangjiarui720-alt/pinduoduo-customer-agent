"""Explicitly authorized startup of the ordinary production workbench.

This developer entry never creates an authorization and never opens/selects a
shop. Normal ``app.py`` startup stays paused. Only the already-open authorized
shop may be armed, once, after its ordinary production checks have passed.
The existing controller still establishes its history baseline and owns all
message/JEV/send guards. This is not an all-conversation switching service.

Required authorization JSON (all keys are mandatory, no extra keys):
schema_version=1, scope="douyin_shop_new_messages", platform="douyin",
authorization_id (fresh UUID), authorization_ref (reference to the new human
approval, supplied by the issuer), session_uuid, shop_id, operator_id,
manifest_sha256, issued_at, expires_at (UTC ISO-8601). Both age and validity
must be at most 15 minutes. This local file is not a cryptographic proof of a
human reply: the issuer must create it only after receiving that approval.

The manifest uses the project's existing ``files: {relative_path: sha256}``
format. Its bytes and every listed file are verified again before consuming
runtime/authorized_reception/<authorization_id>.used with O_EXCL + fsync.
Used/failed consumption is never deleted or retried by this entry point.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import importlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sys
import time
from urllib.parse import urlsplit
import uuid


PROJECT_ROOT = Path(__file__).resolve().parents[1]
AUTH_SCOPE = "douyin_shop_new_messages"
MAX_AGE_SECONDS = 900
ARM_TIMEOUT_SECONDS = 120
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_AUTH_KEYS = {"schema_version", "scope", "platform", "authorization_id",
              "authorization_ref", "session_uuid", "shop_id", "operator_id",
              "manifest_sha256", "issued_at", "expires_at"}
REQUIRED_MANIFEST_FILES = frozenset({
    "app.py", "ui/main_ui.py", "ui/native_reception.py", "ui/reception_auto_reply.py",
    "ui/reception_production.py", "core/reception_profiles.py", "core/reception_dom.py",
    "core/reception_douyin_reader.js", "core/reception_douyin_sdk_send.js",
    "core/reception_auto_reply.py", "core/reception_reply_engine.py",
    "core/auto_reply_policy.py", "core/reception_reply_strategies.py",
    "core/reception_shop_settings.py", "scripts/run_authorized_reception.py",
})


class AuthorizationError(ValueError):
    """Only fixed local error codes; never include authorization/private data."""


def _fail(code):
    raise AuthorizationError(code)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _fail("JSON_DUPLICATE_KEY")
        result[key] = value
    return result


def _read_json(path, limit):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            _fail("JSON_SIZE_LIMIT")
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                           parse_constant=lambda _: _fail("JSON_INVALID"))
    except AuthorizationError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError):
        _fail("JSON_UNREADABLE")
    if type(value) is not dict:
        _fail("JSON_INVALID")
    return value, raw


def _identifier(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and value.lower() not in {"0", "-1", "none", "null", "undefined", "unknown"}
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _uuid(value):
    try:
        return type(value) is str and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _utc(value):
    if type(value) is not str or len(value) > 40:
        _fail("AUTH_TIME_INVALID")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
            _fail("AUTH_TIME_INVALID")
        return parsed.timestamp()
    except (ValueError, OverflowError):
        _fail("AUTH_TIME_INVALID")


@dataclass(frozen=True)
class AuthorizedStartup:
    scope: str = AUTH_SCOPE
    authorization_id: str = field(default="", repr=False)
    authorization_ref: str = field(default="", repr=False)
    session_uuid: str = field(default="", repr=False)
    shop_id: str = field(default="", repr=False)
    operator_id: str = field(default="", repr=False)
    manifest_sha256: str = field(default="", repr=False)
    issued_at: float = field(default=0, repr=False)
    expires_at: float = field(default=0, repr=False)
    authorization_path: Path = field(default=Path(), repr=False)
    authorization_sha256: str = field(default="", repr=False)
    manifest_path: Path = field(default=Path(), repr=False)
    project_root: Path = field(default=PROJECT_ROOT, repr=False)

    @property
    def used_path(self):
        return self.project_root / "runtime" / "authorized_reception" / (self.authorization_id + ".used")

    def check_time(self, now):
        if (type(now) not in (int, float) or not math.isfinite(now)
                or not self.issued_at <= now < self.expires_at
                or not 0 < self.expires_at - self.issued_at <= MAX_AGE_SECONDS
                or now - self.issued_at > MAX_AGE_SECONDS):
            _fail("AUTH_EXPIRED_OR_FUTURE")


def verify_manifest(path, expected_sha256, *, project_root=PROJECT_ROOT):
    """Validate the exact reviewed manifest and every project-local file."""
    manifest, raw = _read_json(path, 1024 * 1024)
    if (type(expected_sha256) is not str or not _SHA.fullmatch(expected_sha256)
            or hashlib.sha256(raw).hexdigest() != expected_sha256):
        _fail("MANIFEST_HASH_MISMATCH")
    files = manifest.get("files")
    if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1
            or type(files) is not dict or not 1 <= len(files) <= 2048
            or not REQUIRED_MANIFEST_FILES.issubset(files)):
        _fail("MANIFEST_INVALID")
    root = Path(project_root).resolve()
    for name, digest in files.items():
        if (type(name) is not str or "\\" in name or ":" in name
                or type(digest) is not str or not _SHA.fullmatch(digest)):
            _fail("MANIFEST_INVALID")
        rel = PurePosixPath(name)
        if (rel.is_absolute() or not rel.parts or any(p in {"", ".", ".."} for p in name.split("/"))):
            _fail("MANIFEST_PATH_INVALID")
        try:
            target = (root / name).resolve(strict=True)
            target.relative_to(root)
            if not target.is_file():
                _fail("MANIFEST_FILE_MISMATCH")
            hasher = hashlib.sha256()
            with target.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(chunk)
            if hasher.hexdigest() != digest:
                _fail("MANIFEST_FILE_MISMATCH")
        except (OSError, ValueError):
            _fail("MANIFEST_FILE_MISMATCH")
    return True


def load_authorization(authorization_path, manifest_path, *, project_root=PROJECT_ROOT, now=None):
    """Read an issuer-provided grant. No directories or files are created."""
    payload, raw = _read_json(authorization_path, 64 * 1024)
    if (set(payload) != _AUTH_KEYS or type(payload.get("schema_version")) is not int
            or payload["schema_version"] != 1 or type(payload.get("scope")) is not str
            or payload["scope"] != AUTH_SCOPE or type(payload.get("platform")) is not str
            or payload["platform"] != "douyin" or not _uuid(payload.get("authorization_id"))
            or not _uuid(payload.get("session_uuid"))
            or not _identifier(payload.get("shop_id")) or not _identifier(payload.get("operator_id"))
            or not _identifier(payload.get("authorization_ref"))):
        _fail("AUTH_INVALID_OR_WRONG_SCOPE")
    grant = AuthorizedStartup(
        authorization_id=payload["authorization_id"], authorization_ref=payload["authorization_ref"],
        session_uuid=payload["session_uuid"], shop_id=payload["shop_id"], operator_id=payload["operator_id"],
        manifest_sha256=payload["manifest_sha256"], issued_at=_utc(payload["issued_at"]),
        expires_at=_utc(payload["expires_at"]), authorization_path=Path(authorization_path).resolve(),
        authorization_sha256=hashlib.sha256(raw).hexdigest(), manifest_path=Path(manifest_path).resolve(),
        project_root=Path(project_root).resolve())
    grant.check_time(time.time() if now is None else now)
    if os.path.lexists(grant.used_path):
        _fail("AUTH_ALREADY_CONSUMED")
    verify_manifest(grant.manifest_path, grant.manifest_sha256, project_root=grant.project_root)
    return grant


def consume_authorization(grant, *, now=None):
    """Durably consume before arming. Partial/failed files remain blocking."""
    checked = load_authorization(grant.authorization_path, grant.manifest_path,
                                 project_root=grant.project_root, now=time.time() if now is None else now)
    if checked != grant:
        _fail("AUTH_CHANGED")
    try:
        grant.used_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(grant.used_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            # Fixed metadata only. No identity, approval text, URL or candidate.
            stream.write(b'{"schema_version":1,"consumed":true}\n')
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        _fail("AUTH_ALREADY_CONSUMED")
    except OSError:
        _fail("AUTH_CONSUMPTION_FAILED")


def revalidate_consumed_inputs(grant, *, now=None):
    """No new permit: recheck immutable approval/source inputs after fsync."""
    grant.check_time(time.time() if now is None else now)
    _, raw = _read_json(grant.authorization_path, 64 * 1024)
    if hashlib.sha256(raw).hexdigest() != grant.authorization_sha256:
        _fail("AUTH_CHANGED")
    verify_manifest(grant.manifest_path, grant.manifest_sha256, project_root=grant.project_root)


@dataclass(frozen=True)
class ArmGuard:
    ready: bool
    reason: str
    context: tuple = field(default=(), repr=False)


def arm_guard(host, grant, production_controller_type):
    """Read current held-page evidence; never navigate, write policy or arm."""
    try:
        if (getattr(host, "_disposed", True) is not False
                or getattr(host, "_host_lock_failed", True) is not False
                or getattr(host, "_host_lock", None) is None
                or host._host_lock.isLocked() is not True):
            return ArmGuard(False, "HOST_NOT_OWNED")
        sid = grant.session_uuid
        record = host.registry.get(sid)
        if (type(record) is not dict or record.get("session_id") != sid
                or record.get("platform") != "douyin" or record.get("identity_verified") is not True
                or record.get("shop_id") != grant.shop_id or record.get("user_id") != grant.operator_id):
            return ArmGuard(False, "BINDING_MISMATCH")
        if record.get("auto_reply_enabled") is not True or record.get("ai_enabled") is not True:
            return ArmGuard(False, "POLICY_NOT_ENABLED")
        controller = host.auto_controller
        if type(controller) is not production_controller_type or controller._disposed:
            return ArmGuard(False, "PRODUCTION_CONTROLLER_REQUIRED")
        if controller.is_enabled(sid):
            return ArmGuard(False, "ALREADY_ARMED")
        if host.current_session_id != sid:
            return ArmGuard(False, "TARGET_NOT_SELECTED")
        browser = host.browsers.get(sid)
        if browser is None or getattr(browser, "_disposed", True) is not False:
            return ArmGuard(False, "TARGET_NOT_OPEN")
        if (host.page_states.get(sid, (None,))[0] != "ready"
                or host.account_states.get(sid) != "verified" or browser.current_route_kind != "chat_url"):
            return ArmGuard(False, "PAGE_OR_ACCOUNT_NOT_READY")
        profile, page = browser.profile, browser.view.page()
        if (page is None or profile is None or page.profile() is not profile
                or browser._page is not page or browser.session.get("session_id") != sid
                or browser.session.get("platform") != "douyin"
                or str(Path(profile.persistentStoragePath()).resolve()) != str(Path(record["profile_dir"]).resolve())):
            return ArmGuard(False, "PAGE_NOT_OWNED")
        current_url = browser.view.url().toString()
        current = urlsplit(current_url)
        if (current.scheme != "https" or current.hostname != "im.jinritemai.com"
                or current.username or current.password or current.port not in (None, 443)
                or current.path.rstrip("/") != "/pc_seller_v2/main/workspace"):
            return ArmGuard(False, "OFFICIAL_CHAT_REQUIRED")
        capability = controller.capability(sid)
        if (type(capability) is not dict or capability.get("mode") != "send"
                or capability.get("can_send") is not True):
            return ArmGuard(False, "SEND_CAPABILITY_UNAVAILABLE")
        epoch = host._identity_epochs.get(sid, 0)
        if type(epoch) is not int or epoch < 0:
            return ArmGuard(False, "PAGE_NOT_OWNED")
        return ArmGuard(True, "READY", (browser, page, profile, epoch, current_url))
    except Exception:
        return ArmGuard(False, "GUARD_UNAVAILABLE")


class AuthorizedArmOnce:
    """UI-thread coordinator. Once stopped/attempted it can never re-arm."""

    def __init__(self, host, grant, production_controller_type, *, clock=time.monotonic,
                 wall_clock=time.time, consumer=consume_authorization):
        self.host, self.grant, self.controller_type = host, grant, production_controller_type
        self.clock, self.wall_clock, self.consumer = clock, wall_clock, consumer
        self.started = clock()
        self.finished = self.attempted = self.armed = False
        self.cancelled = False
        self.reason = "WAITING_FOR_READY"

    def stop(self):
        self.cancelled = True
        self.finished = True
        if not self.attempted:
            self.reason = "STARTUP_CANCELLED"

    def tick(self):
        if self.finished:
            return self.reason
        if self.clock() - self.started >= ARM_TIMEOUT_SECONDS:
            self.finished, self.reason = True, "STARTUP_TIMEOUT"
            return self.reason
        try:
            self.grant.check_time(self.wall_clock())
        except AuthorizationError:
            self.finished, self.reason = True, "AUTH_EXPIRED_OR_FUTURE"
            return self.reason
        guard = arm_guard(self.host, self.grant, self.controller_type)
        self.reason = guard.reason
        if not guard.ready:
            if guard.reason in {"HOST_NOT_OWNED", "BINDING_MISMATCH", "PRODUCTION_CONTROLLER_REQUIRED", "ALREADY_ARMED"}:
                self.finished = True
            return self.reason
        # Mark before filesystem/controller calls, including synchronous re-entry.
        self.attempted = self.finished = True
        held_context = guard.context
        try:
            self.consumer(self.grant, now=self.wall_clock())
            revalidate_consumed_inputs(self.grant, now=self.wall_clock())
            # Consumption performs I/O; check all live evidence again afterwards.
            guard = arm_guard(self.host, self.grant, self.controller_type)
            if (self.cancelled or self.clock() - self.started >= ARM_TIMEOUT_SECONDS
                    or not guard.ready or guard.context != held_context):
                self.reason = "CONSUMED_GUARD_CHANGED"
                return self.reason
            # Hashing the reviewed sources can take time; the grant must still
            # be fresh at the actual arming boundary, not just before that I/O.
            self.grant.check_time(self.wall_clock())
            self.host.auto_controller.set_enabled(self.grant.session_uuid, True)
            self.armed = self.host.auto_controller.is_enabled(self.grant.session_uuid) is True
            self.reason = "ARMED_ONCE" if self.armed else "CONSUMED_ARM_NOT_ENABLED"
        except AuthorizationError as exc:
            self.reason = str(exc)
        except Exception:
            # Enable may have partially succeeded. Pause through the same
            # production controller; never claim that a submitted send vanished.
            try:
                self.host.auto_controller.set_enabled(self.grant.session_uuid, False)
            except Exception:
                pass
            self.reason = "CONSUMED_ARM_FAILED"
        return self.reason


def authorized_native_class(base_type, grant, production_controller_type, timer_type):
    """Inject only the coordinator into the real component; leave its guards intact."""
    class AuthorizedNativeReceptionUI(base_type):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._authorized_startup = AuthorizedArmOnce(self, grant, production_controller_type)
            self._authorized_startup_timer = timer_type(self)
            self._authorized_startup_timer.setInterval(250)
            self._authorized_startup_timer.timeout.connect(self._authorized_startup_tick)
            # An explicit pause before readiness cancels this pending request too.
            if type(self.auto_controller) is production_controller_type:
                self.auto_controller.status_changed.connect(self._authorized_startup_status)
            self._authorized_startup_timer.start()

        def _authorized_startup_status(self, sid, kind, _text):
            if sid == grant.session_uuid and kind == "PAUSED":
                self._authorized_startup.stop()
                self._authorized_startup_timer.stop()

        def _authorized_startup_tick(self):
            prior = self._authorized_startup.reason
            reason = self._authorized_startup.tick()
            if reason != prior:
                print("authorized_reception:" + reason, flush=True)
            if self._authorized_startup.finished:
                self._authorized_startup_timer.stop()
                self._restore_auto_controls()

        def dispose(self):
            coordinator = getattr(self, "_authorized_startup", None)
            if coordinator is not None:
                coordinator.stop()
                self._authorized_startup_timer.stop()
            return super().dispose()

        def pause_native_auto(self):
            coordinator = getattr(self, "_authorized_startup", None)
            if coordinator is not None:
                coordinator.stop()
                self._authorized_startup_timer.stop()
            return super().pause_native_auto()

    return AuthorizedNativeReceptionUI


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorization-file", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args(argv)
    try:
        grant = load_authorization(args.authorization_file, args.manifest)
    except AuthorizationError as exc:
        print("authorized_reception:" + str(exc), file=sys.stderr, flush=True)
        return 2
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    # All Qt/app imports happen after authorization validation. The ordinary
    # application owns its normal mutex, initialization, window and shutdown.
    original_argv = sys.argv
    original_cwd = Path.cwd()
    native_module = None
    original_native = None
    try:
        from scripts.run_native_reception import configure_environment
        configure_environment()
        # The ordinary app still contains relative database/config paths.
        os.chdir(PROJECT_ROOT)
        app_module = importlib.import_module("app")
        if app_module._ensure_single_instance() is not True:
            print("authorized_reception:APPLICATION_ALREADY_RUNNING", file=sys.stderr, flush=True)
            return 3
        native_module = importlib.import_module("ui.native_reception")
        from PyQt6.QtCore import QTimer
        from ui.reception_production import ProductionNativeAutoReplyController
        original_native = native_module.NativeReceptionUI
        native_module.NativeReceptionUI = authorized_native_class(
            original_native, grant, ProductionNativeAutoReplyController, QTimer)
        sys.argv = [str(PROJECT_ROOT / "app.py")]
        return app_module.main()
    finally:
        sys.argv = original_argv
        if native_module is not None and original_native is not None:
            native_module.NativeReceptionUI = original_native
        os.chdir(original_cwd)


if __name__ == "__main__":
    raise SystemExit(main())
