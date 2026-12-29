import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, directory: Path, seed=False):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / 'uploads').mkdir(exist_ok=True)
        self.path = self.directory / 'j8buddies.sqlite3'
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
                INSERT OR IGNORE INTO meta VALUES ('revision', 0);
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY, nickname TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS resources (
                    id INTEGER PRIMARY KEY, title TEXT NOT NULL, address TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '', is_demo INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ratings (
                    resource_id INTEGER NOT NULL REFERENCES resources(id),
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    score REAL NOT NULL CHECK(score >= 0 AND score <= 10 AND score * 2 = CAST(score * 2 AS INTEGER)),
                    updated_at TEXT NOT NULL, PRIMARY KEY(resource_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS previews (
                    id INTEGER PRIMARY KEY, resource_id INTEGER NOT NULL REFERENCES resources(id),
                    filename TEXT NOT NULL, original_name TEXT NOT NULL, kind TEXT NOT NULL,
                    mime TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'upload', created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                    expires_at INTEGER NOT NULL
                );
            ''')
            if 'password_hash' not in {row['name'] for row in db.execute('PRAGMA table_info(users)')}:
                db.execute('ALTER TABLE users ADD COLUMN password_hash TEXT')
            if 'comment' not in {row['name'] for row in db.execute('PRAGMA table_info(ratings)')}:
                db.execute("ALTER TABLE ratings ADD COLUMN comment TEXT NOT NULL DEFAULT ''")
            if seed and not db.execute('SELECT 1 FROM meta WHERE key = ?', ('seeded',)).fetchone():
                if not db.execute('SELECT 1 FROM resources LIMIT 1').fetchone():
                    self._seed(db)
                db.execute('INSERT INTO meta VALUES (?, ?)', ('seeded', 1))
            db.execute("INSERT OR IGNORE INTO meta (key,value) SELECT 'resource_sequence', COALESCE(MAX(id),0) FROM resources")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def bump(db):
        db.execute("UPDATE meta SET value = value + 1 WHERE key = 'revision'")

    def revision(self):
        with self.connect() as db:
            return db.execute("SELECT value FROM meta WHERE key = 'revision'").fetchone()[0]

    def state(self, include_resources=True):
        with self.connect() as db:
            # A single read transaction keeps the snapshot and its revision consistent.
            db.execute('BEGIN')
            users = [dict(row) for row in db.execute('SELECT id,nickname,created_at,password_hash IS NULL AS needs_password FROM users ORDER BY id')]
            if not include_resources:
                revision = db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0]
                return dict(users=users, resources=[], revision=revision)
            resources = [dict(row) for row in db.execute('SELECT * FROM resources ORDER BY id DESC')]
            ratings = [dict(row) for row in db.execute('SELECT r.*, u.nickname FROM ratings r JOIN users u ON u.id=r.user_id ORDER BY r.updated_at, r.user_id')]
            previews = [dict(row) for row in db.execute('SELECT * FROM previews ORDER BY id')]
            revision = db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0]
        by_id = {resource['id']: resource for resource in resources}
        for resource in resources:
            resource.update(ratings=[], previews=[], average=None)
        for rating in ratings:
            by_id[rating['resource_id']]['ratings'].append(rating)
        for preview in previews:
            # Numeric IDs may be reused after deletion. The generated filename is
            # unique per upload, so a different file must have a different cache key.
            preview['url'] = f"/j8buddies/media/{preview['id']}?v={preview['filename']}"
            preview.pop('filename')
            preview.pop('source')
            by_id[preview['resource_id']]['previews'].append(preview)
        for resource in resources:
            if resource['ratings']:
                resource['average'] = round(sum(r['score'] for r in resource['ratings']) / len(resource['ratings']), 2)
        return dict(users=users, resources=resources, revision=revision)

    def create_user(self, nickname, password_hash):
        with self.connect() as db:
            cursor = db.execute('INSERT INTO users (nickname, created_at,password_hash) VALUES (?, ?, ?)', (nickname, now(), password_hash))
            self.bump(db)
            return dict(id=cursor.lastrowid, nickname=nickname)

    def user(self, identity):
        with self.connect() as db:
            row = db.execute('SELECT * FROM users WHERE id=?', (identity,)).fetchone()
            return dict(row) if row else None

    def claim_password(self, identity, password_hash):
        with self.connect() as db:
            result = db.execute('UPDATE users SET password_hash=? WHERE id=? AND password_hash IS NULL', (password_hash, identity))
            if result.rowcount != 1:
                return False
            self.bump(db)
            return True

    def create_session(self, token_hash, user_id, expires_at, current_time, previous_hash=None):
        with self.connect() as db:
            db.execute('DELETE FROM sessions WHERE expires_at<=?', (current_time,))
            if previous_hash:
                db.execute('DELETE FROM sessions WHERE token_hash=?', (previous_hash,))
            db.execute('INSERT INTO sessions VALUES (?,?,?)', (token_hash, user_id, expires_at))

    def session_user(self, token_hash, current_time):
        with self.connect() as db:
            row = db.execute('SELECT u.id,u.nickname FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?', (token_hash, current_time)).fetchone()
            return dict(row) if row else None

    def revoke_session(self, token_hash):
        with self.connect() as db:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (token_hash,))

    def create_resource(self, title, address, note):
        with self.connect() as db:
            # Keep resource links stable even after the newest entry is deleted.
            db.execute("UPDATE meta SET value=value+1 WHERE key='resource_sequence'")
            identity = db.execute("SELECT value FROM meta WHERE key='resource_sequence'").fetchone()[0]
            cursor = db.execute('INSERT INTO resources (id,title,address,note,created_at) VALUES (?,?,?,?,?)', (identity, title, address, note, now()))
            self.bump(db)
            return dict(id=cursor.lastrowid, title=title, address=address, note=note)

    def exists(self, table, identity):
        if table not in ('resources', 'users'):
            raise ValueError('Invalid entity')
        with self.connect() as db:
            return db.execute(f'SELECT 1 FROM {table} WHERE id=?', (identity,)).fetchone() is not None

    def rate(self, resource_id, user_id, score, comment=''):
        with self.connect() as db:
            db.execute('''INSERT INTO ratings (resource_id,user_id,score,updated_at,comment) VALUES (?,?,?,?,?)
                ON CONFLICT(resource_id,user_id) DO UPDATE SET score=excluded.score, updated_at=excluded.updated_at,comment=excluded.comment''',
                (resource_id, user_id, score, now(), comment))
            self.bump(db)

    def add_previews(self, resource_id, previews):
        with self.connect() as db:
            for preview in previews:
                db.execute('INSERT INTO previews (resource_id,filename,original_name,kind,mime,created_at) VALUES (?,?,?,?,?,?)',
                           (resource_id, preview['filename'], preview['original_name'], preview['kind'], preview['mime'], now()))
            self.bump(db)

    def preview(self, identity):
        with self.connect() as db:
            row = db.execute('SELECT * FROM previews WHERE id=?', (identity,)).fetchone()
            return dict(row) if row else None

    def delete_preview(self, resource_id, identity, version):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM previews WHERE id=? AND resource_id=? AND filename=?', (identity, resource_id, version)).fetchone()
            if not row:
                raise KeyError(identity)
            preview = dict(row)
            db.execute('DELETE FROM previews WHERE id=?', (identity,))
            self.bump(db)
        return preview

    def delete_resource(self, identity):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM resources WHERE id=?', (identity,)).fetchone():
                raise KeyError(identity)
            uploads = [row['filename'] for row in db.execute("SELECT filename FROM previews WHERE resource_id=? AND source='upload'", (identity,))]
            db.execute('DELETE FROM ratings WHERE resource_id=?', (identity,))
            db.execute('DELETE FROM previews WHERE resource_id=?', (identity,))
            db.execute('DELETE FROM resources WHERE id=?', (identity,))
            self.bump(db)
        return uploads

    @staticmethod
    def _seed(db):
        timestamp = now()
        users = [db.execute('INSERT INTO users (nickname,created_at) VALUES (?,?)', (name, timestamp)).lastrowid for name in ('林间', 'momo', '阿策')]
        entries = [
            ('设计档案 · 灵感收藏夹', 'https://example.com/design-archive', '留下一些值得反复打开的设计、排版与视觉参考。', ['archive.svg', 'forms.svg'], [9, 8.5, 9.5]),
            ('城市漫游 / 雨后片刻', 'https://example.com/city-walk', '关于城市、街道和日常。适合慢慢看，也欢迎补充你的预览。', ['city.svg'], [8, 8.5, 9]),
            ('从零开始的创作工具箱', '创作工具箱 · 示例资源', '把常用工具收进一个地方。链接、名称、磁力地址都可以记录。', ['toolkit.svg'], [8.5, 9, 8]),
        ]
        for title, address, note, images, scores in entries:
            rid = db.execute('INSERT INTO resources (title,address,note,is_demo,created_at) VALUES (?,?,?,?,?)', (title,address,note,1,timestamp)).lastrowid
            for uid, score in zip(users, scores):
                db.execute('INSERT INTO ratings (resource_id,user_id,score,updated_at) VALUES (?,?,?,?)', (rid, uid, score, timestamp))
            for image in images:
                db.execute('INSERT INTO previews (resource_id,filename,original_name,kind,mime,source,created_at) VALUES (?,?,?,?,?,?,?)', (rid,image,'示例封面','image','image/svg+xml','demo',timestamp))
