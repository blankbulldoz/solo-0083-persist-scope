"""逐确认写身份的事件链：首次落稳、视图取代、掉电遗失与恢复读。"""

from .device import Device
from .errors import InputError
from .replay import MODEL_VERSION, replay


def _trace_mismatch(reason):
    raise InputError('lineage_mismatch', f'写入身份链与设备证据不一致：{reason}', 500)


def _cause(commit):
    return None if commit is None else commit['cause']


def _identity(device, address):
    line = device.cache.peek(address)
    return {'host': (line.version.write if line is not None else device.medium.read(address).write),
            'medium': device.medium.read(address).write,
            'residency': ('dirty' if line.dirty else 'clean') if line is not None else 'absent'}


def _new_record(command, index, epoch, settings, ordinal):
    return {'block': command.block, 'write': command.id, 'data': command.data.hex(),
            'index': index, 'epoch': epoch, 'ordinal': ordinal,
            'confirmation': 'fua' if command.op == 'fua' else
                            ('through' if settings.mode == 'through' else 'volatile'),
            'first_stable': None, 'host_superseded': [], 'host_restored': [],
            'medium_superseded': [], 'reads': [], 'lost_at': None, 'classification': None}


def _classify(record):
    if record['lost_at'] is not None:
        return 'lost'
    if record['first_stable'] is None:
        return 'coalesced' if record['host_superseded'] else 'pending'
    if record['medium_superseded']:
        return 'stable-overwritten'
    return 'stable-intact'


def trace(recording, settings, block=None):
    """从每次确认写出发，投影该地址（或整段录制）的身份链与掉电对账。"""
    scope = 'recording' if block is None else 'block'
    blocks = tuple(range(recording.blocks)) if block is None else (block,)
    device = Device(recording, settings)
    states = {}
    writes, order = {}, []
    ordinals = {}
    cuts, reads = [], []
    expectation = {}
    recording_losses = scoped_losses = 0

    def state(address):
        return states.get(address, {'host': None, 'medium': None, 'residency': 'absent'})

    def focus(command, effects):
        """本步可能改变主机或介质身份、或需要重读状态的地址。"""
        picked = {item['block'] for item in effects.commits}
        if command.op in ('write', 'fua'):
            picked.add(command.block)
        elif command.op == 'read' and effects.read['block'] in blocks:
            picked.add(effects.read['block'])
        elif command.op == 'cut':
            picked.update(item['block'] for item in effects.lost)
        return (picked & set(blocks)) if block is not None else picked

    for index, command in enumerate(recording.commands, 1):
        effects = device.execute(command, index)
        observed = {address: _identity(device, address) for address in focus(command, effects)}
        commit = {}
        for item in effects.commits:
            if item['block'] in observed:
                if item['block'] in commit:
                    _trace_mismatch(f'第 {index} 步对同一地址有两次落稳')
                commit[item['block']] = item
        if command.op in ('write', 'fua') and command.block in annotated(blocks, block):
            ordinals[command.block] = ordinals.get(command.block, 0) + 1
            record = _new_record(command, index, device.epoch, settings, ordinals[command.block])
            writes[command.id] = record
            order.append(record)
            expectation.pop(command.block, None)
        for address, now in observed.items():
            before = state(address)
            if now['medium'] != before['medium']:
                item = commit.get(address)
                if item is None:
                    _trace_mismatch(f'第 {index} 步介质身份变化没有落稳记录')
                if item['write'] != now['medium']:
                    _trace_mismatch(f'第 {index} 步落稳记录与介质身份不符')
                if before['medium'] in writes:
                    writes[before['medium']]['medium_superseded'].append(
                        {'index': index, 'epoch': device.epoch, 'by': now['medium'],
                         'cause': _cause(item)})
                if now['medium'] in writes:
                    record = writes[now['medium']]
                    if record['first_stable'] is None:
                        record['first_stable'] = {'index': index, 'epoch': device.epoch,
                                                  'cause': _cause(item)}
            elif address in commit:
                _trace_mismatch(f'第 {index} 步有落稳记录但介质身份未变')
            if now['host'] != before['host']:
                if command.op == 'cut':
                    if now['host'] in writes:
                        writes[now['host']]['host_restored'].append(
                            {'index': index, 'epoch': device.epoch})
                elif command.op in ('write', 'fua') and now['host'] == command.id:
                    if before['host'] in writes:
                        writes[before['host']]['host_superseded'].append(
                            {'index': index, 'epoch': device.epoch, 'by': command.id})
                else:
                    _trace_mismatch(f'第 {index} 步主机视图身份出现了无解释的变化')
            states[address] = now
        if command.op == 'read':
            read = effects.read
            address = read['block']
            if address in annotated(blocks, block):
                entry = {'index': index, 'epoch': device.epoch, 'block': address,
                         'source': read['source'], 'write': read['write']}
                reads.append(entry)
                if read['write'] in writes:
                    writes[read['write']]['reads'].append(entry)
                pending = expectation.get(address)
                if pending is not None:
                    matched = read['write'] == pending['write']
                    cuts[pending['cut']]['recovery_reads'].append(
                        {'index': index, 'epoch': device.epoch, 'block': address,
                         'expected': pending['write'], 'read': read['write'], 'match': matched})
                    if not matched:
                        _trace_mismatch(f'第 {index} 步恢复读没有指回介质上的写')
                    del expectation[address]
        if command.op == 'cut':
            lost = [item for item in effects.lost if item['block'] in annotated(blocks, block)]
            cut = {'index': index, 'epoch': device.epoch, 'lost': [], 'recovery_reads': []}
            for item in lost:
                write = item['acknowledged']['write']
                cut['lost'].append({'block': item['block'], 'write': write,
                                    'recovered': item['recovered']})
                record = writes.get(write)
                if record is None:
                    _trace_mismatch(f'第 {index} 步遗失记录没有对应的确认写')
                record['lost_at'] = {'index': index, 'epoch': device.epoch,
                                     'recovered': item['recovered']}
            for address in annotated(blocks, block):
                expectation[address] = {'cut': len(cuts), 'write': state(address)['medium']}
            cuts.append(cut)
        for item in effects.lost:
            recording_losses += 1
            if item['block'] in annotated(blocks, block):
                scoped_losses += 1
    states.update({address: _identity(device, address) for address in blocks})
    for record in order:
        record['classification'] = _classify(record)
    counts = {}
    for record in order:
        counts[record['classification']] = counts.get(record['classification'], 0) + 1
    accounted = sum(len(cut['lost']) for cut in cuts)
    if accounted != scoped_losses or counts.get('lost', 0) != scoped_losses:
        _trace_mismatch('遗失清单条数与事件遗失总数不符')
    end = [{'block': address, 'host': states[address]['host'], 'medium': states[address]['medium'],
            'residency': states[address]['residency']} for address in blocks]
    if scope == 'recording' and recording_losses != replay(recording, settings)['summary']['lost_writes']:
        _trace_mismatch('整段追踪的遗失总数与复演汇总不符')
    reconciliation = {'scope': scope, 'losses_in_scope': scoped_losses,
                      'accounted_losses': accounted, 'losses_elsewhere': recording_losses - scoped_losses,
                      'recording_losses': recording_losses, 'complete': True}
    return {'model': MODEL_VERSION, 'scope': scope, 'block': block,
            'blocks': list(blocks), 'settings': settings.document(),
            'epochs': len(cuts), 'writes': order, 'cuts': cuts, 'reads': reads, 'end': end,
            'classification_counts': counts, 'reconciliation': reconciliation,
            'work': {'events': len(recording.commands), 'writes': len(order),
                     'cuts': len(cuts), 'reads': len(reads), 'tracked_blocks': len(blocks)}}


def annotated(blocks, block):
    return (block,) if block is not None else blocks
