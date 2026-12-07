"""Capability discovery and resource selection.

Two separate phases, both metadata-only:

1. **Discovery** — score every registered component against the task
   requirements and return *candidates* with explanations.  Nothing is loaded.
2. **Selection** — filter the candidates by permissions and explicit request
   constraints, and annotate them with a priority.  Still nothing is loaded.

The runtime measures how much time this takes and how many components were
considered vs. shortlisted.  The discovery output must never contain
instruction text.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Iterable

from .errors import PersonalSetupError
from .permissions import PermissionSet
from .registry import CapabilityRegistry, FilterSpec, compact_view
from .task import TaskSpec

WEIGHTS = {
    "capability": 4.0,
    "category": 3.0,
    "keyword": 1.5,
    "tag": 1.0,
    "name": 1.0,
}


#: Statuses that make a component unavailable to every downstream stage.
UNAVAILABLE_STATUSES = frozenset({"disabled", "deprecated", "archived"})


@dataclass
class Candidate:
    id: str
    type: str
    category: str
    score: float
    reasons: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "category": self.category,
            "score": round(self.score, 3),
            "reasons": self.reasons,
            "metadata": self.metadata,
        }


@dataclass
class DiscoveryResult:
    task: TaskSpec
    candidates: list[Candidate]
    considered: int
    excluded: list[dict[str, Any]]
    elapsed_ms: float
    truncated: bool = False
    #: Runtime-minted receipt proving this discovery happened.  Populated by
    #: :meth:`Execution.discover`; ``None`` on raw ``discovery.discover`` calls.
    discovery_receipt: dict[str, Any] | None = None
    discovery_receipt_token: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out = {
            "task": self.task.to_dict(),
            "candidates": [c.to_dict() for c in self.candidates],
            "considered": self.considered,
            "ignored": max(0, self.considered - len(self.candidates)),
            "excluded": self.excluded,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "truncated": self.truncated,
        }
        if self.discovery_receipt is not None:
            out["discovery_receipt"] = self.discovery_receipt
        return out


@dataclass
class SelectionResult:
    selected: list[dict[str, Any]]
    rejected: list[dict[str, Any]]
    elapsed_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected": self.selected,
            "rejected": self.rejected,
            "elapsed_ms": round(self.elapsed_ms, 2),
        }


def discover(
    registry: CapabilityRegistry,
    task: TaskSpec,
    *,
    limit: int = 25,
    min_score: float = 1.0,
    types: Iterable[str] | None = None,
    category: str | None = None,
) -> DiscoveryResult:
    start = time.perf_counter()
    considered = 0
    excluded: list[dict[str, Any]] = []
    candidates: list[Candidate] = []
    allowed_types = set(types) if types else None

    for comp in registry.all():
        considered += 1
        comp_status = str(comp.get("status", "active"))
        if comp_status in UNAVAILABLE_STATUSES:
            excluded.append(
                {"id": comp["id"], "reason": f"status_{comp_status}", "detail_code": "COMPONENT_DISABLED"}
            )
            continue
        if allowed_types and comp["type"] not in allowed_types:
            continue
        if category and comp["category"] != category:
            continue
        score, reasons = score_component(comp, task)
        if score < min_score:
            continue
        candidates.append(
            Candidate(
                id=comp["id"],
                type=comp["type"],
                category=comp["category"],
                score=score,
                reasons=reasons,
                metadata=compact_view(comp),
            )
        )
    candidates.sort(key=lambda c: (-c.score, c.type, c.id))
    truncated = len(candidates) > limit
    if truncated:
        excluded.extend(
            {"id": c.id, "reason": "cutoff_limit", "score": round(c.score, 3)}
            for c in candidates[limit:]
        )
        candidates = candidates[:limit]
    elapsed = (time.perf_counter() - start) * 1000.0
    return DiscoveryResult(task, candidates, considered, excluded, elapsed, truncated)


def score_component(comp: dict[str, Any], task: TaskSpec) -> tuple[float, list[str]]:
    reasons: list[str] = []
    score = 0.0
    task_caps = set(task.capabilities)
    comp_caps = set(comp.get("capabilities", []))
    shared_caps = task_caps & comp_caps
    if shared_caps:
        score += WEIGHTS["capability"] * len(shared_caps)
        reasons.append("capability:" + ",".join(sorted(shared_caps)))
    if task.categories and comp.get("category") in task.categories:
        score += WEIGHTS["category"]
        reasons.append(f"category:{comp['category']}")
    keywords = set(k.lower() for k in task.keywords)
    comp_keywords = set(k.lower() for k in comp.get("keywords", []))
    if keywords & comp_keywords:
        hit = sorted(keywords & comp_keywords)
        score += WEIGHTS["keyword"] * len(hit)
        reasons.append("keyword:" + ",".join(hit))
    comp_tags = set(comp.get("tags", []))
    if task.categories and comp_tags & set(task.categories):
        score += WEIGHTS["tag"]
        reasons.append("tag:" + ",".join(sorted(comp_tags & set(task.categories))))
    name_words = set(comp.get("name", "").lower().replace("-", " ").split())
    if keywords and name_words & keywords:
        score += WEIGHTS["name"]
        reasons.append("name_match")
    # Category-only matches are weak: they must never outrank a component that
    # shares an actual capability or keyword with the task.
    if score > 0 and not shared_caps and not (keywords & comp_keywords) and not (name_words & keywords):
        score *= 0.35
        reasons.append("category_only_damped")
    if comp.get("activation", {}).get("load_policy") == "eager" and score > 0:
        score += 0.25
        reasons.append("eager_hint")
    return score, reasons


def select(
    registry: CapabilityRegistry,
    candidates: list[Candidate] | list[dict[str, Any]],
    *,
    permissions: PermissionSet,
    ids: list[str] | None = None,
    requested: Iterable[str] | None = None,
    types: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
    max_components: int = 20,
    min_score_ratio: float = 0.4,
) -> SelectionResult:
    """Turn candidates into a founded selection.

    Two ways to narrow the candidate set, with deliberately different semantics:

    ``requested``
        "consider only these ids".  They are still filtered normally: the type
        and category filters apply, the relevance floor applies, and a weak
        (category-only) match is still rejected.  This is what an agent uses
        when it names the candidates it wants to work with.

    ``ids``
        "pin exactly these ids".  The caller has made an explicit choice, so the
        relevance floor and the weak-match rule do not apply.  Still subject to
        every hard gate: the id must be present in the candidate set, the
        component must be available, and the caller must hold its permissions
        and its dependency chain's permissions.

    Neither is a security boundary.  Authorisation lives in :class:`Execution`,
    which only ever passes candidates that a verified discovery presented.
    """
    if ids is not None and requested is not None:
        raise PersonalSetupError(
            "INVALID_SELECTION",
            "Pass 'requested' (filtered subset) or 'ids' (explicit pin), not both.",
            {"detail_code": "SELECTION_MODE_AMBIGUOUS"},
        )
    start = time.perf_counter()
    cand_list = [
        c if isinstance(c, Candidate) else Candidate(
            id=c["id"],
            type=c["type"],
            category=c["category"],
            score=float(c.get("score", 0)),
            reasons=c.get("reasons", []),
            metadata=c.get("metadata", {}),
        )
        for c in candidates
    ]
    by_id = {c.id: c for c in cand_list}
    rejected: list[dict[str, Any]] = []
    chosen: list[Candidate] = []
    allowed_types = set(types) if types else None
    allowed_categories = set(categories) if categories else None

    if requested is not None:
        wanted = set(requested)
        missing = [i for i in wanted if i not in by_id]
        for i in missing:
            rejected.append({"id": i, "reason": "not_in_discovery"})
        # ``by_id`` stays complete on purpose: the subset is applied to the
        # iteration below.  Shrinking ``by_id`` here would mark the very ids the
        # caller selected as "not_in_discovery" on the pin path.
        requested_ids = wanted & set(by_id)
    else:
        requested_ids = None

    pinned = set(ids) if ids is not None else set()
    if ids is not None:
        unknown = [i for i in ids if i not in by_id]
        for i in unknown:
            rejected.append({"id": i, "reason": "not_in_discovery"})
        for i in ids:
            if i in by_id:
                chosen.append(by_id[i])
    else:
        considered = (
            [by_id[i] for i in by_id if i in requested_ids]
            if requested_ids is not None
            else cand_list
        )
        top_score = max((c.score for c in considered), default=0.0)
        floor = top_score * min_score_ratio
        for cand in considered:
            if allowed_types and cand.type not in allowed_types:
                continue
            if allowed_categories and cand.category not in allowed_categories:
                continue
            if top_score > 0 and cand.score < floor:
                rejected.append(
                    {
                        "id": cand.id,
                        "reason": "below_relevance_threshold",
                        "score": round(cand.score, 3),
                        "floor": round(floor, 3),
                    }
                )
                continue
            # A candidate whose only signal is its category is not a founded
            # selection: it happens to live in the right folder, nothing more.
            # It stays available for an explicit pin, never for automatic pick.
            if cand.id not in pinned and "category_only_damped" in cand.reasons:
                rejected.append(
                    {
                        "id": cand.id,
                        "reason": "weak_match_category_only",
                        "score": round(cand.score, 3),
                    }
                )
                continue
            chosen.append(cand)

    selected: list[dict[str, Any]] = []
    for cand in chosen:
        comp = registry.get(cand.id) if cand.id in registry else None
        if comp is None:
            rejected.append({"id": cand.id, "reason": "unknown_component"})
            continue
        cand_status = str(comp.get("status", "active"))
        if cand_status in UNAVAILABLE_STATUSES:
            rejected.append(
                {
                    "id": cand.id,
                    "reason": f"status_{cand_status}",
                    "detail_code": "COMPONENT_DISABLED",
                }
            )
            continue
        grants = comp.get("permissions", {}).get("grants", []) or []
        missing = [p for p in grants if not permissions.holds(p)]
        if missing:
            rejected.append({"id": cand.id, "reason": "missing_permissions", "missing": missing})
            continue
        # Preflight: a candidate whose *required* dependency chain needs permissions
        # the caller does not hold must not be proposed. Otherwise selection would
        # hand the agent a component that can never be activated.
        blocked = _dependency_permission_blockers(registry, comp, permissions)
        if blocked:
            rejected.append(
                {
                    "id": cand.id,
                    "reason": "dependency_permission_blocked",
                    "blocked": blocked,
                }
            )
            continue
        selected.append(
            {
                "id": comp["id"],
                "type": comp["type"],
                "category": comp["category"],
                "score": round(cand.score, 3),
                "reasons": cand.reasons,
                "permissions": grants,
            }
        )
    if len(selected) > max_components:
        for extra in selected[max_components:]:
            rejected.append({"id": extra["id"], "reason": "selection_limit"})
        selected = selected[:max_components]
    elapsed = (time.perf_counter() - start) * 1000.0
    return SelectionResult(selected, rejected, elapsed)


def _dependency_permission_blockers(
    registry: CapabilityRegistry,
    comp: dict[str, Any],
    permissions: PermissionSet,
    _seen: set[str] | None = None,
) -> list[dict[str, Any]]:
    from .resolver import DependencyResolver

    resolver = DependencyResolver(registry)
    result = resolver.resolve([comp["id"]], permissions=permissions, strict=False)
    blocked = list(result.permission_blocked)
    blocked.extend({"id": m["id"], "reason": "missing_dependency"} for m in result.missing)
    blocked.extend(
        {"id": u["id"], "reason": f"dependency_{u.get('status', 'unavailable')}"}
        for u in result.unavailable
    )
    return blocked


def quick_search(registry: CapabilityRegistry, text: str) -> list[dict[str, Any]]:
    """Metadata-only free-text search (no task analysis)."""
    return [compact_view(c) for c in registry.search(FilterSpec(text=text))]
