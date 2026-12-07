def power_cut(cache, medium, effects, admission=None):
    for address, line in cache.dirty():
        effects.lost.append({'block': address, 'acknowledged': line.version.document(),
                             'recovered': medium.read(address).document()})
    cache.clear()
    if admission is not None:
        effects.history_reset = admission.reset_for_cut()
