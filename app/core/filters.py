"""
app/core/filters.py
-------------------
Complete project filter engine — the single source of truth for all
project list filtering and metadata logic.

Contents
--------
ProjectFilterParams          — dataclass holding all active query-string values
categorize_status()          — maps a project status → pending/inprogress/completed
apply_filters()              — in-memory ignore-self cascading filter engine
get_mem_counts()             — generic group-by + count helper
compute_dashboard_counts()   — 3-bucket dashboard count (pending/inprogress/complete)
build_project_base_query()   — SQLAlchemy SELECT query builder with RBAC
build_project_filters()      — cascading metadata + persona-based filter response

Usage in router::

    from app.core.filters import (
        ProjectFilterParams,
        compute_dashboard_counts,
        build_project_base_query,
        build_project_filters,
    )

    params  = ProjectFilterParams(...)
    query   = build_project_base_query(service.model, params, current_user)
    pending, inprog, complete = compute_dashboard_counts(sql_items_base, params)
    filters = build_project_filters(sql_items_base, all_filtered_items, params, current_user)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable
from datetime import date

from sqlalchemy import select, or_

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Config object — replaces closure-captured variables
# ---------------------------------------------------------------------------

@dataclass
class ProjectFilterParams:
    """
    Holds every active filter value from the request query-string.
    Construct once in ``list_projects`` and pass to every filter helper.
    """
    asset_type:       list[str] | None = None
    geo_area:         str        | None = None
    geo_area_ids:     list[str] | None = None
    status_filter:    list[str] | None = None
    status_ids:       list[str] | None = None
    creator_ids:      list[str] | None = None
    updater_ids:      list[str] | None = None
    supervisor_ids:   list[str] | None = None
    contractor_ids:   list[str] | None = None
    tpi_engineer_ids: list[str] | None = None
    tpi_id:           int        | None = None
    activities:       list[str] | None = None
    activity_status:  list[str] | None = None
    search:           str        | None = None
    assigned_by:      list[str] | None = None   # unified param — maps to creator_ids or contractor_ids per persona
    _user_role:       str        | None = None   # set by router so filters know persona
    start_date:       date       | None = None
    end_date:         date       | None = None


# ---------------------------------------------------------------------------
# Status categorisation
# ---------------------------------------------------------------------------

def categorize_status(st_id: int | None, st_name: str | None) -> str:
    """Map a project status to one of 3 dashboard buckets: completed / inprogress / pending."""
    name = (st_name or "").lower()
    if "complete" in name or st_id in [9, 10]:
        return "completed"
    if name in ("in progress", "in-progress"):
        return "inprogress"
    return "pending"


# ---------------------------------------------------------------------------
# Core in-memory filter engine
# ---------------------------------------------------------------------------

def apply_filters(items: list, params: ProjectFilterParams, ignore_field: str | None = None) -> list:
    """
    Apply all active frontend filters to *items* using ignore-self cascading.

    ignore_field — the single filter dimension to skip (so the user can see
    what they *could* pick for that filter, not just what they already picked).

    Accepted values: ``"asset_type"`` | ``"area"`` | ``"status"`` |
    ``"created_by"`` | ``"assigned_by"`` | ``"assigned_to"`` |
    ``"activity_type"`` | ``"activity_status"``
    """
    res = items

    # 1. Asset Type (skip deleted assets)
    if params.asset_type and ignore_field != "asset_type":
        res = [
            item for item in res
            if item.asset
            and not item.asset.is_deleted
            and any(
                t.lower() in item.asset.asset_name.lower()
                or item.asset.asset_name.lower() in t.lower()
                for t in params.asset_type
            )
        ]

    # 2. Geo Area
    if ignore_field != "area":
        if params.geo_area_ids:
            ids = [int(v) for v in params.geo_area_ids if str(v).isdigit()]
            if ids:
                res = [item for item in res if item.geo_area_id in ids]
        elif params.geo_area:
            res = [
                item for item in res
                if item.geo_area and (
                    params.geo_area.lower() in item.geo_area.ga_area_name.lower()
                    or str(item.geo_area_id) == params.geo_area
                )
            ]

    # 3. Status
    # ignore_field="status"     → skip both status_ids and status_filter
    # ignore_field="status_ids" → skip only status_ids; still apply status_filter
    #   (used when building project_status options so table-filter doesn't
    #    collapse the option list, but count-filter still narrows it)
    if ignore_field not in ("status", "status_ids"):
        if params.status_ids:
            ids = [int(v) for v in params.status_ids if str(v).isdigit()]
            if ids:
                res = [item for item in res if item.status_id in ids]
        elif params.status_filter:
            res = [
                item for item in res
                if item.status and any(
                    s.lower() in item.status.status_name.lower()
                    or (s.isdigit() and int(s) == item.status_id)
                    for s in params.status_filter
                )
            ]
    elif ignore_field == "status_ids" and params.status_filter:
        # only status_filter: respect the count-filter, skip the table-filter
        res = [
            item for item in res
            if item.status and any(
                s.lower() in item.status.status_name.lower()
                or (s.isdigit() and int(s) == item.status_id)
                for s in params.status_filter
            )
        ]

    # 4. Creator / Assigned By (legacy creator_ids)
    if params.creator_ids and ignore_field not in ("created_by", "assigned_by"):
        ids = [int(v) for v in params.creator_ids if str(v).isdigit()]
        if ids:
            res = [item for item in res if item.created_by in ids]

    # 4b. Unified assigned_by (persona-aware)
    if params.assigned_by and ignore_field != "assigned_by":
        ab_ids = [int(v) for v in params.assigned_by if str(v).isdigit()]
        if ab_ids:
            if params._user_role == "SUPERVISOR":
                res = [item for item in res if item.contractor_id in ab_ids]
            else:
                # Contractor / TPI → assigned_by = BPCL engineer (created_by)
                res = [item for item in res if item.created_by in ab_ids]

    # 5. Supervisor / Assigned To
    if params.supervisor_ids and ignore_field != "assigned_to":
        ids = [int(v) for v in params.supervisor_ids if str(v).isdigit()]
        if ids:
            res = [item for item in res if item.supervisor_id in ids]

    # 6. Contractor (legacy contractor_ids)
    if params.contractor_ids and ignore_field != "assigned_by":
        ids = [int(v) for v in params.contractor_ids if str(v).isdigit()]
        if ids:
            res = [item for item in res if item.contractor_id in ids]

    # 7. Activity Type
    if params.activities and ignore_field != "activity_type":
        act_list = [x.strip().lower() for x in params.activities if x.strip()]
        if act_list:
            res = [
                item for item in res
                if any(
                    act in (item.current_activity or "").lower()
                    or (item.current_activity or "").lower() in act
                    for act in act_list
                )
            ]

    # 8. Activity Status
    if params.activity_status and ignore_field != "activity_status":
        stat_list = [x.strip().lower() for x in params.activity_status if x.strip()]
        if stat_list:
            res = [
                item for item in res
                if any(
                    s in (item.activity_status or "").lower()
                    or (item.activity_status or "").lower() in s
                    for s in stat_list
                )
            ]

    return res


# ---------------------------------------------------------------------------
# Generic in-memory group-by counter
# ---------------------------------------------------------------------------

def get_mem_counts(items: list, group_key_fn: Callable) -> dict[Any, dict]:
    """
    Group *items* by the key returned by ``group_key_fn(item)`` and count them.

    ``group_key_fn`` must return a ``(key, obj)`` tuple.
    Items whose key is ``None`` / falsy are skipped.

    Returns: ``{key: {"obj": obj, "count": int}}``
    """
    counts: dict = {}
    for p in items:
        key, obj = group_key_fn(p)
        if key:
            if key not in counts:
                counts[key] = {"obj": obj, "count": 0}
            counts[key]["count"] += 1
    return counts


# ---------------------------------------------------------------------------
# Dashboard count (3-bucket)
# ---------------------------------------------------------------------------

def compute_dashboard_counts(sql_items_base: list, params: ProjectFilterParams) -> tuple[int, int, int, int]:
    """
    Return ``(pending_count, inprogress_count, completed_count, remaining_count)``
    for the dashboard, computed entirely from ``sql_items_base``.

    Bucket definitions
    ------------------
    * **inprogress** — categorized as "inprogress" by :func:`categorize_status`
    * **completed**  — categorized as "completed" by :func:`categorize_status`
    * **pending**    — status_name contains "Supervisor Assignment Pending"
    * **remaining**  — everything else (e.g. "Yet to assign", "DPR Pending" …)

    Only ``asset_type`` and ``status_filter`` are respected.
    All other filters are ignored so the panel stays stable while drilling.
    """
    SUPERVISOR_PENDING = "supervisor assignment pending"

    full_pending = full_inprogress = full_complete = full_remaining = 0
    filt_pending = filt_inprogress = filt_complete = filt_remaining = 0

    for p in sql_items_base:
        if params.asset_type and not (
            p.asset and not p.asset.is_deleted and any(
                t.lower() in p.asset.asset_name.lower()
                or p.asset.asset_name.lower() in t.lower()
                for t in params.asset_type
            )
        ):
            continue

        status_name_lower = (p.status.status_name if p.status else "").lower()
        cat = categorize_status(p.status_id, p.status.status_name if p.status else "")

        if cat == "completed":
            full_complete += 1
        elif cat == "inprogress":
            full_inprogress += 1
        elif SUPERVISOR_PENDING in status_name_lower:
            full_pending += 1
        else:
            full_remaining += 1      # "Yet to assign", "DPR Pending", etc.

        if params.status_filter:
            matches = p.status and any(
                s.lower() in status_name_lower
                or (s.isdigit() and int(s) == p.status_id)
                for s in params.status_filter
            )
            if matches:
                if cat == "completed":
                    filt_complete += 1
                elif cat == "inprogress":
                    filt_inprogress += 1
                elif SUPERVISOR_PENDING in status_name_lower:
                    filt_pending += 1
                else:
                    filt_remaining += 1

    if params.status_filter:
        return (
            filt_pending    if filt_pending    > 0 else full_pending,
            filt_inprogress if filt_inprogress > 0 else full_inprogress,
            filt_complete   if filt_complete   > 0 else full_complete,
            filt_remaining  if filt_remaining  > 0 else full_remaining,
        )
    return full_pending, full_inprogress, full_complete, full_remaining




# ---------------------------------------------------------------------------
# SQL query builder (formerly query_builder.py)
# ---------------------------------------------------------------------------
def build_project_base_query(
    model,
    params: ProjectFilterParams,
    current_user,
    *,
    ignore_status: bool = False,
    ignore_asset: bool = False,
    ignore_creator: bool = False,
    ignore_area: bool = False,
    ignore_supervisor: bool = False,
    ignore_contractor: bool = False,
    ignore_tpi: bool = False,
):
    """
    Build a SQLAlchemy SELECT for *model* respecting all active filter params + RBAC.

    Pass ``ignore_*=True`` for each dimension to skip (used when fetching the
    "absolute context base" for cascading metadata).
    """
    from app.core.enums import UserRole
    from app.modules.assets.models import Asset
    from app.modules.contractors.models import Contractor
    from app.modules.geoarea.models import GeographicalArea
    from app.modules.status.models import Status
    from app.modules.supervisor.models import Supervisor
    from app.modules.tpi_engineers.models import TpiEngineer
    from app.modules.sites.models import Site, SitePersonnelAssociation

    query = select(model).where(model.is_deleted == 0)

    # Draft visibility: status_id=3 is always private to its creator.
    query = query.where(
        (model.status_id != 3) | (model.created_by == current_user.id)
    )

    # Asset Type
    if params.asset_type and not ignore_asset:
        query = query.join(Asset, model.asset_id == Asset.id).where(
            Asset.is_deleted == 0,
            or_(*[Asset.asset_name.ilike(f"%{t}%") for t in params.asset_type])
        )

    # Geo Area
    if not ignore_area:
        if params.geo_area_ids:
            try:
                geo_ids = [int(v) for v in params.geo_area_ids if str(v).strip().isdigit()]
                if geo_ids:
                    query = query.where(model.geo_area_id.in_(geo_ids))
            except (ValueError, AttributeError):
                logger.warning(f"Invalid geo_area_ids format: {params.geo_area_ids}")
        elif params.geo_area:
            query = query.join(GeographicalArea, model.geo_area_id == GeographicalArea.id).where(
                GeographicalArea.is_deleted == 0
            )
            if params.geo_area.isdigit():
                query = query.where(or_(
                    GeographicalArea.id == int(params.geo_area),
                    GeographicalArea.ga_area_code == str(params.geo_area),
                ))
            else:
                query = query.where(GeographicalArea.ga_area_name.ilike(f"%{params.geo_area}%"))

    # Status
    if not ignore_status:
        if params.status_ids:
            try:
                stat_ids = [int(v) for v in params.status_ids if str(v).strip().isdigit()]
                if stat_ids:
                    query = query.where(model.status_id.in_(stat_ids))
            except (ValueError, AttributeError):
                logger.warning(f"Invalid status_ids format: {params.status_ids}")
        elif params.status_filter:
            query = query.join(Status, model.status_id == Status.id).where(Status.is_deleted == 0)
            numeric_ids  = [int(v) for v in params.status_filter if v.strip().isdigit()]
            name_filters = [v for v in params.status_filter if not v.strip().isdigit()]
            conditions   = []
            if numeric_ids:
                conditions.append(Status.id.in_(numeric_ids))
            for name in name_filters:
                conditions.append(Status.status_name.ilike(f"%{name}%"))
            if conditions:
                query = query.where(or_(*conditions))

    # Creator (legacy creator_ids)
    if params.creator_ids and not ignore_creator:
        try:
            creator_list = [int(v) for v in params.creator_ids if str(v).strip().isdigit()]
            if creator_list:
                query = query.where(model.created_by.in_(creator_list))
        except (ValueError, AttributeError):
            logger.warning(f"Invalid creator_ids format: {params.creator_ids}")

    # Unified assigned_by (persona-aware SQL filter)
    if params.assigned_by and not ignore_creator:
        try:
            ab_list = [int(v) for v in params.assigned_by if str(v).strip().isdigit()]
            if ab_list:
                if params._user_role == "SUPERVISOR":
                    query = query.where(model.contractor_id.in_(ab_list))
                else:
                    query = query.where(model.created_by.in_(ab_list))
        except (ValueError, AttributeError):
            logger.warning(f"Invalid assigned_by format: {params.assigned_by}")

    # Updater
    if params.updater_ids:
        try:
            updater_list = [int(v) for v in params.updater_ids if str(v).strip().isdigit()]
            if updater_list:
                query = query.where(model.updated_by.in_(updater_list))
        except (ValueError, AttributeError):
            logger.warning(f"Invalid updater_ids format: {params.updater_ids}")

    # Supervisor
    if params.supervisor_ids and not ignore_supervisor:
        try:
            supervisor_list = [int(v) for v in params.supervisor_ids if str(v).strip().isdigit()]
            if supervisor_list:
                query = query.where(model.supervisor_id.in_(supervisor_list))
        except (ValueError, AttributeError):
            logger.warning(f"Invalid supervisor_ids format: {params.supervisor_ids}")

    # Contractor
    if params.contractor_ids and not ignore_contractor:
        try:
            contractor_list = [int(v) for v in params.contractor_ids if str(v).strip().isdigit()]
            if contractor_list:
                query = query.where(model.contractor_id.in_(contractor_list))
        except (ValueError, AttributeError):
            logger.warning(f"Invalid contractor_ids format: {params.contractor_ids}")

    # TPI Engineer
    if params.tpi_engineer_ids and not ignore_tpi:
        try:
            tpi_list = [int(v) for v in params.tpi_engineer_ids if str(v).strip().isdigit()]
            if tpi_list:
                query = query.where(model.tpi_engineer_id.in_(tpi_list))
        except (ValueError, AttributeError):
            logger.warning(f"Invalid tpi_engineer_ids format: {params.tpi_engineer_ids}")

    # Search
    if params.search:
        query = query.where(or_(
            model.project_name.ilike(f"%{params.search}%"),
            model.project_id.ilike(f"%{params.search}%"),
            model.area_name.ilike(f"%{params.search}%"),
        ))

    # Date filters (Strict encapsulation bounds)
    if params.start_date:
        query = query.where(model.start_date >= params.start_date)
    if params.end_date:
        query = query.where(model.target_date <= params.end_date)

    # RBAC
    if current_user.role not in [UserRole.ADMIN, UserRole.TM]:
        if current_user.role == UserRole.BPCL_ENGINEER:
            query = query.where(model.created_by == current_user.id)

        elif current_user.role == UserRole.CONTRACTOR:
            query = query.join(Contractor, model.contractor_id == Contractor.id).where(
                Contractor.user_id == current_user.id
            )

        elif current_user.role == UserRole.TPI_ENGINEER:
            # DRS: TPI is assigned directly on the project (project.tpi_engineer_id)
            # Steel: TPI is assigned at site level via SitePersonnelAssociation
            # We must check BOTH to cover all asset types.
            tpi_on_project_subq = (
                select(TpiEngineer.id)
                .where(TpiEngineer.user_id == current_user.id)
            )
            tpi_via_site_subq = (
                select(Site.project_id)
                .join(SitePersonnelAssociation, SitePersonnelAssociation.site_id == Site.id)
                .where(
                    SitePersonnelAssociation.role == UserRole.TPI_ENGINEER,
                    SitePersonnelAssociation.user_id == current_user.id,
                    Site.is_deleted == 0,
                )
            )
            query = query.where(
                or_(
                    model.tpi_engineer_id.in_(tpi_on_project_subq),  # DRS
                    model.id.in_(tpi_via_site_subq),                  # Steel
                )
            )

        elif current_user.role == UserRole.SUPERVISOR:
            # DRS: Supervisor is assigned directly on the project (project.supervisor_id)
            # Steel: Supervisor is assigned at site level via SitePersonnelAssociation
            # We must check BOTH to cover all asset types.
            sup_on_project_subq = (
                select(Supervisor.id)
                .where(Supervisor.user_id == current_user.id)
            )
            sup_via_site_subq = (
                select(Site.project_id)
                .join(SitePersonnelAssociation, SitePersonnelAssociation.site_id == Site.id)
                .where(
                    SitePersonnelAssociation.role == UserRole.SUPERVISOR,
                    SitePersonnelAssociation.user_id == current_user.id,
                    Site.is_deleted == 0,
                )
            )
            query = query.where(
                or_(
                    model.supervisor_id.in_(sup_on_project_subq),  # DRS
                    model.id.in_(sup_via_site_subq),                # Steel
                )
            )

    return query


# ---------------------------------------------------------------------------
# Filter metadata builder (formerly filter_metadata.py)
# ---------------------------------------------------------------------------

def build_project_filters(
    sql_items_base: list,
    all_filtered_items: list,
    params: ProjectFilterParams,
    current_user,
):
    """
    Build the cascading filter options object for the project list response.

    Strategy per filter
    -------------------
    * **Strict cascading** (asset_type, project_status): options from
      ``all_filtered_items`` — counts match ``pagination.total_count``.
    * **Ignore-self cascading** (creator, area, assigned_by, activity_type,
      activity_status, assigned_to): options from
      ``apply_filters(sql_items_base, params, ignore_field=…)`` — user always
      sees what they *could* switch to.

    Returns a :class:`schemas.ProjectFilters` instance scoped to the user's persona.
    """
    # Lazy imports — avoids circular dependency at module load time
    from app.core.enums import UserRole
    from app.modules.common.base_schemas import (
        ActivityStatusFilterCategory, ActivityStatusFilterOption,
        ActivityTypeFilterCategory, ActivityTypeFilterOption,
        AssetTypeFilterCategory, AssetTypeFilterOption,
        GeoAreaFilterCategory, GeoAreaFilterOption,
        StatusFilterCategory, StatusFilterOption,
        UserFilterCategory, UserFilterOption,
        StatusInfo, UserInfo,
    )
    from app.modules.projects import schemas

    is_eo     = current_user.role == UserRole.BPCL_ENGINEER
    is_tm     = current_user.role == UserRole.TM
    is_vendor = current_user.role in [UserRole.CONTRACTOR, UserRole.TPI_ENGINEER, UserRole.SUPERVISOR]

    available_statuses:          list = []
    available_assets:            list = []
    available_creators:          list = []
    available_areas:             list = []
    available_activities:        list = []
    available_activity_statuses: list = []
    available_assigned_to:       list = []

    # EO / TM ─────────────────────────────────────────────────────────────
    if is_eo or is_tm:
        # Compute status options with ignore_field="status_ids":
        #  - status_ids (table filter) is ignored → all statuses stay visible
        #  - status_filter (count filter) is still applied → options narrow when set
        st_c = get_mem_counts(
            apply_filters(sql_items_base, params, ignore_field="status_ids"),
            lambda p: (p.status_id, StatusInfo(id=p.status_id, status_name=p.status.status_name) if p.status else None),
        )
        available_statuses = sorted(
            [StatusFilterOption(**v["obj"].model_dump(), count=v["count"]) for v in st_c.values()],
            key=lambda x: x.id,
        )

        as_c = get_mem_counts(
            apply_filters(sql_items_base, params, ignore_field="asset_type"),
            lambda p: (
                p.asset.asset_name if (p.asset and not p.asset.is_deleted) else None,
                p.asset.asset_name if (p.asset and not p.asset.is_deleted) else None,
            ),
        )
        available_assets = sorted(
            [AssetTypeFilterOption(value=k, count=v["count"]) for k, v in as_c.items()],
            key=lambda x: x.value,
        )

        cr_c = get_mem_counts(
            apply_filters(sql_items_base, params, ignore_field="created_by"),
            lambda p: (p.created_by, UserInfo.model_validate(p.creator) if p.creator else None),
        )
        available_creators = sorted(
            [UserFilterOption(**v["obj"].model_dump(), count=v["count"]) for v in cr_c.values() if v["obj"]],
            key=lambda x: x.full_name or "",
        )

        at_c = get_mem_counts(
            apply_filters(sql_items_base, params, ignore_field="activity_type"),
            lambda p: (p.current_activity, p.current_activity),
        )
        available_activities = sorted(
            [ActivityTypeFilterOption(value=str(k), count=v["count"]) for k, v in at_c.items() if k],
            key=lambda x: x.value,
        )

    # TM / Vendor ─────────────────────────────────────────────────────────
    if is_tm or is_vendor:
        ar_c = get_mem_counts(
            apply_filters(sql_items_base, params, ignore_field="area"),
            lambda p: (p.geo_area_id, p.geo_area.ga_area_name if p.geo_area else None),
        )
        available_areas = sorted(
            [GeoAreaFilterOption(value=str(v["obj"]), count=v["count"]) for v in ar_c.values() if v["obj"]],
            key=lambda x: x.value,
        )

    # Vendor only ─────────────────────────────────────────────────────────
    if is_vendor:
        if current_user.role == UserRole.SUPERVISOR:
            ab_c = get_mem_counts(
                apply_filters(sql_items_base, params, ignore_field="assigned_by"),
                lambda p: (p.contractor_id, UserInfo.model_validate(p.contractor.user) if p.contractor and p.contractor.user else None),
            )
            available_creators = sorted(
                [UserFilterOption(**v["obj"].model_dump(exclude={"id"}), id=k, count=v["count"]) for k, v in ab_c.items() if v["obj"]],
                key=lambda x: x.full_name or "",
            )
        else:
            ab_c = get_mem_counts(
                apply_filters(sql_items_base, params, ignore_field="assigned_by"),
                lambda p: (p.created_by, UserInfo.model_validate(p.creator) if p.creator else None),
            )
            available_creators = sorted(
                [UserFilterOption(**v["obj"].model_dump(), count=v["count"]) for v in ab_c.values() if v["obj"]],
                key=lambda x: x.full_name or "",
            )

        at_c = get_mem_counts(
            apply_filters(sql_items_base, params, ignore_field="activity_type"),
            lambda p: (p.current_activity, p.current_activity),
        )
        available_activities = sorted(
            [ActivityTypeFilterOption(value=str(k), count=v["count"]) for k, v in at_c.items() if k],
            key=lambda x: x.value,
        )

        act_st_c = get_mem_counts(
            apply_filters(sql_items_base, params, ignore_field="activity_status"),
            lambda p: (p.activity_status, p.activity_status),
        )
        available_activity_statuses = sorted(
            [ActivityStatusFilterOption(value=str(k), count=v["count"]) for k, v in act_st_c.items() if k],
            key=lambda x: x.value,
        )

        ato_c: dict = {}
        for p in apply_filters(sql_items_base, params, ignore_field="assigned_to"):
            if p.supervisor and p.supervisor.user:
                s, u = p.supervisor, p.supervisor.user
                key = ("assigned_to", s.id, u.email, u.full_name, u.role.value)
                ato_c[key] = ato_c.get(key, 0) + 1
        available_assigned_to = sorted(
            [UserFilterOption(id=k[1], email=k[2], full_name=k[3], role=k[4], count=cnt) for k, cnt in ato_c.items()],
            key=lambda x: x.full_name or "",
        )

    # Selected values ─────────────────────────────────────────────────────
    selected_status_ids  = [int(v) for v in params.status_ids  if str(v).isdigit()] if params.status_ids  else []
    selected_creator_ids = [int(v) for v in params.creator_ids if str(v).isdigit()] if params.creator_ids else []

    # Persona-scoped assembly ─────────────────────────────────────────────
    filters_kwargs: dict = {}

    if is_eo:
        filters_kwargs["asset_type"]     = AssetTypeFilterCategory(selected=params.asset_type or [], options=available_assets)
        filters_kwargs["project_status"] = StatusFilterCategory(selected=selected_status_ids, options=available_statuses)
        filters_kwargs["created_by"]     = UserFilterCategory(selected=selected_creator_ids, options=available_creators)
        filters_kwargs["activity_type"]  = ActivityTypeFilterCategory(selected=params.activities or [], options=available_activities)

    elif is_tm:
        filters_kwargs["asset_type"]     = AssetTypeFilterCategory(selected=params.asset_type or [], options=available_assets)
        filters_kwargs["project_status"] = StatusFilterCategory(selected=selected_status_ids, options=available_statuses)
        filters_kwargs["created_by"]     = UserFilterCategory(selected=selected_creator_ids, options=available_creators)
        filters_kwargs["area"]           = GeoAreaFilterCategory(selected=[params.geo_area] if params.geo_area else [], options=available_areas)
        filters_kwargs["activity_type"]  = ActivityTypeFilterCategory(selected=params.activities or [], options=available_activities)

    elif is_vendor:
        filters_kwargs["area"] = GeoAreaFilterCategory(selected=[params.geo_area] if params.geo_area else [], options=available_areas)

        # Prefer the unified assigned_by param; fall back to legacy params
        if params.assigned_by:
            selected_assigned_by = [int(v) for v in params.assigned_by if str(v).isdigit()]
        elif current_user.role == UserRole.SUPERVISOR:
            selected_assigned_by = [int(v) for v in params.contractor_ids if str(v).isdigit()] if params.contractor_ids else []
        else:
            selected_assigned_by = selected_creator_ids

        filters_kwargs["assigned_by"]     = UserFilterCategory(selected=selected_assigned_by, options=available_creators)
        filters_kwargs["activity_type"]   = ActivityTypeFilterCategory(selected=params.activities or [], options=available_activities)
        filters_kwargs["activity_status"] = ActivityStatusFilterCategory(selected=params.activity_status or [], options=available_activity_statuses)

        selected_assignee_ids = [int(v) for v in params.supervisor_ids if str(v).isdigit()] if params.supervisor_ids else []
        filters_kwargs["assigned_to"] = UserFilterCategory(selected=selected_assignee_ids, options=available_assigned_to)

    return schemas.ProjectFilters(**filters_kwargs)