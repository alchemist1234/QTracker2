import json
import subprocess
import sys

from tests.fixtures.video_factory import make_video


def test_batch_cli(tmp_path):
    make_video(tmp_path / "a.avi", width=64, height=48, frame_count=5, fps=10, pattern="blobs")
    make_video(tmp_path / "b.avi", width=64, height=48, frame_count=5, fps=10, pattern="blobs")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "output_dir": "out",
                "defaults": {"preset": "default", "outputs": ["project", "json"]},
                "jobs": [
                    {"id": "a", "video": "a.avi"},
                    {"id": "b", "video": "b.avi"},
                    {"id": "bad", "video": "missing.avi"},
                ],
            }
        ),
        encoding="utf-8",
    )
    res = subprocess.run(
        [sys.executable, "-m", "qtracker.cli", "batch", str(manifest), "--jobs", "2", "--quiet"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert res.returncode == 4, res.stdout + res.stderr
    out = tmp_path / "out"
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    by_id = {j["id"]: j for j in summary["jobs"]}
    assert by_id["a"]["status"] == "done" and by_id["b"]["status"] == "done"
    assert by_id["bad"]["status"] == "failed"
    assert (out / "a" / "a.qtrk").is_file() and (out / "a" / "a.json").is_file()
    assert (out / "summary.csv").is_file()
    # resume skips completed jobs
    res2 = subprocess.run(
        [sys.executable, "-m", "qtracker.cli", "batch", str(manifest), "--resume", "--quiet"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert res2.returncode == 4
