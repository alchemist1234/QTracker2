import math
from typing import Dict, Optional, Collection, List, Tuple

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QObject, Signal

from src.view.custom_widget import TrajectoryItem, ParticleGroup, FrameLabelItem
from src.settings.settings import Settings
from src.settings.default_settings import SettingKey
from src.model.models import AnalyzeResult, VideoMetaInfo
from src.model.track_adapter import TrackSetAdapter
from qtracker.core.models import TrackSet


class AnalyzeResultModel(QAbstractTableModel):
    """
    用于TableView显示的Model
    """

    def __init__(self, data: List[AnalyzeResult] = None):
        super(AnalyzeResultModel, self).__init__()
        # 数据
        self._data: List[AnalyzeResult] = [] if data is None else data
        # 表头
        self.headers = ['帧', '时间', 'x(px)', 'y(px)', 'x(μm)', 'y(μm)', '距离', '速度', '角度']

    def rowCount(self, parent=None):
        return len(self._data)

    def columnCount(self, parent=None):
        return len(self.headers)

    def data(self, index: QModelIndex, role=None):
        if role == Qt.ItemDataRole.DisplayRole:
            return self._data[index.row()].data(index.column())

    def headerData(self, section, orientation, role=None):
        # orientation表是行或列
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]

    def reset_data(self, data: List[AnalyzeResult]):
        self.beginResetModel()
        self._data = data
        self.endResetModel()


class DataHelper(QObject):
    sig_calculate_particle = Signal(int, int)

    def __init__(self, settings: Settings):
        """
        存放所有帧的绘制Item以及轨迹数据适配器
        :param settings: 配置信息
        """
        super().__init__()
        self.settings: Settings = settings
        self.particle_positions = TrackSetAdapter(settings)
        self.adapter = self.particle_positions
        # {帧: {粒子ID: 粒子Group, ...}, ...}
        self.particle_group: Dict[int, Dict[int, ParticleGroup]] = {}
        # {帧: {粒子ID: 轨迹Item, ...}, ...}
        self.trajectory_items: Dict[int, Dict[int, TrajectoryItem]] = {}
        # {帧: FrameLabelItem, ...}
        self.frame_label_items: Dict[int, FrameLabelItem] = {}
        # {粒子ID: List[AnalyzeResult], ...}
        self.analyze_result: Dict[int, List[AnalyzeResult]] = {}

    # ----- compatibility helpers ----------------------------------------
    def load_track_set(self, track_set: TrackSet) -> None:
        """Replace all track data with a core TrackSet and rebuild item caches."""
        self.particle_positions.load_track_set(track_set)
        self.particle_group.clear()
        self.trajectory_items.clear()
        self.frame_label_items.clear()
        self.analyze_result = {}
        # Precompute items for every frame that contains observations (matches old flow).
        frames = set()
        for track in track_set:
            frames.update(int(frame) for frame in track.frames.tolist())
        for frame in sorted(frames):
            self.update_frame_items(frame)

    def _invalidate_results(self) -> None:
        self.analyze_result = {}

    # ----- editing passthroughs -----------------------------------------
    def add_particle(self, frame_index: int, particle_id: int, pos: Tuple[float, float]) -> None:
        self.particle_positions.add_particle(frame_index, particle_id, pos)
        self._invalidate_results()
        self.update_frame_items(frame_index)
        self.update_frame_items(self.particle_positions.next_frame(frame_index, particle_id))

    def add_frame_particles(self, frame_index: int, particles: Dict[int, Tuple[float, float]]) -> None:
        self.particle_positions.add_frame_particles(frame_index, particles)
        self._invalidate_results()
        self.update_frame_items(frame_index)

    def add_frame_label(self, frame_index: int) -> None:
        # Frame labels show original 1-based frame numbers
        self.frame_label_items[frame_index] = FrameLabelItem(self.settings, frame_index + 1)

    def remove_particle(self, frame_index: int, particle_id: int) -> None:
        self.particle_positions.remove_particle(frame_index, particle_id)
        self._invalidate_results()
        self.update_frame_items(frame_index)
        self.update_frame_items(self.particle_positions.next_frame(frame_index, particle_id))

    def remove_particles(self, frame_index: int, particle_ids: Collection[int]) -> None:
        updated_frames = {frame_index}
        self.particle_positions.remove_particles(frame_index, particle_ids)
        self._invalidate_results()
        for particle_id in particle_ids:
            updated_frames.add(self.particle_positions.next_frame(frame_index, particle_id))
        for frame in updated_frames:
            self.update_frame_items(frame)

    def remove_frame_particles(self, frame_index: int) -> None:
        self.particle_positions.remove_frame_particles(frame_index)
        self._invalidate_results()
        self.update_frame_items(frame_index)

    def move_particle_by(self, frame_index: int, particle_id: int, vector: Tuple[float, float]) -> None:
        self.particle_positions.move_particle_by(frame_index, particle_id, vector)
        self._invalidate_results()
        self.update_frame_items(frame_index)
        self.update_frame_items(self.particle_positions.next_frame(frame_index, particle_id))

    def move_particles_by(self, frame_index: int, particle_ids: Collection[int],
                          vector: Tuple[float, float]) -> None:
        updated_frames = {frame_index}
        self.particle_positions.move_particles_by(frame_index, particle_ids, vector)
        self._invalidate_results()
        for particle_id in particle_ids:
            updated_frames.add(self.particle_positions.next_frame(frame_index, particle_id))
        for frame in updated_frames:
            self.update_frame_items(frame)

    def combine_particles(self, particle_ids: Collection[int]) -> None:
        if particle_ids is None or len(particle_ids) == 0:
            return
        frame_index = self.particle_positions.combine_particles(particle_ids)
        self._invalidate_results()
        for frame in frame_index:
            self.update_frame_items(frame)

    # ----- item caches ---------------------------------------------------
    def update_frame_items(self, frame_index: int) -> None:
        if frame_index is not None:
            self.__update_particle_items(frame_index)
            self.__update_trajectory_items(frame_index)

    def __update_particle_items(self, frame_index: int) -> None:
        frame_particles = self.particle_positions.get_frame_particles(frame_index)
        if frame_index in self.particle_group:
            del self.particle_group[frame_index]
        frame_particle_group = {}
        for particle_id, pos in frame_particles.items():
            frame_particle_group[particle_id] = ParticleGroup(
                self.settings, particle_id, pos[0], pos[1]
            )
        self.particle_group[frame_index] = frame_particle_group

    def __update_trajectory_items(self, frame_index: int) -> None:
        particles = self.particle_positions.get_particles_before_frame(frame_index)
        if frame_index in self.trajectory_items:
            del self.trajectory_items[frame_index]
        frame_trajectory_items = {}
        for particle_id, pos_list in particles.items():
            if len(pos_list) < 2:
                continue
            pre_pos = None if len(pos_list) == 2 else pos_list[-3]
            start_pos = pos_list[-2]
            end_pos = pos_list[-1]
            pre_speed = None
            if pre_pos:
                pre_dis = math.sqrt((start_pos[0] - pre_pos[0]) ** 2 + (start_pos[1] - pre_pos[1]) ** 2)
                pre_speed = pre_dis / (start_pos[2] - pre_pos[2])
            item = TrajectoryItem(
                self.settings,
                particle_id,
                start_pos[0],
                start_pos[1],
                end_pos[0],
                end_pos[1],
                end_pos[2] - start_pos[2],
                pre_speed,
            )
            frame_trajectory_items[particle_id] = item
        self.trajectory_items[frame_index] = frame_trajectory_items

    def get_particle_items(self, frame_index: int) -> List[ParticleGroup]:
        if frame_index in self.particle_group:
            filtered_particles = self.settings.list_value(SettingKey.index_filter)
            return [item for particle_id, item in self.particle_group[frame_index].items()
                    if particle_id in filtered_particles or not filtered_particles]
        return []

    def get_trajectory_items(self, frame_index: int) -> List[TrajectoryItem]:
        if frame_index not in self.particle_group:
            return []
        filtered_particles = self.settings.list_value(SettingKey.index_filter)
        return [item for f_index, item_dict in self.trajectory_items.items() if f_index <= frame_index
                for particle_id, item in item_dict.items()
                if particle_id in filtered_particles or not filtered_particles]

    def get_frame_label_item(self, frame_index: int) -> Optional[FrameLabelItem]:
        show = self.settings.boolean_value(SettingKey.show_frame_label)
        if not show:
            return None
        item = self.frame_label_items.get(frame_index)
        if item is None:
            item = FrameLabelItem(self.settings, frame_index + 1)
            self.frame_label_items[frame_index] = item
        return item

    # ----- results -------------------------------------------------------
    def analyze(self, fps: float, scale: float) -> None:
        self.analyze_result = self.particle_positions.analyze_particle_data(fps, scale)
        self._invalidate_metrics_signal()

    def _invalidate_metrics_signal(self) -> None:
        total = len(self.analyze_result)
        self.sig_calculate_particle.emit(total, total)

    def get_analyze_result_model(self, particle_id: int) -> AnalyzeResultModel:
        return AnalyzeResultModel(
            self.analyze_result[particle_id] if particle_id in self.analyze_result else []
        )

    def get_all_particle_ids(self) -> List[int]:
        particle_ids = self.particle_positions.get_all_particle_ids()
        particle_ids.sort()
        return particle_ids

    def has_particles(self) -> bool:
        return self.particle_positions.has_particles()

    def max_particle_id(self) -> int:
        return self.particle_positions.max_particle_id()

    def clear(self) -> None:
        self.particle_positions.clear()
        self.particle_group.clear()
        self.trajectory_items.clear()
        self.frame_label_items.clear()
        self.analyze_result.clear()
