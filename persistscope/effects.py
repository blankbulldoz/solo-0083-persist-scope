from dataclasses import dataclass, field


@dataclass
class Effects:
    read: dict | None = None
    commits: list = field(default_factory=list)
    evictions: list = field(default_factory=list)
    lost: list = field(default_factory=list)
    drain: dict | None = None

    def document(self):
        return {'read': self.read, 'commits': self.commits, 'evictions': self.evictions,
                'lost': self.lost, 'drain': self.drain}
