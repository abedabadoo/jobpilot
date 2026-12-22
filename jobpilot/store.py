import json
import re
import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from .application_sync import ApplicationHistory, application_event, is_applied
from .core import (
    BUCKET_LABELS,
    TZ,
    adjusted_fit,
    canonical_url,
    effective_posting_date,
    experience_priority,
    freshness,
    parse_date,
    rank_key,
)
from .posting_identity import (
    employer_route,
    provider_identity,
    same_syndicated_posting,
    syndicated_groups,
    syndication_scope,
)


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._history_cache = None
        self._history_reconciled = None
        self._history_pending = False
        with self.connect() as c:
            c.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, canonical TEXT UNIQUE NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS removed_job_identities (
                    kind TEXT NOT NULL, identity TEXT NOT NULL, job_id INTEGER NOT NULL,
                    PRIMARY KEY(kind, identity));
                CREATE TABLE IF NOT EXISTS job_id_sequence (
                    id INTEGER PRIMARY KEY CHECK(id=1), highwater INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS problems (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS application_history (
                    id TEXT PRIMARY KEY NOT NULL,
                    origin TEXT NOT NULL,
                    job_id INTEGER,
                    payload TEXT NOT NULL
                );
            """)
            c.execute("INSERT OR IGNORE INTO job_id_sequence(id,highwater) VALUES(1,0)")
            self._preserve_job_ids(c)
            for identity, job_id in c.execute(
                "SELECT identity,job_id FROM removed_job_identities WHERE kind='url'"
            ).fetchall():
                if provider := provider_identity({"url": identity}):
                    self._remember_removed(c, job_id, {("provider", provider)})

    @contextmanager
    def connect(self):
        # sqlite3.Connection.__exit__ commits/rolls back but does NOT close.
        # Explicit close avoids exhausting macOS file descriptors during
        # bulk updates such as the first-run ResumeForge profile import.
        connection = sqlite3.connect(self.path, timeout=15)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    def get(self, key, default=None):
        with self.lock, self.connect() as c:
            row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.lock, self.connect() as c:
            c.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    @staticmethod
    def _preserve_job_ids(connection):
        # INTEGER PRIMARY KEY otherwise reuses the largest deleted row ID.
        # Evidence and intervention URLs must never refer to a different job.
        connection.execute("""UPDATE job_id_sequence SET highwater=MAX(highwater,
            COALESCE((SELECT MAX(id) FROM jobs),0),
            COALESCE((SELECT MAX(job_id) FROM removed_job_identities),0)) WHERE id=1""")

    @staticmethod
    def _known_urls(payload):
        return {
            canonical_url(value)
            for value in [
                *(payload.get("known_urls") or []),
                *(payload.get(key) for key in ("url", "source_url", "apply_url")),
            ]
            if isinstance(value, str) and value.startswith(("http://", "https://"))
        }

    @staticmethod
    def _normalize_identity(payload):
        identity = provider_identity(payload)
        if identity:
            payload["provider_identity"] = identity
            if identity.startswith("greenhouse:"):
                public_id = identity.rsplit(":", 1)[1]
                previous = str(payload.get("requisition_id") or "")
                if previous and previous != public_id:
                    payload.setdefault("employer_requisition_id", previous)
                payload["requisition_id"] = public_id
        return payload

    @staticmethod
    def _identity_keys(payload, canonical=None):
        urls = Store._known_urls(payload)
        if canonical:
            urls.add(canonical)
        identities = {("url", url) for url in urls}
        providers = {identity for url in urls if (identity := provider_identity({"url": url}))}
        if identity := provider_identity(payload):
            providers.add(identity)
        identities.update(("provider", identity) for identity in providers)
        requisition = str(payload.get("requisition_id") or "").strip()
        company = str(payload.get("company") or "").strip().casefold()
        # A public ATS identity is scoped to its board. Employer requisitions
        # are only a fallback for sources without stronger provider identities.
        if not providers and requisition and company:
            identities.add(
                ("requisition", json.dumps([company, requisition], separators=(",", ":")))
            )
        return identities

    @staticmethod
    def _remember_removed(connection, job_id, identities):
        connection.executemany(
            "INSERT OR IGNORE INTO removed_job_identities(kind,identity,job_id) VALUES(?,?,?)",
            [(kind, identity, job_id) for kind, identity in identities],
        )

    def application_sync_device(self):
        key = f"application_sync_device_{sys.platform}"
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if row:
                return json.loads(row[0])
            device = uuid4().hex
            c.execute("INSERT INTO settings VALUES(?,?)", (key, json.dumps(device)))
            return device

    @classmethod
    def _tracking_keys(cls, job):
        urls = cls._known_urls(job)
        primary = canonical_url(job.get("url") or "")
        keys = {
            (kind, value)
            for kind, value in cls._identity_keys(job)
            if kind != "url" or value == primary
        }
        for url in urls - {primary}:
            parts = urlsplit(url)
            if re.search(
                r"/(?:job|jobs|opportunity|opportunities|posting)[/-]", parts.path, re.I
            ) or any(
                key.casefold() in {"jk", "gh_jid", "jobid", "job_id", "reqid", "opportunityid"}
                for key, _ in parse_qsl(parts.query)
            ):
                keys.add(("url", url))
        if opening := job.get("greenhouse_opening"):
            keys.add(("opening", opening))
        return keys

    def seed_application_history(self):
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM settings WHERE key='application_sync_seeded'").fetchone():
                return
            local = {
                row[0]
                for row in c.execute("SELECT job_id FROM application_history WHERE origin=''")
            }
            for job_id, raw in c.execute("SELECT id,payload FROM jobs"):
                job = json.loads(raw)
                if job_id not in local and is_applied(job):
                    dates = ("applied_at", "confirmed_at", "submitted_at", "created_at")
                    when = next((job[key] for key in dates if parse_date(job.get(key))), self.now())
                    event = application_event(job, self._tracking_keys(job), True, when)
                    c.execute(
                        "INSERT INTO application_history VALUES(?,'',?,?)",
                        (event["id"], job_id, json.dumps(event)),
                    )
            c.execute("INSERT INTO settings VALUES('application_sync_seeded','true')")

    def local_application_history(self):
        with self.lock, self.connect() as c:
            return [
                json.loads(raw)
                for (raw,) in c.execute(
                    "SELECT payload FROM application_history WHERE origin='' ORDER BY rowid"
                )
            ]

    def _application_history(self, connection):
        revision = connection.execute(
            "SELECT COALESCE(MAX(rowid),0) FROM application_history"
        ).fetchone()[0]
        if self._history_cache is None or self._history_cache[0] != revision:
            events = (
                json.loads(raw)
                for (raw,) in connection.execute("SELECT payload FROM application_history")
            )
            self._history_cache = revision, ApplicationHistory(events)
        return self._history_cache

    def _apply_application_history(self, payload, index):
        if not index.by_key and not index.by_scope:
            return False, False
        event = index.latest(payload, self._tracking_keys(payload))
        if not event or (
            payload.get("application_history_event") == event["id"]
            and is_applied(payload) == event["applied"]
        ):
            return False, False
        if self._cleanup_protected(payload):
            return False, True
        changes_status = is_applied(payload) != event["applied"]
        if changes_status:
            self._set_applied_tracking(payload, event["applied"], event["at"])
        payload["application_history_event"] = event["id"]
        return True, False

    def merge_application_history(self, incoming):
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            c.executemany(
                "INSERT OR IGNORE INTO application_history VALUES(?,?,NULL,?)",
                ((event["id"], peer, json.dumps(event)) for peer, event in incoming),
            )
            revision, index = self._application_history(c)
            if revision == self._history_reconciled and not self._history_pending:
                return 0
            changed = 0
            pending = False
            if index.by_key or index.by_scope:
                for job_id, raw in c.execute("SELECT id,payload FROM jobs"):
                    job = json.loads(raw)
                    applied_before = is_applied(job)
                    updated, deferred = self._apply_application_history(job, index)
                    pending |= deferred
                    if updated:
                        changed += applied_before != is_applied(job)
                        c.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(job), job_id))
            self._history_pending = pending
            self._history_reconciled = revision
            return changed

    def add_job(self, job):
        payload = self._normalize_identity(dict(job))
        url = canonical_url(payload.get("url", ""))
        if not url.startswith(("http://", "https://")):
            raise ValueError("A valid job URL is required.")
        payload.setdefault("created_at", self.now())
        payload.setdefault("status", "queued")
        payload.setdefault("fit", 0)
        payload.setdefault("attempts", 0)
        payload.setdefault("note", "")
        payload.setdefault("source", "Manual")
        payload.setdefault("posted_at", None)
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            identities = self._identity_keys(payload, url)
            removed_id = None
            for kind, identity in identities:
                row = c.execute(
                    "SELECT job_id FROM removed_job_identities WHERE kind=? AND identity=?",
                    (kind, identity),
                ).fetchone()
                if row:
                    removed_id = row[0]
                    break
            if removed_id is not None:
                # A new discovery route can reveal another alias of the same
                # removed requisition. Retain only that minimal identity.
                self._remember_removed(c, removed_id, identities)
                return None
            if (
                payload.get("greenhouse_opening")
                and c.execute(
                    "SELECT 1 FROM removed_job_identities WHERE kind='opening' AND identity=?",
                    (payload["greenhouse_opening"],),
                ).fetchone()
            ):
                return None
            scope = syndication_scope(payload)
            copies = []
            for existing_id, existing_url, raw in c.execute(
                "SELECT id,canonical,payload FROM jobs"
            ):
                existing = json.loads(raw)
                if identities & self._identity_keys(existing):
                    return self._refresh(c, existing_id, existing, payload)
                if (
                    scope
                    and scope == syndication_scope(existing)
                    and same_syndicated_posting(existing, payload)
                ):
                    copies.append((existing_id, existing_url, existing))
            if len(copies) == 1:
                existing_id, existing_url, existing = copies[0]
                removed_copy = c.execute(
                    "SELECT job_id FROM removed_job_identities WHERE kind='url' AND identity=?",
                    (existing_url,),
                ).fetchone()
                if removed_copy:
                    self._remember_removed(c, removed_copy[0], identities)
                    return None
                payload["known_urls"] = sorted(self._known_urls(payload))
                if employer_route(payload["url"]) and not employer_route(payload.get("apply_url")):
                    payload["apply_url"] = payload["url"]
                has_employer_link = any(
                    employer_route(route) for route in self._known_urls(existing)
                )
                if (
                    not has_employer_link
                    and any(employer_route(route) for route in payload["known_urls"])
                    and freshness(payload.get("posted_at")) < 5
                ):
                    existing["posted_at"] = payload["posted_at"]
                for key in ("apply_url", "source_url"):
                    if employer_route(existing.get(key)) and not employer_route(payload.get(key)):
                        payload[key] = existing[key]
                return self._refresh(c, existing_id, existing, payload)
            self._apply_application_history(payload, self._application_history(c)[1])
            self._preserve_job_ids(c)
            next_id = c.execute("SELECT highwater+1 FROM job_id_sequence WHERE id=1").fetchone()[0]
            inserted = c.execute(
                "INSERT OR IGNORE INTO jobs(id,canonical,payload) VALUES(?,?,?)",
                (next_id, url, json.dumps(payload)),
            ).rowcount
            if inserted:
                c.execute("UPDATE job_id_sequence SET highwater=? WHERE id=1", (next_id,))
            row = c.execute("SELECT id,payload FROM jobs WHERE canonical=?", (url,)).fetchone()
            return (
                self.decorate(row[0], json.loads(row[1]))
                if inserted
                else self._refresh(c, row[0], json.loads(row[1]), payload)
            )

    def _refresh(self, connection, job_id, existing, incoming):
        existing["known_urls"] = sorted(self._known_urls(existing) | self._known_urls(incoming))
        for key in ("employer_requisition_id", "ats_board", "public_job_id", "greenhouse_opening"):
            if not existing.get(key) and incoming.get(key):
                existing[key] = incoming[key]
        self._normalize_identity(existing)
        self._apply_application_history(existing, self._application_history(connection)[1])
        if incoming.get("source") == "email" and incoming.get("description_missing"):
            # A later digest must not downgrade verified text or reopen a
            # posting whose public source has confirmed it is closed.
            research = (existing.get("alert_research") or {}).get("state")
            if research in {"verified", "closed", "duplicate"} or (
                existing.get("description")
                and not existing.get("description_missing")
                and existing.get("source") != "email"
            ):
                connection.execute(
                    "UPDATE jobs SET payload=? WHERE id=?", (json.dumps(existing), job_id)
                )
                return self.decorate(job_id, existing)
        # Discovery can improve the exact requisition route even after a resume
        # has been prepared. State and receipt evidence remain authoritative.
        for key in ["source_url", "apply_url"]:
            if incoming.get(key):
                existing[key] = incoming[key]
        # A real publication date can repair an unknown date without
        # changing first discovery or application evidence.
        if freshness(existing.get("posted_at")) == 5 and freshness(incoming.get("posted_at")) < 5:
            existing["posted_at"] = incoming["posted_at"]
        if (
            existing.get("documents")
            or existing.get("uncertain")
            or (
                existing.get("status") == "skipped"
                and existing.get("note") == "Skipped in dashboard."
            )
            or existing.get("status")
            in ["confirmed", "manually_verified", "applied", "submitting", "applying", "preparing"]
        ):
            connection.execute(
                "UPDATE jobs SET payload=? WHERE id=?", (json.dumps(existing), job_id)
            )
            return self.decorate(job_id, existing)
        # Older email digests assigned the subject's first role to every URL.
        # Repair those saved rows once from per-card metadata, without changing
        # jobs that already have application evidence or an active handoff.
        handoff = existing.get("browser_handoff") or {}
        manual_active = (
            handoff.get("mode") == "default_browser" and handoff.get("state") != "closed"
        )
        if (
            incoming.get("source") == existing.get("source") == "email"
            and incoming.get("alert_metadata_version", 0)
            > existing.get("alert_metadata_version", 0)
            and not existing.get("attempts")
            and not manual_active
        ):
            for key in [
                "title",
                "company",
                "location",
                "description",
                "description_missing",
                "alert_subject",
                "alert_received_at",
                "alert_from",
                "alert_metadata_version",
                "status",
                "note",
                "fit",
                "qualification_fit",
                "fit_details",
                "opportunity_exclusion",
                "review_reason",
            ]:
                if key in incoming:
                    existing[key] = incoming[key]
            connection.execute(
                "UPDATE jobs SET payload=? WHERE id=?", (json.dumps(existing), job_id)
            )
            return self.decorate(job_id, existing)
        was_incomplete = (
            not existing.get("description")
            or not existing.get("company")
            or existing.get("description_missing")
        )
        for key in ["title", "company", "location", "requisition_id"]:
            if not existing.get(key) and incoming.get(key):
                existing[key] = incoming[key]
        if was_incomplete and incoming.get("title"):
            existing["title"] = incoming["title"]
        if len(str(incoming.get("description", ""))) > len(str(existing.get("description", ""))):
            existing["description"] = incoming["description"]
            existing["description_missing"] = incoming.get("description_missing", False)
            existing["fit"] = incoming.get("fit", existing.get("fit", 0))
            if "qualification_fit" in incoming:
                existing["qualification_fit"] = incoming["qualification_fit"]
            if "fit_details" in incoming:
                existing["fit_details"] = incoming["fit_details"]
            if "opportunity_exclusion" in incoming:
                existing["opportunity_exclusion"] = incoming["opportunity_exclusion"]
        handoff = existing.get("browser_handoff") or {}
        manual_active = (
            handoff.get("mode") == "default_browser" and handoff.get("state") != "closed"
        )
        if (
            was_incomplete
            and not manual_active
            and not existing.get("attempts")
            and all(existing.get(k) for k in ["title", "company", "description"])
        ):
            existing["status"] = incoming.get("status", existing.get("status", "needs_review"))
            existing["note"] = incoming.get("note", "")
        connection.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(existing), job_id))
        return self.decorate(job_id, existing)

    @staticmethod
    def _identity_priority(payload):
        if payload.get("applied") or payload.get("status") in {
            "applied",
            "confirmed",
            "manually_verified",
            "completed",
        }:
            return 4
        if Store._cleanup_protected(payload) or payload.get("uncertain"):
            return 3
        if payload.get("documents"):
            return 2
        return 1 if payload.get("attempts") else 0

    def reconcile_job_identity(self, job_id, changes):
        """Atomically enrich a researched job and collapse newly learned aliases.

        Return the surviving decorated record (its ID may change), or None when
        the learned identity belongs to removed history. Missing IDs raise KeyError.
        Losing rows remain in the survivor's identity_merge_history; files are
        never moved or deleted.
        """
        source_fields = {
            "url",
            "apply_url",
            "source_url",
            "title",
            "company",
            "location",
            "description",
            "description_missing",
            "posted_at",
            "valid_through",
            "requisition_id",
            "employer_requisition_id",
            "provider_identity",
            "ats_board",
            "public_job_id",
            "greenhouse_opening",
            "is_remote",
            "posting_source",
            "alert_research",
            "needs_description_review",
        }
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            rows = {
                i: (canonical, json.loads(raw))
                for i, canonical, raw in c.execute("SELECT id,canonical,payload FROM jobs")
            }
            if job_id not in rows:
                raise KeyError(job_id)
            canonical, original = rows[job_id]
            incoming = dict(changes)
            incoming.pop("id", None)
            if self._identity_priority(original):
                incoming = {key: value for key, value in incoming.items() if key in source_fields}
            candidate = self._normalize_identity({**original, **incoming})
            candidate["known_urls"] = sorted(
                self._known_urls(original) | self._known_urls(candidate)
            )
            identities = self._identity_keys(candidate, canonical)
            for kind, identity in identities:
                removed = c.execute(
                    "SELECT job_id FROM removed_job_identities WHERE kind=? AND identity=?",
                    (kind, identity),
                ).fetchone()
                if removed:
                    self._remember_removed(c, removed[0], identities)
                    self._preserve_job_ids(c)
                    c.execute("DELETE FROM jobs WHERE id=?", (job_id,))
                    return None
            matched = {job_id}
            while True:
                more = {
                    i
                    for i, (url, payload) in rows.items()
                    if i not in matched and identities & self._identity_keys(payload, url)
                }
                if not more:
                    break
                matched.update(more)
                for i in more:
                    identities.update(self._identity_keys(rows[i][1], rows[i][0]))
            survivor_id = max(matched, key=lambda i: (self._identity_priority(rows[i][1]), -i))
            survivor = dict(candidate if survivor_id == job_id else rows[survivor_id][1])
            aliases = set(self._known_urls(candidate))
            history = list(survivor.get("identity_merge_history") or [])
            for i in sorted(matched):
                aliases.update(self._known_urls(rows[i][1]))
                if i != survivor_id:
                    history.append(
                        {
                            "job_id": i,
                            "canonical": rows[i][0],
                            "payload": rows[i][1],
                            "merged_at": self.now(),
                        }
                    )
            # Preserve completed/active workflow fields; fill only source facts
            # that are absent or were explicitly marked incomplete.
            if survivor_id != job_id:
                for key in source_fields:
                    if key in {"url", "source_url", "apply_url", "provider_identity"}:
                        continue
                    value = candidate.get(key)
                    if value is not None and (
                        not survivor.get(key)
                        or key == "alert_research"
                        or (key == "description" and survivor.get("description_missing"))
                    ):
                        survivor[key] = value
                if not survivor.get("apply_url") and candidate.get("apply_url"):
                    survivor["apply_url"] = candidate["apply_url"]
                if survivor.get("description") and not candidate.get("description_missing", True):
                    survivor["description_missing"] = False
            survivor["known_urls"] = sorted(aliases)
            if history:
                survivor["identity_merge_history"] = history
            survivor["updated_at"] = self.now()
            self._normalize_identity(survivor)
            self._apply_application_history(survivor, self._application_history(c)[1])
            # Serialize before writes; SQLite rollback also protects any future
            # writes added to this transaction.
            serialized = json.dumps(survivor)
            self._preserve_job_ids(c)
            for duplicate_id in matched - {survivor_id}:
                c.execute("DELETE FROM jobs WHERE id=?", (duplicate_id,))
            c.execute("UPDATE jobs SET payload=? WHERE id=?", (serialized, survivor_id))
            return self.decorate(survivor_id, survivor)

    def decorate(self, job_id, payload):
        p = dict(payload, id=job_id)
        if p.get("opportunity_exclusion"):
            p["hidden_opportunity"] = True
        base = p.get("qualification_fit")
        if type(base) is int and 0 <= base <= 100:
            p.update(adjusted_fit(p, base))
        date, basis = effective_posting_date(p)
        p["effective_posted_at"] = date.isoformat() if date else None
        p["posting_date_estimated"] = basis == "estimated"
        p["bucket"] = freshness(date)
        p["bucket_label"] = BUCKET_LABELS[p["bucket"]]
        p["priority_tier"] = experience_priority(p)
        return p

    def jobs(self):
        with self.lock, self.connect() as c:
            rows = c.execute("SELECT id,payload FROM jobs").fetchall()
        return sorted([self.decorate(i, json.loads(p)) for i, p in rows], key=rank_key)

    def remember_openings(self, openings):
        if not openings:
            return
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            for job_id, opening in openings.items():
                row = c.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
                if not row:
                    continue
                payload = json.loads(row[0])
                if not payload.get("greenhouse_opening"):
                    payload["greenhouse_opening"] = opening
                    c.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(payload), job_id))

    def grouped_jobs(self):
        """Show one opportunity per opening and keep the saved records and files."""
        jobs = self.jobs()
        groups = {}
        for job in jobs:
            if opening := job.get("greenhouse_opening"):
                groups.setdefault(opening, {})[job["id"]] = job
        for copies in syndicated_groups(jobs):
            openings = {
                job["greenhouse_opening"] for job in copies if job.get("greenhouse_opening")
            }
            if len(openings) <= 1:
                key = next(iter(openings), copies[0]["id"])
                groups.setdefault(key, {}).update((job["id"], job) for job in copies)
        with self.lock, self.connect() as c:
            removed = set(
                c.execute(
                    "SELECT kind,identity FROM removed_job_identities WHERE kind IN ('opening','url')"
                )
            )
        for job in jobs:
            if ("url", canonical_url(job.get("url") or "")) in removed:
                job["hidden_opportunity"] = True
        for opening, by_id in groups.items():
            group = list(by_id.values())
            applied = max(
                (job for job in group if is_applied(job)),
                key=lambda job: (bool(job.get("documents")), job["fit"], -job["id"]),
                default=None,
            )
            visible = (
                None
                if ("opening", opening) in removed or applied
                else max(
                    (job for job in group if not job.get("hidden_opportunity")),
                    key=lambda job: (
                        job.get("status") != "skipped",
                        bool(job.get("preparation_requested") or job.get("status") == "preparing"),
                        job.get("is_remote") is True,
                        bool(job.get("documents")),
                        job["fit"],
                        employer_route(job.get("apply_url") or job.get("url")),
                        -job["id"],
                    ),
                    default=None,
                )
            )
            for job in group:
                job["hidden_opportunity"] = job is not visible
                if applied and is_applied(job):
                    job["hidden_applied"] = job is not applied
                if len(group) > 1:
                    job["alternate_posting_ids"] = [
                        other["id"] for other in group if other is not job
                    ]
        return jobs

    def get_job(self, job_id):
        with self.lock, self.connect() as c:
            row = c.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self.decorate(job_id, json.loads(row[0])) if row else None

    def update_job(self, job_id, **changes):
        with self.lock, self.connect() as c:
            row = c.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            payload = json.loads(row[0])
            payload.update(changes)
            payload["updated_at"] = self.now()
            self._apply_application_history(payload, self._application_history(c)[1])
            c.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(payload), job_id))
            return self.decorate(job_id, payload)

    @staticmethod
    def _set_applied_tracking(payload, applied, when):
        if applied:
            if payload.get("status") != "applied":
                payload["applied_prior_status"] = payload.get("status", "queued")
                payload["applied_prior_uncertain"] = payload.get("uncertain", False)
            payload.update(
                applied=True,
                status="applied",
                uncertain=False,
                applied_at=payload.get("applied_at") or when,
            )
            handoff = payload.get("browser_handoff") or {}
            if handoff.get("mode") == "default_browser":
                payload["browser_handoff"] = {**handoff, "state": "closed", "outcome": "applied"}
        else:
            previous = payload.pop("applied_prior_status", payload.get("status"))
            if previous not in ["queued", "prepared", "needs_review", "error", "skipped"]:
                previous = "prepared" if payload.get("documents") else "queued"
            payload.update(
                applied=False,
                applied_at=None,
                status=previous,
                uncertain=payload.pop("applied_prior_uncertain", payload.get("uncertain", False)),
            )
            if "manual_applied" in payload:
                payload["manual_applied"] = False
            if payload.get("preparation_prior_status") == "applied":
                payload["preparation_prior_status"] = previous

    def mark_applied(self, job_id, applied):
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            payload = json.loads(row[0])
            if payload.get("status") in ["preparing", "applying", "submitting"] or (
                payload.get("review_session") or {}
            ).get("state") in ["opening", "opened"]:
                raise ValueError("Wait for this job's active work to finish.")
            when = parse_date(self.now())
            keys = self._tracking_keys(payload)
            previous = self._application_history(c)[1].latest(payload, keys)
            if previous:
                when = max(when, parse_date(previous["at"]) + timedelta(microseconds=1))
            timestamp = when.isoformat()
            event = application_event(payload, keys, applied, timestamp)
            self._set_applied_tracking(payload, applied, timestamp)
            payload.update(updated_at=timestamp, application_history_event=event["id"])
            c.execute(
                "INSERT INTO application_history VALUES(?,'',?,?)",
                (event["id"], job_id, json.dumps(event)),
            )
            c.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(payload), job_id))
            return self.decorate(job_id, payload)

    def remove_job(self, job_id):
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT canonical,payload FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            payload = json.loads(row[1])
            if self._cleanup_protected(payload):
                raise ValueError(
                    "Finish this job's active work or browser handoff before removing it."
                )
            self._preserve_job_ids(c)
            identities = self._identity_keys(payload, row[0])
            if opening := payload.get("greenhouse_opening"):
                identities.add(("opening", opening))
            if scope := syndication_scope(payload):
                peers = []
                canonicals = {}
                for other_id, canonical, raw in c.execute("SELECT id,canonical,payload FROM jobs"):
                    other = json.loads(raw)
                    if syndication_scope(other) == scope:
                        peers.append({**other, "id": other_id})
                        canonicals[other_id] = canonical
                for group in syndicated_groups(peers):
                    if any(other["id"] == job_id for other in group):
                        for other in group:
                            identities.update(self._identity_keys(other, canonicals[other["id"]]))
                        break
            self._remember_removed(c, job_id, identities)
            c.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        return {"deleted_count": 1, "deleted_ids": [job_id], "skipped_count": 0}

    @staticmethod
    def problem_url(value):
        try:
            parts = urlsplit(str(value or ""))
            if (
                parts.scheme not in ["http", "https"]
                or not parts.hostname
                or parts.username
                or parts.password
            ):
                return ""
            safe_keys = {"jk", "jobid", "job_id", "requisitionid", "gh_jid", "lang"}
            query = urlencode(
                [(key, value) for key, value in parse_qsl(parts.query) if key.lower() in safe_keys]
            )
            return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
        except ValueError:
            return ""

    def add_problem(self, message, *, category="worker", job=None, url=None, source=None):
        job = job or {}
        payload = {
            "message": str(message)[:600],
            "title": str(job.get("title") or "")[:180],
            "company": str(job.get("company") or "")[:180],
            "url": self.problem_url(url or job.get("url") or job.get("apply_url")),
            "created_at": self.now(),
            "resolved": False,
            "category": category,
        }
        if source:
            payload["source"] = self._problem_source(source)
        with self.lock, self.connect() as c:
            for problem_id, raw in c.execute("SELECT id,payload FROM problems ORDER BY id DESC"):
                previous = json.loads(raw)
                if not previous.get("resolved") and all(
                    previous.get(key) == payload.get(key)
                    for key in ["message", "title", "company", "url", "category", "source"]
                ):
                    return {**previous, "id": problem_id}
            result = c.execute("INSERT INTO problems(payload) VALUES(?)", (json.dumps(payload),))
            return {**payload, "id": result.lastrowid}

    @staticmethod
    def _problem_source(source):
        value = str(source or "").strip().casefold()
        return "email" if value in {"email", "gmail"} else value

    def resolve_source_problems(self, source, *, category="search"):
        """Resolve only outstanding Problems belonging to a recovered source/category."""
        normalized = self._problem_source(source)
        if not normalized:
            return 0
        prefixes = {normalized}
        if normalized == "email":
            prefixes.add("gmail")
        count = 0
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            for problem_id, raw in c.execute("SELECT id,payload FROM problems").fetchall():
                payload = json.loads(raw)
                if payload.get("resolved") or payload.get("category") != category:
                    continue
                recorded = payload.get("source")
                message = str(payload.get("message") or "").strip().casefold()
                matches = (
                    self._problem_source(recorded) == normalized
                    if recorded
                    else any(
                        message.startswith(prefix + separator)
                        for prefix in prefixes
                        for separator in (" ", ":")
                    )
                )
                if matches:
                    payload.update(
                        resolved=True, resolved_at=self.now(), resolution="source_recovered"
                    )
                    c.execute(
                        "UPDATE problems SET payload=? WHERE id=?",
                        (json.dumps(payload), problem_id),
                    )
                    count += 1
        return count

    def problems(self):
        with self.lock, self.connect() as c:
            rows = c.execute("SELECT id,payload FROM problems ORDER BY id DESC").fetchall()
        return [{**json.loads(raw), "id": problem_id} for problem_id, raw in rows]

    def resolve_problem(self, problem_id):
        with self.lock, self.connect() as c:
            row = c.execute("SELECT payload FROM problems WHERE id=?", (problem_id,)).fetchone()
            if not row:
                raise KeyError(problem_id)
            payload = json.loads(row[0])
            payload.update(resolved=True, resolved_at=self.now())
            c.execute("UPDATE problems SET payload=? WHERE id=?", (json.dumps(payload), problem_id))
            return {**payload, "id": problem_id}

    def resolve_all_problems(self):
        resolved = []
        with self.lock, self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            timestamp = self.now()
            for problem_id, raw in c.execute("SELECT id,payload FROM problems").fetchall():
                payload = json.loads(raw)
                if payload.get("resolved"):
                    continue
                payload.update(resolved=True, resolved_at=timestamp)
                c.execute(
                    "UPDATE problems SET payload=? WHERE id=?", (json.dumps(payload), problem_id)
                )
                resolved.append(problem_id)
        return resolved

    @staticmethod
    def _cleanup_cutoff(cutoff):
        if not isinstance(cutoff, datetime) or cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("Cleanup requires a timezone-aware datetime cutoff.")
        return cutoff.astimezone(timezone.utc)

    @staticmethod
    def _cleanup_protected(payload):
        handoff = payload.get("browser_handoff") or {}
        review = payload.get("review_session") or {}
        return (
            payload.get("status") in ["preparing", "applying", "submitting"]
            or (handoff.get("mode") == "default_browser" and handoff.get("state") != "closed")
            or review.get("state") in ["opening", "opened"]
        )

    def cleanup_preview(self, cutoff):
        cutoff = self._cleanup_cutoff(cutoff)
        now = parse_date(self.now())
        eligible, protected, unknown = [], 0, 0
        with self.lock, self.connect() as c:
            for job_id, raw in c.execute("SELECT id,payload FROM jobs"):
                payload = json.loads(raw)
                posted, _ = effective_posting_date(payload, now)
                if posted is None:
                    unknown += 1
                elif posted <= cutoff and posted <= now:
                    if self._cleanup_protected(payload):
                        protected += 1
                    else:
                        eligible.append(self.decorate(job_id, payload))
        return {
            "jobs": sorted(eligible, key=rank_key),
            "protected_count": protected,
            "unknown_date_count": unknown,
        }

    def delete_old_jobs(self, cutoff, job_ids):
        cutoff = self._cleanup_cutoff(cutoff)
        if not isinstance(job_ids, list) or any(
            type(job_id) is not int or job_id <= 0 for job_id in job_ids
        ):
            raise ValueError("Cleanup job IDs must be a list of positive integers.")
        requested = list(dict.fromkeys(job_ids))
        deleted = []
        with self.lock, self.connect() as c:
            # Reserve the write transaction before reading eligibility, also
            # protecting this check from another Store/database connection.
            c.execute("BEGIN IMMEDIATE")
            self._preserve_job_ids(c)
            now = parse_date(self.now())
            for job_id in requested:
                row = c.execute(
                    "SELECT canonical,payload FROM jobs WHERE id=?", (job_id,)
                ).fetchone()
                if not row:
                    continue
                payload = json.loads(row[1])
                posted, _ = effective_posting_date(payload, now)
                if (
                    posted is None
                    or posted > cutoff
                    or posted > now
                    or self._cleanup_protected(payload)
                ):
                    continue
                self._remember_removed(c, job_id, self._identity_keys(payload, row[0]))
                c.execute("DELETE FROM jobs WHERE id=?", (job_id,))
                deleted.append(job_id)
        return {
            "deleted_count": len(deleted),
            "deleted_ids": deleted,
            "skipped_count": len(requested) - len(deleted),
        }

    def event(self, message, level="info"):
        with self.lock, self.connect() as c:
            c.execute(
                "INSERT INTO events(at,level,message) VALUES(?,?,?)",
                (self.now(), level, str(message)[:2000]),
            )
            c.execute(
                "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 1000)"
            )

    def events(self):
        with self.lock, self.connect() as c:
            rows = c.execute(
                "SELECT at,level,message FROM events ORDER BY id DESC LIMIT 80"
            ).fetchall()
        return [dict(zip(["at", "level", "message"], row)) for row in rows]

    def recover(self):
        for job in self.jobs():
            if job.get("review_session", {}).get("state") in ["opening", "opened"]:
                self.update_job(
                    job["id"],
                    review_session={
                        **job["review_session"],
                        "state": "closed",
                        "closed_at": self.now(),
                        "interrupted": True,
                    },
                )
            if job["status"] == "submitting":
                self.update_job(
                    job["id"],
                    status="needs_review",
                    uncertain=True,
                    note="Submission outcome uncertain after interruption. Verify receipt before any retry.",
                )
            elif job["status"] == "preparing":
                review = job.get("preparation_prior_status") == "needs_review"
                applied = job.get("applied") or job.get("preparation_prior_status") == "applied"
                self.update_job(
                    job["id"],
                    status="applied" if applied else ("needs_review" if review else "queued"),
                    preparation_requested=True,
                    note=(
                        job.get("preparation_prior_note", "")
                        + " Preparation interrupted; review retained."
                    )
                    if review
                    else "Preparation interrupted; safely requeued.",
                )
            elif job["status"] == "applying":
                self.update_job(
                    job["id"],
                    status="prepared" if job.get("documents") else "queued",
                    note="Form inspection interrupted before submission checkpoint; safely requeued.",
                )

    def metrics(self):
        jobs = self.jobs()
        today = datetime.now(timezone.utc).astimezone(TZ).date()
        confirmed = [j for j in jobs if j["status"] == "confirmed"]
        applied = [j for j in jobs if j.get("applied") or j["status"] == "applied"]
        errors = [j for j in jobs if j["status"] == "error"]

        def local_today(value):
            d = parse_date(value)
            return bool(d and d.astimezone(TZ).date() == today)

        total = len(confirmed) + len(errors)
        return {
            "confirmed": len(confirmed),
            "applied": len(applied),
            "errors": len(errors),
            "success_rate": round(len(confirmed) / total * 100, 1) if total else None,
            "applied_today": sum(local_today(j.get("applied_at")) for j in applied)
            + sum(local_today(j.get("confirmed_at")) for j in confirmed if not j.get("applied")),
            "queued": sum(j["status"] in ["queued", "preparing", "prepared"] for j in jobs),
            "review": sum(j["status"] == "needs_review" for j in jobs),
            "manually_verified": sum(j["status"] == "manually_verified" for j in jobs),
            "discovered_today": sum(local_today(j.get("created_at")) for j in jobs),
        }
