from .contracts import ContractTracker
from .device import Device
from .metrics import summarize
from .projection import snapshot

MODEL_VERSION = 1


def replay(recording, settings):
    device = Device(recording, settings)
    tracker = ContractTracker(recording) if recording.contracts else None
    initial = snapshot(device, recording.blocks)
    events = []
    for order, command in enumerate(recording.commands, 1):
        effects = device.execute(command, order)
        if tracker is not None:
            tracker.observe(device.medium, order, command, effects.read)
        events.append({'index': order, 'command': command.document(), 'epoch': device.epoch,
                       'dirty': len(device.cache.dirty()), 'effects': effects.document(),
                       'blocks': snapshot(device, recording.blocks)})
    result = {'model': MODEL_VERSION, 'settings': settings.document(), 'initial': initial,
              'events': events, 'summary': summarize(events)}
    if tracker is not None:
        result['contracts'] = tracker.document()
    return result
