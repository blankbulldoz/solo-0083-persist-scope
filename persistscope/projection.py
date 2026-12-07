def snapshot(device, blocks):
    result = []
    for address in range(blocks):
        stable = device.medium.read(address)
        line = device.cache.peek(address)
        if device.persistent:
            entry = device.buffer.peek(address)
            protected = entry.version if entry else None
            visible = protected or (line.version if line else stable)
            if protected is not None:
                residency = 'protected'
            elif line is not None:
                residency = 'clean'
            else:
                residency = 'absent'
            result.append({'block': address, 'stable': stable.document(),
                           'protected': (protected.document() if protected else None),
                           'visible': visible.document(), 'residency': residency})
        else:
            result.append({'block': address, 'stable': stable.document(),
                           'visible': (line.version if line else stable).document(),
                           'residency': ('dirty' if line.dirty else 'clean') if line else 'absent'})
    return result
