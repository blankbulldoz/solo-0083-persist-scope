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
from .scenarios import SCENARIOS, load_document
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
    if chosen('admission'):
        check_admission(root)
    if chosen('handoff'):
        package = ok(root, '/export', args)
        changed = {**package, 'settings': {'mode': 'through', 'slots': 2}}
        with service(path.with_name('receiver.sqlite3')) as remote:
            require(request(remote, '/import', changed)[0] == 422, '变更策略的交接件应拒绝')
            require(ok(remote, '/recordings') == [], '失配导入不应进入目录')
            require(ok(remote, '/import', package)['digest'] == digest, '有效交接件未保存')
            require(ok(remote, '/replay', args) == result, '接收端证据不一致')
        print('交接：另一目录复算、证据失配拒绝及一致入册通过')


def replay_scenario(root, key, admission, slots=4):
    document = load_document(key)
    digest = ok(root, '/recordings', document)['digest']
    settings = {'mode': 'back', 'slots': slots, 'admission': admission}
    return digest, ok(root, '/replay', {'digest': digest, 'settings': settings})


def event_map(result):
    return {item['command']['id']: item for item in result['events']}


def decisions(result, ids):
    events = event_map(result)
    return [events[cid]['effects']['read']['admission']['decision'] for cid in ids]


def check_admission(root):
    """读准入新策略 reuse 与基线 lru 的同容量对照及逐事件证据。"""
    examples = ok(root, '/examples')
    require({item['key'] for item in examples} >= set(SCENARIOS), '内置对照场景未送达')
    require(ok(root, '/examples/scan-hotspot')['name'], '场景一文档读取失败')
    require(request(root, '/examples/missing')[0] == 404, '未知内置场景应 404')

    # ---- 场景一：双扫夹热 -------------------------------------------------
    digest1, lru1 = replay_scenario(root, 'scan-hotspot', 'lru')
    _, reuse1 = replay_scenario(root, 'scan-hotspot', 'reuse')
    el, er = event_map(lru1), event_map(reuse1)
    hot_ids = ['hot-reread-1', 'hot-reread-2', 'hot-reread-3', 'hot-reread-4']
    lru_hot_hits = sum(el[cid]['effects']['read']['source'] == 'cache' for cid in hot_ids)
    reuse_hot_hits = sum(er[cid]['effects']['read']['source'] == 'cache' for cid in hot_ids)
    require(lru_hot_hits == 2 and reuse_hot_hits == 4,
            f'热点命中对照错误：lru={lru_hot_hits} reuse={reuse_hot_hits}（应 2/4）')

    def read_dirty_destages(result):
        rows = []
        for event in result['events']:
            if event['effects']['read']:
                rows.extend(c for c in event['effects']['commits'] if c['cause'] == 'evict')
        return rows

    lru_destage = read_dirty_destages(lru1)
    reuse_destage = read_dirty_destages(reuse1)
    require([c['write'] for c in lru_destage] == ['hot-write', 'write-l', 'write-r'],
            '基线读路径应三次诱发脏落稳且次序对应三个未落稳写')
    require([c['block'] for c in lru_destage] == [0, 1, 9], '读诱发脏落稳地址错误')
    require(reuse_destage == [], 'reuse 旁路读不应诱发任何淘汰落稳')

    lru_cut, reuse_cut = el['cut-main']['effects'], er['cut-main']['effects']
    require([item['acknowledged']['write'] for item in lru_cut['lost']] == [],
            '基线的读诱发落稳应使三份写在掉电前进入介质')
    require(sorted(item['acknowledged']['write'] for item in reuse_cut['lost'])
            == ['hot-write', 'write-l', 'write-r'], 'reuse 下三份写应仍在脏缓存并于掉电遗失')
    require(lru_cut['history_reset']['cleared_entries'] == 0, 'lru 不应有附加历史')
    require(reuse_cut['history_reset']['cleared_entries'] == 13
            and reuse_cut['history_reset']['capacity'] == 16
            and reuse_cut['history_reset']['survives_cut'] is False,
            '掉电应清空 13 条 reuse 历史并报告 16 条容量上界')
    require(reuse1['admission']['history_capacity'] == 16
            and reuse1['admission']['history_survives_cut'] is False, '历史空间上界文档错误')

    lru_rec = {cid: el[cid]['effects']['read'] for cid in ('recover-hot', 'recover-l', 'recover-r')}
    reuse_rec = {cid: er[cid]['effects']['read'] for cid in ('recover-hot', 'recover-l', 'recover-r')}
    require(lru_rec['recover-hot']['data'] == 'a0' * 16 and lru_rec['recover-hot']['write'] == 'hot-write',
            '基线掉电后应恢复读诱发落稳的热点写版本')
    require(reuse_rec['recover-hot']['data'] == '01' * 16 and reuse_rec['recover-hot']['write'] is None,
            'reuse 掉电后热点应回退到初始映像')
    require(reuse_rec['recover-l']['data'] == '00' * 16 and reuse_rec['recover-r']['data'] == '00' * 16,
            'reuse 掉电后扫描写应回退全零')

    rejected = er['l1']['effects']['read']
    require(rejected['admission']['decision'] == 'bypass'
            and rejected['admission']['reason'] == 'first-encounter-cold-scan'
            and rejected['admission']['prior_reads'] == 0
            and rejected['admission']['history_capacity'] == 16,
            '缺失读 l1 的旁路准入证据不完整')
    require(er['l1']['effects']['commits'] == [] and er['l1']['effects']['evictions'] == [],
            '被旁路的缺失读不得产生淘汰或落稳')
    admitted_by_reread = er['hot-reread-1']['effects']['read']
    require(admitted_by_reread['source'] == 'cache'
            and admitted_by_reread['admission']['decision'] == 'hit', '热点写后重读应命中')

    # 同录制同容量的 /compare 应按事件对齐两套准入证据；同策略自对照无差异
    query = {'digest': digest1,
             'left': {'mode': 'back', 'slots': 4, 'admission': 'lru'},
             'right': {'mode': 'back', 'slots': 4, 'admission': 'reuse'}}
    verdict = ok(root, '/compare', query)
    require(verdict['left']['admission_decisions'].get('admit') == 18
            and verdict['right']['admission_decisions'].get('bypass') == 16,
            '对照汇总的准入计数错误')
    cut_diff = next(item for item in verdict['differences'] if item['id'] == 'cut-main')
    require('lost' in cut_diff['effects'] and 'history_reset' in cut_diff['effects'],
            '掉电事件的遗失与历史清除应进入对齐差异')
    same = ok(root, '/compare', {**query, 'right': query['left']})
    require(same['differences'] == [], '相同准入策略对照应无差异')
    bad = request(root, '/replay', {'digest': digest1,
                                    'settings': {'mode': 'back', 'slots': 4, 'admission': 'nope'}})
    require(bad[0] == 400 and bad[1]['error'] == 'bad_admission', '未知读准入策略必须拒绝')
    legacy = ok(root, '/replay', {'digest': digest1, 'settings': {'mode': 'back', 'slots': 4}})
    require(legacy['settings']['admission'] == 'lru'
            and legacy['summary'] == lru1['summary'], '省略 admission 必须回退基线且结果不变')

    # ---- 场景二：扫缩成环与重访适应 --------------------------------------
    digest2, lru2 = replay_scenario(root, 'revisit-loop', 'lru')
    _, reuse2 = replay_scenario(root, 'revisit-loop', 'reuse')
    el2, er2 = event_map(lru2), event_map(reuse2)
    loop_a_r1 = [f'a1-{b}' for b in (4, 5, 6, 7)]
    loop_b_r1 = [f'b1-{b}' for b in (16, 17, 18, 19)]
    loop_b_r2 = [f'b2-{b}' for b in (16, 17, 18, 19)]
    loop_b_r3 = [f'b3-{b}' for b in (16, 17, 18, 19)]
    post_r1 = [f'post-r1-{b}' for b in (16, 17, 18, 19)]
    post_r2 = [f'post-r2-{b}' for b in (16, 17, 18, 19)]
    require(decisions(reuse2, loop_a_r1) == ['admit'] * 4,
            '扫描已首次观察的子区间在短环第一轮应凭重访确认准入')
    require(decisions(reuse2, [f'a2-{b}' for b in (4, 5, 6, 7)]) == ['hit'] * 4
            and decisions(reuse2, [f'a3-{b}' for b in (4, 5, 6, 7)]) == ['hit'] * 4,
            '短环 A 第二、三轮应全部缓存命中')
    require(decisions(reuse2, loop_b_r1) == ['bypass'] * 4,
            '全新短环第一轮必须呈现确认延迟（代价）')
    require(decisions(reuse2, loop_b_r2) == ['admit'] * 4
            and decisions(reuse2, loop_b_r3) == ['hit'] * 4,
            '全新短环第二轮准入、第三轮命中，适应多次实际重访失败')
    require(decisions(lru2, loop_b_r1) == ['admit'] * 4
            and decisions(lru2, loop_b_r2) == ['hit'] * 4,
            '基线对全新窗口第一轮即完整准入')
    require(er2['fade-r1']['effects']['read']['source'] == 'cache'
            and er2['fade-r2']['effects']['read']['source'] == 'cache',
            'reuse 下长扫不占槽，淡出的原热点应保持命中')
    require(el2['fade-r1']['effects']['read']['source'] == 'medium'
            and el2['fade-r2']['effects']['read']['source'] == 'cache',
            '基线下长扫应已挤掉原热点，淡出首读为缺失')
    peak = max(row['admission']['history_entries'] or 0
               for event in reuse2['events'] if event['effects']['read']
               for row in [event['effects']['read']])
    require(peak == 17 and reuse2['admission']['history_capacity'] == 20,
            f'历史峰值/上界错误：peak={peak}')
    require(er2['cut-end']['effects']['history_reset']['cleared_entries'] == 17,
            '场景二掉电应清空 17 条历史')
    require(decisions(reuse2, post_r1) == ['bypass'] * 4
            and decisions(reuse2, post_r2) == ['admit'] * 4,
            '掉电清空历史后应重新经历一轮确认再准入')
    require(decisions(lru2, post_r1) == ['admit'] * 4
            and decisions(lru2, post_r2) == ['hit'] * 4,
            '基线掉电后按原规则直接重新预热')
    query2 = {'digest': digest2,
              'left': {'mode': 'back', 'slots': 4, 'admission': 'lru'},
              'right': {'mode': 'back', 'slots': 4, 'admission': 'reuse'}}
    verdict2 = ok(root, '/compare', query2)
    require(verdict2['right']['admission_decisions'].get('bypass') == 21,
            '场景二 reuse 旁路计数应为 21（1 热点首读 + 12 长扫 + 4 新环首轮 + 4 掉电后首轮）')
    print('读准入：双扫夹热的命中/脏落稳/恢复版本与旁路证据通过')
    print('读准入：扫缩成环的重访适应、确认代价、历史上界与掉电清除/再学习通过')


def main():
    parser = argparse.ArgumentParser(description='核对稳界生产工作流')
    parser.add_argument('workflow', choices=('all', 'record', 'read', 'write', 'drain', 'flush',
                                             'fua', 'cut', 'compare', 'inspect', 'handoff',
                                             'admission'))
    args = parser.parse_args()
    with TemporaryDirectory(prefix='persistscope-') as temp:
        path = Path(temp) / 'source.sqlite3'
        with service(path) as root:
            check(args.workflow, root, path)


if __name__ == '__main__':
    main()
