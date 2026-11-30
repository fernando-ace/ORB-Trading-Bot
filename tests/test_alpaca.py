import json

import pytest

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
