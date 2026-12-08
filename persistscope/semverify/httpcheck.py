"""通过现有 HTTP 入口核对代表边界。

与 ``persistscope.verify`` 一样启动真实的 ``ThreadingHTTPServer``（临时 SQLite
目录、回环地址），但判定预期值仍全部来自独立 oracle：HTTP 响应只是另一条
SUT 观察通道。覆盖 /example、/recordings、/replay、/export、/import 与错误边界。
"""

import json
import threading
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .diff import normalize_production
from .oracle import run_reference
from .space import (HTTP_HANDOFF_SETTING, HTTP_HANDOFF_WITNESS,
                    HTTP_WITNESS_IDS, SETTINGS_BY_LABEL, WITNESS_BY_ID)

PREFIX = '/api/steadiness'


@contextmanager
def serve(db_path):
    from persistscope.server import open_server  # 生产传输层（被核对对象）

    server = open_server(0, db_path)
    # 安静化访问日志；语义结果不依赖日志。
    from persistscope.server import Handler
    Handler.log_message = lambda self, fmt, *args: None
    worker = threading.Thread(target=server.serve_forever,
                              kwargs={'poll_interval': 0.02}, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()


def request(root, route, document=None, method=None):
    data = None if document is None else json.dumps(document).encode('utf-8')
    req = Request(root + PREFIX + route, data=data,
                  headers={'Content-Type': 'application/json'},
                  method=method or ('POST' if document is not None else 'GET'))
    try:
        with urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def get_text(root, path):
    try:
        with urlopen(root + path, timeout=10) as response:
            return response.status, response.read().decode('utf-8', errors='replace')
    except HTTPError as error:
        return error.code, error.read().decode('utf-8', errors='replace')


def _check(check_id, title, ok, detail, case_id=None, recording=None,
           settings=None, reference=None, actual=None, divergence=None):
    return {'id': check_id, 'title': title, 'ok': ok, 'detail': detail,
            'case_id': case_id, 'recording': recording, 'settings': settings,
            'reference': reference, 'actual': actual, 'divergence': divergence}


def _compare_http(check_id, title, root, recording, settings, case_id):
    code, receipt = request(root, '/recordings', recording)
    if code != 200:
        return _check(check_id, title, False,
                      f'录制入库失败 HTTP {code}: {receipt}', case_id, recording, settings)
    digest = receipt['digest']
    code, result = request(root, '/replay', {'digest': digest, 'settings': settings})
    if code != 200:
        return _check(check_id, title, False,
                      f'HTTP /replay 失败 {code}: {result}', case_id, recording, settings)
    reference = run_reference(recording, settings)
    actual = normalize_production(result)
    from .diff import first_divergence
    divergence = first_divergence(reference, actual)
    return _check(check_id, title, divergence is None,
                  'HTTP 迹线与独立 oracle 完全一致' if divergence is None
                  else f'首个分歧 {divergence["path_text"]}',
                  case_id, recording, settings, reference, actual, divergence)


def expected_compare_differences(recording, left_settings, right_settings):
    """用两份独立 oracle 迹线按 production.comparison 同构标准推导差异列表。"""
    left = run_reference(recording, left_settings)
    right = run_reference(recording, right_settings)
    differences = []
    for a, b in zip(left['events'], right['events'], strict=True):
        stable = [x['block'] for x, y in zip(a['blocks'], b['blocks'], strict=True)
                  if x['stable'] != y['stable']]
        visible = [x['block'] for x, y in zip(a['blocks'], b['blocks'], strict=True)
                   if x['visible'] != y['visible']]
        effects = [name for name in ('read', 'commits', 'evictions', 'lost')
                   if a[name] != b[name]]
        if stable or visible or effects:
            differences.append({'index': a['index'], 'id': a['command_id'],
                                'stable': stable, 'visible': visible,
                                'effects': effects})
    return differences


def _compare_endpoint_check(check_id, title, root, digest, recording,
                            left_settings, right_settings):
    from .diff import first_divergence
    code, verdict = request(root, '/compare',
                            {'digest': digest, 'left': left_settings,
                             'right': right_settings})
    if code != 200:
        return _check(check_id, title, False, f'HTTP /compare 失败 {code}: {verdict}')
    expected = expected_compare_differences(recording, left_settings, right_settings)
    actual = verdict.get('differences')
    divergence = first_divergence(expected, actual)
    return _check(check_id, title, divergence is None,
                  f'/compare 差异对齐与 oracle 推导一致（{len(actual)} 个请求帧有差异）'
                  if divergence is None else f'/compare 分歧：{divergence["path_text"]}',
                  check_id, recording, left_settings, None, None, divergence)


def run_http_tier():
    """执行全部 HTTP 代表边界检查，返回 check 列表（失败含完整迹线）。"""
    checks = []
    with TemporaryDirectory(prefix='semverify-http-') as temp:
        db_path = Path(temp) / 'source.sqlite3'
        with serve(db_path) as root:
            # 1) 随包示例：GET /example -> 入库 -> 两种策略 HTTP 复演 vs oracle。
            code, example = request(root, '/example')
            checks.append(_check('HTTP-00', 'GET /example 送达随包录制',
                                 code == 200 and example.get('format') == 1,
                                 f'HTTP {code}，命令数 {len(example.get("commands", []))}'))
            if code == 200:
                code, receipt = request(root, '/recordings', example)
                example_digest = receipt.get('digest') if code == 200 else None
                checks.append(_check('HTTP-01', '示例录制入库得到摘要',
                                     code == 200 and bool(example_digest),
                                     f'HTTP {code} digest={example_digest}'))
                if example_digest:
                    code, reopened = request(root, f'/recordings/{example_digest}')
                    checks.append(_check(
                        'HTTP-01b', 'GET /recordings/{digest} 按摘要重开示例',
                        code == 200 and reopened.get('name') == example.get('name'),
                        f'HTTP {code} name={reopened.get("name") if isinstance(reopened, dict) else reopened}'))
                if example_digest:
                    for label in ('back-slots2', 'through-slots2'):
                        settings = SETTINGS_BY_LABEL[label]
                        cid = f'HTTP-EXAMPLE@{label}'
                        code, result = request(
                            root, '/replay', {'digest': example_digest, 'settings': settings})
                        if code != 200:
                            checks.append(_check(cid, f'示例 HTTP 复演 {label}', False,
                                                 f'HTTP {code}: {result}'))
                            continue
                        reference = run_reference(example, settings)
                        actual = normalize_production(result)
                        from .diff import first_divergence
                        divergence = first_divergence(reference, actual)
                        checks.append(_check(
                            cid, f'随包示例经 HTTP 与 oracle 一致（{label}）',
                            divergence is None,
                            '逐步骤主机/介质/身份/原因全部一致' if divergence is None
                            else f'首个分歧 {divergence["path_text"]}',
                            cid, example, settings, reference, actual, divergence))

                # /compare 现有入口：差异对齐必须与两份独立 oracle 迹线的推导一致。
                checks.append(_compare_endpoint_check(
                    'HTTP-COMPARE-POLICY',
                    '随包示例 /compare（back/2 vs through/2）与 oracle 差异推导一致',
                    root, example_digest, example,
                    SETTINGS_BY_LABEL['back-slots2'], SETTINGS_BY_LABEL['through-slots2']))
                checks.append(_compare_endpoint_check(
                    'HTTP-COMPARE-SAME',
                    '随包示例 /compare 同策略对照无差异',
                    root, example_digest, example,
                    SETTINGS_BY_LABEL['back-slots2'], SETTINGS_BY_LABEL['back-slots2']))

            # 2) W 层代表边界经真实 HTTP 入口核对。
            http_settings = {
                'W11': HTTP_HANDOFF_SETTING, 'W07': 'back-slots2',
                'W20': 'back-slots2', 'W14': 'back-slots2',
                'W18': 'back-slots2', 'W31': 'through-slots2',
                'W13': 'back-slots2', 'W35': 'back-slots2',
            }
            for wid in HTTP_WITNESS_IDS:
                witness = WITNESS_BY_ID[wid]
                label = http_settings[wid]
                settings = SETTINGS_BY_LABEL[label]
                cid = f'HTTP-{wid}@{label}'
                checks.append(_compare_http(
                    f'HTTP-{wid}', f'代表边界 {wid} {witness["title"]}（HTTP {label}）',
                    root, witness['recording'], settings, cid))

            # 3) 交接闭环：export -> 另起服务 import -> replay，证据必须过独立 oracle。
            handoff = WITNESS_BY_ID[HTTP_HANDOFF_WITNESS]
            hsettings = SETTINGS_BY_LABEL[HTTP_HANDOFF_SETTING]
            code, receipt = request(root, '/recordings', handoff['recording'])
            hdigest = receipt['digest'] if code == 200 else None
            package = None
            if hdigest:
                code, package = request(root, '/export',
                                        {'digest': hdigest, 'settings': hsettings})
                checks.append(_check('HTTP-HANDOFF-EXPORT', '现有 /export 生成交接件',
                                     code == 200 and package.get('evidence_digest'),
                                     f'HTTP {code}'))
            with TemporaryDirectory(prefix='semverify-receiver-') as remote_temp:
                remote_db = Path(remote_temp) / 'receiver.sqlite3'
                with serve(remote_db) as remote:
                    code, listing = request(remote, '/recordings')
                    checks.append(_check('HTTP-HANDOFF-EMPTY', '接收端目录初始为空',
                                         code == 200 and listing == [],
                                         f'HTTP {code} listing={listing}'))
                    if package is not None:
                        tampered = {**package,
                                    'settings': {'mode': 'through', 'slots': 2}}
                        code, denied = request(remote, '/import', tampered)
                        checks.append(_check(
                            'HTTP-HANDOFF-TAMPER', '篡改策略的交接件被 /import 拒绝（422）',
                            code == 422 and denied.get('error') == 'evidence_mismatch',
                            f'HTTP {code} {denied.get("error")}'))
                        code, saved = request(remote, '/import', package)
                        checks.append(_check(
                            'HTTP-HANDOFF-IMPORT', '有效交接件在另一服务入册',
                            code == 200 and saved.get('digest') == hdigest,
                            f'HTTP {code} saved={saved}'))
                        if code == 200:
                            cid = f'HTTP-HANDOFF-REPLAY@{HTTP_HANDOFF_SETTING}'
                            code, result = request(
                                remote, '/replay',
                                {'digest': saved['digest'], 'settings': hsettings})
                            reference = run_reference(handoff['recording'], hsettings)
                            actual = normalize_production(result) if code == 200 else None
                            from .diff import first_divergence
                            divergence = None if actual is None else \
                                first_divergence(reference, actual)
                            checks.append(_check(
                                'HTTP-HANDOFF-ORACLE',
                                '交接件接收端复演结果与独立 oracle 一致（不只同引擎自洽）',
                                code == 200 and divergence is None,
                                '接收端 HTTP 迹线通过独立语义判定'
                                if divergence is None else
                                f'HTTP {code} 分歧：{divergence["path_text"] if divergence else result}',
                                cid, handoff['recording'], hsettings,
                                reference, actual, divergence))

            # 4) 错误边界经 HTTP 核对（校验/摘要/设置）。
            bad_address = {**WITNESS_BY_ID['W01']['recording'],
                           'name': 'semverify-neg-address',
                           'commands': [{'id': 'bad', 'op': 'read', 'block': 9}]}
            code, body = request(root, '/recordings', bad_address)
            checks.append(_check('HTTP-NEG-ADDRESS', '越界地址经 HTTP 拒绝（400）',
                                 code == 400 and body.get('error') == 'bad_number',
                                 f'HTTP {code} {body.get("error")}: {body.get("message")}'))

            code, body = request(root, '/replay',
                                 {'digest': hdigest or 'a' * 64,
                                  'settings': {'mode': 'back', 'slots': 0}})
            checks.append(_check('HTTP-NEG-SETTINGS', '非法槽数经 HTTP 拒绝（400）',
                                 code == 400 and body.get('error') == 'bad_number',
                                 f'HTTP {code} {body.get("error")}'))

            code, body = request(root, '/replay',
                                 {'digest': 'a' * 64,
                                  'settings': {'mode': 'back', 'slots': 1}})
            checks.append(_check('HTTP-NEG-DIGEST', '未知摘要经 HTTP 返回 404',
                                 code == 404 and body.get('error') == 'missing_recording',
                                 f'HTTP {code} {body.get("error")}'))

            dup = {**WITNESS_BY_ID['W01']['recording'], 'name': 'semverify-neg-dup',
                   'commands': [{'id': 'dup', 'op': 'read', 'block': 0},
                                {'id': 'dup', 'op': 'read', 'block': 1}]}
            code, body = request(root, '/recordings', dup)
            checks.append(_check('HTTP-NEG-DUPID', '重复命令 ID 经 HTTP 拒绝（400）',
                                 code == 400 and body.get('error') == 'duplicate_command',
                                 f'HTTP {code} {body.get("error")}'))

            bad_data = {**WITNESS_BY_ID['W01']['recording'], 'name': 'semverify-neg-data',
                        'commands': [{'id': 'baddata', 'op': 'write', 'block': 0,
                                      'data': 'gg' * 16}]}
            code, body = request(root, '/recordings', bad_data)
            checks.append(_check('HTTP-NEG-DATA', '非法块数据经 HTTP 拒绝（400）',
                                 code == 400 and body.get('error') == 'bad_data',
                                 f'HTTP {code} {body.get("error")}'))

            code, listing = request(root, '/recordings')
            checks.append(_check('HTTP-CATALOG', '录制目录可经 HTTP 列出且含本批录制',
                                 code == 200 and isinstance(listing, list)
                                 and len(listing) >= 8,
                                 f'HTTP {code} 目录条数 {len(listing) if isinstance(listing, list) else "?"}'))

            status, html = get_text(root, '/')
            checks.append(_check('HTTP-STATIC-INDEX', '现有 HTTP 入口送达浏览器工作台首页',
                                 status == 200 and '请求时间轨' in html,
                                 f'HTTP {status}，首页 {len(html)} 字符，含时间轨标记'))

            code, body = request(root, '/no-such-route', {'x': 1})
            checks.append(_check('HTTP-NEG-ROUTE', '未知 POST 路由经 HTTP 返回 404',
                                 code == 404 and body.get('error') == 'missing_route',
                                 f'HTTP {code} {body.get("error")}'))
    return checks
