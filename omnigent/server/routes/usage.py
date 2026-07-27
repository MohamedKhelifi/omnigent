"""API route for the admin per-user LLM cost report."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Request

from omnigent.errors import ErrorCode, OmnigentError
from omnigent.runtime.policies.builder import load_session_usage
from omnigent.server.auth import RESERVED_USER_LOCAL, AuthProvider
from omnigent.server.routes._auth_helpers import require_user
from omnigent.server.schemas import (
    AdminDailyCost,
    AdminModelUsage,
    AdminUsageReport,
    AdminUserUsage,
)
from omnigent.stores import ConversationStore
from omnigent.stores.permission_store import PermissionStore

# The daily rollup floor for an "all-time" sum: earlier than any real row, so
# a ``>=`` bound on this day totals every recorded day.
_EPOCH_DAY = "0000-00-00"

# Days of daily-trend history returned by the admin report.
_DAILY_TREND_DAYS = 14


def _utc_today() -> str:
    """Return the current UTC day as a zero-padded ``"YYYY-MM-DD"`` string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _day_offset(day_utc: str, *, days: int) -> str:
    """Return ``day_utc`` minus ``days``, as ``"YYYY-MM-DD"``."""
    day = datetime.strptime(day_utc, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return (day - timedelta(days=days)).strftime("%Y-%m-%d")


def _session_models(usage: dict[str, Any]) -> dict[str, float]:
    """
    Project a session's ``by_model`` map into a ``{model_id: cost_usd}`` dict.

    Models with no recorded cost are omitted; keys are the raw harness model
    ids, shown faithfully.
    """
    by_model = usage.get("by_model")
    if not isinstance(by_model, dict):
        return {}
    models: dict[str, float] = {}
    for model_id, model_usage in by_model.items():
        if not isinstance(model_usage, dict):
            continue
        cost = model_usage.get("total_cost_usd")
        if isinstance(cost, (int, float)) and cost > 0:
            models[str(model_id)] = float(cost)
    return models


def _collect_model_usage(
    conversation_store: ConversationStore,
) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    """
    Aggregate per-model spend per owner across every top-level session.

    Walks the full session list (archived included, so past spend keeps
    counting), resolves each root session's owner, and merges its
    ``by_model`` breakdown. Sessions with no owner grant (recorded before
    auth was enabled) attribute to the reserved local owner.

    :param conversation_store: Store for the session walk and usage reads.
    :returns: ``(per_user, server_wide)`` — ``{user: {model: usd}}`` and the
        all-users ``{model: usd}`` merge.
    """
    per_user: dict[str, dict[str, float]] = {}
    server_wide: dict[str, float] = {}
    after: str | None = None
    while True:
        page = conversation_store.list_conversations(
            limit=200,
            after=after,
            include_archived=True,
            order="desc",
            sort_by="updated_at",
        )
        for conv in page.data:
            if conv.parent_conversation_id is not None:
                continue  # sub-agents roll up into their root's usage
            usage = load_session_usage(conv.id, conversation_store)
            models = _session_models(usage)
            if not models:
                continue
            owner = conversation_store.get_session_owner(conv.id) or RESERVED_USER_LOCAL
            user_models = per_user.setdefault(owner, {})
            for model_id, cost in models.items():
                user_models[model_id] = user_models.get(model_id, 0.0) + cost
                server_wide[model_id] = server_wide.get(model_id, 0.0) + cost
        if not page.has_more:
            break
        after = page.last_id
    return per_user, server_wide


def _build_admin_usage_report(conversation_store: ConversationStore) -> AdminUsageReport:
    """
    Build the server-wide per-user cost summary.

    Window totals (today / 7d / 30d / all-time) come from the daily rollup
    per user, summed server-wide for the report header; the daily-trend
    series comes from the same rollup. The per-model breakdowns come from
    each session's ``by_model`` usage, so they reflect the sessions
    currently on the server while the window totals stay exhaustive.

    :param conversation_store: Store to read the rollup and sessions from.
    :returns: The populated :class:`AdminUsageReport`, highest all-time
        spend first.
    """
    today = _utc_today()
    totals = conversation_store.sum_daily_cost_by_user(_EPOCH_DAY)
    today_by_user = conversation_store.sum_daily_cost_by_user(today)
    last_7d = conversation_store.sum_daily_cost_by_user(_day_offset(today, days=6))
    last_30d = conversation_store.sum_daily_cost_by_user(_day_offset(today, days=29))

    daily_totals: dict[str, float] = {}
    for day, _user, cost in conversation_store.list_daily_cost(
        _day_offset(today, days=_DAILY_TREND_DAYS - 1)
    ):
        daily_totals[day] = daily_totals.get(day, 0.0) + cost
    daily = [
        AdminDailyCost(day_utc=day, cost_usd=cost) for day, cost in sorted(daily_totals.items())
    ]

    models_by_user, models_server = _collect_model_usage(conversation_store)
    models = [
        AdminModelUsage(model=model_id, cost_usd=cost)
        for model_id, cost in sorted(models_server.items(), key=lambda kv: kv[1], reverse=True)
    ]

    users = [
        AdminUserUsage(
            user_id=user_id,
            cost_today=today_by_user.get(user_id, 0.0),
            cost_last_7d=last_7d.get(user_id, 0.0),
            cost_last_30d=last_30d.get(user_id, 0.0),
            total_cost_usd=total,
            models=dict(
                sorted(
                    models_by_user.get(user_id, {}).items(),
                    key=lambda kv: kv[1],
                    reverse=True,
                )
            ),
        )
        for user_id, total in sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    ]

    return AdminUsageReport(
        cost_today=sum(today_by_user.values()),
        cost_last_7d=sum(last_7d.values()),
        cost_last_30d=sum(last_30d.values()),
        total_cost_usd=sum(totals.values()),
        daily=daily,
        models=models,
        users=users,
    )


def create_usage_router(
    conversation_store: ConversationStore,
    *,
    auth_provider: AuthProvider | None = None,
    permission_store: PermissionStore | None = None,
) -> APIRouter:
    """
    Create the usage-report router.

    The report is user-scoped, not session-scoped, so it lives in its own
    router rather than under the sessions router.

    :param conversation_store: Store for the daily rollup and session reads.
    :param auth_provider: Auth provider for user identity. ``None`` disables
        auth (single-user / local mode).
    :param permission_store: Store for the admin flag. ``None`` (single-user
        mode) disables the admin report - there is no roster to sum.
    :returns: The configured router (mounted under ``/v1``).
    """
    router = APIRouter()

    @router.get("/usage/admin", response_model=AdminUsageReport)
    async def get_admin_usage(request: Request) -> AdminUsageReport:
        """
        Aggregate every user's LLM spend for the admin roster view.

        Admin-gated on the server (client-side admin chrome is UX only):
        the caller must carry the shared ``users.is_admin`` flag. In
        single-user mode there is no permission store and no roster, so
        the route 403s rather than guessing a scope.
        """
        user_id = require_user(request, auth_provider)
        if user_id is None or permission_store is None:
            raise OmnigentError(
                "Admin privileges required to read server-wide usage",
                code=ErrorCode.FORBIDDEN,
            )
        is_admin = await asyncio.to_thread(permission_store.is_admin, user_id)
        if not is_admin:
            raise OmnigentError(
                "Admin privileges required to read server-wide usage",
                code=ErrorCode.FORBIDDEN,
            )
        return await asyncio.to_thread(_build_admin_usage_report, conversation_store)

    return router
