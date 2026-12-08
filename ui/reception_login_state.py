"""Login state observed on the owned merchant page."""


def has_confirmed_login_expiry(browser, epoch, session):
    """Only the same page, identity epoch, shop and operator can attest expiry."""
    scope = getattr(browser, "_sidebar_expired_login", None)
    if type(scope) is not tuple or scope[1:] != (epoch, session.get("shop_id"), session.get("user_id")):
        return False
    try:
        return scope[0] is browser.view.page()
    except (AttributeError, RuntimeError):
        return False  # The widget may be closing while the sidebar refreshes.
