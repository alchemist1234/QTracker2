"""Pydantic models for application settings and presets."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from qtracker.core.params import AnalysisParams, DisplaySettings


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecentEntry(_Model):
    path: str
    name: str
    opened_at: str
    source_exists: bool | None = None


class ExportDefaults(_Model):
    video_format: Literal["mp4", "mov", "avi", "webm"] = "mp4"
    video_quality: Literal["high", "medium", "low"] = "high"
    include_overlay: bool = True
    use_crop: bool = True
    data_format: Literal["csv", "json", "xlsx"] = "csv"
    include_summary: bool = True


class AppSettings(_Model):
    schema_version: int = Field(default=1, ge=1)
    language: Literal["system", "zh_CN", "en"] = "system"
    theme: Literal["system", "light", "dark"] = "system"
    cache_budget_mb: int = Field(default=512, ge=64, le=8192)
    auto_analyze_on_open: bool = False
    auto_preview: bool = True
    autosave_interval_s: int = Field(default=120, ge=30)
    default_preset: str = "default"
    log_level: Literal["INFO", "DEBUG", "WARNING"] = "INFO"
    pending_migration_notice: str = ""
    recent_projects: list[RecentEntry] = Field(default_factory=list, max_length=10)
    recent_videos: list[RecentEntry] = Field(default_factory=list, max_length=10)
    last_open_dir: str | None = None
    export_defaults: ExportDefaults = Field(default_factory=ExportDefaults)
    window_geometry: str | None = None
    window_state: str | None = None
    workspace_layout: dict[str, object] = Field(default_factory=dict)
    display_font_fallbacks: list[str] = Field(default_factory=list)
    parameter_panel_mode: Literal["simple", "expert"] = "simple"
    auto_tune_on_open: bool = False
    auto_check_updates: bool = False
    analysis_execution: Literal["auto", "thread", "process"] = "auto"


class Preset(_Model):
    schema_version: int = Field(default=1, ge=1)
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    analysis: AnalysisParams = Field(default_factory=AnalysisParams)
    display: DisplaySettings | None = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("预设名称不能为空")
        return value
