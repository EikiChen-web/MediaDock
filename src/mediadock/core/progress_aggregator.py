"""Attempt-scoped aggregation of yt-dlp component progress.

yt-dlp reports each selected download component independently.  A ``bv+ba``
job therefore contains a video 0..100 sequence followed by an audio 0..100
sequence, and fragmented downloads may continuously revise
``total_bytes_estimate``.  This module projects those records onto one stable
task-level denominator established by the safe ``before_dl`` component plan.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import PurePath
from typing import Any, Mapping

from .progress_parser import InfoEvent, ProgressSnapshot


@dataclass(frozen=True, slots=True)
class DownloadComponentPlan:
    format_id: str = ""
    filepath: str = ""
    exact_bytes: int | None = None
    estimated_bytes: int | None = None
    vcodec: str = ""
    acodec: str = ""

    @property
    def weight_bytes(self) -> int | None:
        return self.exact_bytes or self.estimated_bytes


@dataclass(slots=True)
class _ComponentState:
    plan: DownloadComponentPlan
    fraction: float | None = None
    downloaded_bytes: int = 0
    fixed_total_bytes: int | None = None
    fixed_fragment_count: int | None = None
    finished: bool = False


class TaskProgressAggregator:
    """Aggregate ordered progress records for one Downloader attempt."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._components: list[_ComponentState] = []
        self._weights: list[float] = []
        self._byte_weighted = False
        self._all_weights_exact = False
        self._active_index: int | None = None
        self._signature: tuple[Any, ...] = ()
        self._top_level_plan: DownloadComponentPlan | None = None
        self._composite_state: _ComponentState | None = None
        self._indeterminate_plan = False

    @property
    def enabled(self) -> bool:
        return bool(self._components) or self._indeterminate_plan

    def observe_info(self, event: InfoEvent) -> None:
        if event.event.lower() not in {"before_dl", "before"}:
            return
        raw = event.raw
        overflow = any(
            _text(raw.get(field))
            for field in (
                "requested_downloads_overflow_format_id",
                "requested_formats_overflow_format_id",
            )
        )
        components = [] if overflow else _component_plans(raw)
        top_level_plan = _plan_from_mapping(raw)
        signature: tuple[Any, ...] = (
            event.video_id,
            event.playlist_index,
            overflow,
            tuple(
            (
                component.format_id,
                component.filepath,
                component.exact_bytes,
                component.estimated_bytes,
            )
            for component in components
            ),
            (
                top_level_plan.format_id,
                top_level_plan.filepath,
                top_level_plan.exact_bytes,
                top_level_plan.estimated_bytes,
            )
            if top_level_plan is not None
            else None,
        )
        # ``before_dl`` may be printed more than once for the same selected
        # entry.  Reinitialising here would make the second record reset a live
        # task back to zero.
        if signature == self._signature:
            return
        self._signature = signature
        self._top_level_plan = top_level_plan
        self._composite_state = None
        self._active_index = None
        self._indeterminate_plan = overflow or not components
        self._components = [_ComponentState(component) for component in components]
        if self._indeterminate_plan:
            self._weights = []
            self._byte_weighted = False
            self._all_weights_exact = False
            return
        expected = [component.weight_bytes for component in components]
        self._byte_weighted = bool(expected) and all(
            value is not None and value > 0 for value in expected
        )
        self._all_weights_exact = self._byte_weighted and all(
            component.exact_bytes is not None for component in components
        )
        self._weights = (
            [float(value) for value in expected if value is not None]
            if self._byte_weighted
            else [1.0] * len(components)
        )
    def aggregate(self, snapshot: ProgressSnapshot) -> ProgressSnapshot:
        if not self.enabled:
            return snapshot

        if self._indeterminate_plan:
            return self._indeterminate_snapshot(snapshot, "incomplete_component_plan")

        if self._composite_state is not None or self._is_composite_snapshot(snapshot):
            return self._aggregate_composite(snapshot)
        if self._has_unknown_component_id(snapshot):
            return self._indeterminate_snapshot(snapshot, "unknown_component_identity")

        index = self._component_index(snapshot)
        component = self._components[index]
        self._active_index = index
        if snapshot.downloaded_bytes is not None:
            component.downloaded_bytes = max(0, int(snapshot.downloaded_bytes))

        component_finished = snapshot.status in {"merging", "finished", "postprocessing"}
        if component_finished:
            component.finished = True
            component.fraction = 1.0
        else:
            fraction = self._component_fraction(component, snapshot)
            if fraction is not None:
                component.fraction = fraction

        weighted_done = sum(
            weight * (1.0 if state.finished else (state.fraction or 0.0))
            for weight, state in zip(self._weights, self._components, strict=True)
        )
        total_weight = sum(self._weights)
        overall_fraction = weighted_done / total_weight if total_weight else 0.0
        all_finished = all(state.finished for state in self._components)
        has_coordinate = any(
            state.finished or state.fraction is not None for state in self._components
        )
        percent = (
            100.0
            if all_finished
            else min(99.9, overall_fraction * 100.0)
            if has_coordinate
            else None
        )

        total_bytes: int | None = None
        downloaded_bytes = sum(state.downloaded_bytes for state in self._components)
        total_bytes_estimate: int | None = None
        eta = snapshot.eta
        if self._byte_weighted:
            if self._all_weights_exact:
                total_bytes = int(total_weight)
            else:
                total_bytes_estimate = int(total_weight)
            if snapshot.speed and snapshot.speed > 0:
                eta = max(
                    0,
                    int((total_weight - weighted_done) / snapshot.speed),
                )
        elif len(self._components) == 1:
            # A single stream does not need component weights.  Once yt-dlp has
            # supplied an exact total, keep exposing that stable denominator on
            # later sparse records even if they only carry a rolling estimate.
            total_bytes = component.plan.exact_bytes or component.fixed_total_bytes

        raw = dict(snapshot.raw)
        raw["_mediadock_aggregation"] = {
            "component_index": index,
            "component_count": len(self._components),
            "component_format_id": component.plan.format_id,
            "component_finished": component.finished,
            "byte_weighted": self._byte_weighted,
        }
        return replace(
            snapshot,
            status="merging" if all_finished else "downloading",
            percent=percent,
            downloaded_bytes=downloaded_bytes,
            total_bytes=total_bytes,
            total_bytes_estimate=total_bytes_estimate,
            eta=eta,
            raw=raw,
        )

    def _is_composite_snapshot(self, snapshot: ProgressSnapshot) -> bool:
        if len(self._components) < 2:
            return False
        format_id = _progress_format_id(snapshot.raw)
        if not format_id:
            return False
        component_ids = {
            state.plan.format_id for state in self._components if state.plan.format_id
        }
        return (
            format_id not in component_ids
            and self._top_level_plan is not None
            and format_id == self._top_level_plan.format_id
        )

    def _has_unknown_component_id(self, snapshot: ProgressSnapshot) -> bool:
        if len(self._components) < 2:
            return False
        format_id = _progress_format_id(snapshot.raw)
        if not format_id:
            return False
        return format_id not in {
            state.plan.format_id for state in self._components if state.plan.format_id
        }

    def _aggregate_composite(self, snapshot: ProgressSnapshot) -> ProgressSnapshot:
        if self._composite_state is None:
            plan = self._top_level_plan or DownloadComponentPlan(
                format_id=_progress_format_id(snapshot.raw)
            )
            self._composite_state = _ComponentState(plan)
        state = self._composite_state
        if snapshot.downloaded_bytes is not None:
            state.downloaded_bytes = max(0, int(snapshot.downloaded_bytes))
        finished = snapshot.status in {"merging", "finished", "postprocessing"}
        if finished:
            state.finished = True
            state.fraction = 1.0
        else:
            fraction = self._component_fraction(state, snapshot)
            if fraction is not None:
                state.fraction = fraction

        exact_total = state.plan.exact_bytes or state.fixed_total_bytes
        estimated_total = None if exact_total else state.plan.estimated_bytes
        percent = (
            100.0
            if state.finished
            else min(99.9, state.fraction * 100.0)
            if state.fraction is not None
            else None
        )
        raw = dict(snapshot.raw)
        raw["_mediadock_aggregation"] = {
            "component_count": len(self._components),
            "component_format_id": state.plan.format_id,
            "component_finished": state.finished,
            "mode": "composite",
        }
        return replace(
            snapshot,
            status="merging" if state.finished else "downloading",
            percent=percent,
            downloaded_bytes=state.downloaded_bytes,
            total_bytes=exact_total,
            total_bytes_estimate=estimated_total,
            raw=raw,
        )

    @staticmethod
    def _indeterminate_snapshot(
        snapshot: ProgressSnapshot, reason: str
    ) -> ProgressSnapshot:
        raw = dict(snapshot.raw)
        raw["_mediadock_aggregation"] = {
            "mode": "indeterminate",
            "reason": reason,
        }
        return replace(
            snapshot,
            status="downloading",
            percent=None,
            total_bytes=None,
            total_bytes_estimate=None,
            raw=raw,
        )

    def _component_index(self, snapshot: ProgressSnapshot) -> int:
        filenames = tuple(
            path
            for path in (
                _normalise_path(snapshot.tmpfilename),
                _normalise_path(snapshot.filename),
            )
            if path
        )
        format_id = _progress_format_id(snapshot.raw)

        for index, state in enumerate(self._components):
            if format_id and state.plan.format_id == format_id:
                return index
        for index, state in enumerate(self._components):
            if any(_paths_match(filename, state.plan.filepath) for filename in filenames):
                return index

        if self._active_index is not None:
            active = self._components[self._active_index]
            if not active.finished or snapshot.status == "merging":
                return self._active_index
        for index, state in enumerate(self._components):
            if not state.finished:
                return index
        return max(0, len(self._components) - 1)

    @staticmethod
    def _component_fraction(
        component: _ComponentState, snapshot: ProgressSnapshot
    ) -> float | None:
        exact = component.plan.exact_bytes
        estimate = component.plan.estimated_bytes
        if exact is not None and exact > 0 and snapshot.downloaded_bytes is not None:
            fraction = snapshot.downloaded_bytes / exact
        elif (
            component.fixed_total_bytes is not None
            and snapshot.downloaded_bytes is not None
        ):
            fraction = snapshot.downloaded_bytes / component.fixed_total_bytes
        elif snapshot.total_bytes is not None and snapshot.total_bytes > 0:
            if component.fixed_total_bytes is None:
                component.fixed_total_bytes = snapshot.total_bytes
            fraction = (snapshot.downloaded_bytes or 0) / component.fixed_total_bytes
        elif estimate is not None and estimate > 0 and snapshot.downloaded_bytes is not None:
            fraction = snapshot.downloaded_bytes / estimate
        elif (
            snapshot.fragment_index is not None
            and snapshot.fragment_count is not None
            and snapshot.fragment_count > 0
        ):
            # Fragment count is fixed for the component; unlike yt-dlp's rolling
            # byte estimate it cannot make the denominator grow mid-download.
            if component.fixed_fragment_count is None:
                component.fixed_fragment_count = snapshot.fragment_count
            fraction = snapshot.fragment_index / component.fixed_fragment_count
        else:
            # A rolling total estimate and yt-dlp's derived percent share the
            # same unstable denominator.  Without a fixed coordinate, retain
            # the last task-level value instead of inventing near-completion.
            return None
        return max(0.0, min(0.999, float(fraction)))


def _component_plans(raw: Mapping[str, Any]) -> list[DownloadComponentPlan]:
    # ``requested_formats`` is yt-dlp's explicit bv+ba component plan.  Some
    # extractors only expose ``requested_downloads``, while a single muxed
    # download exposes neither and must use the safe top-level projection.
    for field in ("requested_formats", "requested_downloads"):
        result = _plans_from_value(raw.get(field))
        if result:
            return result
    top_level = _plan_from_mapping(raw)
    return [top_level] if top_level is not None else []


def _plans_from_value(value: Any) -> list[DownloadComponentPlan]:
    if isinstance(value, Mapping):
        candidates: list[Any] = [value]
    elif isinstance(value, list):
        candidates = value
    else:
        return []

    result: list[DownloadComponentPlan] = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        plan = _plan_from_mapping(candidate)
        if plan is not None:
            result.append(plan)
    return result


def _plan_from_mapping(candidate: Mapping[str, Any]) -> DownloadComponentPlan | None:
    format_id = _text(candidate.get("format_id"))
    filepath = _text(candidate.get("filepath"))
    exact = _positive_int(candidate.get("filesize"))
    estimate = _positive_int(candidate.get("filesize_approx"))
    vcodec = _text(candidate.get("vcodec"))
    acodec = _text(candidate.get("acodec"))
    if not any((format_id, filepath, exact, estimate, vcodec, acodec)):
        return None
    return DownloadComponentPlan(
        format_id=format_id,
        filepath=filepath,
        exact_bytes=exact,
        estimated_bytes=estimate,
        vcodec=vcodec,
        acodec=acodec,
    )


def _progress_format_id(raw: Mapping[str, Any]) -> str:
    direct = _text(raw.get("format_id"))
    if direct:
        return direct
    info = raw.get("info_dict")
    return _text(info.get("format_id")) if isinstance(info, Mapping) else ""


def _normalise_path(value: Any) -> str:
    text = _text(value).replace("\\", "/").rstrip("/").lower()
    return text[:-5] if text.endswith(".part") else text


def _paths_match(progress_path: str, planned_path: str) -> bool:
    planned = _normalise_path(planned_path)
    if not planned:
        return False
    if progress_path == planned:
        return True
    # yt-dlp may add a temporary suffix around a selected component filename.
    return PurePath(progress_path).name == PurePath(planned).name


def _positive_int(value: Any) -> int | None:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"", "na", "none", "null"} else text


__all__ = ["DownloadComponentPlan", "TaskProgressAggregator"]
