"""Three-way source merges at role, evidence and scalar-field granularity."""

from __future__ import annotations

import copy
import re

_MISSING = object()
_RECORDS = {"roles", "experience", "bullets", "facts", "education"}


def _norm(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _same(left, right, kind):
    if not isinstance(left, dict) or not isinstance(right, dict):
        return left == right
    if kind in {"roles", "experience"}:
        a = left.get("source_role_id") or left.get("id")
        b = right.get("source_role_id") or right.get("id")
        return bool(a and a == b) or (
            _norm(left.get("company")) == _norm(right.get("company"))
            and _norm(left.get("title")) == _norm(right.get("title"))
        )
    if kind == "education":
        return _norm(left.get("institution")) == _norm(
            right.get("institution")
        ) and _norm(left.get("degree")) == _norm(right.get("degree"))
    a = str(left.get("id") or "").removeprefix("rf:")
    b = str(right.get("id") or "").removeprefix("rf:")
    return bool(a and a == b) or (
        _norm(left.get("text")) == _norm(right.get("text"))
        and left.get("role_id") == right.get("role_id")
    )


def _find(rows, record, kind):
    key = record.get("id") or record.get("source_role_id")
    exact = [
        i
        for i, row in enumerate(rows)
        if key and (row.get("id") or row.get("source_role_id")) == key
    ]
    if len(exact) == 1:
        return exact[0]
    matches = [i for i, row in enumerate(rows) if _same(row, record, kind)]
    return matches[0] if len(matches) == 1 else None


def merge_profiles(local, baseline, source, *, unresolved=()):
    """Preserve independent edits/deletions; report only actual conflicts.

    Without a baseline, union independently recorded history conservatively.
    Source order places a new role before its next existing source neighbor.
    """
    local = copy.deepcopy(local)
    baseline = copy.deepcopy(baseline) if isinstance(baseline, dict) else {}
    source = copy.deepcopy(source)
    role_aliases = {}
    aliases = {}

    def align(left, old, right, kind):
        for incoming in right:
            bi = _find(old, incoming, kind)
            li = _find(left, incoming, kind)
            if li is None and bi is not None:
                li = _find(left, old[bi], kind)
            key = "id" if incoming.get("id") else "source_role_id"
            canonical = incoming.get(key)
            for rows, index in ((left, li), (old, bi)):
                if index is not None and canonical:
                    prior = rows[index].get(key)
                    if prior:
                        aliases[str(prior)] = canonical
                        if kind == "roles":
                            role_aliases[str(prior)] = canonical
                    rows[index][key] = canonical
            if kind in {"roles", "experience"}:
                for child in ("bullets", "facts"):
                    align(
                        left[li].get(child, []) if li is not None else [],
                        old[bi].get(child, []) if bi is not None else [],
                        incoming.get(child, []),
                        child,
                    )

    for field in ("roles", "experience", "education"):
        align(
            local.get(field, []), baseline.get(field, []), source.get(field, []), field
        )
    for profile in (local, baseline):
        for fact in profile.get("facts", []):
            if fact.get("role_id") in role_aliases:
                fact["role_id"] = role_aliases[fact["role_id"]]
    align(
        local.get("facts", []),
        baseline.get("facts", []),
        source.get("facts", []),
        "facts",
    )
    pending = {
        tuple(aliases.get(str(part), part) for part in item["path"])
        for item in unresolved
        if isinstance(item, dict) and isinstance(item.get("path"), list)
    }
    conflicts = []

    def conflict(path, left, right):
        conflicts.append(
            {
                "path": list(path),
                "field": str(path[-1]),
                "local": None if left is _MISSING else copy.deepcopy(left),
                "source": None if right is _MISSING else copy.deepcopy(right),
                "local_deleted": left is _MISSING,
                "source_deleted": right is _MISSING,
            }
        )

    def merge(left, base, right, path=()):
        if left == right:
            return copy.deepcopy(left)
        if right is _MISSING:
            if left == base:
                return _MISSING
            if base is not _MISSING or path in pending:
                conflict(path, left, right)
            return copy.deepcopy(left)
        if left is _MISSING:
            if base is _MISSING:
                return copy.deepcopy(right)
            if right != base or path in pending:
                conflict(path, left, right)
            return _MISSING
        if isinstance(left, dict) and isinstance(right, dict):
            old = base if isinstance(base, dict) else {}
            result = {}
            for key in dict.fromkeys([*left, *right]):
                # Internal role IDs may differ across device imports; retain
                # existing references while matching the same employer/title.
                if key == "id" and key in left:
                    result[key] = left[key]
                    continue
                if key == "source_role_id" and key in right:
                    result[key] = right[key]
                    continue
                value = merge(
                    left.get(key, _MISSING),
                    old.get(key, _MISSING),
                    right.get(key, _MISSING),
                    (*path, key),
                )
                if value is not _MISSING:
                    result[key] = value
            return result
        if isinstance(left, list) and isinstance(right, list):
            old = base if isinstance(base, list) else []
            kind = str(path[-1])
            if kind in _RECORDS:
                result = []
                for row in left:
                    bi = _find(old, row, kind)
                    si = _find(right, row, kind)
                    before = old[bi] if bi is not None else _MISSING
                    incoming = right[si] if si is not None else _MISSING
                    identifier = str(
                        row.get("id")
                        or row.get("source_role_id")
                        or row.get("company")
                        or row.get("institution")
                    )
                    value = merge(row, before, incoming, (*path, identifier))
                    if value is not _MISSING:
                        result.append(value)
                for index, row in enumerate(right):
                    if _find(left, row, kind) is not None:
                        continue
                    bi = _find(old, row, kind)
                    identifier = str(
                        row.get("id")
                        or row.get("source_role_id")
                        or row.get("company")
                        or row.get("institution")
                    )
                    value = merge(
                        _MISSING,
                        old[bi] if bi is not None else _MISSING,
                        row,
                        (*path, identifier),
                    )
                    if value is _MISSING:
                        continue
                    position = len(result)
                    for neighbor in right[index + 1 :]:
                        found = _find(result, neighbor, kind)
                        if found is not None:
                            position = found
                            break
                    result.insert(position, value)
                return result
            # Set-like skill inventories retain independent additions and
            # deletions without replacing someone's entire local inventory.
            if all(isinstance(item, str) for item in [*left, *right, *old]):
                deleted = {
                    _norm(item)
                    for item in old
                    if not any(_norm(item) == _norm(v) for v in left)
                }
                result = [
                    v
                    for v in left
                    if v not in old or any(_norm(v) == _norm(r) for r in right)
                ]
                for value in right:
                    if _norm(value) not in deleted and not any(
                        _norm(value) == _norm(v) for v in result
                    ):
                        result.append(value)
                return result
        if left == base:
            return copy.deepcopy(right)
        if right == base and path not in pending:
            return copy.deepcopy(left)
        if base is _MISSING and left in ("", None):
            return copy.deepcopy(right)
        conflict(path, left, right)
        return copy.deepcopy(left)

    result = merge(local, baseline if isinstance(baseline, dict) else {}, source)
    return result, conflicts
