import os
import logging
from typing import Tuple, List

import cv2
import numpy as np

from PySide6.QtWidgets import (QGraphicsScene, QGraphicsPixmapItem, QGraphicsSceneMouseEvent, QInputDialog, QMessageBox,
                               QLineEdit, QWidget)
from PySide6.QtGui import QPixmap, QImage, QKeyEvent, QPainter
from PySide6.QtCore import Slot, QByteArray, QBuffer, QPointF, Qt, QRectF, Signal

from src.model.qt_models import DataHelper
from src.model.enums import OperationMode
from src.view.custom_widget import CropRectItem
from src.settings.default_settings import SettingKey
from src.settings.settings import Settings
from src.util.common_util import split_indexes_text, suggest_next_particle_id
from src.util.export_util import resolve_export_format
from src.util.frame_range import next_loaded_frame

logger = logging.getLogger(__name__)


class VideoScene(QGraphicsScene):
    sig_export_start = Signal(int)
    sig_export_frame = Signal(int)
    sig_export_finish = Signal()
    sig_export_failed = Signal(str)
    sig_frame_changed = Signal(int)
    sig_calculate_particle = Signal(int, int)
    sig_mouse_move = Signal(float, float)

    def __init__(self, parent: QWidget = None, settings: Settings = None):
        super().__init__(parent)
        # 设置图形项搜索方法
        self.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.settings = settings
        # 当前操作模式
        self.mode = OperationMode.MOVE
        # 用base64存储图像数据，用QImage或者QPixmap存储内存占用过大
        self.frames_base64 = {}
        # 当前加载会话代号，用于丢弃已过期的帧
        self.session = 0
        # GraphicItem存储容器
        self.data_helper = DataHelper(self.settings)
        # 当前添加到QGraphicsScene中的粒子Item
        self.particle_items = []
        # 当前添加到QGraphicsScene中的轨迹Item
        self.trajectory_items = []
        # 当前帧
        self.current_frame_index = -1
        # 当前鼠标按下位置
        self.mouse_press_pos = QPointF()

        # 帧图像对象
        self.current_frame_item = QGraphicsPixmapItem()
        self.addItem(self.current_frame_item)

        # 帧号对象
        self.frame_label_item = None

        # 裁切框
        self.crop_item: CropRectItem = CropRectItem()
        self.addItem(self.crop_item)
        # 粒子计算完后发出信号，更新状态栏
        self.data_helper.sig_calculate_particle.connect(self.__calculate_particle)
        self.sceneRectChanged.connect(self.rect_changed)

    def set_session(self, session: int) -> None:
        """设置当前加载会话代号，用于过滤旧加载会话的残留帧。"""
        self.session = session

    def has_frames(self) -> bool:
        """是否已经加载了至少一帧图像。"""
        return bool(self.frames_base64)

    @Slot(int, np.ndarray)
    async def add_frame(self, index: int, frame: np.ndarray, session: int | None = None) -> None:
        """
        添加帧图像
        :param index: 帧ID
        :param frame: 帧数据
        :param session: 加载会话代号，与当前会话不一致时丢弃
        """
        if session is not None and session != self.session:
            return
        h, w, c = frame.shape
        img = QImage(frame.data, w, h, QImage.Format.Format_RGB888)
        await self.save_frame_base64(index, img)

    @Slot(int)
    def change_display(self, index: int) -> None:
        """
        切换帧显示
        """
        self.current_frame_index = index
        self.__change_frame_display(index)
        self.__change_trajectory_display(index)
        self.__change_particle_display(index)
        self.sig_frame_changed.emit(index)

    @Slot()
    def change_to_next_frame(self) -> None:
        """
        切换到下一帧
        """
        next_frame = next_loaded_frame(self.frames_base64.keys(), self.current_frame_index)
        if next_frame is None:
            return
        self.change_display(next_frame)

    def sorted_frame_indexes(self) -> List[int]:
        """
        当前所有帧号(顺序)
        :return: 有序帧号
        """
        frame_indexes = list(self.frames_base64.keys())
        frame_indexes.sort()
        return frame_indexes

    def __change_frame_display(self, frame_index: int) -> None:
        """
        切换图像显示
        :param frame_index: 帧ID
        """
        width, height = 0, 0
        if frame_index in self.frames_base64:
            base64 = self.frames_base64[frame_index]
            byte_arr = QByteArray(base64)
            img = QImage()
            img.loadFromData(QByteArray.fromBase64(byte_arr))
            pixmap = QPixmap.fromImage(img)
            width, height = pixmap.width(), pixmap.height()
            self.current_frame_item.setPixmap(pixmap)
        # 帧号
        if self.frame_label_item:
            self.removeItem(self.frame_label_item)
        self.frame_label_item = self.data_helper.get_frame_label_item(frame_index)
        if self.frame_label_item:
            self.frame_label_item.refresh(width, height)
            self.addItem(self.frame_label_item)

    def __change_particle_display(self, frame_index: int) -> None:
        """
        切换粒子显示
        :param frame_index: 帧ID
        """
        for item in self.particle_items:
            self.removeItem(item)
        self.particle_items = self.data_helper.get_particle_items(frame_index)
        for item in self.particle_items:
            item.refresh()
            self.addItem(item)

    def __change_trajectory_display(self, frame_index: int) -> None:
        """
        切换轨迹显示
        :param frame_index: 帧ID
        """
        for item in self.trajectory_items:
            self.removeItem(item)
        self.trajectory_items = self.data_helper.get_trajectory_items(frame_index)
        for item in self.trajectory_items:
            item.refresh()
            self.addItem(item)

    @Slot(int, list)
    def add_frame_particles(self, frame_index: int, particles: List[Tuple[int, Tuple[int, int]]]):
        """
        添加一帧所有粒子
        :param frame_index: 帧ID
        :param particles: 粒子数据, {粒子ID:(x, y),...}
        """
        particle_map = {p[0]: p[1] for p in particles}
        self.data_helper.add_frame_particles(frame_index, particle_map)
        self.data_helper.add_frame_label(frame_index)

    @Slot()
    def combine_particles(self) -> None:
        """
        合并粒子
        """
        indexes = {item.index for item in self.selectedItems() if hasattr(item, 'index')}
        if len(indexes) == 0:
            text, ok = QInputDialog.getText(None, "输入", "待合并的粒子编号(,或者空格分隔)", QLineEdit.EchoMode.Normal)
            if ok:
                indexes = split_indexes_text(text)
                self.data_helper.combine_particles(indexes)
                self.change_display(self.current_frame_index)
        else:
            self.data_helper.combine_particles(indexes)
            self.change_display(self.current_frame_index)

    @Slot(bool)
    def set_particle_visible(self, show: bool) -> None:
        """
        是否显示粒子
        :param show: 是否显示
        """
        self.settings.set_value(SettingKey.show_particle, show)
        self.change_display(self.current_frame_index)

    @Slot(bool)
    def set_mark_visible(self, show: bool) -> None:
        """
        是否显示标记
        :param show: 是否显示
        """
        self.settings.set_value(SettingKey.show_mark, show)
        self.change_display(self.current_frame_index)

    @Slot(bool)
    def set_trajectory_visible(self, show: bool) -> None:
        """
        是否显示轨迹
        :param show: 是否显示
        """
        self.settings.set_value(SettingKey.show_trajectory, show)
        self.change_display(self.current_frame_index)

    @Slot(str)
    def set_filter(self, filter_str: str) -> None:
        """
        过滤粒子显示
        :param filter_str: 过滤字符串, 支持"-"进行范围过滤，多个粒子可以使用","或者" "分割
        """
        indexes = split_indexes_text(filter_str)
        self.settings.set_value(SettingKey.index_filter, indexes)
        self.change_display(self.current_frame_index)

    def set_frame_label_visible(self, show: bool) -> None:
        """
        是否显示帧号
        :param show: 是否隐藏
        """
        self.settings.set_value(SettingKey.show_frame_label, show)
        self.change_display(self.current_frame_index)

    async def save_frame_base64(self, index: int, img: QImage):
        """
        QImage 转 Base64
        :param index: 帧号
        :param img: QImage
        :return: Base64 bytes
        """
        # quality = self.settings.int_value(default_settings.frame_quality)
        byte_arr = QByteArray()
        buffer = QBuffer(byte_arr)
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        img.save(buffer, 'jpg', 100)
        self.frames_base64[index] = byte_arr.toBase64().data()
        if index == 1:
            self.change_display(1)

    def clear_data(self) -> None:
        """
        清除所有数据
        """
        self.current_frame_index = -1
        # 通过切换帧到-1来清除Scene上的所有Item，避免把一些固有对象(比如图像Item和裁切Item)清除
        self.change_display(-1)
        self.data_helper.clear()
        self.frames_base64.clear()
        self.data_helper.clear()
        self.particle_items.clear()
        self.trajectory_items.clear()
        self.frame_label_item = None
        self.current_frame_item.setPixmap(QPixmap())

    @Slot(OperationMode)
    def update_mode(self, mode: OperationMode) -> None:
        """
        更新当前模式 MOVE/ADD/CROP
        :param mode: OperationMode
        """
        self.mode = mode

    def __calculate_particle(self, current: int, total: int) -> None:
        """
        中转粒子计算完信号
        :param current: 已计算完粒子数
        :param total: 总粒子数
        """
        self.sig_calculate_particle.emit(current, total)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        """
        鼠标按下事件
        :param event: QGraphicsSceneMouseEvent
        """
        scene_pos = event.scenePos()
        self.mouse_press_pos = scene_pos
        if self.mode == OperationMode.ADD:
            # 添加模式
            if self.current_frame_index in self.frames_base64:
                scene_point = scene_pos.toPoint()
                existing_ids = getattr(self.data_helper.particle_positions, 'particles', {}).keys()
                default_id = suggest_next_particle_id(existing_ids)
                index, ok = QInputDialog.getInt(None, '输入', '粒子编号', default_id, 1, 2147483647, 1)
                if ok:
                    self.data_helper.add_particle(self.current_frame_index, index, (scene_point.x(), scene_point.y()))
                    self.change_display(self.current_frame_index)
            else:
                QMessageBox.information(self, '提示', f'未加载视频')
        elif self.mode == OperationMode.CROP:
            # 裁切模式
            if event.buttons() == Qt.MouseButton.LeftButton:
                self.crop_item.setX(scene_pos.x())
                self.crop_item.setY(scene_pos.y())
                # self.crop_item.setRect(QRectF(scene_pos, scene_pos))
                self.crop_item.setRect(QRectF(0, 0, 0, 0))
                self.crop_item.setVisible(True)
            if event.buttons() == Qt.MouseButton.RightButton:
                self.crop_item.setRect(QRectF(0, 0, 0, 0))
                self.crop_item.setVisible(False)
        super(VideoScene, self).mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        """
        鼠标松开事件
        :param event: QGraphicsSceneMouseEvent
        """
        pos = event.scenePos()
        # 移动距离
        moved = pos - self.mouse_press_pos
        # 如果有移动距离，并且有所选对象，进行移动
        if moved.manhattanLength() > 0:
            selected = self.selectedItems()
            particle_ids = {item.index for item in selected if hasattr(item, 'index')}
            if len(particle_ids) > 0:
                # 所有选中的粒子ID
                self.data_helper.move_particles_by(self.current_frame_index, particle_ids, (moved.x(), moved.y()))
                self.data_helper.update_frame_items(self.current_frame_index)
                # 这里更新不能调用self.change_display(), 会导致selectedItems清空, 下次移动时坐标会变成(0, 0)
                self.__change_trajectory_display(self.current_frame_index)

        super(VideoScene, self).mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        """
        鼠标移动事件
        :param event: QGraphicsSceneMouseEvent
        """
        scene_pos = event.scenePos()
        self.sig_mouse_move.emit(scene_pos.x(), scene_pos.y())
        if self.mode == OperationMode.CROP:
            # 裁切模式下左键拖拽，绘制裁切框
            if event.buttons() == Qt.MouseButton.LeftButton:
                # 因导出的时候为避免将裁切边框显示出来，将裁切范围左、上位置缩小了1像素，所以在绘制边框时扩大1像素
                left = min(self.mouse_press_pos.x(), scene_pos.x()) - 1
                right = max(self.mouse_press_pos.x(), scene_pos.x())
                top = min(self.mouse_press_pos.y(), scene_pos.y()) - 1
                bottom = max(self.mouse_press_pos.y(), scene_pos.y())
                # 避免边框超出图片边界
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
        """
        键盘事件
        :param event: QKeyEvent
        """
        if event.key() == Qt.Key.Key_Delete:
            # 按下删除键
            if len(self.selectedItems()) > 0:
                # 所有选中的粒子ID
                particle_ids = {item.index for item in self.selectedItems()}
                self.data_helper.remove_particles(self.current_frame_index, particle_ids)
                self.change_display(self.current_frame_index)
        super(VideoScene, self).keyPressEvent(event)

    @Slot(str, int)
    def export(self, file_path: str, fps: int) -> None:
        """
        视频导出，支持裁切
        :param file_path: 导出文件位置
        :param fps: 帧率
        """
        indexes = self.sorted_frame_indexes()
        if not indexes:
            self.sig_export_failed.emit('没有可导出的视频帧，请先加载视频')
            return
        try:
            ext, fourcc = resolve_export_format(file_path)
        except ValueError as exc:
            self.sig_export_failed.emit(str(exc))
            return

        # 获取图像高、宽，以及需要保存的区域
        if self.crop_item and self.crop_item.rect().width() > 0 and self.crop_item.rect().height() > 0:
            img_width = int(self.crop_item.rect().width())
            img_height = int(self.crop_item.rect().height())
            rect = self.crop_item.mapRectToScene(self.crop_item.rect())
            source = QRectF(rect.x() + 1, rect.y() + 1, img_width - 1, img_height - 1)
        else:
            img_width = self.current_frame_item.pixmap().width()
            img_height = self.current_frame_item.pixmap().height()
            source = QRectF(0, 0, img_width, img_height)

        temp_path = os.path.join(
            os.path.dirname(file_path),
            f"{os.path.splitext(os.path.basename(file_path))[0]}.part{ext}",
        )
        writer = None
        try:
            if img_width <= 0 or img_height <= 0:
                raise ValueError('没有可导出的图像')
            writer = cv2.VideoWriter()
            opened = writer.open(temp_path, cv2.VideoWriter_fourcc(*fourcc), fps, (img_width, img_height), True)
            if not opened or not writer.isOpened():
                raise RuntimeError('无法创建视频写入器，请检查输出路径与编码支持')

            self.sig_export_start.emit(indexes[-1])
            painter = QPainter()

            # 逐帧导出到临时文件，全部成功后再替换目标文件
            for frame in indexes:
                self.change_display(frame)
                img = QImage(img_width, img_height, QImage.Format.Format_ARGB32)
                painter.begin(img)
                try:
                    self.render(painter, source=source)
                finally:
                    painter.end()
                shape = (img.height(), img.bytesPerLine() * 8 // img.depth(), 4)
                ptr = img.bits()
                arr = np.array(ptr, dtype=np.uint8).reshape(shape)
                arr = arr[..., :3]
                writer.write(arr)
                self.sig_export_frame.emit(frame)

            writer.release()
            writer = None
            os.replace(temp_path, file_path)
            self.sig_export_finish.emit()
        except Exception as exc:
            logger.exception('导出视频失败: %s', file_path)
            self.sig_export_failed.emit(f'导出失败：{exc}')
        finally:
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
        """
        显示设置更新后, 刷新item显示
        """
        self.change_display(self.current_frame_index)

    @Slot(QRectF)
    def rect_changed(self, value):
        if self.current_frame_item.pixmap().rect():
            self.setSceneRect(self.current_frame_item.pixmap().rect())
