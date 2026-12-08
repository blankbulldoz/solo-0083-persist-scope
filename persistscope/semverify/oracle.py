"""独立语义参照模型（独立预言机）。

本模块只依据 ``PROJECT_SPEC.md`` 与 ``README.md`` 公布的语义，用标准库
重新实现稳界的有界块设备：稳定介质、有界 LRU 缓存、脏版本写序、五种落稳
原因、单块预算、显式同步、FUA 与掉电恢复。

硬约束：本模块**不得**导入 ``persistscope.device`` / ``cache`` / ``medium`` /
``destage`` / ``recovery`` / ``replay`` 等任何生产决策模块。预期值全部由
这里的状态转移计算；生产复演只作为被核对对象，由 ``runner`` 另行调用。

输出形状与生产复演的“语义事实投影”一致（见 :mod:`persistscope.semverify.diff`），
便于逐步骤、逐字段比对：

* ``initial``：首条命令之前每个地址的稳定值/身份与驻留；
* ``events[i]``：第 i+1 条命令之后的主机可见值（``blocks[].visible``）、
  介质值（``blocks[].stable``）、真实写身份（版本里的 ``write``）、
  落稳记录（``commits[].cause``）、淘汰见证（``evictions``）与掉电遗失
  对照（``lost``），以及读来源、代次和脏槽数。
"""

from collections import OrderedDict
from dataclasses import dataclass

BLOCK_BYTES = 16
ZERO_HEX = '00' * BLOCK_BYTES

#: 规格允许的全部落稳原因；oracle 只会产生这五种。
CAUSE_EVICT = 'evict'
CAUSE_THROUGH = 'through'
CAUSE_FUA = 'fua'
CAUSE_FLUSH = 'flush'
CAUSE_DRAIN = 'drain'

READ_SOURCE_CACHE = 'cache'
READ_SOURCE_MEDIUM = 'medium'

RES_ABSENT = 'absent'
RES_CLEAN = 'clean'
RES_DIRTY = 'dirty'


@dataclass(frozen=True)
class RefVersion:
    """一块 16 字节的版本；``write`` 是产生它的命令 ID，初始介质为 ``None``。"""

    data: bytes
    write: str | None = None
    order: int = 0

    def document(self):
        return {'data': self.data.hex(), 'write': self.write}


ZERO_VERSION = RefVersion(bytes(BLOCK_BYTES), None, 0)


@dataclass
class RefLine:
    """缓存槽中的一行：版本 + 脏标记。"""

    version: RefVersion
    dirty: bool


class ReferenceDevice:
    """与生产实现完全独立的状态机；方法名也刻意不同，避免照抄结构。"""

    def __init__(self, recording):
        self.block_count = recording['blocks']
        self.mode = recording['_settings']['mode']
        self.slots = recording['_settings']['slots']
        # 稳定介质：只保存显式初始行与已落稳版本；缺省地址读全零且无身份。
        self.medium = {}
        for row in recording.get('initial', []):
            self.medium[row['block']] = RefVersion(
                bytes.fromhex(row['data']), None, 0)
        # LRU 顺序：队首最久未用，队尾最近使用。
        self.cache = OrderedDict()
        self.epoch = 0

    # ---- 基础观察 -------------------------------------------------------

    def medium_version(self, address):
        return self.medium.get(address, ZERO_VERSION)

    def block_row(self, address):
        stable = self.medium_version(address)
        line = self.cache.get(address)
        if line is None:
            visible = stable
            residency = RES_ABSENT
        else:
            visible = line.version
            residency = RES_DIRTY if line.dirty else RES_CLEAN
        return {
            'block': address,
            'stable': stable.document(),
            'visible': visible.document(),
            'residency': residency,
        }

    def snapshot(self):
        return [self.block_row(address) for address in range(self.block_count)]

    def dirty_lines_in_write_order(self):
        """当前全部脏行，按其版本的写入序号升序（相同地址只可能有一行）。"""
        return sorted(
            ((address, line) for address, line in self.cache.items() if line.dirty),
            key=lambda item: item[1].version.order,
        )

    # ---- 落稳与淘汰（独立实现同一组规则） ------------------------------

    def commit_to_medium(self, address, version, commits, cause):
        self.medium[address] = version
        commits.append({'block': address, **version.document(), 'cause': cause})

    def evict_lru_if_full(self, address, commits, evictions):
        """为 ``address`` 准入腾出一个槽；地址已驻留或容量未满时不淘汰。

        淘汰的若是脏行，必须先按淘汰原因落稳，再留淘汰见证；干净行只留见证。
        无论脏净，淘汰见证都记录被淘汰行的真实写身份。
        """
        if address in self.cache or len(self.cache) < self.slots:
            return
        victim_address, victim_line = self.cache.popitem(last=False)
        if victim_line.dirty:
            self.commit_to_medium(
                victim_address, victim_line.version, commits, CAUSE_EVICT)
        evictions.append({
            'block': victim_address,
            'dirty': victim_line.dirty,
            'write': victim_line.version.write,
        })

    def insert_line(self, address, line):
        self.cache[address] = line
        self.cache.move_to_end(address)

    # ---- 命令转移 -------------------------------------------------------

    def execute(self, command, order):
        effects = {'read': None, 'commits': [], 'evictions': [], 'lost': []}
        op = command['op']
        if op == 'read':
            self.do_read(command['block'], effects)
        elif op in ('write', 'fua'):
            self.do_write(command, order, effects)
        elif op in ('flush', 'drain'):
            budget = None if op == 'flush' else command['budget']
            self.do_drain(budget, effects)
        elif op == 'cut':
            self.do_cut(effects)
            self.epoch += 1  # 掉电并立即重新上线：代次在该事件上递增
        else:  # 枚举空间只会产生合法命令；这里防御性报错而非静默
            raise ValueError(f'oracle 不认识的命令: {op!r}')
        return effects

    def do_read(self, address, effects):
        line = self.cache.get(address)
        if line is not None:
            self.cache.move_to_end(address)  # 命中提升 LRU
            source = READ_SOURCE_CACHE
            observed = line.version
        else:
            source = READ_SOURCE_MEDIUM
            # 读缺失的完整 LRU 准入：可能先淘汰并落稳脏 victim。
            self.evict_lru_if_full(address, effects['commits'], effects['evictions'])
            observed = self.medium_version(address)
            self.insert_line(address, RefLine(observed, False))
        effects['read'] = {
            'block': address,
            **observed.document(),
            'source': source,
        }

    def do_write(self, command, order, effects):
        address = command['block']
        # 每条写命令都铸造新身份；即使字节与既有版本完全相同。
        version = RefVersion(bytes.fromhex(command['data']), command['id'], order)
        if command['op'] == 'fua' or self.mode == 'through':
            cause = CAUSE_FUA if command['op'] == 'fua' else CAUSE_THROUGH
            # 目标确认时即已落稳。
            self.commit_to_medium(address, version, effects['commits'], cause)
            # 只协调已经驻留的副本；目标缺席时不借 FUA/直写预热缓存。
            if address in self.cache:
                self.insert_line(address, RefLine(version, False))
        else:
            # 回写：先为新地址准入（可能淘汰并落稳），再以脏行进入缓存后确认。
            self.evict_lru_if_full(address, effects['commits'], effects['evictions'])
            self.insert_line(address, RefLine(version, True))

    def do_drain(self, budget, effects):
        # budget is None 表示 flush：排清全部最新脏值；否则只落稳前 budget 块。
        cause = CAUSE_FLUSH if budget is None else CAUSE_DRAIN
        dirty = self.dirty_lines_in_write_order()
        selected = dirty if budget is None else dirty[:budget]
        for address, line in selected:
            self.commit_to_medium(address, line.version, effects['commits'], cause)
            # 落稳后该行转为干净，版本身份不变。
            self.cache[address] = RefLine(line.version, False)

    def do_cut(self, effects):
        # 只丢失当时脏缓存中的最新写身份；逐块对照“已确认身份”与“介质恢复身份”。
        for address, line in self.dirty_lines_in_write_order():
            recovered = self.medium_version(address)
            effects['lost'].append({
                'block': address,
                'acknowledged': line.version.document(),
                'recovered': recovered.document(),
            })
        self.cache.clear()  # 清空全部缓存槽；随后读按介质正常重新预热


def run_reference(recording, settings):
    """对一份录制文档 + 设置文档运行独立参照模型，返回语义事实迹线。

    ``recording`` 与 ``settings`` 都是普通 JSON 风格 dict（与 HTTP 入口载荷同形）。
    为便于 oracle 读取设置，函数会在副本上注入 ``_settings``，不修改入参。
    """
    document = dict(recording)
    document['_settings'] = dict(settings)
    device = ReferenceDevice(document)
    initial = device.snapshot()
    events = []
    for order, command in enumerate(recording['commands'], 1):
        effects = device.execute(command, order)
        events.append({
            'index': order,
            'command_id': command['id'],
            'op': command['op'],
            'epoch': device.epoch,
            'dirty': len(device.dirty_lines_in_write_order()),
            'read': effects['read'],
            'commits': effects['commits'],
            'evictions': effects['evictions'],
            'lost': effects['lost'],
            'blocks': device.snapshot(),
        })
    return {'initial': initial, 'events': events}
