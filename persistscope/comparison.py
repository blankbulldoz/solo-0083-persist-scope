from .replay import replay


def compare(recording, left_settings, right_settings):
    left, right = replay(recording, left_settings), replay(recording, right_settings)
    differences = []
    for a, b in zip(left['events'], right['events'], strict=True):
        stable = [x['block'] for x, y in zip(a['blocks'], b['blocks'], strict=True) if x['stable'] != y['stable']]
        visible = [x['block'] for x, y in zip(a['blocks'], b['blocks'], strict=True) if x['visible'] != y['visible']]
        effects = [name for name in a['effects'] if a['effects'][name] != b['effects'][name]]
        if stable or visible or effects:
            differences.append({'index': a['index'], 'id': a['command']['id'],
                                'stable': stable, 'visible': visible, 'effects': effects})
    return {'left': left['summary'], 'right': right['summary'], 'differences': differences}
