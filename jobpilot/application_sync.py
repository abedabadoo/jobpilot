"""Share application marks through a private folder available on both computers."""

import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .core import parse_date
from .posting_identity import _description_shingles, _employer_routes, _host, syndication_scope

_FILE = re.compile(r"jobpilot-applied-([a-f0-9]{32})\.json")
_EVENT_ID = re.compile(r"[a-f0-9]{32}")
_KEY = re.compile(r"[a-f0-9]{24}")
_SHINGLE = re.compile(r"[a-f0-9]{16}")
_SKETCH_SIZE = 64
_MAX_BYTES = 24 * 1024 * 1024
_MAX_FILES = 32
_MAX_KEYS = 128
_APPLIED = {"applied", "manual_applied", "confirmed", "manually_verified", "completed"}


def is_applied(job):
    return bool(job.get("applied") or job.get("manual_applied") or job.get("status") in _APPLIED)


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def identity_tokens(keys):
    return sorted({_digest(f"{kind}:{value}") for kind, value in keys})[:_MAX_KEYS]


@lru_cache(maxsize=128)
def _sketch(description):
    shingles = _description_shingles(description)
    if len(shingles) < 100:
        return ()
    return tuple(sorted({_digest(item)[:16] for item in shingles})[:_SKETCH_SIZE])


def _scope(job):
    scope = syndication_scope(job)
    return _digest(json.dumps(scope)) if scope else ""


def _copy_signature(job, scope):
    posted = parse_date(job.get("posted_at")) or parse_date(job.get("created_at"))
    host = _host(job.get("url"))
    if not (scope and posted and host):
        return None
    sketch = _sketch(str(job.get("description") or "")[:24000])
    if not sketch:
        return None
    employer_req = str(job.get("employer_requisition_id") or "").strip().casefold()
    opening = str(job.get("greenhouse_opening") or "")
    return {
        "scope": scope,
        "day": posted.date().isoformat(),
        "source": _digest(host),
        "requisition": _digest(employer_req) if employer_req else "",
        "opening": _digest(opening) if opening else "",
        "routes": sorted({_digest(route) for route in _employer_routes(job)})[:_MAX_KEYS],
        "sketch": list(sketch),
    }


def application_event(job, keys, applied, when):
    return {
        "id": uuid4().hex,
        "at": parse_date(when).astimezone(timezone.utc).isoformat(),
        "applied": applied,
        "keys": identity_tokens(keys),
        "copy": _copy_signature(job, _scope(job)),
    }


def _same_copy(first, second):
    if first["source"] == second["source"]:
        return False
    if abs(date.fromisoformat(first["day"]) - date.fromisoformat(second["day"])) > timedelta(
        days=7
    ):
        return False
    for key in ("requisition", "opening"):
        if first[key] and second[key] and first[key] != second[key]:
            return False
    if first["routes"] and second["routes"] and set(first["routes"]).isdisjoint(second["routes"]):
        return False
    a, b = set(first["sketch"]), set(second["sketch"])
    sample = sorted(a | b)[:_SKETCH_SIZE]
    return len(set(sample) & a & b) >= 0.94 * len(sample)


def _order(event):
    return event["at"], event["applied"], event["id"]


class ApplicationHistory:
    def __init__(self, events):
        self.by_key = {}
        self.by_scope = defaultdict(list)
        for event in sorted(events, key=_order):
            for key in event["keys"]:
                self.by_key[key] = event
            if event["copy"]:
                self.by_scope[event["copy"]["scope"]].append(event)

    def latest(self, job, keys):
        exact = [self.by_key[key] for key in identity_tokens(keys) if key in self.by_key]
        candidates = self.by_scope.get(_scope(job))
        if candidates and (signature := _copy_signature(job, candidates[0]["copy"]["scope"])):
            copies = [event for event in candidates if _same_copy(signature, event["copy"])]
            # A syndicated ad with no requisition must never choose between
            # two distinct employer openings that use the same description.
            routes = [set(event["copy"]["routes"]) for event in copies if event["copy"]["routes"]]
            if not routes or set.intersection(*routes):
                exact.extend(copies)
        return max(exact, key=_order, default=None)


def _tokens(values, pattern, maximum):
    if not isinstance(values, list) or len(values) > maximum:
        raise ValueError("Invalid application sync identifiers.")
    if not all(isinstance(value, str) and pattern.fullmatch(value) for value in values):
        raise ValueError("Invalid application sync identifier.")
    return sorted(set(values))


def _validate_event(event, now):
    if not isinstance(event, dict) or set(event) != {"id", "at", "applied", "keys", "copy"}:
        raise ValueError("Invalid application sync entry.")
    if not isinstance(event["id"], str) or not _EVENT_ID.fullmatch(event["id"]):
        raise ValueError("Invalid application sync entry ID.")
    when = parse_date(event["at"])
    if when is None or when > now + timedelta(days=1) or type(event["applied"]) is not bool:
        raise ValueError("Invalid application sync date or status.")
    keys = _tokens(event["keys"], _KEY, _MAX_KEYS)
    copy = event["copy"]
    if copy is not None:
        if not isinstance(copy, dict) or set(copy) != {
            "scope",
            "day",
            "source",
            "requisition",
            "opening",
            "routes",
            "sketch",
        }:
            raise ValueError("Invalid application sync posting.")
        for field in ("scope", "source", "requisition", "opening"):
            value = copy[field]
            if not isinstance(value, str) or (
                not _KEY.fullmatch(value) and (value or field in {"scope", "source"})
            ):
                raise ValueError("Invalid application sync posting identity.")
        day = date.fromisoformat(copy["day"]).isoformat()
        routes = _tokens(copy["routes"], _KEY, _MAX_KEYS)
        sketch = _tokens(copy["sketch"], _SHINGLE, _SKETCH_SIZE)
        if len(sketch) != _SKETCH_SIZE:
            raise ValueError("Invalid application sync posting fingerprint.")
        copy = {**copy, "day": day, "routes": routes, "sketch": sketch}
    return {
        "id": event["id"],
        "at": when.astimezone(timezone.utc).isoformat(),
        "applied": event["applied"],
        "keys": keys,
        "copy": copy,
    }


def _peer_events(path, device):
    with path.open("rb") as handle:
        raw = handle.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("An application sync file exceeds the size limit.")
    packet = json.loads(raw)
    if (
        not isinstance(packet, dict)
        or packet.get("version") != 1
        or packet.get("device") != device
        or not isinstance(packet.get("events"), list)
    ):
        raise ValueError("Unrecognized application sync file.")
    now = datetime.now(timezone.utc)
    return [_validate_event(event, now) for event in packet["events"]]


def _publish(path, packet):
    data = json.dumps(packet, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(data) > _MAX_BYTES:
        raise ValueError("The application history exceeds the sync file size limit.")
    # Only the owning device writes this file. A provider never sees a
    # half-written snapshot, and an older copy cannot erase imported marks.
    if path.is_file() and not path.is_symlink() and path.stat().st_size == len(data):
        if path.read_bytes() == data:
            return
    temporary = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=".jobpilot-", suffix=".tmp", delete=False
        ) as f:
            temporary = Path(f.name)
            f.write(data)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def synchronize(store, folder, seen=None):
    """Merge every available device's marks and publish this device's history."""
    folder = Path(folder)
    device = store.application_sync_device()
    store.seed_application_history()
    peer_files = []
    for path in folder.iterdir():
        match = _FILE.fullmatch(path.name)
        if match and match[1] != device and not path.is_symlink():
            peer_files.append((path, match[1]))
            if len(peer_files) > _MAX_FILES:
                raise ValueError("This folder contains too many JobPilot sync files.")
    peer_count = unreadable = 0
    incoming = []
    observed = set()
    for path, peer in peer_files:
        try:
            info = path.stat()
            if not path.is_file():
                continue
            stamp = (path, info.st_size, info.st_mtime_ns)
            if seen is None or stamp not in seen:
                incoming.extend((peer, item) for item in _peer_events(path, peer))
            observed.add(stamp)
            peer_count += 1
        except (OSError, ValueError, TypeError, OverflowError):
            unreadable += 1
    changed = store.merge_application_history(incoming)
    if seen is not None:
        seen.clear()
        seen.update(observed)
    _publish(
        folder / f"jobpilot-applied-{device}.json",
        {"version": 1, "device": device, "events": store.local_application_history()},
    )
    return {"peers": peer_count, "changed": changed, "unreadable": unreadable}
