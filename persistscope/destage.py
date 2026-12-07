def persist(medium, address, version, effects, cause):
    medium.commit(address, version)
    effects.commits.append({'block': address, **version.document(), 'cause': cause})


def drain(cache, medium, effects, budget, cost):
    if budget is None:
        for address, line in cache.dirty():
            persist(medium, address, line.version, effects, 'flush')
            cache.clean(address)
        return
    remaining = budget
    segments = []
    while remaining >= cost.startup + 1:
        dirty = cache.dirty()
        if not dirty:
            break
        anchor = dirty[0][0]
        last = anchor
        if cost.merge:
            for address in sorted(address for address, _ in dirty if address > anchor):
                if address - last - 1 > cost.startup:
                    break
                if cost.startup + (address - anchor + 1) > remaining:
                    break
                last = address
        segment = [(address, line) for address, line in dirty if anchor <= address <= last]
        for address, line in segment:
            persist(medium, address, line.version, effects, 'drain')
            cache.clean(address)
        blocks = sorted(address for address, _ in segment)
        spent = cost.startup + (last - anchor + 1)
        segments.append({'first': anchor, 'last': last, 'blocks': blocks,
                         'clean': [address for address in range(anchor, last + 1) if address not in blocks],
                         'cost': spent})
        remaining -= spent
    effects.drain = {'budget': budget, 'spent': budget - remaining, 'segments': segments,
                     'deferred': [{'block': address, 'write': line.version.write}
                                  for address, line in cache.dirty()]}


def reserve(cache, medium, address, effects):
    victim = cache.make_room(address)
    if victim is not None:
        victim_address, line = victim
        if line.dirty:
            persist(medium, victim_address, line.version, effects, 'evict')
        effects.evictions.append({'block': victim_address, 'dirty': line.dirty,
                                  'write': line.version.write})
