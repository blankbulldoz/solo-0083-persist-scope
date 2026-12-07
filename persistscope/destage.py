def persist(medium, address, version, effects, cause):
    medium.commit(address, version)
    effects.commits.append({'block': address, **version.document(), 'cause': cause})


def drain(cache, medium, effects, budget=None):
    cause = 'flush' if budget is None else 'drain'
    for address, line in cache.dirty()[:budget]:
        persist(medium, address, line.version, effects, cause)
        cache.clean(address)


def reserve(cache, medium, address, effects):
    victim = cache.make_room(address)
    if victim is not None:
        victim_address, line = victim
        if line.dirty:
            persist(medium, victim_address, line.version, effects, 'evict')
        effects.evictions.append({'block': victim_address, 'dirty': line.dirty,
                                  'write': line.version.write})


def release(cache, address):
    """介质已经包含该地址的最新版本，作废仍驻留的易失读副本。"""
    if cache.peek(address) is not None:
        cache.lines.pop(address)


def buffer_commit(buffer, cache, medium, address, version, effects, cause):
    """落稳一个受保护版本：出缓冲、作废旧读缓存、写介质并记录原因。"""
    buffer.remove(address)
    release(cache, address)
    persist(medium, address, version, effects, cause)


def buffer_drain(buffer, cache, medium, effects, budget=None):
    """预算回写或同步：按受保护版本的写入顺序把缓冲版本落到介质。"""
    cause = 'flush' if budget is None else 'drain'
    for address, version in buffer.ordered()[:budget]:
        buffer_commit(buffer, cache, medium, address, version, effects, cause)
