"""Read-only routes for installed harness catalog metadata."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx
from fastapi import APIRouter, Request

from omnigent.harness_plugins import harness_catalog
from omnigent.server.auth import AuthProvider
from omnigent.server.routes._auth_helpers import require_user

logger = logging.getLogger(__name__)

# TTL for the pre-create codex model catalog below. The upstream catalogs
# (OpenRouter, OpenAI) change rarely; five minutes keeps the picker fresh
# without hammering the provider on every landing-composer open.
_CODEX_MODELS_TTL_S = 300.0
_HTTP_TIMEOUT_S = 10.0

# Single-slot cache: (monotonic expiry, payload). The catalog is
# deployment-global (it derives from the server's provider config, not
# from a user), so one slot suffices.
_codex_models_cache: tuple[float, dict[str, Any]] | None = None


def _server_providers_config() -> dict[str, object] | None:
    """Locate the ``providers:`` block visible to the server process.

    Three homes, in precedence order:

    1. Top-level ``providers:`` in the server config file
       (``OMNIGENT_CONFIG`` / ``<data_dir>/config.yaml``).
    2. ``sandbox.host_config.providers`` in the same file — the K8s
       deployment shape, where the block is authored for the sandbox
       pods' ``~/.omnigent/config.yaml`` but is equally readable here.
    3. The onboarding config (``~/.omnigent/config.yaml``) — the laptop
       path when the server runs without a dedicated config file.

    :returns: A ``{"providers": {...}}`` mapping suitable for
        :func:`omnigent.onboarding.provider_config.load_providers`, or
        ``None`` when no block is configured anywhere.
    """
    from omnigent.onboarding.provider_config import load_config
    from omnigent.server.server_config import load_server_config

    server_config = load_server_config()
    block = server_config.get("providers")
    if isinstance(block, dict) and block:
        return {"providers": block}
    sandbox = server_config.get("sandbox")
    host_config = sandbox.get("host_config") if isinstance(sandbox, dict) else None
    block = host_config.get("providers") if isinstance(host_config, dict) else None
    if isinstance(block, dict) and block:
        return {"providers": block}
    onboarding = load_config()
    block = onboarding.get("providers")
    if isinstance(block, dict) and block:
        return {"providers": block}
    return None


def _models_listing_url(base_url: str) -> str:
    """Derive the OpenAI-compatible model-listing URL from a base URL.

    Mirrors ``omnigent.model_catalog._models_url`` (kept local — that
    helper is module-private and this route must not couple to it).

    :param base_url: Endpoint base URL, e.g.
        ``"https://openrouter.ai/api/v1"``.
    :returns: ``<base>/models`` when the base already ends in ``/v1``,
        else ``<base>/v1/models``.
    """
    trimmed = base_url.rstrip("/")
    if trimmed.endswith("/v1"):
        return f"{trimmed}/models"
    return f"{trimmed}/v1/models"


def _resolve_codex_family() -> tuple[str, str | None, str | None] | None:
    """Resolve the openai-family endpoint the codex launch would use.

    Follows the same provider precedence as the spawn path (explicit
    per-family default, else first provider serving the family), but is
    deliberately fail-soft on the credential: the server pod often lacks
    the family's ``api_key_ref`` env var (in the K8s deployment the key
    lives in the sandbox pods' secret, not the server's). Listing then
    proceeds unauthenticated — OpenRouter's ``/models`` is public — and
    only the fetch itself decides whether that suffices.

    :returns: ``(base_url, api_key_or_none, default_model_or_none)``, or
        ``None`` when no provider serves the openai family.
    """
    from omnigent.errors import OmnigentError
    from omnigent.onboarding.provider_config import (
        OPENAI_FAMILY,
        first_available_provider,
        get_default_provider,
    )

    config = _server_providers_config()
    if config is None:
        return None
    try:
        entry = get_default_provider(config, OPENAI_FAMILY) or first_available_provider(
            config, OPENAI_FAMILY
        )
    except OmnigentError as exc:
        logger.warning("codex model catalog: provider config unusable: %s", exc)
        return None
    if entry is None:
        return None
    try:
        # Resolves ``api_key_ref`` — raises when the env var is absent.
        family = entry.family(OPENAI_FAMILY)
    except OmnigentError:
        family = entry.families.get(OPENAI_FAMILY)
    if family is None or not family.base_url:
        return None
    return (family.base_url, family.api_key, family.default_model)


async def _fetch_codex_models() -> dict[str, Any]:
    """Fetch the openai-family model catalog for the pre-create picker.

    :returns: ``{"models": [{"id", "display_name"}, ...],
        "default_model": str | None}``. ``models`` is empty when no
        provider is configured or the listing endpoint is unreachable —
        the web picker then simply hides its Model section.
    """
    resolved = _resolve_codex_family()
    if resolved is None:
        return {"models": [], "default_model": None}
    base_url, api_key, default_model = resolved
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            resp = await client.get(_models_listing_url(base_url), headers=headers)
            resp.raise_for_status()
            payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("codex model catalog fetch from %s failed: %s", base_url, exc)
        return {"models": [], "default_model": default_model}
    models: list[dict[str, Any]] = []
    data = payload.get("data") if isinstance(payload, dict) else None
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id:
            continue
        name = item.get("name")
        models.append(
            {
                "id": model_id,
                "display_name": name if isinstance(name, str) and name else None,
            }
        )
    return {"models": models, "default_model": default_model}


def create_harnesses_router(*, auth_provider: AuthProvider | None = None) -> APIRouter:
    """Build the router for ``GET /harnesses`` and its sub-resources."""
    router = APIRouter()

    @router.get("/harnesses")
    async def list_harnesses(request: Request) -> dict[str, list[dict[str, Any]]]:
        require_user(request, auth_provider)
        return {"data": harness_catalog()}

    @router.get("/harnesses/codex/models")
    async def list_codex_models(request: Request) -> dict[str, Any]:
        """Openai-family model catalog for the NEW-SESSION codex picker.

        The in-session picker is fed by the live Codex app-server's
        ``model/list`` — which cannot exist before the session (and its
        sandbox pod) does. This route lets the landing composer offer the
        same choice up front by asking the configured provider endpoint
        (e.g. OpenRouter) directly; the pick rides along on the create as
        ``model_override``, which the codex launch already honors
        (``pinned = model or family.default_model``).
        """
        global _codex_models_cache
        require_user(request, auth_provider)
        now = time.monotonic()
        if _codex_models_cache is not None and now < _codex_models_cache[0]:
            return _codex_models_cache[1]
        payload = await _fetch_codex_models()
        # An empty catalog is NOT cached for the full TTL: it usually means
        # the provider endpoint hiccuped, and pinning the failure for five
        # minutes would blank the picker long after the endpoint recovered.
        ttl = _CODEX_MODELS_TTL_S if payload["models"] else 15.0
        _codex_models_cache = (now + ttl, payload)
        return payload

    return router
