"""接近上限的录制：状态隔离与只向前消费的空间成本。

运行 ``python3 -m persistscope.sample_retention``。录制为 128 块、256 条
命令，覆盖回写、读、FUA、预算回写、同步和掉电；比较整段保留、只留最近
若干帧、只向前消费三种策略，并给出两份独立复演各自的常驻状态成本。
"""

import json

from .recordings import parse_recording
from .session import Session
from .settings import parse_settings

SETTINGS = parse_settings({'mode': 'back', 'slots': 8})


def near_limit():
    document = {'format': 1, 'name': '近上限录制', 'blocks': 128,
                'initial': [{'block': address, 'data': f'{address:02x}' * 16}
                            for address in range(0, 128, 8)],
                'commands': []}
    for index in range(256):
        kind, address = index % 8, (index * 37) % 128
        command = {'id': f'c{index}', 'op': 'write', 'block': address,
                   'data': f'{(index + 1) % 256:02x}' * 16}
        if kind == 2:
            command = {'id': f'c{index}', 'op': 'read', 'block': address}
        elif kind == 3:
            command = {'id': f'c{index}', 'op': 'fua', 'block': address,
                       'data': f'{(index + 3) % 256:02x}' * 16}
        elif kind == 4:
            command = {'id': f'c{index}', 'op': 'drain', 'budget': 2}
        elif kind == 5:
            command = {'id': f'c{index}', 'op': 'flush'}
        elif kind == 6:
            command = {'id': f'c{index}', 'op': 'cut'}
        document['commands'].append(command)
    return parse_recording(document)


def wire(recording, retention):
    return recording.document()


def measure():
    recording = near_limit()
    from .evidence import Retention
    strategies = {'全部保留': Retention.all(), '最近 8 帧': Retention.last(8),
                  '只向前消费': Retention.none()}
    results = {}
    for name, retention in strategies.items():
        session = Session(recording, SETTINGS, retention)
        session.advance()
        results[name] = session.state()['retained_bytes']

    first = Session(recording, SETTINGS)
    first.advance(128)
    second = Session(recording, SETTINGS)
    second.advance(128)
    independent = first.state()['retained_bytes'] + second.state()['retained_bytes']

    frames = [frame.size() for frame in Session(recording, SETTINGS).advance()]
    return {'recording': len(json.dumps(recording.document(), ensure_ascii=False,
                                        separators=(',', ':'))),
            'frames': len(frames), 'smallest_frame': min(frames), 'largest_frame': max(frames),
            'strategies': results, 'two_runs': independent}


def run():
    data = measure()
    print(f"录制 JSON {data['recording']} 字节 · {data['frames']} 帧 · "
          f"单帧 {data['smallest_frame']}–{data['largest_frame']} 字节")
    for name, value in data['strategies'].items():
        share = value / data['recording']
        print(f'{name}：保留 {value} 字节（约录制体积的 {share:.1f} 倍）')
    print(f'两份独立复演各保留一半进度：证据 {data["two_runs"]} 字节，'
          f'各自还有独立的介质、缓存槽与推进游标')


if __name__ == '__main__':
    run()
