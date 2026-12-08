"""可运行样例：同一执行边界上的逐条、交替、批量与延迟查询。

直接运行 ``python3 -m persistscope.sample_steps`` 即可看到它们逐帧相等。
样例只在进程内复演，不依赖网络；录制覆盖读触发脏淘汰、同值 FUA、掉电
清缓存和无关地址四类证据。
"""

import json

from .recordings import parse_recording
from .session import Session
from .settings import parse_settings

SETTINGS = parse_settings({'mode': 'back', 'slots': 2})


def recording():
    return {
        'format': 1,
        'name': '逐条核对样例',
        'blocks': 6,
        'initial': [
            {'block': 0, 'data': '19' * 16},
            {'block': 3, 'data': '37' * 16},
        ],
        'commands': [
            {'id': 'warm', 'op': 'read', 'block': 0},
            {'id': 'plate', 'op': 'write', 'block': 0, 'data': 'a1' * 16},
            {'id': 'keep', 'op': 'write', 'block': 3, 'data': 'a1' * 16},
            {'id': 'lookup', 'op': 'read', 'block': 0},
            {'id': 'scout', 'op': 'read', 'block': 5},
            {'id': 'stamp', 'op': 'fua', 'block': 2, 'data': 'c3' * 16},
            {'id': 'force-again', 'op': 'fua', 'block': 2, 'data': 'c3' * 16},
            {'id': 'power', 'op': 'cut'},
            {'id': 'recover', 'op': 'read', 'block': 0},
            {'id': 'untouched', 'op': 'read', 'block': 3},
        ],
    }


def batch():
    """整段复演：走完录制，返回与 HTTP ``/replay`` 相同的结构。"""
    session = Session(parse_recording(recording()), SETTINGS)
    session.advance()
    return session.document()


def stepwise():
    """逐条复演：每条命令单独前进，每次都拿到该帧的冻结证据。"""
    session = Session(parse_recording(recording()), SETTINGS)
    events = []
    while not session.done:
        events.append(session.step().document())
    return {**session.document(), 'events': events}


def alternating():
    """两份独立复演按请求交替前进，返回每一轮的两侧帧。"""
    left = Session(parse_recording(recording()), SETTINGS)
    right = Session(parse_recording(recording()), SETTINGS)
    rows = []
    while not left.done or not right.done:
        rows.append((left.step().document() if not left.done else None,
                     right.step().document() if not right.done else None))
    return rows


def delayed():
    """走完全部请求后晚些取回早先帧；掉电与后继写不改变旧字节。"""
    session = Session(parse_recording(recording()), SETTINGS)
    session.advance()
    return {'lookup': session.recall(4), 'stamp': session.recall(6),
            'power': session.recall(8), 'untouched': session.recall(10)}


def run():
    built = batch()
    reference = built['events']
    single = stepwise()['events']
    alternate = alternating()
    late = delayed()
    checks = {
        '逐条 == 批量': single == reference,
        '交替左 == 批量': [row[0] for row in alternate] == reference,
        '交替右 == 批量': [row[1] for row in alternate] == reference,
        '延迟 lookup == 批量第 4 帧': late['lookup'] == reference[3],
        '延迟 stamp == 批量第 6 帧': late['stamp'] == reference[5],
        '延迟掉电 == 批量第 8 帧': late['power'] == reference[7],
        '延迟无关地址 == 批量第 10 帧': late['untouched'] == reference[9],
    }
    for name, verdict in checks.items():
        print(f'{name}: {"一致" if verdict else "不一致"}')
    print()
    for index in (4, 5, 6, 8, 10):
        frame = reference[index - 1]
        effects = frame['effects']
        print(f"#{index} {frame['command']['id']}: "
              f"read={effects['read'] and (effects['read']['source'], effects['read']['write'])} "
              f"commits={[(c['block'], c['write'], c['cause']) for c in effects['commits']]} "
              f"lost={[(item['block'], item['acknowledged']['write']) for item in effects['lost']]} "
              f"#2.stable={frame['blocks'][2]['stable']['write']} "
              f"#3.residency={frame['blocks'][3]['residency']}")
    print()
    print('样例录制帧大小（字节）:', sum(len(json.dumps(event, ensure_ascii=False)) for event in reference))


if __name__ == '__main__':
    run()
