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
