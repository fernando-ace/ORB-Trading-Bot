import pytest

from orb.alias_replay import replacements

CATALOG = [
    {"snapshot_symbol": "BKNG", "historical_symbol": "PCLN", "before": "2018-02-27"}
]


def test_old_identifier_only_before_effective_date_and_when_member():
    assert replacements(CATALOG, {"BKNG", "PCLN"}, "2018-02-26") == {"BKNG": "PCLN"}
    assert not replacements(CATALOG, {"BKNG"}, "2018-02-27")
    assert not replacements(CATALOG, {"OTHER"}, "2018-02-26")


def test_duplicate_historical_security_across_two_replacements_is_rejected():
    catalog = CATALOG + [
        {
            "snapshot_symbol": "OTHER",
            "historical_symbol": "PCLN",
            "before": "2018-02-27",
        }
    ]
    with pytest.raises(ValueError, match="Conflicting historical tickers"):
        replacements(catalog, {"OTHER", "BKNG"}, "2018-02-26")
