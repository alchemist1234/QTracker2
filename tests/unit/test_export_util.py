import pytest

from src.util.export_util import resolve_export_format


def test_export_extension_is_case_insensitive():
    assert resolve_export_format("clip.AVI") == (".avi", "XVID")
    assert resolve_export_format("clip.Mp4") == (".mp4", "X264")


@pytest.mark.parametrize("name", ["clip.mov", "clip", "clip.unknown"])
def test_export_extension_rejects_unsupported(name):
    with pytest.raises(ValueError):
        resolve_export_format(name)
