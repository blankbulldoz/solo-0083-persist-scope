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
    if chosen('lineage'):
        lineage = ok(root, '/lineage-example')
        lineage_digest = ok(root, '/recordings', lineage)['digest']
        check_lineage(root, path, lineage, lineage_digest, args)


def limit_recording(blocks=128, commands=256, hot=4):
    """接近支持上限：热点地址只写 4 次，其余事件与所查地址无关。"""
    rows = []
    for index in range(commands):
        block = 0 if index < hot else (index % (blocks - 1)) + 1
        rows.append({'id': f'w{index}', 'op': 'write', 'block': block,
                     'data': f'{index % 256:02x}' * 16})
    return {'format': 1, 'name': '上限压力录制', 'blocks': blocks,
            'initial': [{'block': 0, 'data': '11' * 16}], 'commands': rows}


def check_lineage(root, path, lineage, digest, base_args):
    settings = lambda mode: {'digest': digest, 'settings': {'mode': mode, 'slots': 2}}
    back = ok(root, '/trace', {**settings('back'), 'block': 0})
    full = ok(root, '/replay', settings('back'))
    chain = {record['write']: record for record in back['writes']}
    require([record['write'] for record in back['writes']] ==
            ['a1', 'b1', 'a2', 'same1', 'same2', 'b2', 'a3'], '确认写次序不符')
    require(all(chain[name]['classification'] == 'coalesced' for name in ('a1', 'b1', 'a2')),
            '未落稳即被覆盖的写应归为合并取代')
    require(all(chain[name]['first_stable'] is None for name in ('a1', 'b1', 'a2')),
            '合并取代的写不应有首次落稳')
    require(chain['same1']['classification'] == 'stable-overwritten', '已落稳再被覆盖应单列')
    require(chain['same1']['first_stable']['cause'] == 'fua' and
            chain['same1']['medium_superseded'][0]['by'] == 'same2', '同值 FUA 的落稳或介质取代点不符')
    require(chain['same1']['host_superseded'][0]['by'] == 'same2', '同值 FUA 的主机视图取代点不符')
    require(chain['a3']['classification'] == 'lost' and chain['a3']['lost_at']['index'] == 10,
            '掉电遗失的写应归为遗失并标出事件')
    require(chain['a3']['lost_at']['recovered']['write'] == 'same2', '遗失写的恢复值未指回介质上的写')
    require(chain['same2']['classification'] == 'stable-intact', '留在介质的写应归为仍有效')
    require([read['write'] for read in back['reads']] == ['same2', 'same2'], '恢复读未指回实际介质写')
    require([len(cut['lost']) for cut in back['cuts']] == [0, 1], '两次掉电的遗失条数不符')
    require([cut['recovery_reads'][0]['match'] for cut in back['cuts']] == [True, True],
            '恢复读与介质写未对齐')
    require(back['reconciliation']['losses_in_scope'] == 1 and
            back['reconciliation']['recording_losses'] == full['summary']['lost_writes'],
            '掉电遗失总数未逐条对账')
    require(back['scope'] == 'block' and back['work']['tracked_blocks'] == 1, '追查范围不符')
    through = ok(root, '/trace', {**settings('through'), 'block': 0})
    direct = {record['write']: record for record in through['writes']}
    require(all(record['classification'] != 'lost' for record in direct.values()), '直写下不应有遗失写')
    require(direct['a1']['first_stable']['index'] == 1 and
            direct['a1']['medium_superseded'][0]['by'] == 'b1', '直写首次落稳或介质取代不符')
    require(direct['a3']['classification'] == 'stable-intact', '直写末次写应留在介质')
    require(through['reconciliation']['recording_losses'] == 0, '直写掉电不应遗失写')
    repeat = ok(root, '/trace', {**settings('back'), 'block': 0})
    require(repeat == back, '重复查地址应得到同一证据')
    other = ok(root, '/trace', {**settings('back'), 'block': 3})
    require(other['writes'] == [] and other['reconciliation']['losses_in_scope'] == 0,
            '无关地址不应出现确认写')
    require(other['reconciliation']['losses_elsewhere'] ==
            other['reconciliation']['recording_losses'] and
            other['reconciliation']['recording_losses'] == full['summary']['lost_writes'],
            '无关地址的掉电账目应指向录制的总数')
    require(request(root, '/trace', {**settings('back'), 'block': 8})[0] == 400, '越界追查地址应拒绝')
    require(request(root, '/trace', {**settings('back'), 'scope': 'block'})[0] == 400,
            '按地址追查缺少 block 应拒绝')
    require(ok(root, '/trace', settings('back'))['scope'] == 'recording', '缺省追查应覆盖整段录制')
    scoped = ok(root, '/export', {**settings('back'), 'scope': 'block', 'block': 0})
    require(scoped['lineage_digest'] != scoped['evidence_digest'] and scoped['block'] == 0,
            '按地址交接应绑定身份链')
    with service(path.with_name('lineage-receiver.sqlite3')) as remote:
        require(request(remote, '/import', {**scoped, 'block': 3})[0] == 422, '地址失配的交接件应拒绝')
        require(ok(remote, '/import', scoped)['digest'] == digest, '按地址交接未入册')
        require(ok(remote, '/trace', {**settings('back'), 'block': 0}) == back, '接收端身份链不一致')
        require(ok(remote, '/recordings') == [{'digest': digest, 'name': lineage['name']}],
                '失配导出不应留下伪录制')
    pressure = limit_recording()
    pressure_digest = ok(root, '/recordings', pressure)['digest']
    work = ok(root, '/trace', {'digest': pressure_digest, 'settings': {'mode': 'back', 'slots': 32},
                               'block': 0})
    require(work['work'] == {'events': 256, 'writes': 4, 'cuts': 0, 'reads': 0, 'tracked_blocks': 1},
            '上限录制的工作量总结不符')
    require(len(work['writes']) == 4, '上限录制热点地址的确认写数不符')
    require(ok(root, '/trace', {'digest': pressure_digest, 'settings': {'mode': 'back', 'slots': 32},
                                'block': 0}) == work, '上限录制重复查地址应稳定')
    whole = ok(root, '/trace', {'digest': pressure_digest, 'settings': {'mode': 'back', 'slots': 32},
                                'scope': 'recording'})
    require(whole['scope'] == 'recording' and whole['work']['writes'] == 256 and
            whole['work']['events'] == 256, '整段追查应覆盖全部确认写')
    handoff_all = ok(root, '/export', {'digest': pressure_digest,
                                        'settings': {'mode': 'back', 'slots': 32},
                                        'scope': 'block', 'block': 0})
    require(handoff_all['block'] == 0 and 'lineage_digest' in handoff_all, '上限录制按地址导出失败')
    print('身份链：合并取代、已落稳再覆盖、掉电遗失、恢复读指回、两次掉电逐条对账通过')
    print('压力：上限录制重复查地址与按地址导出可用，工作量有界可复现')


def main():
    parser = argparse.ArgumentParser(description='核对稳界生产工作流')
    parser.add_argument('workflow', choices=('all', 'record', 'read', 'write', 'drain', 'flush',
                                             'fua', 'cut', 'compare', 'inspect', 'handoff', 'lineage'))
    args = parser.parse_args()
    with TemporaryDirectory(prefix='persistscope-') as temp:
        path = Path(temp) / 'source.sqlite3'
        with service(path) as root:
            check(args.workflow, root, path)


if __name__ == '__main__':
    main()
