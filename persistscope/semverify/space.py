"""验证子空间的形式化定义、全量枚举器与具名见证序列。

设计目标：用一个**有限、可公布、可逐例复演**的子空间覆盖稳界全部语义规则与
题目点名的交互链。子空间分两层：

* ``E`` 层（穷举层）：在固定字母表 ``ALPHABET``（19 个命令符号）上，枚举
  长度 1..``max_len`` 的**全部**命令序列，每条录制与设置网格
  ``SETTINGS_GRID``（back/through × 1/2 槽）做笛卡尔积。层内不做任何等价
  归并——每个符号在每个位置、每个前缀上下文里都被执行。
* ``W`` 层（见证层）：长度超过穷举界、或需要精确叙事链的具名长序列
  （见 ``WITNESSES``），每条都带语义标签，逐条走同一 oracle 比对。

地址固定为 3 个（题目下限 2 个；第 3 个地址让“两槽 + 第三地址”的 LRU 淘汰
可达）；写值固定为 2 个 16 字节常量；初始映像固定为地址 0 的无身份种子值，
地址 1/2 隐式全零。预算符号取 1 与 2（单块预算是题目硬性边界；预算大于脏块
数、预算 32 上限等归并边界由 W32/W33/W34 等锚点核对）。

预算外区域的等价归并边界在 ``docs/SEMANTIC_VERIFICATION.md`` 与运行报告中
明确说明，例如：槽数 ≥ 地址数时缓存不再淘汰（W34 用 slots=3/32 锚定平台）；
块数 > 3 只是快照行与地址键的线性扩展，状态机不依赖地址总数做算术。
"""

from itertools import product

# ---- 固定有限维度 -----------------------------------------------------------

BLOCK_COUNT = 3
ADDRESSES = (0, 1, 2)

#: 两种写值（16 字节），与初始种子值互不相同。
VALUE_X = 'aa' * 16
VALUE_Y = '55' * 16
VALUES = (('VX', VALUE_X), ('VY', VALUE_Y))

#: 初始介质：地址 0 有种子字节但没有用户写身份（write=None）；1/2 隐式零。
INITIAL = [{'block': 0, 'data': '0f' * 16}]
INITIAL_SEED_HEX = '0f' * 16
ZERO_HEX = '00' * 16

#: 题目要求的两个槽位边界 × 两种策略。
SETTINGS_GRID = [
    {'label': 'back-slots1', 'mode': 'back', 'slots': 1},
    {'label': 'back-slots2', 'mode': 'back', 'slots': 2},
    {'label': 'through-slots1', 'mode': 'through', 'slots': 1},
    {'label': 'through-slots2', 'mode': 'through', 'slots': 2},
]
SETTINGS_BY_LABEL = {item['label']: {'mode': item['mode'], 'slots': item['slots']}
                     for item in SETTINGS_GRID}

#: 穷举默认长度界（运行预算内全量）；``--deep`` 可提到 4。
DEFAULT_MAX_LEN = 3
DEEP_MAX_LEN = 4

# ---- 命令字母表（19 个符号） ------------------------------------------------

def _symbols():
    symbols = []

    def add(tag, command):
        symbols.append({'tag': tag, 'command': command})

    for address in ADDRESSES:
        add(f'read-a{address}', {'op': 'read', 'block': address})
    for address in ADDRESSES:
        for label, value in VALUES:
            add(f'write-a{address}-{label}',
                {'op': 'write', 'block': address, 'data': value})
    for address in ADDRESSES:
        for label, value in VALUES:
            add(f'fua-a{address}-{label}',
                {'op': 'fua', 'block': address, 'data': value})
    add('drain-budget1', {'op': 'drain', 'budget': 1})
    add('drain-budget2', {'op': 'drain', 'budget': 2})
    add('flush', {'op': 'flush'})
    add('cut', {'op': 'cut'})
    return symbols


ALPHABET = _symbols()
ALPHABET_SIZE = len(ALPHABET)  # 3 读 + 6 写 + 6 FUA + 2 预算 + 1 flush + 1 cut = 19


def sequence_count(max_len):
    """长度 1..max_len 的序列总数 = Σ |A|^k。"""
    total = 0
    power = 1
    for _ in range(max_len):
        power *= ALPHABET_SIZE
        total += power
    return total


def case_run_count(max_len):
    """穷举层设置-用例数 = 序列数 × 设置网格数。"""
    return sequence_count(max_len) * len(SETTINGS_GRID)


def materialize_recording(length, symbol_indexes, ordinal, name_prefix='semverify-e'):
    """把一个符号下标序列物化为合法录制文档（命令 ID 按位置唯一分配）。"""
    commands = []
    for position, symbol_index in enumerate(symbol_indexes, 1):
        symbol = ALPHABET[symbol_index]['command']
        command = {'id': f's{position:02d}'}
        command.update(symbol)
        commands.append(command)
    return {
        'format': 1,
        'name': f'{name_prefix}L{length}-{ordinal:06d}',
        'blocks': BLOCK_COUNT,
        'initial': [dict(row) for row in INITIAL],
        'commands': commands,
    }


def exhaustive_case_id(length, ordinal, setting_label):
    return f'E-L{length}-{ordinal:06d}@{setting_label}'


def parse_exhaustive_case_id(case_id):
    """解析 ``E-L<len>-<ordinal>@<setting-label>``；失败返回 None。"""
    try:
        head, setting_label = case_id.split('@', 1)
        _, length_text, ordinal_text = head.split('-')
        length = int(length_text[1:])
        ordinal = int(ordinal_text)
        settings = SETTINGS_BY_LABEL[setting_label]
    except (ValueError, KeyError):
        return None
    return length, ordinal, settings, setting_label


def materialize_exhaustive_by_ordinal(length, ordinal):
    """按全局序号（仅在该长度的 product 枚举内，0 基）重建序列录制。"""
    for current, indexes in enumerate(product(range(ALPHABET_SIZE), repeat=length)):
        if current == ordinal:
            return materialize_recording(length, indexes, ordinal)
    raise IndexError(f'长度 {length} 不存在序号 {ordinal}')


def iter_exhaustive(max_len):
    """逐序列产出 ``(length, ordinal_in_length, recording)``。"""
    for length in range(1, max_len + 1):
        for ordinal, indexes in enumerate(product(range(ALPHABET_SIZE), repeat=length)):
            yield length, ordinal, materialize_recording(length, indexes, ordinal)


# ---- 具名见证序列（W 层） ---------------------------------------------------

def _r(cid, block):
    return {'id': cid, 'op': 'read', 'block': block}


def _w(cid, block, data=VALUE_X):
    return {'id': cid, 'op': 'write', 'block': block, 'data': data}


def _f(cid, block, data=VALUE_X):
    return {'id': cid, 'op': 'fua', 'block': block, 'data': data}


def _d(cid, budget):
    return {'id': cid, 'op': 'drain', 'budget': budget}


def _fl(cid):
    return {'id': cid, 'op': 'flush'}


def _cu(cid):
    return {'id': cid, 'op': 'cut'}


def _witness(wid, title, commands, tags, settings=None):
    recording = {
        'format': 1,
        'name': f'semverify-{wid.lower()}',
        'blocks': BLOCK_COUNT,
        'initial': [dict(row) for row in INITIAL],
        'commands': commands,
    }
    return {'id': wid, 'title': title, 'tags': tags,
            'settings': settings, 'recording': recording}


FORK_SETTING = ['back-slots2']
EVICT_SETTING = ['back-slots1']
SLOTS3_SETTINGS = [{'mode': 'back', 'slots': 3}, {'mode': 'back', 'slots': 32}]

WITNESSES = [
    _witness('W01', '冷读带种子初始地址', [_r('rd-init', 0)],
             ['read.miss', 'initial.seeded']),
    _witness('W02', '冷读隐式全零地址', [_r('rd-zero', 1)],
             ['read.miss', 'initial.zero']),
    _witness('W03', '回写确认与落稳分离', [_w('w1', 0, VALUE_X)],
             ['write.back.ack', 'commit.absent']),
    _witness('W04', '直写缺席目标直接落稳但不预热', [_w('tw1', 1, VALUE_Y)],
             ['write.through.stable', 'through.absent-bypass']),
    _witness('W05', '直写更新已驻留副本后命中新身份',
             [_r('warm', 0), _w('tw', 0, VALUE_X), _r('look', 0)],
             ['read.hit', 'through.resident-update']),
    _witness('W06', '回写后读命中脏行', [_w('w', 0, VALUE_X), _r('r', 0)],
             ['read.hit', 'write.back.ack']),
    _witness('W07', '同字节两次写仍有新身份并在掉电时认最新',
             [_w('first', 0, VALUE_X), _w('second', 0, VALUE_X), _cu('cut')],
             ['identity.same-bytes-new-id', 'cut.lost-latest']),
    _witness('W08', '同末态路径 A：回写后显式同步',
             [_w('fork-write', 0, VALUE_X), _fl('fork-flush')],
             ['theme.same-endstate', 'commit.flush'], FORK_SETTING),
    _witness('W09', '同末态路径 B：FUA 强制写',
             [_w('fork-write', 0, VALUE_X), _f('fork-fua', 0, VALUE_X)],
             ['theme.same-endstate', 'commit.fua'], FORK_SETTING),
    _witness('W10', '同末态路径 C：单块预算回写',
             [_w('fork-write', 0, VALUE_X), _d('fork-drain', 1)],
             ['theme.same-endstate', 'commit.drain', 'budget.single'], FORK_SETTING),
    _witness('W11', '关键链：一次读经淘汰把脏写推上介质，改变掉电恢复值',
             [_w('put-a', 0, VALUE_X), _r('scout-b', 1), _cu('power'),
              _r('recover-a', 0), _r('recheck-b', 1)],
             ['theme.read-eviction-recovery', 'evict.dirty', 'evict.clean',
              'commit.evict', 'cut.empty', 'read.after-cut'], EVICT_SETTING),
    _witness('W12', 'W11 对照：没有淘汰读时同一写在掉电中遗失',
             [_w('put-a', 0, VALUE_X), _cu('power'), _r('recover-a', 0)],
             ['theme.read-eviction-recovery', 'cut.lost-latest',
              'read.after-cut'], EVICT_SETTING),
    _witness('W13', '两槽 LRU：第三地址准入淘汰最久未用脏行，掉电逐块恢复',
             [_w('w-a', 0, VALUE_X), _w('w-b', 1, VALUE_Y), _r('touch-a', 0),
              _w('w-c', 2, VALUE_X), _cu('cut'),
              _r('rec0', 0), _r('rec1', 1), _r('rec2', 2)],
             ['lru.reorder', 'evict.dirty', 'cut.lost-order', 'read.after-cut'],
             ['back-slots2']),
    _witness('W14', '单块预算按写序只落稳最早一块',
             [_w('paint', 0, VALUE_X), _w('label', 1, VALUE_Y),
              _d('budget', 1), _cu('power'), _r('r0', 0), _r('r1', 1)],
             ['budget.single', 'commit.drain', 'drain.order', 'cut.lost-latest'],
             ['back-slots2']),
    _witness('W15', '预算 2 恰好排清两块',
             [_w('a', 0, VALUE_X), _w('b', 1, VALUE_Y), _d('all', 2), _cu('cut')],
             ['budget.multi', 'commit.drain', 'cut.empty'], ['back-slots2']),
    _witness('W16', '预算大于脏块数时提前排空',
             [_w('only', 0, VALUE_X), _d('big', 2), _cu('cut')],
             ['budget.overflow', 'commit.drain', 'cut.empty']),
    _witness('W17', '淘汰与同步混合路径后全部稳定并逐块恢复',
             [_w('a', 0, VALUE_X), _w('b', 1, VALUE_Y), _w('c', 2, VALUE_X),
              _fl('seal'), _cu('cut'), _r('r0', 0), _r('r1', 1), _r('r2', 2)],
             ['commit.evict', 'commit.flush', 'cut.empty', 'read.after-cut'],
             ['back-slots2']),
    _witness('W18', '同步后再写：掉电遗失新身份、恢复同步旧字节',
             [_w('first', 0, VALUE_X), _fl('seal'), _w('second', 0, VALUE_Y),
              _cu('cut'), _r('recover', 0)],
             ['theme.sync-then-loss', 'cut.lost-latest', 'read.after-cut'],
             ['back-slots2']),
    _witness('W19', 'FUA 只落稳目标，别处脏块继续脏并在掉电遗失',
             [_w('dirty-a', 0, VALUE_X), _f('force-c', 2, VALUE_Y),
              _cu('cut'), _r('r2', 2)],
             ['commit.fua', 'fua.scope', 'cut.lost-latest', 'read.after-cut']),
    _witness('W20', 'FUA 更新已驻留脏副本，随后读不得返回旧字节',
             [_w('put', 0, VALUE_X), _f('force', 0, VALUE_Y), _r('read-back', 0)],
             ['fua.resident-update', 'read.hit']),
    _witness('W21', 'FUA 同字节新身份成为介质真实身份',
             [_w('put', 0, VALUE_X), _f('force', 0, VALUE_X),
              _cu('cut'), _r('r0', 0)],
             ['identity.same-bytes-new-id', 'commit.fua', 'cut.empty']),
    _witness('W22', '空缓存直接掉电', [_cu('lonely-cut')],
             ['cut.empty', 'epoch.advance']),
    _witness('W23', '连续两次掉电：首次遗失、二次无脏可丢、恢复旧初始',
             [_w('put', 0, VALUE_X), _cu('cut1'), _cu('cut2'), _r('r0', 0)],
             ['cut.repeat', 'cut.lost-latest', 'read.after-cut']),
    _witness('W24', '掉电后读预热再写、二次掉电仍遗失新写',
             [_w('put', 0, VALUE_X), _cu('cut1'), _r('warm', 0),
              _w('again', 0, VALUE_Y), _cu('cut2'), _r('r0', 0)],
             ['cut.recover-rewrite', 'cut.lost-latest', 'read.after-cut'],
             ['back-slots2']),
    _witness('W25', '读缺失淘汰干净 LRU 行（留见证但无落稳）',
             [_w('a', 0, VALUE_X), _fl('seal'), _w('b', 1, VALUE_Y),
              _r('scout', 2), _cu('cut')],
             ['evict.clean', 'evict.dirty-absent', 'cut.lost-latest'],
             ['back-slots2']),
    _witness('W26', '两次单块预算逐块排清',
             [_w('a', 0, VALUE_X), _w('b', 1, VALUE_Y),
              _d('d1', 1), _d('d2', 1), _cu('cut')],
             ['budget.single', 'drain.order', 'cut.empty'], ['back-slots2']),
    _witness('W27', '空缓存显式同步无介质写', [_fl('nothing')],
             ['flush.empty']),
    _witness('W28', '空缓存预算回写无介质写', [_d('nothing', 1)],
             ['drain.empty', 'budget.single']),
    _witness('W29', '同地址三次覆盖只认最新身份，预算落稳最新版',
             [_w('w1', 0, VALUE_X), _w('w2', 0, VALUE_Y), _w('w3', 0, VALUE_X),
              _d('d', 1), _cu('cut'), _r('r0', 0)],
             ['write.overwrite-chain', 'identity.latest', 'commit.drain']),
    _witness('W30', '缺席 FUA 落稳后，回写另一地址；掉电只遗失回写',
             [_f('f', 2, VALUE_Y), _w('w', 0, VALUE_X),
              _cu('cut'), _r('r2', 2), _r('r0', 0)],
             ['fua.absent-bypass', 'cut.lost-latest', 'read.after-cut']),
    _witness('W31', '直写缺席不预热，随后读来源仍是 medium 且身份为直写 ID',
             [_w('t1', 0, VALUE_X), _r('r0', 0), _w('t2', 1, VALUE_Y), _r('r1', 1)],
             ['through.absent-bypass', 'read.miss', 'read.identity']),
    _witness('W32', '预算上限 32 的合法边界', [_w('a', 0, VALUE_X), _d('max', 32)],
             ['budget.max32', 'commit.drain']),
    _witness('W33', '预算 3 覆盖两块脏值（预算超过脏数）',
             [_w('a', 0, VALUE_X), _w('b', 1, VALUE_Y), _d('three', 3)],
             ['budget.overflow', 'commit.drain']),
    _witness('W34', '槽数 ≥ 地址数的无淘汰平台（slots=3 与 32 锚点）',
             [_w('w-a', 0, VALUE_X), _w('w-b', 1, VALUE_Y), _r('touch-a', 0),
              _w('w-c', 2, VALUE_X), _cu('cut'),
              _r('rec0', 0), _r('rec1', 1), _r('rec2', 2)],
             ['capacity.plateau', 'cut.lost-order', 'lru.reorder'], SLOTS3_SETTINGS),
    _witness('W35', '独立叙事长链：预热/回写/淘汰读/FUA/掉电/恢复/预算/同步/再掉电',
             [_r('warm', 0), _w('plate', 0, VALUE_X), _w('spare', 1, VALUE_Y),
              _r('lookup', 0), _r('scout', 2), _f('stamp', 2, VALUE_X),
              _cu('power-a'), _r('recover', 0), _w('paint', 1, VALUE_Y),
              _w('label', 0, VALUE_Y), _d('budget', 1), _fl('seal'),
              _cu('power-b'), _r('recheck', 0)],
             ['narrative.full', 'theme.read-eviction-recovery', 'budget.single',
              'commit.flush', 'commit.fua', 'cut.repeat', 'read.after-cut']),
    _witness('W36', '直写 + 读预热后，单槽读第三地址淘汰干净行',
             [_w('tw1', 1, VALUE_Y), _r('r1', 1), _w('tw0', 0, VALUE_X),
              _r('r2', 2)],
             ['through.absent-bypass', 'evict.clean', 'read.miss'],
             ['through-slots1']),
    _witness('W37', 'FUA 缺席目标已在介质，随后 flush 不重复漏刷',
             [_w('a', 0, VALUE_X), _f('f', 1, VALUE_Y), _fl('seal'), _cu('cut')],
             ['fua.absent-bypass', 'commit.flush', 'cut.empty']),
]

WITNESS_BY_ID = {w['id']: w for w in WITNESSES}

#: HTTP 入口代表边界（从 W 层挑选，另加随包示例与交接闭环）。
HTTP_WITNESS_IDS = [
    'W11',  # 读淘汰改变恢复（slots=1 back）
    'W07',  # 同值新身份 + 掉电遗失
    'W20',  # FUA 更新驻留副本
    'W14',  # 单块预算次序
    'W18',  # 同步后再写的遗失/恢复
    'W31',  # 直写缺席不预热、读来源 medium
    'W13',  # 两槽 LRU 淘汰
    'W35',  # 完整叙事长链
]
HTTP_PRIMARY_SETTING = 'back-slots2'
HTTP_HANDOFF_WITNESS = 'W11'
HTTP_HANDOFF_SETTING = 'back-slots1'


def subspace_manifest(max_len=DEFAULT_MAX_LEN):
    """返回可写入报告/文档的子空间公布信息（含精确计数）。"""
    return {
        'name': 'PersistScope 独立语义验证有限子空间',
        'addresses': list(ADDRESSES),
        'block_count': BLOCK_COUNT,
        'write_values': [{'label': label, 'hex': value} for label, value in VALUES],
        'initial_image': [dict(row) for row in INITIAL],
        'initial_seed_hex': INITIAL_SEED_HEX,
        'implicit_zero_hex': ZERO_HEX,
        'settings_grid': [{'label': item['label'], 'mode': item['mode'],
                            'slots': item['slots']} for item in SETTINGS_GRID],
        'alphabet_size': ALPHABET_SIZE,
        'alphabet': [{'tag': item['tag'], 'command': item['command']}
                     for item in ALPHABET],
        'exhaustive_max_len': max_len,
        'sequence_counts_by_length': {
            str(length): ALPHABET_SIZE ** length for length in range(1, max_len + 1)},
        'total_sequences': sequence_count(max_len),
        'settings_per_sequence': len(SETTINGS_GRID),
        'total_exhaustive_case_runs': case_run_count(max_len),
        'witness_count': len(WITNESSES),
        'http_witness_ids': HTTP_WITNESS_IDS,
        'equivalence_boundaries': [
            '穷举层 E 在声明字母表与长度界内为全量枚举，不做等价归并。',
            '槽数维度只枚举 1 与 2：slots=1 覆盖每次跨地址准入的淘汰；slots=2 覆盖'
            '多驻留 LRU 重排与第三地址淘汰；slots>=3（本字母表仅 3 地址）无容量压力，'
            '由 W34 在 slots=3/32 锚定同一平台行为。',
            '预算维度枚举 1 与 2：budget=1 为题目要求的单块边界并覆盖写序截取；'
            'budget>=当前脏块数时提前排空，由 W16/W33（budget=2/3）与 W32（上限 32）'
            '锚定；budget 的数值大小只决定截取长度，不改变落稳原因与次序规则。',
            '地址维度固定 0/1/2：状态机对地址键无算术依赖，块数仅决定快照行数与'
            '校验上界；多地址排序（介质快照按地址、脏回写按版本序）由 3 地址覆盖。',
            '长度 > 穷举界的交互由 W 层最长 14 命令的具名链覆盖；所有长链同样逐'
            '步骤与 oracle 比对，失败包携带完整输入。',
        ],
    }
