"""Local, single-profile storage. Each turn has its own short SQLite transaction."""
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class Fact:
    kind: str
    value: str

    @property
    def key(self):
        if self.kind == "address":
            return "address:" + self.value.split(" ", 1)[0]
        if self.kind == "name":
            return "name"
        group = "preference" if self.kind in ("like", "dislike") else self.kind
        value = "".join(self.value.casefold().split())
        if group == "preference":
            # “我喜欢喝咖啡” and “我不喜欢咖啡了” refer to the same preference.
            value = re.sub(r"^[吃喝](?=..)", "", value)
            value = re.sub(r"^(颜色|水果|饮料|食物|电影|歌曲|运动)是.+", r"\1", value)
        return group + ":" + value

    @property
    def label(self):
        return {"name": "姓名", "like": "喜欢", "dislike": "不喜欢",
                "event": "经历", "topic": "聊过", "address": "专属称呼", "boundary": "不拿这件事开玩笑"}[self.kind] + "：" + self.value


@dataclass(frozen=True)
class Record(Fact):
    id: int
    day: str


class Store:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        db = sqlite3.connect(self.path, timeout=3)
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL, value TEXT NOT NULL, day TEXT NOT NULL)""")
            # Invalidate short histories in other clients on correction/deletion.
            db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, revision INTEGER)")
            db.execute("INSERT OR IGNORE INTO state VALUES (1,0)")
            db.execute("""CREATE TABLE IF NOT EXISTS relationship (
                id INTEGER PRIMARY KEY CHECK(id=1), turns INTEGER NOT NULL DEFAULT 0,
                banter TEXT NOT NULL DEFAULT 'auto', quiet_day TEXT NOT NULL DEFAULT '',
                initiative INTEGER NOT NULL DEFAULT 1)""")
            db.execute("INSERT OR IGNORE INTO relationship(id) VALUES(1)")
            yield Ledger(db)
            db.commit()
        finally:
            db.close()


class Ledger:
    def __init__(self, db):
        self.db = db
        self.revision = db.execute("SELECT revision FROM state WHERE id=1").fetchone()[0]

    def invalidate(self):
        self.revision += 1
        self.db.execute("UPDATE state SET revision=? WHERE id=1", (self.revision,))

    def records(self):
        return [Record(*row) for row in self.db.execute(
            "SELECT kind,value,id,day FROM facts ORDER BY id DESC")]

    def save(self, facts):
        for fact in facts:
            old = self.db.execute("SELECT kind,value FROM facts WHERE slot=?", (fact.key,)).fetchone()
            if old == (fact.kind, fact.value):
                continue
            if old:
                self.invalidate()
            self.db.execute("INSERT OR REPLACE INTO facts(slot,kind,value,day) VALUES(?,?,?,?)",
                            (fact.key, fact.kind, fact.value, date.today().isoformat()))

    def remove(self, ids):
        self.db.executemany("DELETE FROM facts WHERE id=?", [(i,) for i in ids])
        self.invalidate()
