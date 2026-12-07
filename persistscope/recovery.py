def power_cut(cache, medium, effects):
    for address, line in cache.dirty():
        effects.lost.append({'block': address, 'acknowledged': line.version.document(),
                             'recovered': medium.read(address).document()})
    cache.clear()
