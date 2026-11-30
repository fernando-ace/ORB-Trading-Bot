"""Verify cold-start selected-path parity against a complete SIP minute panel."""

import json
from pathlib import Path

import pandas as pd

from orb.storage import digest, write_json


def main() -> None:
    full = Path("data/full_parity")
    selected = Path("data/selected_parity/results")
    full_receipt = full / "result.json"
    selected_receipt = Path("data/selected_parity.json")
    shards = sorted(full.glob("*/complete.json"))
    assert len(shards) == json.loads(full_receipt.read_text())["sessions"]
    partial = json.loads(selected_receipt.read_text())
    found = {}
    for name, dates in (
        ("daily", ["date", "model"]),
        ("trades", ["date", "model", "symbol"]),
    ):
        b = selected / f"{name}.parquet"
        assert digest(b) == partial["files"][str(b)]
        values = []
        for receipt in shards:
            f = receipt.parent / b.name
            assert digest(f) == json.loads(receipt.read_text())["outputs"][b.name]
            values.append(pd.read_parquet(f))
        left, right = pd.concat(values), pd.read_parquet(b)
        left = (
            left[left.model.isin(right.model)].sort_values(dates).reset_index(drop=True)
        )
        right = right.sort_values(dates).reset_index(drop=True)
        columns = right.columns.intersection(left.columns)
        assert len(columns) and len(left) > 0
        pd.testing.assert_frame_equal(
            left[columns],
            right[columns],
            check_exact=False,
            rtol=1e-10,
            atol=1e-12,
            check_dtype=False,
        )
        found[name] = {"rows": len(left), "columns": columns.tolist()}
    write_json(
        Path("evidence/selected_parity.json"),
        {
            "first": shards[0].parent.name,
            "last": shards[-1].parent.name,
            "full_receipt_sha256": digest(full_receipt),
            "selected_receipt_sha256": digest(selected_receipt),
            "rtol": 1e-10,
            "atol": 1e-12,
            "matched": found,
        },
    )


if __name__ == "__main__":
    main()
