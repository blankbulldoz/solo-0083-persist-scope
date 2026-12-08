"""顺序执行、事件证据、快照与计数。

整段复演就是一次走完录制的会话；逐条检查、交替推进和延迟查询使用
``session.Session``。所有路径共用同一执行边界，因此事件字节完全一致。
"""

from .evidence import Retention
from .session import MODEL_VERSION, Session, replay

__all__ = ['MODEL_VERSION', 'Session', 'replay', 'Retention']
