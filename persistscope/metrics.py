from collections import Counter


def summarize(events):
    commits = Counter(commit['cause'] for event in events for commit in event['effects']['commits'])
    reads = Counter(event['effects']['read']['source'] for event in events if event['effects']['read'])
    decisions = Counter(
        event['effects']['read'].get('admission', {}).get('decision')
        for event in events if event['effects']['read'])
    read_evict_commits = sum(
        1 for event in events if event['effects']['read']
        for commit in event['effects']['commits'] if commit['cause'] == 'evict')
    return {'stable_writes': sum(commits.values()), 'commit_causes': dict(commits),
            'read_hits': reads['cache'], 'read_misses': reads['medium'],
            'admission_decisions': {key: decisions[key] for key in ('hit', 'admit', 'bypass')
                                    if decisions[key]},
            'read_induced_evict_commits': read_evict_commits,
            'lost_writes': sum(len(event['effects']['lost']) for event in events),
            'peak_dirty': max(event['dirty'] for event in events)}
