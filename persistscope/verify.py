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
from .reduce import reduce_recording
from .recordings import parse_recording
from .settings import parse_settings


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
    if chosen('reduce'):
        fixture_path = Path(__file__).resolve().parents[1] / 'examples' / 'reduce_witness.json'
        fixture = json.loads(fixture_path.read_text(encoding='utf-8'))
        fx_digest = ok(root, '/recordings', fixture)['digest']
        query = {'digest': fx_digest, 'settings': {'mode': 'back', 'slots': 3},
                 'cut_id': 'cut-field', 'block': 0, 'budget': 1000}
        code, bad = request(root, '/reduce', {**query, 'block': 1})
        require(code == 422 and bad['error'] == 'witness_not_found', '无遗失见证的块必须拒绝约简')
        report = ok(root, '/reduce', query)
        wo, wr = report['witness_original'], report['witness_recomputed']
        pattern = 'c0de' * 8
        require(wo['lost_write'] == 'w-lost' and wo['recovered_write'] == 'w-stable', '原始掉电见证身份不符')
        require(wo['lost_data'] == wo['recovered_data'] == pattern, '同值覆盖字节不符')
        require(wr['lost_write'] == 'w-lost' and wr['recovered_write'] == 'w-stable'
                and report['witness_preserved'] is True, '约简复算未保持同一写身份见证')
        require(report['identity_note']['same_bytes_lost_vs_recovered'] is True, '同字节必须按写身份区分')
        reduction = report['reduction']
        expected_kept = ['w-stable', 'chain-fill-2', 'chain-order-touch',
                         'rd-evict-stable', 'w-lost', 'cut-field']
        expected_deleted = ['field-warm', 'noise-a1', 'noise-a2', 'noise-flush-early',
                            'noise-drain-null', 'noise-touch-1', 'noise-touch-2',
                            'noise-same-x1', 'noise-same-x2', 'noise-fua-2',
                            'chain-fill-1', 'press-w4', 'tap-clean-b3', 'guard-lost-0',
                            'press-w5', 'tap-clean-b3-2', 'guard-lost-0-2',
                            'cancel-dup-read', 'cancel-dup-read-2', 'cancel-pair-w',
                            'cancel-pair-r', 'after-recover-0', 'tail-write', 'tail-flush']
        require(reduction['original_commands'] == 30 and reduction['reduced_commands'] == 6,
                '混合录制约简规模不符')
        require(reduction['kept_ids'] == expected_kept, '约简保留核心与因果链不符：' + str(reduction['kept_ids']))
        require(reduction['deleted_ids'] == expected_deleted, '实际删除步骤集合不符：' + str(reduction['deleted_ids']))
        cert = report['certification']
        require(cert['single_deletion_minimal'] is True and cert['certificate_items'] == 5
                and cert['unchecked_items'] == [], '逐条删除证书不完整')
        require(all(row['checked'] and row['deletion_preserves_witness'] is False
                    for row in report['certificate']), '终轮证书应证明每个保留项单独删除都破坏见证')
        rd_cert = next(row for row in report['certificate'] if row['id'] == 'rd-evict-stable')
        require('rd-evict-stable' in rd_cert['explanation'] and '淘汰' in rd_cert['explanation'],
                '读触发淘汰的换对象解释缺失')
        lineage = report['lineage']
        require(lineage['recovered_source']['write'] == 'w-stable'
                and lineage['recovered_source']['cause'] == 'evict'
                and lineage['recovered_source']['event_id'] == 'rd-evict-stable',
                '恢复稳定版本的读淘汰链归因错误')
        require(report['budget']['search_checks_used'] <= 1000 and report['budget']['exhausted'] is False,
                '检查预算记账错误')
        red_receipt = ok(root, '/recordings', report['reduced_recording'])
        require(red_receipt['digest'] == report['reduced_digest'], '约简录制规范摘要不符')
        red_replay = ok(root, '/replay', {'digest': red_receipt['digest'], 'settings': report['settings']})
        require(red_replay['summary'] == report['recomputed_summary'], '约简录制复演摘要与报告不符')
        red_cut = next(event for event in red_replay['events'] if event['command']['id'] == 'cut-field')
        red_row = next(row for row in red_cut['effects']['lost'] if row['block'] == 0)
        require(red_row['acknowledged']['write'] == 'w-lost' and red_row['recovered']['write'] == 'w-stable',
                '约简录制 HTTP 复演见证不符')
        package = ok(root, '/export', {'digest': red_receipt['digest'], 'settings': report['settings']})
        require(package['evidence_digest'] == report['evidence_digest'], '交接件证据摘要与约简报告不符')
        with service(path.with_name('reduce-receiver.sqlite3')) as remote:
            imported = ok(remote, '/import', package)
            require(imported['digest'] == red_receipt['digest'], '约简交接件入册摘要不符')
            remote_replay = ok(remote, '/replay', {'digest': imported['digest'], 'settings': report['settings']})
            require(remote_replay == red_replay, '接收端交接复算与约简端不一致')
            require(ok(remote, '/import', report['handoff'])['digest'] == red_receipt['digest'],
                    '报告内嵌交接件复算失败')
        require(ok(root, '/recordings/' + fx_digest)['commands'] == fixture['commands'], '原始录制被约简流程改动')
        np_report = ok(root, '/reduce', {'digest': digest, 'settings': args['settings'],
                                         'cut_id': 'power-a', 'block': 0, 'budget': 400})
        require(np_report['witness_original']['lost_write'] == 'plate'
                and np_report['witness_original']['recovered_write'] is None, '铭牌见证提取错误')
        require(np_report['certification']['single_deletion_minimal'] is True, '铭牌约简逐条证书失败')
        require(np_report['reduction']['kept_ids'] == ['plate', 'power-a'],
                '铭牌最小核心不符：' + str(np_report['reduction']['kept_ids']))
        starved = reduce_recording(parse_recording(fixture),
                                   parse_settings({'mode': 'back', 'slots': 3}),
                                   'cut-field', 0, budget=12)
        require(starved['budget']['exhausted'] is True
                and starved['certification']['single_deletion_minimal'] is False, '预算耗尽状态未如实标记')
        require(bool(starved['uncertainty']) and starved['witness_preserved'] is True,
                '预算不足时必须给出剩余不确定性且已得约简仍保见证')
        require(len(starved['reduction']['kept_ids']) < 30, '预算内仍应产生实际约简')
        print('约简：混合录制 30→6 保身份见证、逐条反证、读淘汰归因、交接复算与预算不确定性通过')


def main():
    parser = argparse.ArgumentParser(description='核对稳界生产工作流')
    parser.add_argument('workflow', choices=('all', 'record', 'read', 'write', 'drain', 'flush',
                                             'fua', 'cut', 'reduce', 'compare', 'inspect', 'handoff'))
    args = parser.parse_args()
    with TemporaryDirectory(prefix='persistscope-') as temp:
        path = Path(temp) / 'source.sqlite3'
        with service(path) as root:
            check(args.workflow, root, path)


if __name__ == '__main__':
    main()
