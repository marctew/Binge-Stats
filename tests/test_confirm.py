"""Settings' API tokens and Webhooks cards ask before Revoke, New secret and Delete (DESIGN-SPEC 7.10):
the forms keep data-confirm, and every page loads Design Uniformity's confirm.js, which handles it
(copied in by the design updater to static/design/)."""
import re
from pathlib import Path

from bingestats.services import api_tokens, webhooks

STATIC = Path(__file__).resolve().parent.parent / "bingestats" / "static"


def test_settings_confirms_are_handled(logged_in, app_conn):
    api_tokens.create(app_conn, "PC panel", "read")
    webhooks.create(app_conn, "Docket", "https://docket.example/hook")
    html = logged_in.get("/settings").get_data(as_text=True)

    confirms = re.findall(r'<form[^>]*data-confirm="([^"]+)"', html)
    assert any(c.startswith("Revoke PC panel?") for c in confirms)
    assert any(c.startswith("Give Docket a new secret?") for c in confirms)
    assert "Delete the Docket webhook?" in confirms

    # Design Uniformity's confirm.js handles data-confirm, loaded by base.html on every page.
    assert re.search(r'<script src="/static/design/confirm\.js[^"]*" defer>', html)
    assert (STATIC / "design" / "confirm.js").is_file()
    # The stopgap that stood in for it in app.js is gone, so only one handler asks.
    assert "dataset.confirm" not in (STATIC / "js" / "app.js").read_text()
    # No inline handlers.
    assert not re.search(r"\sonsubmit=|\sonclick=", html)
