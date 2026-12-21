"""Dockable editor panels."""

from qtracker.ui.panels.calibration_panel import CalibrationPanel
from qtracker.ui.panels.display_panel import DisplayPanel
from qtracker.ui.panels.parameter_panel import ParameterPanel
from qtracker.ui.panels.particle_list_panel import ParticleListPanel
from qtracker.ui.panels.results_dock import ResultsDock
from qtracker.ui.panels.task_center import TaskCenter

__all__ = [
    "CalibrationPanel",
    "DisplayPanel",
    "ParameterPanel",
    "ParticleListPanel",
    "ResultsDock",
    "TaskCenter",
]
