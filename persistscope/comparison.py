"""同轨策略差异：两份独立复演按同一请求全局交替推进，再对齐冻结帧。

两边的执行边界都是 ``Session``，因此这里不是在批量结果上事后比较，而是让
两份运行真正同时活着、按录制顺序一步一轮地前进，最后按请求序号对齐。
"""

from .session import Session


def _run_both(recording, left_settings, right_settings):
    left, right = Session(recording, left_settings), Session(recording, right_settings)
    while not left.done or not right.done:
        if not left.done:
            left.step()
        if not right.done:
            right.step()
    return left.document(), right.document()


def compare(recording, left_settings, right_settings):
    left, right = _run_both(recording, left_settings, right_settings)
    differences = []
    for a, b in zip(left['events'], right['events'], strict=True):
        stable = [x['block'] for x, y in zip(a['blocks'], b['blocks'], strict=True) if x['stable'] != y['stable']]
        visible = [x['block'] for x, y in zip(a['blocks'], b['blocks'], strict=True) if x['visible'] != y['visible']]
        effects = [name for name in a['effects'] if a['effects'][name] != b['effects'][name]]
        if stable or visible or effects:
            differences.append({'index': a['index'], 'id': a['command']['id'],
                                'stable': stable, 'visible': visible, 'effects': effects})
    return {'left': left['summary'], 'right': right['summary'], 'differences': differences}
