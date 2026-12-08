"""冻结帧、保留策略与延迟查询。

执行边界每走一步只产出一个 ``Frame``。帧在生成时就把当时的命令、效果和
逐块快照序列化成独立文本，之后无论缓存被写、被淘汰还是被掉电清空，已经
交出的帧都不会跟着改变。批量复演、逐条检查和延迟查询因此可以直接比对。
"""

import json
from collections import OrderedDict
from dataclasses import dataclass

from .errors import InputError


def freeze(value):
    """把证据写成不共享任何可变结构的文本。"""
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=False)


@dataclass(frozen=True)
class Frame:
    """一步请求的不可变证据。

    只保留序号和冻结文本；``document`` 每次都从文本重建，调用方拿到的字典
    不会与执行器的缓存或介质共享引用。
    """

    index: int
    payload: str

    @classmethod
    def capture(cls, document):
        return cls(document['index'], freeze(document))

    def document(self):
        return json.loads(self.payload)

    def size(self):
        return len(self.payload.encode('utf-8'))


@dataclass(frozen=True)
class Retention:
    """帧保留策略。

    ``capacity is None`` 表示全部保留，``0`` 表示只向前消费不保留历史，
    正整数表示只保留最近若干帧。已淘汰的帧不能再被延迟查询取回。
    """

    capacity: int | None = None

    @classmethod
    def all(cls):
        return cls(None)

    @classmethod
    def none(cls):
        return cls(0)

    @classmethod
    def last(cls, count):
        if type(count) is not int or count < 1:
            raise ValueError('保留帧数必须是正整数。')
        return cls(count)

    def keeps(self):
        return self.capacity is None or self.capacity > 0

    def document(self):
        return {'mode': ('all' if self.capacity is None else
                         ('none' if self.capacity == 0 else 'last')),
                'frames': self.capacity}


class EvidenceLog:
    """按请求序号登记已保留的帧，便于晚些时候按序号取回。"""

    def __init__(self, retention=Retention.all()):
        self.retention = retention
        self.frames = OrderedDict()

    def record(self, frame):
        if not self.retention.keeps():
            return
        self.frames[frame.index] = frame
        if self.retention.capacity is not None:
            while len(self.frames) > self.retention.capacity:
                self.frames.popitem(last=False)

    def get(self, index):
        frame = self.frames.get(index)
        if frame is None:
            raise InputError('missing_evidence', f'第 {index} 条事件未保留。', 404)
        return frame

    def indices(self):
        return list(self.frames)

    def retained_bytes(self):
        return sum(frame.size() for frame in self.frames.values())

    def clear(self):
        self.frames.clear()
