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
    if chosen('contract'):
        require(set(result) == {'model', 'settings', 'initial', 'events', 'summary'},
                '未声明契约的录制结果应保持原样')

        def declared(contracts, commands):
            recording = {**example, 'contracts': contracts, 'commands': commands}
            receipt = ok(root, '/recordings', recording)
            return receipt['digest'], ok(root, '/replay', {**args, 'digest': receipt['digest']})

        # 同一标记地址连续提交两代
        two_digest, two = declared(
            [{'marker': 'mark-1', 'expects': ['data-1']}, {'marker': 'mark-2', 'expects': ['data-2']}],
            [{'id': 'data-1', 'op': 'write', 'block': 1, 'data': 'a1' * 16},
             {'id': 'mark-1', 'op': 'write', 'block': 7, 'data': 'b1' * 16},
             {'id': 'seal-1', 'op': 'flush'},
             {'id': 'data-2', 'op': 'write', 'block': 2, 'data': 'c2' * 16},
             {'id': 'mark-2', 'op': 'write', 'block': 7, 'data': 'd2' * 16},
             {'id': 'seal-2', 'op': 'flush'},
             {'id': 'power', 'op': 'cut'},
             {'id': 'probe', 'op': 'read', 'block': 7},
             {'id': 'scout', 'op': 'read', 'block': 1}])
        gen1, gen2 = two['contracts']
        require([j['verdict'] for j in gen1['judgments']] == ['honored', 'superseded', 'absent', 'absent'],
                '第一代判定轨迹错误')
        shift = gen1['judgments'][1]
        require(shift['event'] == 6 and shift['command'] == 'seal-2' and shift['observed'] == 'mark-2',
                '取代第一代的事件或身份错误')
        require([j['verdict'] for j in gen2['judgments']] == ['honored', 'honored', 'honored'],
                '第二代判定轨迹错误')
        readback = gen2['judgments'][-1]
        require(readback['trigger'] == 'read' and readback['observed'] == 'mark-2'
                and gen2['status'] == 'honored', '恢复后重新读取应见到第二代')
        require(gen1['status'] == 'absent' and len(gen1['judgments']) == 4 and len(gen2['judgments']) == 3,
                '非标记地址的读取不应产生契约判定')

        # 同字节复写：承诺身份决定履约
        _, same = declared(
            [{'marker': 'tag-a', 'expects': ['first']}, {'marker': 'tag-b', 'expects': ['again']}],
            [{'id': 'first', 'op': 'write', 'block': 3, 'data': 'aa' * 16},
             {'id': 'again', 'op': 'write', 'block': 3, 'data': 'aa' * 16},
             {'id': 'tag-a', 'op': 'write', 'block': 7, 'data': 'b7' * 16},
             {'id': 'tag-b', 'op': 'write', 'block': 6, 'data': 'b6' * 16},
             {'id': 'seal', 'op': 'flush'}])
        tag_a, tag_b = same['contracts']
        violation = tag_a['judgments'][0]['violations'][0]
        require(tag_a['judgments'][0]['verdict'] == 'breached' and violation['kind'] == 'replaced',
                '同字节异身份应判取代违约')
        require(violation['write'] == 'first' and violation['stable']['write'] == 'again'
                and violation['stable']['data'] == 'aa' * 16, '取代证据应指向同字节的第二次写')
        require(tag_a['status'] == 'breached' and tag_b['judgments'][0]['verdict'] == 'honored',
                '承诺第二次写的契约应履约')

        # FUA 标记领先于部分数据，立即掉电
        _, rushed = declared(
            [{'marker': 'rush', 'expects': ['data-a', 'data-b']}],
            [{'id': 'data-a', 'op': 'write', 'block': 1, 'data': 'a1' * 16},
             {'id': 'data-b', 'op': 'write', 'block': 2, 'data': 'b2' * 16},
             {'id': 'rush', 'op': 'fua', 'block': 7, 'data': 'c3' * 16},
             {'id': 'power', 'op': 'cut'}])
        contract = rushed['contracts'][0]
        commit, recovery = contract['judgments']
        require(commit['trigger'] == 'commit' and commit['verdict'] == 'breached'
                and [v['kind'] for v in commit['violations']] == ['pending', 'pending'],
                '强制标记领先数据应判当时违约')
        require(recovery['trigger'] == 'cut' and recovery['verdict'] == 'breached'
                and all(v['stable']['write'] is None for v in recovery['violations'])
                and contract['status'] == 'breached', '掉电后应按恢复标记重判违约')

        # 补写不能抹掉当时违约，恢复按介质重判
        _, healed = declared(
            [{'marker': 'rush', 'expects': ['data-a', 'data-b']}],
            [{'id': 'data-a', 'op': 'write', 'block': 1, 'data': 'a1' * 16},
             {'id': 'data-b', 'op': 'write', 'block': 2, 'data': 'b2' * 16},
             {'id': 'rush', 'op': 'fua', 'block': 7, 'data': 'c3' * 16},
             {'id': 'seal', 'op': 'flush'},
             {'id': 'power', 'op': 'cut'},
             {'id': 'probe', 'op': 'read', 'block': 7}])
        contract = healed['contracts'][0]
        require([j['verdict'] for j in contract['judgments']] == ['breached', 'honored', 'honored'],
                '补写后的判定轨迹错误')
        require(contract['judgments'][0]['violations'] and contract['status'] == 'honored',
                '当时违约证据应保留，恢复后重判履约')
        require(contract['judgments'][2]['observed'] == 'rush', '重读标记应观察到本代')

        # 同步完成后再标记
        _, clean = declared(
            [{'marker': 'tag', 'expects': ['data-a', 'data-b']}],
            [{'id': 'data-a', 'op': 'write', 'block': 1, 'data': 'a1' * 16},
             {'id': 'data-b', 'op': 'write', 'block': 2, 'data': 'b2' * 16},
             {'id': 'seal', 'op': 'flush'},
             {'id': 'tag', 'op': 'write', 'block': 7, 'data': 'c3' * 16},
             {'id': 'seal-2', 'op': 'flush'},
             {'id': 'power', 'op': 'cut'},
             {'id': 'probe', 'op': 'read', 'block': 7}])
        contract = clean['contracts'][0]
        require([j['verdict'] for j in contract['judgments']] == ['honored', 'honored', 'honored']
                and [j['event'] for j in contract['judgments']] == [5, 6, 7],
                '同步后标记应全程履约')

        # 声明校验与目录重开
        base = [{'id': 'data-a', 'op': 'write', 'block': 1, 'data': 'a1' * 16},
                {'id': 'tag', 'op': 'write', 'block': 7, 'data': 'c3' * 16}]

        def rejected(contracts):
            return request(root, '/recordings', {**example, 'contracts': contracts, 'commands': base})[0]
        require(rejected([{'marker': 'missing', 'expects': ['data-a']}]) == 400, '未知标记应拒绝')
        require(rejected([{'marker': 'tag', 'expects': ['missing']}]) == 400, '未知承诺写应拒绝')
        require(rejected([{'marker': 'data-a', 'expects': ['tag']}]) == 400, '承诺写晚于标记应拒绝')
        require(rejected([{'marker': 'tag', 'expects': ['data-a', 'data-a']}]) == 400, '承诺重复应拒绝')
        require(rejected([{'marker': 'tag', 'expects': ['tag']}]) == 400, '标记不能承诺自身')
        require(rejected([{'marker': 'tag', 'expects': ['data-a']},
                          {'marker': 'tag', 'expects': ['data-a']}]) == 400, '标记复用应拒绝')
        reopened = ok(root, '/recordings/' + two_digest)
        require(reopened['contracts'] == [{'marker': 'mark-1', 'expects': ['data-1']},
                                          {'marker': 'mark-2', 'expects': ['data-2']}], '目录重开契约声明不符')

        # 契约证据随交接件复算
        package = ok(root, '/export', {'digest': two_digest, 'settings': args['settings']})
        tampered = json.loads(json.dumps(package))
        tampered['recording']['contracts'] = tampered['recording']['contracts'][:1]
        with service(path.with_name('receiver.sqlite3')) as remote:
            require(request(remote, '/import', tampered)[0] == 422, '删改契约声明的交接件应拒绝')
            require(ok(remote, '/import', package)['digest'] == two_digest, '契约交接件未保存')
            require(ok(remote, '/replay', {'digest': two_digest, 'settings': args['settings']}) == two,
                    '接收端契约证据不一致')
        print('契约：两代同址、同字节异身份、强制领先、同步后标记、掉电重判及交接复算通过')


def main():
    parser = argparse.ArgumentParser(description='核对稳界生产工作流')
    parser.add_argument('workflow', choices=('all', 'record', 'read', 'write', 'drain', 'flush',
                                             'fua', 'cut', 'compare', 'inspect', 'handoff', 'contract'))
    args = parser.parse_args()
    with TemporaryDirectory(prefix='persistscope-') as temp:
        path = Path(temp) / 'source.sqlite3'
        with service(path) as root:
            check(args.workflow, root, path)


if __name__ == '__main__':
    main()
