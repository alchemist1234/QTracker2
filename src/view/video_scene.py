import logging
import os
from typing import List, Tuple

import cv2
import numpy as np

from PySide6.QtWidgets import (
    QGraphicsScene,
    QGraphicsPixmapItem,
    QGraphicsSceneMouseEvent,
    QInputDialog,
    QMessageBox,
    QWidget,
)
from PySide6.QtGui import QPixmap, QImage, QKeyEvent, QPainter
from PySide6.QtCore import Slot, QPointF, Qt, QRectF, Signal

from src.model.qt_models import DataHelper
from src.model.enums import OperationMode
from src.view.custom_widget import CropRectItem
from src.settings.default_settings import SettingKey
from src.settings.settings import Settings
from src.util.common_util import split_indexes_text, suggest_next_particle_id
from src.util.export_util import resolve_export_format
from qtracker.core.video.source import create_source

logger = logging.getLogger(__name__)


class VideoScene(QGraphicsScene):
    sig_export_start = Signal(int)
    sig_export_frame = Signal(int)
    sig_export_finish = Signal()
    sig_export_failed = Signal(str)
    sig_frame_changed = Signal(int)
    sig_calculate_particle = Signal(int, int)
    sig_mouse_move = Signal(float, float)
    sig_frame_error = Signal(str)

    def __init__(self, parent: QWidget = None, settings: Settings = None):
        super().__init__(parent)
        self.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.settings = settings
        self.mode = OperationMode.MOVE
        self.frame_provider = None
        # core 0-based frame indices used internally (UI slider/label maps +1)
        self.current_frame_index = -1  # requested target frame
        self.displayed_frame_index = -1  # frame currently shown in scene
        self.frame_count = 0
        self.data_helper = DataHelper(self.settings)
        self.particle_items = []
        self.trajectory_items = []
        self.mouse_press_pos = QPointF()

        self.current_frame_item = QGraphicsPixmapItem()
        self.addItem(self.current_frame_item)
        self.frame_label_item = None
        self.crop_item: CropRectItem = CropRectItem()
        self.addItem(self.crop_item)
        self.data_helper.sig_calculate_particle.connect(self.__calculate_particle)
        self.sceneRectChanged.connect(self.rect_changed)

    # ----- provider / frame display -------------------------------------
    def set_frame_provider(self, provider) -> None:
        if self.frame_provider is not None:
            try:
                self.frame_provider.sig_frame_ready.disconnect(self._on_frame_ready)
                self.frame_provider.sig_frame_failed.disconnect(self._on_frame_failed)
            except Exception:
                pass
        self.frame_provider = provider
        if provider is not None:
            provider.sig_frame_ready.connect(self._on_frame_ready)
            provider.sig_frame_failed.connect(self._on_frame_failed)

    def set_frame_count(self, frame_count: int) -> None:
        self.frame_count = max(0, int(frame_count or 0))

    def has_frames(self) -> bool:
        return self.frame_count > 0

    def _active_frame_index(self) -> int:
        if self.displayed_frame_index >= 0:
            return self.displayed_frame_index
        return self.current_frame_index

    def change_display(self, index: int) -> None:
        """Request a core 0-based frame; image/items update asynchronously when ready."""
        if index is None or index < 0:
            self.current_frame_index = -1 if index is None else int(index)
            self.sig_frame_changed.emit(int(self.current_frame_index))
            return
        self.current_frame_index = int(index)
        self.sig_frame_changed.emit(self.current_frame_index)
        if self.frame_provider is not None:
            self.frame_provider.request_frame(self.current_frame_index)

    @Slot(int, int, object)
    def _on_frame_ready(self, index: int, generation: int, frame: np.ndarray) -> None:
        if self.frame_provider is not None and generation != self.frame_provider.generation:
            return
        if index != self.current_frame_index:
            return
        self._apply_frame_image(index, frame)

    @Slot(int, int, str)
    def _on_frame_failed(self, index: int, generation: int, message: str) -> None:
        if self.frame_provider is not None and generation != self.frame_provider.generation:
            return
        logger.warning("帧加载失败: frame=%s, %s", index, message)
        self.sig_frame_error.emit(f"帧 {index + 1} 加载失败：{message}")

    def _apply_frame_image(self, index: int, rgb: np.ndarray) -> None:
        array = np.ascontiguousarray(rgb)
        h, w, _ = array.shape
        image = QImage(array.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(image)
        self.current_frame_item.setPixmap(pixmap)
        self.displayed_frame_index = int(index)
        self.setSceneRect(QRectF(0, 0, w, h))
        if self.frame_label_item:
            self.removeItem(self.frame_label_item)
            self.frame_label_item = None
        label = self.data_helper.get_frame_label_item(int(index))
        if label:
            label.refresh(w, h)
            self.addItem(label)
            self.frame_label_item = label
        self.__change_trajectory_display(int(index))
        self.__change_particle_display(int(index))

    def show_frame_sync(self, core_frame: int, rgb: np.ndarray) -> None:
        """Synchronously set background image + items (used by synchronous export)."""
        self.current_frame_index = int(core_frame)
        self._apply_frame_image(int(core_frame), rgb)

    def change_to_next_frame(self) -> None:
        if self.frame_count <= 0:
            return
        current = self.current_frame_index if self.current_frame_index >= 0 else -1
        next_frame = current + 1
        if next_frame >= self.frame_count:
            next_frame = 0
        self.change_display(next_frame)

    def _reload_current_items(self) -> None:
        frame = self.displayed_frame_index
        if frame >= 0:
            self.__change_trajectory_display(frame)
            self.__change_particle_display(frame)

    def __change_particle_display(self, frame_index: int) -> None:
        for item in self.particle_items:
            self.removeItem(item)
        self.particle_items = self.data_helper.get_particle_items(frame_index)
        for item in self.particle_items:
            item.refresh()
            self.addItem(item)

    def __change_trajectory_display(self, frame_index: int) -> None:
        for item in self.trajectory_items:
            self.removeItem(item)
        self.trajectory_items = self.data_helper.get_trajectory_items(frame_index)
        for item in self.trajectory_items:
            item.refresh()
            self.addItem(item)

    @Slot(int, list)
    def add_frame_particles(self, frame_index: int, particles: List[Tuple[int, Tuple[int, int]]]):
        particle_map = {p[0]: p[1] for p in particles}
        self.data_helper.add_frame_particles(frame_index, particle_map)
        self.data_helper.add_frame_label(frame_index)
        self._reload_current_items()

    @Slot()
    def combine_particles(self) -> None:
        indexes = {item.index for item in self.selectedItems() if hasattr(item, 'index')}
        if len(indexes) == 0:
            text, ok = QInputDialog.getText(None, "输入", "待合并的粒子编号(,或者空格分隔)")
            if ok:
                indexes = split_indexes_text(text)
                self.data_helper.combine_particles(indexes)
                self._reload_current_items()
        else:
            self.data_helper.combine_particles(indexes)
            self._reload_current_items()

    @Slot(bool)
    def set_particle_visible(self, show: bool) -> None:
        self.settings.set_value(SettingKey.show_particle, show)
        self._reload_current_items()

    @Slot(bool)
    def set_mark_visible(self, show: bool) -> None:
        self.settings.set_value(SettingKey.show_mark, show)
        self._reload_current_items()

    @Slot(bool)
    def set_trajectory_visible(self, show: bool) -> None:
        self.settings.set_value(SettingKey.show_trajectory, show)
        self._reload_current_items()

    @Slot(str)
    def set_filter(self, filter_str: str) -> None:
        indexes = split_indexes_text(filter_str)
        self.settings.set_value(SettingKey.index_filter, indexes)
        self._reload_current_items()

    def set_frame_label_visible(self, show: bool) -> None:
        self.settings.set_value(SettingKey.show_frame_label, show)
        self.refresh_items()

    def clear_data(self) -> None:
        self.current_frame_index = -1
        self.displayed_frame_index = -1
        self.frame_count = 0
        for item in self.particle_items:
            self.removeItem(item)
        self.particle_items.clear()
        for item in self.trajectory_items:
            self.removeItem(item)
        self.trajectory_items.clear()
        if self.frame_label_item:
            self.removeItem(self.frame_label_item)
            self.frame_label_item = None
        self.data_helper.clear()
        self.current_frame_item.setPixmap(QPixmap())
        self.setSceneRect(QRectF())

    @Slot(OperationMode)
    def update_mode(self, mode: OperationMode) -> None:
        self.mode = mode

    def __calculate_particle(self, current: int, total: int) -> None:
        self.sig_calculate_particle.emit(current, total)

    # ----- interaction ---------------------------------------------------
    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        scene_pos = event.scenePos()
        self.mouse_press_pos = scene_pos
        frame = self._active_frame_index()
        if self.mode == OperationMode.ADD:
            if self.displayed_frame_index >= 0:
                scene_point = scene_pos.toPoint()
                default_id = suggest_next_particle_id(
                    range(1, self.data_helper.max_particle_id() + 1)
                )
                index, ok = QInputDialog.getInt(None, '输入', '粒子编号', default_id, 1, 2147483647, 1)
                if ok:
                    self.data_helper.add_particle(frame, index, (float(scene_point.x()), float(scene_point.y())))
                    self._reload_current_items()
            else:
                QMessageBox.information(self, '提示', '未加载视频')
        elif self.mode == OperationMode.CROP:
            if event.buttons() == Qt.MouseButton.LeftButton:
                self.crop_item.setX(scene_pos.x())
                self.crop_item.setY(scene_pos.y())
                self.crop_item.setRect(QRectF(0, 0, 0, 0))
                self.crop_item.setVisible(True)
            if event.buttons() == Qt.MouseButton.RightButton:
                self.crop_item.setRect(QRectF(0, 0, 0, 0))
                self.crop_item.setVisible(False)
        super(VideoScene, self).mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        pos = event.scenePos()
        moved = pos - self.mouse_press_pos
        frame = self.displayed_frame_index
        if moved.manhattanLength() > 0 and frame >= 0:
            selected = self.selectedItems()
            particle_ids = {item.index for item in selected if hasattr(item, 'index')}
            if len(particle_ids) > 0:
                self.data_helper.move_particles_by(frame, particle_ids, (moved.x(), moved.y()))
                self.data_helper.update_frame_items(frame)
                self.__change_trajectory_display(frame)
        super(VideoScene, self).mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        scene_pos = event.scenePos()
        self.sig_mouse_move.emit(scene_pos.x(), scene_pos.y())
        if self.mode == OperationMode.CROP:
            if event.buttons() == Qt.MouseButton.LeftButton:
                left = min(self.mouse_press_pos.x(), scene_pos.x()) - 1
                right = max(self.mouse_press_pos.x(), scene_pos.x())
                top = min(self.mouse_press_pos.y(), scene_pos.y()) - 1
                bottom = max(self.mouse_press_pos.y(), scene_pos.y())
                top = max(-1.0, top)
                left = max(-1.0, left)
                right = min(self.current_frame_item.pixmap().width() * 1.0, right)
                bottom = min(self.current_frame_item.pixmap().height() * 1.0, bottom)
                self.crop_item.setX(left)
                self.crop_item.setY(top)
                self.crop_item.setRect(QRectF(0, 0, right - left, bottom - top))
        else:
            super(VideoScene, self).mouseMoveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Delete:
            frame = self.displayed_frame_index
            if len(self.selectedItems()) > 0 and frame >= 0:
                particle_ids = {item.index for item in self.selectedItems() if hasattr(item, 'index')}
                self.data_helper.remove_particles(frame, particle_ids)
                self._reload_current_items()
        super(VideoScene, self).keyPressEvent(event)

    # ----- export --------------------------------------------------------
    @Slot(str, int)
    def export(self, file_path: str, fps: int) -> None:
        """Export video using an independent sequential decoder (synchronous, v3.2)."""
        if self.frame_provider is None or self.frame_provider.source_path is None:
            self.sig_export_failed.emit('没有可导出的视频，请先打开视频')
            return
        source_path = self.frame_provider.source_path
        meta = self.frame_provider.meta
        if meta is None:
            self.sig_export_failed.emit('没有可导出的视频，请先打开视频')
            return
        try:
            ext, fourcc = resolve_export_format(file_path)
        except ValueError as exc:
            self.sig_export_failed.emit(str(exc))
            return

        if self.crop_item and self.crop_item.rect().width() > 0 and self.crop_item.rect().height() > 0:
            img_width = int(self.crop_item.rect().width())
            img_height = int(self.crop_item.rect().height())
            rect = self.crop_item.mapRectToScene(self.crop_item.rect())
            source_rect = QRectF(rect.x() + 1, rect.y() + 1, img_width - 1, img_height - 1)
        else:
            img_width = int(meta.width)
            img_height = int(meta.height)
            source_rect = QRectF(0, 0, img_width, img_height)

        temp_path = os.path.join(
            os.path.dirname(file_path),
            f"{os.path.splitext(os.path.basename(file_path))[0]}.part{ext}",
        )
        writer = None
        video_source = None
        try:
            if img_width <= 0 or img_height <= 0:
                raise ValueError('没有可导出的图像')
            writer_fps = float(fps) if fps and float(fps) > 0 else 10.0
            writer = cv2.VideoWriter()
            opened = writer.open(temp_path, cv2.VideoWriter_fourcc(*fourcc), writer_fps, (img_width, img_height), True)
            if not opened or not writer.isOpened():
                raise RuntimeError('无法创建视频写入器，请检查输出路径与编码支持')

            video_source = create_source(source_path)
            if video_source.meta.frame_count is not None:
                total_frames = int(video_source.meta.frame_count)
            else:
                total_frames = int(video_source.ensure_index().frame_count)
            if total_frames <= 0:
                raise RuntimeError('没有可导出的视频帧')
            self.sig_export_start.emit(total_frames)
            painter = QPainter()
            for frame in video_source.frames(0, total_frames):
                self.show_frame_sync(frame.index, frame.rgb)
                img = QImage(img_width, img_height, QImage.Format.Format_ARGB32)
                painter.begin(img)
                try:
                    self.render(painter, source=source_rect)
                finally:
                    painter.end()
                shape = (img.height(), img.bytesPerLine() * 8 // img.depth(), 4)
                arr = np.array(img.bits(), dtype=np.uint8).reshape(shape)
                arr = arr[..., :3]
                writer.write(arr)
                self.sig_export_frame.emit(frame.index + 1)

            writer.release()
            writer = None
            os.replace(temp_path, file_path)
            self.sig_export_finish.emit()
        except Exception as exc:
            logger.exception('导出视频失败: %s', file_path)
            self.sig_export_failed.emit(f'导出失败：{exc}')
        finally:
            if video_source is not None:
                try:
                    video_source.close()
                except Exception:
                    pass
            if writer is not None:
                try:
                    writer.release()
                except Exception:
                    logger.exception('释放视频写入器失败')
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    logger.warning('无法清理导出临时文件: %s', temp_path)

    def refresh_items(self) -> None:
        """Refresh overlay items after display settings or track data changes."""
        if self.current_frame_index is None or self.current_frame_index < 0:
            return
        if self.frame_provider is not None:
            cached = self.frame_provider.get_cached(self.current_frame_index)
            if cached is not None:
                self._apply_frame_image(self.current_frame_index, cached)
                return
            self.frame_provider.request_frame(self.current_frame_index)
        elif self.displayed_frame_index >= 0:
            self._reload_current_items()

    @Slot(QRectF)
    def rect_changed(self, value):
        if self.current_frame_item.pixmap().rect():
            self.setSceneRect(self.current_frame_item.pixmap().rect())
