from .device import Device
from .metrics import summarize
from .projection import snapshot

MODEL_VERSION = 1


def replay(recording, settings):
    device = Device(recording, settings)
    initial = snapshot(device, recording.blocks)
    events = []
    for order, command in enumerate(recording.commands, 1):
        effects = device.execute(command, order)
        event = {'index': order, 'command': command.document(), 'epoch': device.epoch,
                 'dirty': len(device.cache.dirty()), 'effects': effects.document(),
                 'blocks': snapshot(device, recording.blocks)}
        if device.persistent:
            event['buffered'] = len(device.buffer)
        events.append(event)
    return {'model': MODEL_VERSION, 'settings': settings.document(), 'initial': initial,
            'events': events, 'summary': summarize(events)}
