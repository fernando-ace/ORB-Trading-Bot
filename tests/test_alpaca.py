import json

import pytest
import requests

from orb.alpaca import MarketData, collect


class Pages(MarketData):
    def __init__(self):
        self.calls = []

    def get(self, path, params):
        self.calls.append(params)
        if len(self.calls) == 2:
            raise RuntimeError("interrupted")
        return {
            "bars": {"ABC": [{"o": 1}]},
            "next_page_token": None if "page_token" in params else "b",
        }


def test_resumable_feed_specific_cache(tmp_path):
    api = Pages()
    args = (api, "minute", "sip", ["ABC"], "2020-01-01", "2020-01-03", tmp_path)
    with pytest.raises(RuntimeError):
        collect(*args)
    (manifest,) = collect(*args)
    assert [p["rows"] for p in json.loads(manifest.read_text())["pages"]] == [1, 1]
    assert api.calls[-1]["page_token"] == "b"
    assert api.calls[-1]["feed"] == "sip"
    assert collect(*args) == [manifest]
    assert len(api.calls) == 3
    manifest.with_name("00000.parquet").write_bytes(b"corruption")
    with pytest.raises(ValueError, match="integrity"):
        collect(*args)


def test_retryable_response_and_rate_limit_reuse_read_only_request(monkeypatch):
    api = MarketData.__new__(MarketData)
    api.client = requests.Session()
    monkeypatch.setattr(api, "pace", lambda: None)
    monkeypatch.setattr("orb.alpaca.time.sleep", lambda _: None)
    replies = []
    for status, body in [(200, b"{"), (429, b""), (200, b'{"bars":{}}')]:
        r = requests.Response()
        r.status_code = status
        r._content = body
        r.headers["Retry-After"] = "Wed, 21 Oct 2026 07:28:00 GMT"
        replies.append(r)

    def get(url, **kwargs):
        assert url == "https://data.alpaca.markets/v2/stocks/bars"
        assert kwargs["params"] == {"feed": "sip"}
        assert not kwargs["allow_redirects"]
        return replies.pop(0)

    monkeypatch.setattr(api.client, "get", get)
    assert api.get("/v2/stocks/bars", {"feed": "sip"}) == {"bars": {}}
    assert not replies
