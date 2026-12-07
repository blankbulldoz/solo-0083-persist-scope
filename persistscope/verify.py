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
        print('预算：只落稳最早一块，剩余脏状态通过')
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
    if chosen('guarded'):
        guarded = {'mode': 'persist', 'slots': 2}

        def replay_of(name):
            document = json.loads((Path(__file__).resolve().parents[1] / 'examples' / name).read_text())
            receipt = ok(root, '/recordings', document)
            return ok(root, '/replay', {'digest': receipt['digest'], 'settings': guarded}), receipt

        dense, dense_receipt = replay_of('guarded-dense.json')
        spread, _ = replay_of('guarded-spread.json')
        dev = {item['command']['id']: item for item in dense['events']}

        # 同址覆盖只保留最新受保护写，不额外占用缓冲。
        require(dev['a2']['blocks'][0]['protected']['write'] == 'a2'
                and dev['a2']['buffered'] == 1 and dev['a2']['blocks'][0]['stable']['write'] is None,
                '同址覆盖须保留最新受保护版本且不增加缓冲占用')
        # 第三个地址进入两槽缓冲时，先腾位并给出原因。
        spill = dev['c1']['effects']['commits']
        require(len(spill) == 1 and spill[0]['block'] == 0 and spill[0]['write'] == 'a2'
                and spill[0]['cause'] == 'spill' and dev['c1']['buffered'] == 2,
                '满缓冲新地址须先按写入顺序腾位并记录原因')
        # 第一次掉电：读缓存清空，受保护写全部保留，无遗失。
        require(dev['cut-1']['effects']['lost'] == [] and dev['cut-1']['effects']['cleared'] >= 0
                and dev['cut-1']['buffered'] == 2, '持久设备掉电不应遗失受保护写')
        # 第二次掉电前仅回写一个地址，恢复后同址读优先返回仍受保护的较新版本。
        require([c['write'] for c in dev['partial-drain']['effects']['commits']] == ['b1'],
                '预算回写未按受保护版本写入顺序落稳一个地址')
        recover = dev['recheck-0']['effects']['read']
        require(recover['source'] == 'medium' and recover['write'] == 'a2',
                '连续掉电后已落稳地址须从介质读回腾位版本')
        # 同步把剩余受保护版本全部落稳并出缓冲。
        require(dev['seal']['buffered'] == 0
                and [c['write'] for c in dev['seal']['effects']['commits']] == ['c1'],
                '同步须排空剩余受保护缓冲且确认边界等于落稳边界')
        require(all(not block['protected'] for block in dev['recheck-2']['blocks']),
                '同步后不应再显示受保护在途版本')

        sev = {item['command']['id']: item for item in spread['events']}
        # 同址 FUA 落稳后，被它取代的版本不得再回写。
        force = sev['force-2']['effects']['commits']
        require(force == [{'block': 2, 'data': 'f2' * 16, 'write': 'force-2', 'cause': 'fua'}],
                'FUA 须直接落稳目标并记录强制原因')
        require(sev['r2']['effects']['read']['source'] == 'medium'
                and sev['r2']['effects']['read']['write'] == 'force-2',
                'FUA 之后同址读不得再返回受缓冲保护的旧版本')
        flush_writes = [c['write'] for c in sev['seal']['effects']['commits']]
        require('p2' not in flush_writes and flush_writes == ['p3', 'p4'],
                '被 FUA 取代的在途版本不得在同步时再次回写')
        # 掉电清掉读缓存，受保护版本恢复后由缓冲优先提供。
        require(sev['r3']['effects']['read']['source'] == 'buffer'
                and sev['r3']['effects']['read']['write'] == 'p3',
                '掉电后同址读须优先返回仍受保护的较新版本')

        # 覆盖密集 vs 地址分散：缓冲压力与同步成本对照。
        require(dense['summary']['peak_buffered'] == 2 and spread['summary']['peak_buffered'] == 2,
                '两槽录制的缓冲峰值应为 2')
        require(spread['summary']['spill_writes'] > dense['summary']['spill_writes'],
                '地址分散录制应产生更多腾位介质写')
        require(spread['summary']['stable_writes'] > dense['summary']['stable_writes'],
                '地址分散录制的同步介质成本应更高')
        verdict = ok(root, '/compare', {'digest': dense_receipt['digest'],
                                        'left': guarded, 'right': {'mode': 'back', 'slots': 2}})
        cut_diff = next(item for item in verdict['differences'] if item['id'] == 'cut-1')
        require('lost' in cut_diff['effects'] and verdict['left']['lost_writes'] == 0,
                '持久与易失回写应对齐掉电遗失差异')

        # 交接复算：新模型结果可导出、换实例复算一致。
        package = ok(root, '/export', {'digest': dense_receipt['digest'], 'settings': guarded})
        with service(path.with_name('guarded-receiver.sqlite3')) as remote:
            require(ok(remote, '/import', package)['digest'] == dense_receipt['digest'],
                    '持久模式交接件未能入册')
            require(ok(remote, '/replay', {'digest': dense_receipt['digest'], 'settings': guarded}) == dense,
                    '持久模式交接复算结果不一致')
        print('持久受保护：同址覆盖、腾位原因、连续掉电部分回写、FUA 取代、录制对照与交接复算通过')


def main():
    parser = argparse.ArgumentParser(description='核对稳界生产工作流')
    parser.add_argument('workflow', choices=('all', 'record', 'read', 'write', 'drain', 'flush',
                                             'fua', 'cut', 'compare', 'inspect', 'handoff', 'guarded'))
    args = parser.parse_args()
    with TemporaryDirectory(prefix='persistscope-') as temp:
        path = Path(temp) / 'source.sqlite3'
        with service(path) as root:
            check(args.workflow, root, path)


if __name__ == '__main__':
    main()
