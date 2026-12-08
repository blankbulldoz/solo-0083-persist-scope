from collections import Counter


class Metrics:
    """增量累计复演指标，不依赖保留的事件列表。"""

    def __init__(self):
        self.commits = Counter()
        self.reads = Counter()
        self.lost = 0
        self.peak = 0

    def observe(self, dirty, effects):
        self.commits.update(commit['cause'] for commit in effects['commits'])
        if effects['read'] is not None:
            self.reads[effects['read']['source']] += 1
        self.lost += len(effects['lost'])
        self.peak = max(self.peak, dirty)

    def document(self):
        return {'stable_writes': sum(self.commits.values()), 'commit_causes': dict(self.commits),
                'read_hits': self.reads['cache'], 'read_misses': self.reads['medium'],
                'lost_writes': self.lost, 'peak_dirty': self.peak}


def summarize(events):
    metrics = Metrics()
    for event in events:
        metrics.observe(event['dirty'], event['effects'])
    return metrics.document()
