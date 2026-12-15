"""Requirement coverage shared by writing, selection and pass comparison."""
from functools import lru_cache
import re

from .planning import ALIASES, keyword_matches, capability_overlap, _pattern
from . import priorities


@lru_cache(maxsize=4096)
def named_tools(term):
    return tuple(name for name in ALIASES
                 if name not in {'Git', 'GitHub', 'GitLab', 'Infrastructure as Code', 'CI/CD',
                                 'SRE', 'SOC', 'SIEM', 'IAM', 'RBAC', 'REST API'}
                 and keyword_matches(term, name))


@lru_cache(maxsize=4096)
def tool_groups(term):
    """Separate mandatory tools from adjacent lists of accepted alternatives."""
    spans = []
    for name in named_tools(term):
        matches = [re.search(_pattern(alias), term, 0 if name == 'Go' else re.I)
                   for alias in ALIASES[name]]
        match = next((m for m in matches if m), None)
        if match:
            spans.append((match.start(), match.end(), name))
    spans.sort()
    chains = []
    for span in spans:
        if chains and re.fullmatch(r'[\s,\/]*(?:or[\s,\/]*)?',
                                   term[chains[-1][-1][1]:span[0]], re.I):
            chains[-1].append(span)
        else:
            chains.append([span])
    groups = []
    for chain in chains:
        start, end = chain[0][0], chain[-1][1]
        alternative = bool(re.search(r'\bor\b', term[start:end], re.I)
                           or re.match(r'[\s,]*or equivalent\b', term[end:], re.I))
        if alternative:
            groups.append(tuple(row[2] for row in chain))
        else:
            groups.extend((row[2],) for row in chain)
    return tuple(groups)


def grouped_requirements(keywords):
    result = []
    for keyword in keywords:
        if keyword.kind == 'credential':
            continue
        cap = priorities.capability(keyword.term)
        identity = priorities.normalize(cap.label if cap else keyword.term)
        if any(identity == old[0] for old in result):
            continue
        result.append((identity, keyword))
    return [keyword for _, keyword in result][:16]


@lru_cache(maxsize=16384)
def requirement_strength(text, term):
    """Exact tools outrank transferable work; alternatives require one tool."""
    groups = tool_groups(term)
    if groups:
        hits = sum(any(keyword_matches(text, name) for name in group) for group in groups)
        if hits:
            return hits / len(groups)
        # A related cloud or programming tool is not the requested product.
        return .15 if priorities.related(text, term) else 0.0
    if keyword_matches(text, term):
        return 1.0
    overlap = capability_overlap(text, term)
    if overlap >= .25:
        return min(.65, overlap)
    return .2 if priorities.related(text, term) else 0.0


def evidence_utility(selected, keywords):
    """Reward breadth before repetition, then useful supporting evidence."""
    value = sum(1 + 2 * c.quality for c in selected)
    for index, keyword in enumerate(grouped_requirements(keywords)):
        strengths = [requirement_strength(c.text, keyword.term) for c in selected]
        if strengths:
            weight = keyword.weight / (1 + index / 12)
            maximum = max(strengths)
            coverage = 30 if maximum >= .95 else 6 if maximum >= .2 else 0
            value += weight * (coverage + 2 * sum(strengths))
    return value
