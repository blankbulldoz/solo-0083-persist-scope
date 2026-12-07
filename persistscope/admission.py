"""读入路径的准入策略。

基线策略 ``lru`` 保持规格原有行为：任何读缺失都立即通过
``Cache.insert`` 进入同一个有界 LRU 数据槽，准入前由
``destage.reserve`` 腾出位置（脏受害者先落稳）。

新策略 ``reuse`` 在数据槽之外维护一张**有界重访历史**：

* 历史按地址记录 ``reads``（该地址被读命令实际观察到的次数）与
  ``last``（最近一次读的命令序号），键空间是录制的全部地址
  （``0 .. blocks-1``，块数 2–128），因此历史条目数的硬上界就是
  ``blocks``，与数据槽数无关；
* 首次遇到的缺失读只登记历史、**不占数据槽**（``bypass``），主机
  字节仍由稳定介质提供；
* 同一地址在本上电代次内再次被读（历史中已有至少一次观察）时，
  缺失读才按与基线完全相同的腾位/脏淘汰规则准入（``admit``）；
* 已驻留命中走 LRU 提升，同时累计历史；若准入后又被淘汰，后续缺失
  读凭历史立即重新准入；
* 掉电 ``cut`` 与数据槽一样清空这张易失历史，并在 cut 事件证据中
  记录清除条目数；介质与写入身份不受影响。

准入证据逐事件写入 ``effects.read.admission``，复演结果顶层的
``admission`` 文档给出规则、空间上界与终态历史。
"""

from collections import OrderedDict
from dataclasses import dataclass

from .cache import Line
from .destage import reserve


@dataclass(frozen=True)
class AdmissionMeta:
    policy: str
    rule: str
    history_capacity: int
    history_survives_cut: bool
    entry_fields: tuple[str, ...]

    def document(self, history_size=0, history=()):
        return {
            'policy': self.policy,
            'rule': self.rule,
            'history_capacity': self.history_capacity,
            'history_entries': history_size,
            'history_survives_cut': self.history_survives_cut,
            'entry_fields': list(self.entry_fields),
            'history': list(history),
        }


class ReadHistory:
    """地址 -> {'reads': int, 'last': int} 的有界表；键不超过块数。"""

    def __init__(self, capacity):
        self.capacity = capacity
        self.records = OrderedDict()

    def read_count(self, address):
        record = self.records.get(address)
        return 0 if record is None else record['reads']

    def observe(self, address, order):
        record = self.records.get(address)
        if record is None:
            if len(self.records) >= self.capacity:
                raise RuntimeError('读历史上界被突破。')
            record = {'reads': 0, 'last': 0}
            self.records[address] = record
        record['reads'] += 1
        record['last'] = order
        self.records.move_to_end(address)
        return record

    def reset(self):
        cleared = len(self.records)
        self.records.clear()
        return cleared

    def document(self):
        return [{'block': address, 'reads': record['reads'], 'last': record['last']}
                for address, record in self.records.items()]


class ReadAdmission:
    """按设置决定读缺失是否进入数据槽，并产出可对照的逐事件证据。"""

    def __init__(self, name, block_count):
        self.name = name
        self.block_count = block_count
        if name == 'reuse':
            self.history = ReadHistory(block_count)
            self.meta = AdmissionMeta(
                'reuse',
                '首次冷读仅登记重访历史并旁路介质；同一地址第二次及以后被读的缺失才准入，'
                '准入仍走同一数据槽上限与脏淘汰先落稳规则。',
                block_count, False, ('block', 'reads', 'last'))
        else:
            self.history = None
            self.meta = AdmissionMeta(
                'lru', '读缺失一律完整准入共享 LRU 数据槽（基线行为）。',
                0, False, ())

    # -- 读路径 -------------------------------------------------------
    def hit_trace(self, address, order):
        """缓存命中：LRU 提升已由 Cache.access 完成。"""
        if self.history is not None:
            prior = self.history.read_count(address)
            record = self.history.observe(address, order)
            return {'policy': self.name, 'decision': 'hit', 'reason': 'resident-lru',
                    'prior_reads': prior, 'observed_reads': record['reads'],
                    'history_entries': len(self.history.records),
                    'history_capacity': self.history.capacity}
        return {'policy': self.name, 'decision': 'hit', 'reason': 'shared-lru'}

    def miss(self, cache, medium, address, order, effects):
        """处理读缺失，返回 ``(用于读证据的 Line, 准入痕迹)``。

        只有真正准入时才调用 ``reserve`` + ``Cache.insert``，因此旁路
        读不会诱发任何淘汰或脏落稳。
        """
        if self.name == 'lru':
            reserve(cache, medium, address, effects)
            line = Line(medium.read(address), False)
            cache.insert(address, line)
            trace = {'policy': 'lru', 'decision': 'admit', 'reason': 'shared-lru-miss',
                     'prior_reads': None, 'history_entries': 0, 'history_capacity': 0}
            return line, trace

        prior = self.history.read_count(address)
        if prior >= 1:
            reserve(cache, medium, address, effects)
            line = Line(medium.read(address), False)
            cache.insert(address, line)
            decision, reason = 'admit', 'reread-confirmed'
        else:
            # 首次遭遇：字节来自介质，构造只读视图用于证据，绝不插入数据槽。
            line = Line(medium.read(address), False)
            decision, reason = 'bypass', 'first-encounter-cold-scan'
        record = self.history.observe(address, order)
        trace = {'policy': 'reuse', 'decision': decision, 'reason': reason,
                 'prior_reads': prior, 'observed_reads': record['reads'],
                 'history_entries': len(self.history.records),
                 'history_capacity': self.history.capacity}
        return line, trace

    # -- 掉电 ---------------------------------------------------------
    def reset_for_cut(self):
        if self.history is None:
            return {'policy': 'lru', 'cleared_entries': 0, 'capacity': 0,
                    'survives_cut': False, 'note': '基线策略无附加读历史。'}
        cleared = self.history.reset()
        return {'policy': 'reuse', 'cleared_entries': cleared,
                'capacity': self.history.capacity, 'survives_cut': False,
                'note': '读准入历史位于易失内存，随掉电清空；稳定介质与写身份保留。'}

    # -- 结果文档 -----------------------------------------------------
    def document(self):
        if self.history is None:
            return self.meta.document()
        return self.meta.document(len(self.history.records), self.history.document())
