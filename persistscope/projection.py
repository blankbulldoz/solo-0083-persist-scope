def snapshot(device, blocks):
    result = []
    for address in range(blocks):
        stable = device.medium.read(address)
        line = device.cache.peek(address)
        result.append({'block': address, 'stable': stable.document(),
                       'visible': (line.version if line else stable).document(),
                       'residency': ('dirty' if line.dirty else 'clean') if line else 'absent'})
    return result
