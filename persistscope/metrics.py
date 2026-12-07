from collections import Counter


def summarize(events):
    commits = Counter(commit['cause'] for event in events for commit in event['effects']['commits'])
    reads = Counter(event['effects']['read']['source'] for event in events if event['effects']['read'])
    summary = {'stable_writes': sum(commits.values()), 'commit_causes': dict(commits),
               'read_hits': reads['cache'], 'read_misses': reads['medium'],
               'lost_writes': sum(len(event['effects']['lost']) for event in events),
               'peak_dirty': max(event['dirty'] for event in events)}
    if any('buffered' in event for event in events):
        summary['buffer_reads'] = reads['buffer']
        summary['peak_buffered'] = max(event['buffered'] for event in events)
        summary['spill_writes'] = commits['spill']
        summary['cache_cleared'] = sum(event['effects']['cleared'] for event in events)
    return summary
