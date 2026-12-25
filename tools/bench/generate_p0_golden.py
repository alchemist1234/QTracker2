"""Generate deterministic P0 golden snapshots from the current implementation.

Run once before behavior-preserving hot-path changes (and again only for an
explicitly intended behavior change):

    uv run python tools/bench/generate_p0_golden.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.fixtures.p0_golden import detection_snapshot, tracking_snapshot


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Generate P0 golden snapshots")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "tests" / "fixtures" / "golden",
    )
    args = parser.parse_args(argv)
    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    detection = detection_snapshot()
    tracking = tracking_snapshot()
    det_path = out_dir / "p0_detection.json"
    track_path = out_dir / "p0_tracking.json"
    det_path.write_text(
        json.dumps(detection, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    track_path.write_text(
        json.dumps(tracking, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {det_path} ({len(detection)} cases, {det_path.stat().st_size} bytes)")
    print(f"wrote {track_path} ({len(tracking)} cases, {track_path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
