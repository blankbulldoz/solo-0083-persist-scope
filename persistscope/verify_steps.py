"""逐条推进、延迟查询与旧交接件复算的 HTTP 核对。"""

import json

from .api import ROOT
from .verify import ok, request, require


def check_steps(root):
    example = ok(root, '/example')
    digest = ok(root, '/recordings', example)['digest']
    settings = {'mode': 'back', 'slots': 2}
    batch = ok(root, '/replay', {'digest': digest, 'settings': settings})
    reference = {event['index']: event for event in batch['events']}

    # 逐条：每前进一条得到一条冻结帧，与整段结果的同一序号逐条相等。
    identifier = ok(root, '/sessions', {'digest': digest, 'settings': settings,
                                        'keep': {'mode': 'all'}})['session']
    stepwise = {}
    for _ in range(len(example['commands'])):
        document = ok(root, f'/sessions/{identifier}/step', {'steps': 1})
        stepwise[document['steps'][-1]['index']] = document['steps'][-1]
    require(stepwise == reference, '逐条推进的事件与整段复演不一致')

    # 交替：两份独立复演各走一步，两侧事件都仍与整段结果逐条相等。
    left = ok(root, '/sessions', {'digest': digest, 'settings': settings, 'keep': {'mode': 'all'}})['session']
    right = ok(root, '/sessions', {'digest': digest, 'settings': settings, 'keep': {'mode': 'all'}})['session']
    for _ in range(len(example['commands'])):
        ok(root, f'/sessions/{left}/step', {'steps': 1})
        ok(root, f'/sessions/{right}/step', {'steps': 1})
    for identifier in (left, right):
        frames = {event['index']: event for event in ok(root, f'/sessions/{identifier}')['events']}
        require(frames == reference, '交替推进的独立复演与整段结果不一致')

    # 延迟查询：读触发脏淘汰、同值 FUA、掉电清缓存和无关地址都保持原字节。
    lookup = ok(root, f'/sessions/{left}/events/4')
    require(lookup['effects']['read']['write'] == 'plate' and lookup['effects']['read']['source'] == 'cache',
            '延迟读未取回脏命中证据')
    require(lookup['blocks'][0]['visible']['write'] == 'plate', '延迟帧的可见身份被后续写改动')
    scout = ok(root, f'/sessions/{left}/events/5')
    require(scout['effects']['commits'][0]['cause'] == 'evict' and
            scout['effects']['commits'][0]['block'] == 1, '读缺失未落稳脏淘汰目标')
    require(scout['blocks'][4]['stable']['data'] == '00' * 16, '读到的未初始化地址不应带身份')
    stamp = ok(root, f'/sessions/{left}/events/6')
    require(stamp['blocks'][2]['stable']['write'] == 'stamp' and stamp['blocks'][0]['residency'] == 'dirty',
            '强制写的延迟证据与当次不符')
    power = ok(root, f'/sessions/{left}/events/7')
    require(power['effects']['lost'][0]['acknowledged']['write'] == 'plate' and power['epoch'] == 1,
            '掉电证据未在延迟查询中保留')
    require(power['blocks'][0]['visible']['write'] is None, '掉电后的可见身份被缓存旧值污染')
    require(ok(root, f'/sessions/{left}/events/6')['blocks'][2]['stable']['write'] == 'stamp',
            '掉电后延迟查询返回了不同的稳定字节')

    # 只向前消费：每次前进仍返回本帧效果，但旧帧明确不再可取回。
    fleeting = ok(root, '/sessions', {'digest': digest, 'settings': settings,
                                      'keep': {'mode': 'none'}})['session']
    document = ok(root, f'/sessions/{fleeting}/step', {'steps': 5})
    require(document['retained'] == [] and len(document['steps']) == 5, '不保留历史时仍应返回每帧效果')
    require(document['summary']['read_misses'] == 2, '不保留历史时指标仍须完整')
    require(request(root, f'/sessions/{fleeting}/events/1')[0] == 404, '未保留的旧帧应明确拒绝查询')

    # 有界保留：最近若干帧可取回，较早的按保留策略过期。
    recent = ok(root, '/sessions', {'digest': digest, 'settings': settings,
                                    'keep': {'mode': 'last', 'frames': 2}})['session']
    ok(root, f'/sessions/{recent}/step', {'steps': 6})
    require(request(root, f'/sessions/{recent}/events/5')[0] == 200, '最近保留的帧应可延迟查询')
    require(request(root, f'/sessions/{recent}/events/1')[0] == 404, '已被保留策略淘汰的帧不应取回')

    # 执行完毕不能再前进；关闭会话后延迟查询明确失效。
    finished = ok(root, '/sessions', {'digest': digest, 'settings': settings,
                                      'keep': {'mode': 'all'}})['session']
    ok(root, f'/sessions/{finished}/step', {'steps': len(example['commands'])})
    require(request(root, f'/sessions/{finished}/step', {'steps': 1})[0] == 400, '执行完毕的会话仍可前进')
    ok(root, f'/sessions/{finished}/close', {})
    require(request(root, f'/sessions/{finished}/events/1')[0] == 404, '关闭后的会话不应再取回帧')
    print('逐条：逐条、交替、批量与延迟查询事件一致，保留策略边界通过')


def check_legacy(root):
    package = json.loads((ROOT / 'examples/legacy-handoff.json').read_text(encoding='utf-8'))
    receipt = ok(root, '/import', package)
    settings = package['settings']
    require(ok(root, '/replay', {'digest': receipt['digest'], 'settings': settings}) ==
            ok(root, '/replay', {'digest': package['recording_digest'], 'settings': settings}),
            '旧交接件复算结果与录制不一致')
    lean = ok(root, '/replay', {'digest': receipt['digest'], 'settings': settings, 'keep': 'none'})
    full = ok(root, '/replay', {'digest': receipt['digest'], 'settings': settings})
    require(lean['events'] == [] and lean['summary'] == full['summary'], '整段调用不保留历史时汇总应不变')
    print('交接：仓库内旧交接件按原结果摘要入册，整段调用可只取本次效果')
