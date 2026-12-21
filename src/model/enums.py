from enum import Enum


class WorkingState(Enum):
    LOAD = 0, '加载'
    ANALYZE = 1, '分析'
    CALCULATE = 2, '计算'
    EXPORT = 3, '导出'
