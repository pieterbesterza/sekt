"""Document store: Firestore on Google Cloud, SQLite locally and in tests. Same API for both.

Documents are plain dicts. Queries are equality filters only (Firestore serves those from automatic single-field
indexes, so no paid/composite index setup); sorting and limits happen in Python on the small result sets we use.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from .config import settings

Doc = dict[str, Any]

USERS, PROJECTS, ASSETS, VERSIONS, MESSAGES, JOBS, EXPORTS = (
    "users", "projects", "assets", "versions", "messages", "jobs", "exports")
USAGE, TAKEDOWNS, REPORTS, AUDIT = "usage", "takedowns", "reports", "audit"
EMAIL_CODES = "email_codes"
SUBSCRIPTIONS, PAYMENTS = "subscriptions", "payments"
CREDITS, ORDERS = "credits", "orders"  # credit ledger, one-off purchases (top-ups)
SIGNUP_GRANTS = "signup_grants"
ADVENT_DAYS = "advent_days"  # SEKT Advent: credit gifts handed out per door (id = "YYYY-12-DD"), for the daily cap
SUPPORT = "support"  # support requests and suggestions from the in-app form
REFERRALS = "referrals"  # invite codes (id = the code) -> the inviting user
REFERRAL_EARNINGS = "referral_earnings"  # cash earned for a friend's first paid plan (id = the friend's uid)
PAYOUTS = "payouts"  # referral payout requests, paid by hand
CREATORS = "creators"  # creator program applications (id = the applicant's uid)
EMAIL_LOG = "email_log"  # lifecycle emails sent (id = uid:kind:key), for at-most-once sending and the daily cap
SHARES = "shares"  # share links for client review (id = the public token)
SHOWCASE = "showcase"  # "Feature my video" opt-ins waiting for the admin (id = the export id)
TOOL_RUNS = "tool_runs"  # the free single-purpose tools (/tools/...): one doc per anonymous run (id = its secret token)
TOOL_DAYS = "tool_days"  # per-IP and global daily counts for the free tools (id = "YYYY-MM-DD:<ip hash>" / ":all")
PUBLISH_ACCOUNTS = "publish_accounts"  # connected YouTube / Instagram / TikTok accounts (tokens encrypted)
PUBLISH_POSTS = "publish_posts"  # one publish (now or scheduled) of an export to one account


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return uuid.uuid4().hex


class DocStore(Protocol):
    def get(self, coll: str, doc_id: str) -> Doc | None: ...
    def put(self, coll: str, doc_id: str, data: Doc) -> Doc: ...
    def update(self, coll: str, doc_id: str, fields: Doc) -> None: ...
    def delete(self, coll: str, doc_id: str) -> None: ...
    def query(self, coll: str, **eq: Any) -> list[Doc]: ...
    def transact_update(self, coll: str, doc_id: str, fn: Callable[[Doc | None], Doc | None]) -> Doc | None: ...


class SqliteStore:
    """Local/test backend: one table of JSON documents."""

    def __init__(self, path: Path | str) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, timeout=30, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("CREATE TABLE IF NOT EXISTS docs (coll TEXT, id TEXT, data TEXT, PRIMARY KEY (coll, id))")

    def get(self, coll: str, doc_id: str) -> Doc | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM docs WHERE coll=? AND id=?", (coll, doc_id)).fetchone()
        return ({"id": doc_id, **json.loads(row[0])}) if row else None

    def put(self, coll: str, doc_id: str, data: Doc) -> Doc:
        body = {k: v for k, v in data.items() if k != "id"}
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?)", (coll, doc_id, json.dumps(body)))
        return {"id": doc_id, **body}

    def update(self, coll: str, doc_id: str, fields: Doc) -> None:
        with self._lock:
            cur = self.get(coll, doc_id)
            if cur is None:
                raise KeyError(f"{coll}/{doc_id} not found")
            cur.update(fields)
            self.put(coll, doc_id, cur)

    def delete(self, coll: str, doc_id: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM docs WHERE coll=? AND id=?", (coll, doc_id))

    def query(self, coll: str, **eq: Any) -> list[Doc]:
        sql, args = "SELECT id, data FROM docs WHERE coll=?", [coll]
        for k, v in eq.items():
            sql += f" AND json_extract(data, '$.{k}') IS ?"
            args.append(int(v) if isinstance(v, bool) else v)
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [{"id": r[0], **json.loads(r[1])} for r in rows]

    def transact_update(self, coll: str, doc_id: str, fn: Callable[[Doc | None], Doc | None]) -> Doc | None:
        with self._lock:
            new = fn(self.get(coll, doc_id))
            if new is not None:
                self.put(coll, doc_id, new)
            return new


class FirestoreStore:
    def __init__(self, project: str, prefix: str = "") -> None:
        from google.cloud import firestore

        self._fs = firestore
        self.db = firestore.Client(project=project)
        self.prefix = prefix  # "stg_" on the staging copy, so it never touches live data

    def _c(self, coll: str):  # noqa: ANN202
        return self.db.collection(self.prefix + coll)

    def get(self, coll: str, doc_id: str) -> Doc | None:
        snap = self._c(coll).document(doc_id).get()
        return {"id": snap.id, **snap.to_dict()} if snap.exists else None

    def put(self, coll: str, doc_id: str, data: Doc) -> Doc:
        body = {k: v for k, v in data.items() if k != "id"}
        self._c(coll).document(doc_id).set(body)
        return {"id": doc_id, **body}

    def update(self, coll: str, doc_id: str, fields: Doc) -> None:
        self._c(coll).document(doc_id).update(fields)

    def delete(self, coll: str, doc_id: str) -> None:
        self._c(coll).document(doc_id).delete()

    def query(self, coll: str, **eq: Any) -> list[Doc]:
        from google.cloud.firestore_v1.base_query import FieldFilter

        q = self._c(coll)
        for k, v in eq.items():
            q = q.where(filter=FieldFilter(k, "==", v))
        return [{"id": s.id, **s.to_dict()} for s in q.stream()]

    def transact_update(self, coll: str, doc_id: str, fn: Callable[[Doc | None], Doc | None]) -> Doc | None:
        ref = self._c(coll).document(doc_id)
        transaction = self.db.transaction()

        @self._fs.transactional
        def run(tx):  # noqa: ANN001
            snap = ref.get(transaction=tx)
            cur = {"id": snap.id, **snap.to_dict()} if snap.exists else None
            new = fn(cur)
            if new is not None:
                tx.set(ref, {k: v for k, v in new.items() if k != "id"})
            return new

        return run(transaction)


_store: DocStore | None = None


def init_store(force: DocStore | None = None) -> DocStore:
    global _store
    if force is not None:
        _store = force
    elif settings.backend == "gcp":
        _store = FirestoreStore(settings.gcp_project, "stg_" if settings.staging else "")
    else:
        _store = SqliteStore(settings.data_dir / "store.db")
    return _store


def db() -> DocStore:
    assert _store is not None, "init_store() not called"
    return _store


def newest(docs: list[Doc], key: str = "created_at", limit: int | None = None) -> list[Doc]:
    out = sorted(docs, key=lambda d: d.get(key) or "", reverse=True)
    return out[:limit] if limit else out


def oldest(docs: list[Doc], key: str = "created_at") -> list[Doc]:
    return sorted(docs, key=lambda d: d.get(key) or "")
