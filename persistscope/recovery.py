def power_cut(cache, medium, effects):
    for address, line in cache.dirty():
        effects.lost.append({'block': address, 'acknowledged': line.version.document(),
                             'recovered': medium.read(address).document()})
    cache.clear()


def protected_cut(buffer, cache, effects):
    """持久设备掉电：只清空易失读缓存，受保护写全部保留，因此没有遗失写。"""
    effects.cleared = len(cache.lines)
    cache.clear()
