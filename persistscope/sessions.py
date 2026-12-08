"""按需登记的逐条会话。

会话本身不做持久化：它绑定本进程里一份录制与一个策略，保存的只是可以继续
推进的执行边界。超出上限时按最近使用顺序淘汰最旧会话，之后对它的延迟查询
得到明确的 ``missing_session``，不会假装证据仍然保留。
"""

import re
import threading
from collections import OrderedDict

from .errors import InputError
from .session import Session

SESSION_ID = re.compile(r'run-[A-Za-z0-9_-]{1,40}')


class SessionStore:
    def __init__(self, limit=16):
        if type(limit) is not int or limit < 1:
            raise ValueError('会话上限必须是正整数。')
        self.limit = limit
        self.sessions = OrderedDict()
        self.serial = 0
        self._lock = threading.Lock()

    def open(self, recording, settings, retention):
        with self._lock:
            self.serial += 1
            identifier = f'run-{self.serial}'
            self.sessions[identifier] = Session(recording, settings, retention)
            while len(self.sessions) > self.limit:
                _, session = self.sessions.popitem(last=False)
                session.close()
            return identifier

    def get(self, identifier):
        if not isinstance(identifier, str) or SESSION_ID.fullmatch(identifier) is None:
            raise InputError('bad_session', '会话标识无效。')
        with self._lock:
            session = self.sessions.get(identifier)
            if session is None:
                raise InputError('missing_session', '会话已关闭、过期或不存在。', 404)
            self.sessions.move_to_end(identifier)
            return session

    def states(self):
        with self._lock:
            return [(identifier, session.state()) for identifier, session in self.sessions.items()]

    def close(self, identifier):
        with self._lock:
            session = self.sessions.pop(identifier, None)
        if session is None:
            raise InputError('missing_session', '会话已关闭、过期或不存在。', 404)
        session.close()
        return session

    def shutdown(self):
        with self._lock:
            sessions = list(self.sessions.values())
            self.sessions.clear()
        for session in sessions:
            session.close()
