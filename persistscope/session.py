"""逐步执行的复演会话：执行边界与保留边界。

会话把「执行多少步」「留下多少证据」「何时取回旧证据」与设备语义分开。
``Device`` 仍然只负责读写、落稳和掉电；会话负责推进序号、冻结帧、累计指标
并按保留策略登记事件。整段 ``replay``、逐条检查、交替推进和延迟查询都建立
在同一个会话上，所以它们看到的事件字节与身份必然一致。
"""

import threading

from .device import Device
from .errors import InputError
from .evidence import EvidenceLog, Frame, Retention
from .metrics import Metrics
from .projection import snapshot
MODEL_VERSION = 1


class Session:
    """一份独立复演的可暂停执行。

    每个会话只有一条前进方向：``step`` 消耗下一条命令，``recall`` 只读已经
    生成并由保留策略登记过的帧。执行器内部状态不再对外暴露，取到的证据都是
    生成当时冻结的副本。
    """

    def __init__(self, recording, settings, retention=Retention.all()):
        self.recording = recording
        self.settings = settings
        self.device = Device(recording, settings)
        self.retention = retention
        self.evidence = EvidenceLog(retention)
        self.metrics = Metrics()
        self.position = 0
        self.closed = False
        self._lock = threading.Lock()
        self.initial = Frame.capture({'index': 0, 'blocks': snapshot(self.device, recording.blocks)})

    def __len__(self):
        return len(self.recording.commands)

    @property
    def remaining(self):
        return len(self.recording.commands) - self.position

    @property
    def done(self):
        return self.position >= len(self.recording.commands)

    def step(self):
        """前进一条请求，返回该帧的冻结证据。

        返回值不受保留策略影响：只关心本次效果的调用即使不保留历史，也能
        拿到本次命令的事件。
        """
        with self._lock:
            self._ensure_running()
            command = self.recording.commands[self.position]
            self.position += 1
            effects = self.device.execute(command, self.position).document()
            dirty = len(self.device.cache.dirty())
            frame = Frame.capture({'index': self.position, 'command': command.document(),
                                   'epoch': self.device.epoch, 'dirty': dirty,
                                   'effects': effects,
                                   'blocks': snapshot(self.device, self.recording.blocks)})
            self.metrics.observe(dirty, effects)
            self.evidence.record(frame)
            return frame

    def advance(self, count=None):
        """连续前进若干条请求；``count`` 为 ``None`` 时走到录制末尾。"""
        if count is not None and (type(count) is not int or count < 0):
            raise InputError('bad_steps', '前进步数必须是非负整数。')
        if count is not None and count > self.remaining:
            raise InputError('bad_steps', f'只能再前进 {self.remaining} 条。')
        return [self.step() for _ in range(self.remaining if count is None else count)]

    def recall(self, index):
        """晚些时候按序号取回仍被保留的帧。"""
        with self._lock:
            if self.closed:
                raise InputError('closed_session', '会话已结束，不能再取回帧。', 404)
            if index < 1 or index > 256:
                raise InputError('bad_index', '事件序号须为 1 至 256。')
            if index > self.position:
                raise InputError('missing_evidence', f'第 {index} 条事件尚未生成。', 404)
            return self.evidence.get(index).document()

    def recall_all(self):
        """按序号返回全部已保留帧，供批量组装或对照使用。"""
        with self._lock:
            return [frame.document() for frame in self.evidence.frames.values()]

    def retained_indices(self):
        with self._lock:
            return self.evidence.indices()

    def state(self):
        with self._lock:
            return {'position': self.position, 'remaining': self.remaining,
                    'epoch': self.device.epoch, 'dirty': len(self.device.cache.dirty()),
                    'retained': len(self.evidence.frames),
                    'retained_bytes': self.evidence.retained_bytes(), 'done': self.done}

    def document(self):
        """批量结果组装：与整段复演相同的键和数组顺序，只含已保留的事件。"""
        with self._lock:
            return {'model': MODEL_VERSION, 'settings': self.settings.document(),
                    'initial': self.initial.document()['blocks'],
                    'events': [frame.document() for frame in self.evidence.frames.values()],
                    'summary': self.metrics.document()}

    def close(self):
        with self._lock:
            self.closed = True
            self.evidence.clear()

    def _ensure_running(self):
        if self.closed:
            raise InputError('closed_session', '会话已结束，不能再前进。')
        if self.done:
            raise InputError('finished_session', '录制已经执行完毕。')


def replay(recording, settings, retention=Retention.all()):
    """整段复演：走完录制，返回与旧交接件相同的证据结构。"""
    session = Session(recording, settings, retention)
    session.advance()
    return session.document()


def outcome(recording, settings):
    """只关心本次效果的整段调用：共用执行边界，但不保留逐帧历史。"""
    return replay(recording, settings, Retention.none())
