"""P0 golden snapshot tests: detect/track outputs must match the frozen baseline."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from tests.fixtures.p0_golden import (
    detection_cases,
    detection_snapshot,
    tracking_cases,
    tracking_snapshot,
)

GOLDEN_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "golden"


def _load(name: str) -> dict:
    path = GOLDEN_DIR / name
    assert path.is_file(), f"missing golden snapshot: {path}; regenerate with tools/bench/generate_p0_golden.py"
    return json.loads(path.read_text(encoding="utf-8"))


def test_detection_matches_p0_golden():
    golden = _load("p0_detection.json")
    current = detection_snapshot()
    assert set(golden) == set(current)
    for name, expected in golden.items():
        actual = current[name]
        assert actual["frame"] == expected["frame"], name
        for key in ("xs", "ys"):
            np.testing.assert_allclose(
                np.asarray(actual[key], dtype=np.float64),
                np.asarray(expected[key], dtype=np.float64),
                rtol=0.0,
                atol=1e-4,
                err_msg=f"{name}.{key}",
            )
        for key in ("areas", "intensities"):
            np.testing.assert_allclose(
                np.asarray(actual[key], dtype=np.float64),
                np.asarray(expected[key], dtype=np.float64),
                rtol=0.0,
                atol=1e-4,
                err_msg=f"{name}.{key}",
            )
        assert actual["mask_sha256"] == expected["mask_sha256"], f"{name}.mask"
        assert actual["elapsed_ms_positive"] == expected["elapsed_ms_positive"], name
        for key, value in expected["counts"].items():
            assert actual["counts"].get(key) == value, f"{name}.counts[{key}]"


def test_tracking_matches_p0_golden():
    golden = _load("p0_tracking.json")
    current = tracking_snapshot()
    assert set(golden) == set(current)
    for name, expected in golden.items():
        actual = current[name]
        assert actual["next_id"] == expected["next_id"], name
        assert actual["stats"] == expected["stats"], name
        got_tracks = {item["id"]: item for item in actual["tracks"]}
        exp_tracks = {item["id"]: item for item in expected["tracks"]}
        assert set(got_tracks) == set(exp_tracks), f"{name}.track_ids"
        for track_id, exp in exp_tracks.items():
            got = got_tracks[track_id]
            assert got["frames"] == exp["frames"], f"{name}.{track_id}.frames"
            assert got["sources"] == exp["sources"], f"{name}.{track_id}.sources"
            for key in ("xs", "ys"):
                np.testing.assert_allclose(
                    np.asarray(got[key], dtype=np.float64),
                    np.asarray(exp[key], dtype=np.float64),
                    rtol=0.0,
                    atol=2e-5,
                    err_msg=f"{name}.{track_id}.{key}",
                )
        # Exact reproducibility between repeated runs as well.
        assert {c["name"] for c in tracking_cases()} == set(golden)


@pytest.mark.parametrize("case", detection_cases(), ids=lambda c: c["name"])
def test_detection_golden_cases_are_deterministic(case):
    from qtracker.core.detection import DetectionPipeline

    pipeline = DetectionPipeline(case["params"])
    first = pipeline.detect(case["frame"], case["frame_index"], roi=case["roi"])
    second = pipeline.detect(case["frame"], case["frame_index"], roi=case["roi"])
    assert np.array_equal(first.xs, second.xs)
    assert np.array_equal(first.ys, second.ys)
    assert np.array_equal(first.areas, second.areas)
    assert np.array_equal(first.intensities, second.intensities)
