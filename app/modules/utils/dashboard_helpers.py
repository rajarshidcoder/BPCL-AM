"""
Dynamic Activity Dashboard Helpers
===================================
Asset-agnostic dashboard layout, chainage-based site progress, and
activity status aggregation.  No DB models or migrations — pure logic
operating on data fetched by the caller.
"""
from __future__ import annotations

import logging
from datetime import datetime, time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1.  ASSET LAYOUT REGISTRY
# ---------------------------------------------------------------------------
# Maps normalised asset names → ordered group definitions.
# Each asset also declares a `progress_anchor` — the activity whose
# per-segment completion drives overall site progress.

ASSET_LAYOUTS: Dict[str, Dict[str, Any]] = {
    "STEEL PIPELINE": {
        "progress_anchor": "Pipe Book Upload",
        "groups": {
            "Construction Activities": [
                "Trenching", "Stringing", "Welding", "NDT/RT inspection",
                "Coating", "Lowering", "Backfilling", "Pulling",
            ],
            "Equipment Creation": ["Create Equipment"],
            "Testing": [
                "As-Built Diagram & Pipe Book", "Flushing",
                "Hydro testing", "Swabbing", "Nitrogen Purging",
            ],
            "Commissioning & Pipe book": ["Commissioning", "Pipe Book Upload"],
        },
    },
    "MDPE PIPELINE": {
        "progress_anchor": "Commissioning",
        "groups": {
            "Construction Activities": ["Jointing", "Backfilling", "Pulling"],
            "Equipment Creation": ["Create Equipment"],
            "Testing": [
                "As-Built Diagram", "Flushing",
                "Pneumatic test", "Nitrogen Purging",
            ],
            "Commissioning": ["Commissioning"],
        },
    },
}

# Group → Material Icon mapping
GROUP_ICON_MAP: Dict[str, str] = {
    "Construction Activities": "clock",
    "Equipment Creation": "precision_manufacturing",
    "Testing": "science",
    "Commissioning & Pipe book": "rocket_launch",
    "Commissioning": "rocket_launch",
}

# Status IDs from the `status` table
COMPLETED_STATUS_IDS: Set[int] = {9}          # TPI Approved
ANY_WORK_STATUS_IDS: Set[int] = {3, 5, 6, 7, 9, 20, 23, 25, 27}  # Any non-default state

# Activities that use separate models (no SiteActivity row)
SPECIAL_ACTIVITIES: Set[str] = {"Create Equipment"}


# ---------------------------------------------------------------------------
# 2.  LAYOUT LOOKUP
# ---------------------------------------------------------------------------

def _normalise(name: str) -> str:
    return name.strip().upper()


def get_layout_for_asset(asset_name: str) -> Optional[Dict[str, Any]]:
    """Return the ASSET_LAYOUTS entry matching *asset_name*, or ``None``."""
    key = _normalise(asset_name)
    for layout_key, layout in ASSET_LAYOUTS.items():
        if _normalise(layout_key) == key:
            return layout
    return None


# ---------------------------------------------------------------------------
# 3.  SITE PROGRESS  (chainage-segment based)
# ---------------------------------------------------------------------------

def _merge_intervals(intervals: List[Tuple[float, float]]) -> float:
    """Merge overlapping [start, end) intervals and return total length."""
    if not intervals:
        return 0.0
    sorted_iv = sorted(intervals)
    merged_len = 0.0
    cur_s, cur_e = sorted_iv[0]
    for nxt_s, nxt_e in sorted_iv[1:]:
        if nxt_s <= cur_e:
            cur_e = max(cur_e, nxt_e)
        else:
            merged_len += (cur_e - cur_s)
            cur_s, cur_e = nxt_s, nxt_e
    merged_len += (cur_e - cur_s)
    return merged_len


def calculate_site_progress(
    site_activities: Sequence[Any],
    site_chainage_from: float,
    site_chainage_to: float,
    progress_anchor_name: str,
    completed_ids: Set[int] = COMPLETED_STATUS_IDS,
) -> int:
    """
    Overall site progress = % of site length where the *progress anchor*
    activity has been completed (status ∈ completed_ids).

    Each SiteActivity record is treated as a segment defined by
    ``activity_details.chainage_from`` / ``chainage_to``.
    """
    total_len = abs(site_chainage_to - site_chainage_from)
    if total_len <= 0:
        return 0

    anchor_slug = progress_anchor_name.strip().lower()
    completed_intervals: List[Tuple[float, float]] = []

    for sa in site_activities:
        act_name = (sa.master_activity.name if sa.master_activity else "").strip().lower()
        if act_name != anchor_slug:
            continue
        if sa.status_id not in completed_ids:
            continue
        details = sa.activity_details or {}
        c_from = details.get("chainage_from")
        c_to = details.get("chainage_to")
        if c_from is not None and c_to is not None:
            completed_intervals.append((float(c_from), float(c_to)))

    completed_len = _merge_intervals(completed_intervals)
    progress = int((completed_len / total_len) * 100)
    return min(progress, 100)


# ---------------------------------------------------------------------------
# 4.  ACTIVITY STATUS AGGREGATION  (across segments)
# ---------------------------------------------------------------------------

def _coverage_ratio(
    intervals: List[Tuple[float, float]],
    site_from: float,
    site_to: float,
) -> float:
    """Fraction of [site_from, site_to] covered by merged intervals."""
    site_start, site_end = min(site_from, site_to), max(site_from, site_to)
    total = site_end - site_start
    if total <= 0:
        return 0.0
    covered = _merge_intervals([
        (max(s, site_start), min(e, site_end))
        for s, e in intervals if s < site_end and e > site_start
    ])
    return covered / total


def aggregate_activity_status(
    activity_name: str,
    site_activities: Sequence[Any],
    site_from: float,
    site_to: float,
    completed_ids: Set[int] = COMPLETED_STATUS_IDS,
    any_work_ids: Set[int] = ANY_WORK_STATUS_IDS,
) -> Tuple[str, Optional[datetime]]:
    """
    Aggregate dashboard status for a single activity across all segments.

    Returns ``(status_str, last_updated_datetime)``.

    Rules (from spec):
        * **Yet to Start** — no records exist at all
        * **Completed** — approved chainage covers the entire site range
        * **In Progress** — at least one record exists but not fully covered
    """
    slug = activity_name.strip().lower()

    matching = [
        sa for sa in site_activities
        if (sa.master_activity.name if sa.master_activity else "").strip().lower() == slug
    ]

    if not matching:
        return ("Yet to Start", None)

    # Latest update timestamp
    latest_dt: Optional[datetime] = None
    for sa in matching:
        ts = sa.record_date or sa.updated_date or sa.created_date
        if ts is not None:
            # record_date is a date, not datetime — convert for comparison
            if not isinstance(ts, datetime):
                ts = datetime.combine(ts, time.min)
            if latest_dt is None or ts > latest_dt:
                latest_dt = ts

    # Collect approved chainage intervals
    approved_intervals: List[Tuple[float, float]] = []
    for sa in matching:
        if sa.status_id not in completed_ids:
            continue
        details = sa.activity_details or {}
        cf = details.get("chainage_from")
        ct = details.get("chainage_to")
        if cf is not None and ct is not None:
            approved_intervals.append((float(cf), float(ct)))

    if approved_intervals:
        ratio = _coverage_ratio(approved_intervals, site_from, site_to)
        if ratio >= 0.9999:         # floating-point tolerance
            return ("Completed", latest_dt)

    return ("In Progress", latest_dt)


# ---------------------------------------------------------------------------
# 5.  EQUIPMENT STATUS  (no chainage concept)
# ---------------------------------------------------------------------------

def aggregate_equipment_status(
    equipments: Sequence[Any],
    completed_ids: Set[int] = COMPLETED_STATUS_IDS,
) -> Tuple[str, Optional[datetime]]:
    """
    Equipment dashboard status:
        * Yet to Start → no records
        * Completed    → all equipment have status ∈ completed_ids
        * In Progress  → otherwise
    """
    if not equipments:
        return ("Yet to Start", None)

    latest_dt: Optional[datetime] = None
    all_done = True
    for eq in equipments:
        ts = getattr(eq, "updated_date", None) or getattr(eq, "created_date", None)
        if ts and (latest_dt is None or ts > latest_dt):
            latest_dt = ts
        if eq.status_id not in completed_ids:
            all_done = False

    if all_done:
        return ("Completed", latest_dt)
    return ("In Progress", latest_dt)


# ---------------------------------------------------------------------------
# 6.  FULL DASHBOARD BUILDER
# ---------------------------------------------------------------------------

def build_activity_dashboard(
    layout: Dict[str, Any],
    site_activities: Sequence[Any],
    site_from: float,
    site_to: float,
    equipments: Sequence[Any] = (),
) -> Tuple[int, List[Dict[str, Any]]]:
    """
    Build the complete dashboard payload.

    Returns ``(overall_site_progress, activity_groups_list)``.
    """
    progress_anchor = layout.get("progress_anchor", "Pipe Book Upload")
    groups_def = layout.get("groups", {})

    # --- Overall site progress ---
    overall_progress = calculate_site_progress(
        site_activities, site_from, site_to, progress_anchor,
    )

    # --- Activity groups ---
    activity_groups: List[Dict[str, Any]] = []

    for group_name, activity_names in groups_def.items():
        icon = GROUP_ICON_MAP.get(group_name, "circle")
        cards: List[Dict[str, Any]] = []

        for act_name in activity_names:
            if act_name in SPECIAL_ACTIVITIES:
                # Equipment — uses separate model
                status, last_updated = aggregate_equipment_status(equipments)
            else:
                status, last_updated = aggregate_activity_status(
                    act_name, site_activities, site_from, site_to,
                )

            cards.append({
                "name": act_name,
                "status": status,
                "last_updated": last_updated,
                "icon": icon,
            })

        if cards:
            activity_groups.append({
                "group_name": group_name,
                "activities": cards,
            })

    return overall_progress, activity_groups
