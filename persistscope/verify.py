"""使用真实 HTTP 边界进行有界生产核对。"""

import argparse
import json
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .api import PREFIX
from .server import open_server


@contextmanager
def service(path):
    with open_server(0, path) as server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            worker.join()


def request(root, route, document=None):
    content = None if document is None else json.dumps(document).encode('utf-8')
    req = Request(root + PREFIX + route, data=content, headers={'Content-Type': 'application/json'})
    try:
        with urlopen(req, timeout=8) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def require(ok, reason):
    if not ok:
        raise SystemExit(reason)


def ok(root, route, document=None):
    code, value = request(root, route, document)
    require(code == 200, f'{route}：HTTP {code} {value}')
    return value


def check(scope, root, path):
    example = ok(root, '/example')
    receipt = ok(root, '/recordings', example)
    digest = receipt['digest']
    args = {'digest': digest, 'settings': {'mode': 'back', 'slots': 2}}
    chosen = lambda name: scope in (name, 'all')
    if chosen('record'):
        invalid = deepcopy(example)
        invalid['commands'][0]['block'] = example['blocks']
        require(request(root, '/recordings', invalid)[0] == 400, '越界地址必须拒绝')
        require(ok(root, '/recordings', example) == receipt, '同内容应重用摘要')
        with service(path) as reopened:
            require(ok(reopened, '/recordings') == [receipt], '重开目录记录不符')
            require(ok(reopened, '/recordings/' + digest) == example, '重开录制不符')
        print('录制：去重、越界拒绝、独立服务重新读取通过')
    result = ok(root, '/replay', args)
    event = {item['command']['id']: item for item in result['events']}
    if chosen('read'):
        require(event['warm']['effects']['read']['data'] == '19' * 16, '初始数据未由介质读取')
        require(event['lookup']['effects']['read']['write'] == 'plate', '读取未命中最新脏块')
        require(event['scout']['effects']['commits'][0]['write'] == 'spare', '未落稳正确的脏淘汰目标')
        print('读取：冷读、脏命中提升 LRU、缺失淘汰落稳通过')
    if chosen('write'):
        row = event['plate']['blocks'][0]
        require(row['stable']['data'] == '19' * 16 and row['visible']['data'] == 'a1' * 16, '回写确认应与落稳分离')
        direct = ok(root, '/replay', {**args, 'settings': {'mode': 'through', 'slots': 2}})
        require(direct['events'][1]['effects']['commits'][0]['write'] == 'plate', '直写确认未落稳')
        recording = {**example, 'commands': [
            {'id': 'first', 'op': 'write', 'block': 0, 'data': 'a1' * 16},
            {'id': 'second', 'op': 'write', 'block': 0, 'data': 'a1' * 16},
            {'id': 'cut', 'op': 'cut'},
        ]}
        replay = ok(root, '/replay', {**args, 'digest': ok(root, '/recordings', recording)['digest']})
        lost = replay['events'][-1]['effects']['lost']
        require(len(lost) == 1 and lost[0]['acknowledged']['write'] == 'second', '同值复写身份混同')
        print('写入：回写、直写及同字节新身份通过')
    if chosen('drain'):
        require([item['write'] for item in event['budget']['effects']['commits']] == ['paint'], '回写预算或次序错误')
        require(event['budget']['blocks'][4]['residency'] == 'dirty', '超预算后仍有块应保持脏态')
        detail = event['budget']['effects']['drain']
        require(detail['segments'] == [{'first': 3, 'last': 3, 'blocks': [3], 'clean': [], 'cost': 1}], '默认预算段明细错误')
        require(detail['budget'] == 1 and detail['spent'] == 1, '默认预算成本错误')
        require(detail['deferred'] == [{'block': 4, 'write': 'label'}], '默认预算暂缓明细错误')
        equivalent = ok(root, '/replay', {**args, 'settings': {'mode': 'back', 'slots': 2,
                                                               'cost': {'startup': 0, 'merge': False}}})
        require(equivalent['events'] == result['events'] and equivalent['summary'] == result['summary'],
                '零启动费逐块模型应等同默认块数预算')
        print('预算：只落稳最早一块，段范围、成本、暂缓明细及默认等价性通过')
    if chosen('segment'):
        recording = {**example, 'name': '连续段合并对照', 'blocks': 16,
                     'initial': [{'block': 3, 'data': '33' * 16}],
                     'commands': [
                         {'id': 'lone', 'op': 'write', 'block': 12, 'data': 'aa' * 16},
                         {'id': 'run-a', 'op': 'write', 'block': 4, 'data': 'bb' * 16},
                         {'id': 'run-b', 'op': 'write', 'block': 5, 'data': 'cc' * 16},
                         {'id': 'tight', 'op': 'drain', 'budget': 4},
                         {'id': 'run-c', 'op': 'write', 'block': 6, 'data': 'dd' * 16},
                         {'id': 'merge', 'op': 'drain', 'budget': 8},
                         {'id': 'mid-cut', 'op': 'cut'},
                         {'id': 'probe', 'op': 'read', 'block': 6},
                         {'id': 'run-d', 'op': 'write', 'block': 4, 'data': 'ee' * 16},
                         {'id': 'run-e', 'op': 'write', 'block': 5, 'data': 'ff' * 16},
                         {'id': 'far', 'op': 'write', 'block': 9, 'data': '11' * 16},
                         {'id': 'sweep', 'op': 'drain', 'budget': 8},
                         {'id': 'tail-cut', 'op': 'cut'},
                         {'id': 'reprobe', 'op': 'read', 'block': 9},
                         {'id': 'last', 'op': 'write', 'block': 7, 'data': '77' * 16},
                         {'id': 'seal', 'op': 'flush'},
                         {'id': 'final-cut', 'op': 'cut'},
                         {'id': 'confirm', 'op': 'read', 'block': 7},
                         {'id': 'gap-a', 'op': 'write', 'block': 2, 'data': '22' * 16},
                         {'id': 'gap-b', 'op': 'write', 'block': 4, 'data': '44' * 16},
                         {'id': 'span', 'op': 'drain', 'budget': 8},
                         {'id': 'gap-cut', 'op': 'cut'},
                         {'id': 'gap-probe', 'op': 'read', 'block': 3},
                     ]}
        segment_digest = ok(root, '/recordings', recording)['digest']
        left = {'mode': 'back', 'slots': 4, 'cost': {'startup': 2, 'merge': False}}
        right = {'mode': 'back', 'slots': 4, 'cost': {'startup': 2, 'merge': True}}
        split = ok(root, '/replay', {'digest': segment_digest, 'settings': left})
        merged = ok(root, '/replay', {'digest': segment_digest, 'settings': right})
        side = {item['command']['id']: item for item in split['events']}
        same = {item['command']['id']: item for item in merged['events']}
        tight = same['tight']['effects']['drain']
        require(tight['segments'] == [{'first': 12, 'last': 12, 'blocks': [12], 'clean': [], 'cost': 3}],
                '最老的稀疏脏写未被新来的连续段挤掉')
        require(tight['deferred'] == [{'block': 4, 'write': 'run-a'}, {'block': 5, 'write': 'run-b'}],
                '紧预算后的暂缓明细错误')
        more, less = same['merge']['effects']['drain'], side['merge']['effects']['drain']
        require(more['budget'] == less['budget'] == 8, '对照两侧预算不一致')
        require(more['segments'] == [{'first': 4, 'last': 6, 'blocks': [4, 5, 6], 'clean': [], 'cost': 5}],
                '合并段范围或成本错误')
        require(less['segments'] == [{'first': 4, 'last': 4, 'blocks': [4], 'clean': [], 'cost': 3},
                                     {'first': 5, 'last': 5, 'blocks': [5], 'clean': [], 'cost': 3}],
                '逐块侧段范围或成本错误')
        require(more['spent'] == 5 and less['spent'] == 6, '同预算下实付成本错误')
        require(more['deferred'] == [] and less['deferred'] == [{'block': 6, 'write': 'run-c'}],
                '合并步暂缓明细错误')
        require(side['mid-cut']['effects']['lost'] == [
            {'block': 6, 'acknowledged': {'data': 'dd' * 16, 'write': 'run-c'},
             'recovered': {'data': '00' * 16, 'write': None}}], '逐块侧中间掉电遗失明细错误')
        require(same['mid-cut']['effects']['lost'] == [], '合并侧中间掉电不应有遗失')
        require(same['probe']['effects']['read']['data'] == 'dd' * 16, '合并落稳的写未真实恢复')
        require(side['probe']['effects']['read']['data'] == '00' * 16, '逐块侧暂缓写不应提前恢复')
        sweep = same['sweep']['effects']['drain']
        require(sweep['segments'] == [{'first': 4, 'last': 5, 'blocks': [4, 5], 'clean': [], 'cost': 4},
                                      {'first': 9, 'last': 9, 'blocks': [9], 'clean': [], 'cost': 3}],
                '稀疏写应独立成段且不被合并段挤掉')
        require(sweep['spent'] == 7 and sweep['deferred'] == [], '扫尾预算实付或暂缓错误')
        require(side['sweep']['effects']['drain']['deferred'] == [{'block': 9, 'write': 'far'}],
                '逐块侧扫尾暂缓明细错误')
        require(same['tail-cut']['effects']['lost'] == [], '合并侧二次掉电不应有遗失')
        require(side['tail-cut']['effects']['lost'][0]['acknowledged']['write'] == 'far', '逐块侧二次掉电遗失错误')
        require(same['reprobe']['effects']['read']['data'] == '11' * 16, '稀疏写落稳后未恢复')
        require(side['reprobe']['effects']['read']['data'] == '00' * 16, '逐块侧稀疏写不应提前恢复')
        require(same['seal']['effects']['commits'] == [
            {'block': 7, 'data': '77' * 16, 'write': 'last', 'cause': 'flush'}], '显式同步语义改变')
        require(same['seal']['effects']['drain'] is None and same['final-cut']['effects']['lost'] == [],
                '同步后的掉电不应遗失写')
        require(same['confirm']['effects']['read']['data'] == '77' * 16, '同步写的字节未恢复')
        span = same['span']['effects']['drain']['segments'][0]
        require(span == {'first': 2, 'last': 4, 'blocks': [2, 4], 'clean': [3], 'cost': 5},
                '跨干净地址的段明细错误')
        require(all(commit['block'] != 3 for item in merged['events'] for commit in item['effects']['commits']),
                '经过的干净地址不得计为落稳脏写')
        require(same['gap-probe']['effects']['read']['data'] == '33' * 16, '经过的干净地址介质被改动')
        verdict = ok(root, '/compare', {'digest': segment_digest, 'left': left, 'right': right})
        step = next(item for item in verdict['differences'] if item['id'] == 'merge')
        require(6 in step['stable'] and 'drain' in step['effects'], '同轨对照未对齐合并步差异')
        require(verdict['left']['stable_writes'] == 8 and verdict['right']['stable_writes'] == 10,
                '同轨对照落稳计数错误')
        require(verdict['left']['lost_writes'] == 2 and verdict['right']['lost_writes'] == 0,
                '同轨对照遗失计数错误')
        package = ok(root, '/export', {'digest': segment_digest, 'settings': right})
        with service(path.with_name('segment.sqlite3')) as remote:
            require(ok(remote, '/import', package)['digest'] == segment_digest, '成本模型交接件未保存')
            require(ok(remote, '/replay', {'digest': segment_digest, 'settings': package['settings']}) == merged,
                    '接收端复算的选择与成本不一致')
        bad = {'startup': 2}, {'startup': 2, 'merge': True, 'extra': 1}, {'startup': -1, 'merge': True}
        for cost in bad:
            settings = {'mode': 'back', 'slots': 4, 'cost': cost}
            require(request(root, '/replay', {'digest': segment_digest, 'settings': settings})[0] == 400,
                    f'非法成本模型应拒绝：{cost}')
        print('分段：反饥饿、同预算多落稳、干净地址不计、中间掉电核对、同轨对照与交接复算通过')
    if chosen('flush'):
        require(event['seal']['effects']['commits'][0]['write'] == 'label' and event['seal']['dirty'] == 0, '同步未排清脏缓存')
        require(event['power-b']['effects']['lost'] == [], '同步后的掉电不应遗失写')
        print('同步：刷清剩余脏块，随后掉电仍可读通过')
    if chosen('fua'):
        stamp = event['stamp']
        require(stamp['blocks'][2]['stable']['data'] == 'c3' * 16 and stamp['blocks'][0]['residency'] == 'dirty', '强制落稳作用域错误')
        recording = {**example, 'commands': [
            {'id': 'put', 'op': 'write', 'block': 0, 'data': 'a1' * 16},
            {'id': 'force', 'op': 'fua', 'block': 0, 'data': 'c3' * 16},
            {'id': 'read', 'op': 'read', 'block': 0},
        ]}
        replay = ok(root, '/replay', {**args, 'digest': ok(root, '/recordings', recording)['digest']})
        read = replay['events'][-1]['effects']['read']
        require(read['source'] == 'cache' and read['write'] == 'force', '驻留副本未被强制写更新')
        print('强制写：只落稳目标，更新驻留旧值通过')
    if chosen('cut'):
        cut = event['power-a']
        require(cut['effects']['lost'][0]['acknowledged']['write'] == 'plate' and cut['epoch'] == 1, '遗失身份或上电代次错误')
        require(event['recover']['effects']['read']['data'] == '19' * 16, '掉电后未恢复到原字节')
        require(event['recheck']['effects']['read']['data'] == 'e5' * 16, '同步写的字节未恢复')
        print('掉电：未落稳写回退、已落稳写保留并正常再读通过')
    if chosen('inspect'):
        require(result['initial'][0]['visible']['write'] is None, '初始快照被改动')
        require(event['lookup']['blocks'][0]['visible']['write'] == 'plate', '历史快照被后续掉电改动')
        require(event['power-a']['blocks'][0]['visible']['write'] is None, '恢复块的身份投影错误')
        with urlopen(root, timeout=5) as response:
            require('请求时间轨' in response.read().decode(), '网页工作台未送达')
        print('追查：初始、历史和掉电块身份隔离，工作台送达通过')
    if chosen('compare'):
        query = {'digest': digest, 'left': args['settings'], 'right': {'mode': 'through', 'slots': 2}}
        verdict = ok(root, '/compare', query)
        cut = next(item for item in verdict['differences'] if item['id'] == 'power-a')
        require(0 in cut['visible'] and 'lost' in cut['effects'] and verdict['right']['lost_writes'] == 0, '对照未对齐掉电后的差异')
        require(ok(root, '/compare', {**query, 'right': args['settings']})['differences'] == [], '同策略应无差异')
        print('对照：同录制按请求对齐，识别掉电差异，通过同策略对照')
    if chosen('handoff'):
        package = ok(root, '/export', args)
        changed = {**package, 'settings': {'mode': 'through', 'slots': 2}}
        with service(path.with_name('receiver.sqlite3')) as remote:
            require(request(remote, '/import', changed)[0] == 422, '变更策略的交接件应拒绝')
            require(ok(remote, '/recordings') == [], '失配导入不应进入目录')
            require(ok(remote, '/import', package)['digest'] == digest, '有效交接件未保存')
            require(ok(remote, '/replay', args) == result, '接收端证据不一致')
        print('交接：另一目录复算、证据失配拒绝及一致入册通过')


def main():
    parser = argparse.ArgumentParser(description='核对稳界生产工作流')
    parser.add_argument('workflow', choices=('all', 'record', 'read', 'write', 'drain', 'segment', 'flush',
                                             'fua', 'cut', 'compare', 'inspect', 'handoff'))
    args = parser.parse_args()
    with TemporaryDirectory(prefix='persistscope-') as temp:
        path = Path(temp) / 'source.sqlite3'
        with service(path) as root:
            check(args.workflow, root, path)


if __name__ == '__main__':
    main()
