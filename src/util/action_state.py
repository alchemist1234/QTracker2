"""Pure helper computing which main-window actions should be enabled."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ActionAvailability:
    analyze: bool
    compute: bool
    export_video: bool
    show_result: bool


def compute_action_availability(
    *, has_video: bool, has_particles: bool, has_result: bool, has_frames: bool
) -> ActionAvailability:
    return ActionAvailability(
        analyze=has_video,
        compute=has_video and has_particles,
        export_video=has_video and has_frames,
        show_result=has_video and has_result,
    )
