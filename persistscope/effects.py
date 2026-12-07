from dataclasses import dataclass, field


@dataclass
class Effects:
    read: dict | None = None
    commits: list = field(default_factory=list)
    evictions: list = field(default_factory=list)
    lost: list = field(default_factory=list)
    cleared: int = 0

    def document(self):
        return {'read': self.read, 'commits': self.commits, 'evictions': self.evictions,
                'lost': self.lost, 'cleared': self.cleared}
