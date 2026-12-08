"""实际覆盖范围计量：语义标签矩阵 + 生产模块行覆盖追踪（标准库 settrace）。"""

import ast
import sys
from pathlib import Path


def tags_for_trace(view, recording=None, setting_label=None):
    """从一份已比对的语义迹线派生它实际触达的规则标签。"""
    tags = set()
    if setting_label:
        tags.add(f'settings.{setting_label}')
    for event in view['events']:
        op = event['op']
        tags.add(f'op.{op}')
        if event['read']:
            tags.add('read.' + ('hit' if event['read']['source'] == 'cache'
                                 else 'miss'))
            if event['epoch'] >= 1:
                tags.add('read.after-cut')
            if event['read']['write'] is not None:
                tags.add('read.identity')
        for commit in event['commits']:
            tags.add(f'commit.{commit["cause"]}')
        for eviction in event['evictions']:
            tags.add('evict.dirty' if eviction['dirty'] else 'evict.clean')
        if op == 'cut':
            if event['lost']:
                tags.add('cut.lost')
                for item in event['lost']:
                    if item['acknowledged']['write'] is not None:
                        tags.add('cut.lost-latest')
            else:
                tags.add('cut.empty')
        if event['epoch'] >= 1 and op != 'cut':
            tags.add('epoch.advanced')
    if recording is not None:
        identities = {}
        for command in recording['commands']:
            if command['op'] in ('write', 'fua'):
                key = (command['block'], command['data'])
                identities.setdefault(key, set()).add(command['id'])
        if any(len(ids) >= 2 for ids in identities.values()):
            tags.add('identity.same-bytes-new-id')
        if any(c['op'] == 'drain' and c['budget'] == 1 for c in recording['commands']):
            tags.add('budget.single')
        if any(c['op'] == 'drain' and c['budget'] >= 2 for c in recording['commands']):
            tags.add('budget.multi')
        if any(c['op'] == 'drain' and c['budget'] == 32 for c in recording['commands']):
            tags.add('budget.max32')
    return tags


class LineCoverage:
    """轻量行覆盖收集器：只统计**生产包** ``persistscope/*.py`` 的命中行。

    验证套件自身（``persistscope.semverify``）不是被验证对象，不计入覆盖率；
    其有效性由标签矩阵、内置自检与故障注入实验证明。追踪在 ``run()`` 入口
    启用，而生产模块在首个用例执行时才延迟导入，因此导入期语句也能被计数；
    HTTP 服务线程通过 ``threading.settrace`` 共享同一收集器。
    """

    def __init__(self, package_root):
        self.root = Path(package_root).resolve()
        self.watch = {}   # 绝对路径 -> 报告用模块名
        for path in self.root.glob('*.py'):
            self.watch[str(path.resolve())] = f'persistscope.{path.stem}'
        self.hits = {path: set() for path in self.watch}
        self._previous = None

    def _trace(self, frame, event, arg):
        if event == 'line':
            path = frame.f_code.co_filename
            if path in self.watch:
                self.hits[path].add(frame.f_lineno)
        return self._trace

    def __enter__(self):
        self._previous = sys.gettrace()
        sys.settrace(self._trace)
        return self

    def __exit__(self, exc_type, exc, tb):
        sys.settrace(self._previous)
        return False

    def report(self):
        rows = []
        for path, module in sorted(self.watch.items(), key=lambda kv: kv[1]):
            source = Path(path).read_text(encoding='utf-8')
            total_lines = len(source.splitlines())
            statement_lines = _statement_lines(source)
            hit = self.hits[path]
            executable_hit = len(hit & statement_lines)
            rows.append({
                'module': module,
                'file': Path(path).relative_to(self.root.parent).as_posix(),
                'source_lines': total_lines,
                'statement_lines': len(statement_lines),
                'hit_lines': len(hit),
                'hit_statement_lines': executable_hit,
                'statement_coverage': round(executable_hit / len(statement_lines), 4)
                if statement_lines else None,
                'unhit_statement_lines': sorted(statement_lines - hit),
            })
        return rows


def _statement_lines(source):
    """收集语句起始行（AST stmt 节点），作为行覆盖率分母。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    return {node.lineno for node in ast.walk(tree) if isinstance(node, ast.stmt)}


class CoverageMatrix:
    """标签 → 触达用例计数与样例 ID。"""

    def __init__(self):
        self.tag_cases = {}
        self.total_cases = 0

    def add(self, tags, case_id):
        self.total_cases += 1
        for tag in tags:
            bucket = self.tag_cases.setdefault(tag, {'count': 0, 'examples': []})
            bucket['count'] += 1
            if len(bucket['examples']) < 6:
                bucket['examples'].append(case_id)

    def document(self):
        return {tag: {'count': item['count'], 'examples': item['examples']}
                for tag, item in sorted(self.tag_cases.items())}
