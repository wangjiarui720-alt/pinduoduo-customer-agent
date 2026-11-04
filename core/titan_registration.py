"""Startup policy for Titan business registration.

The normal application launch should register every account discovered from the
local account store, including accounts added after this release.  An explicit
comma-separated environment value remains available for diagnostics.  The
helper is intentionally side-effect-light so launchers and tests can share the
same blank-value semantics without importing the Qt application entrypoint.
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping


TITAN_REGISTER_ENV = "PDD_TITAN_REGISTER_SHOPS"
TITAN_REGISTER_ALL = "*"


def ensure_titan_registration_scope(
    environ: MutableMapping[str, str] | None = None,
) -> str:
    """Return and normalize the Titan registration scope.

    Empty or whitespace-only inherited values are treated as unset.  This is
    important for Windows shortcuts and service wrappers that export an empty
    variable: an empty value must not silently put the application back into
    legacy transport-only mode.  Non-empty explicit values are preserved.
    """

    env = os.environ if environ is None else environ
    value = str(env.get(TITAN_REGISTER_ENV, "") or "").strip()
    if not value:
        value = TITAN_REGISTER_ALL
        env[TITAN_REGISTER_ENV] = value
    return value

