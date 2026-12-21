from src.util.csv_export import write_csv_rows


def test_write_csv_rows_uses_utf8_bom(tmp_path):
    target = tmp_path / "result.csv"
    rows = [["帧", "速度"], [1, "1.5"]]
    write_csv_rows(str(target), rows)
    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert "帧,速度" in raw.decode("utf-8-sig")
    assert "1,1.5" in raw.decode("utf-8-sig")
