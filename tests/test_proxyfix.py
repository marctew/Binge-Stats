"""APP-STANDARD 4 (design v1.26): with trusted_proxies set, ProxyFix uses x_for=0. The scheme and host still
come from the proxy's headers, but the address never comes from X-Forwarded-For, which anyone can send."""
from flask import request

from bingestats import config
from bingestats import create_app


def test_x_forwarded_for_is_not_trusted(tmp_path):
    data = tmp_path / "data"
    config.load(str(data))                                  # writes the default config.toml
    path = data / "config.toml"
    text = path.read_text()
    assert "trusted_proxies = []" in text
    path.write_text(text.replace("trusted_proxies = []", 'trusted_proxies = ["192.168.4.122"]'))
    app = create_app(str(data), testing=True)
    seen = {}

    @app.before_request
    def _grab():
        seen.update(addr=request.remote_addr, scheme=request.scheme, host=request.host)

    app.test_client().get("/healthz", environ_base={"REMOTE_ADDR": "192.168.4.20"},
                          headers={"X-Forwarded-For": "8.8.8.8", "X-Forwarded-Proto": "https",
                                   "X-Forwarded-Host": "binge.marctew.co.uk"})
    assert seen == {"addr": "192.168.4.20", "scheme": "https", "host": "binge.marctew.co.uk"}
