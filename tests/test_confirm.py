"""Settings' API tokens and Webhooks cards ask before Revoke, New secret and Delete (DESIGN-SPEC 7.10):
the forms keep data-confirm, and the page loads the script that handles it (static/js/app.js)."""
import re
from pathlib import Path

from bingestats.services import api_tokens, webhooks

APP_JS = Path(__file__).resolve().parent.parent / "bingestats" / "static" / "js" / "app.js"


def test_settings_confirms_are_handled(logged_in, app_conn):
    api_tokens.create(app_conn, "PC panel", "read")
    webhooks.create(app_conn, "Docket", "https://docket.example/hook")
    html = logged_in.get("/settings").get_data(as_text=True)

    confirms = re.findall(r'<form[^>]*data-confirm="([^"]+)"', html)
    assert any(c.startswith("Revoke PC panel?") for c in confirms)
    assert any(c.startswith("Give Docket a new secret?") for c in confirms)
    assert "Delete the Docket webhook?" in confirms

    # The handler is in app.js, loaded by base.html on every page, Settings included.
    assert re.search(r'<script src="/static/js/app\.js[^"]*" defer>', html)
    js = APP_JS.read_text()
    assert 'addEventListener("submit"' in js and "dataset.confirm" in js
    assert "window.confirm(" not in js and not re.search(r"[^.\w]confirm\(", js)
    # No inline handlers: the page's confirms come only from the delegated listener.
    assert not re.search(r"\sonsubmit=|\sonclick=", html)
