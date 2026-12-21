"""Shared fixtures for tests."""

from __future__ import annotations

from src.settings.default_settings import SettingKey, SettingItem


class DefaultSettings:
    """Stands in for Settings without touching QSettings."""

    def __init__(self, overrides: dict[SettingKey, object] | None = None):
        self.overrides = dict(overrides or {})

    def value(self, key: SettingKey):
        if key in self.overrides:
            return self.overrides[key]
        item: SettingItem = key.value
        return item.default_value

    def int_value(self, key: SettingKey) -> int:
        return int(self.value(key))

    def float_value(self, key: SettingKey) -> float:
        return float(self.value(key))

    def boolean_value(self, key: SettingKey) -> bool:
        value = self.value(key)
        if isinstance(value, str):
            return value.lower() == "true"
        return bool(value)

    def list_value(self, key: SettingKey) -> list:
        value = self.value(key)
        if isinstance(value, list):
            return value
        return [value]

    def str_value(self, key: SettingKey) -> str:
        return str(self.value(key))

    def set_value(self, key: SettingKey, value) -> None:
        self.overrides[key] = value
