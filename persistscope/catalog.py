import json
import sqlite3
from contextlib import closing

from .canonical import canonical, fingerprint
from .errors import InputError
from .recordings import parse_recording


class Catalog:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute('CREATE TABLE IF NOT EXISTS recordings '
                         '(serial INTEGER PRIMARY KEY, digest TEXT UNIQUE, name TEXT, body TEXT)')

    def save(self, recording):
        document = recording.document()
        digest = fingerprint(document)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('INSERT INTO recordings (digest, name, body) VALUES (?, ?, ?) '
                         'ON CONFLICT(digest) DO NOTHING', (digest, recording.name, canonical(document)))
        return {'digest': digest, 'name': recording.name}

    def list(self):
        with closing(sqlite3.connect(self.path)) as conn:
            return [{'digest': digest, 'name': name} for digest, name in conn.execute(
                'SELECT digest, name FROM recordings ORDER BY serial DESC LIMIT 100')]

    def get(self, digest):
        with closing(sqlite3.connect(self.path)) as conn:
            row = conn.execute('SELECT body FROM recordings WHERE digest=?', (digest,)).fetchone()
        if row is None:
            raise InputError('missing_recording', '找不到该录制。', 404)
        return parse_recording(json.loads(row[0]))
