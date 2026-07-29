import { useQuery } from "@tanstack/react-query";
import { authenticatedFetch } from "@/lib/identity";

/**
 * Pre-create codex model catalog for the new-session landing picker.
 *
 * The in-session codex picker is fed by the live Codex app-server's
 * ``model/list`` (pushed into the session snapshot), which cannot exist
 * before the session does. This hook instead asks the server's
 * ``/v1/harnesses/codex/models`` route, which lists the configured
 * openai-family provider endpoint (e.g. OpenRouter) directly — so the
 * landing composer can offer the same choice up front and send it on the
 * create as ``model_override``.
 */

export interface CodexCatalogModel {
  id: string;
  /** Human label from the provider (e.g. "OpenAI: GPT-5.1-Codex"), or null. */
  displayName: string | null;
}

export interface CodexCatalog {
  models: CodexCatalogModel[];
  /** The family's configured default model id, or null. */
  defaultModel: string | null;
}

const EMPTY_CATALOG: CodexCatalog = { models: [], defaultModel: null };

interface CodexCatalogWire {
  models?: { id?: string; display_name?: string | null }[];
  default_model?: string | null;
}

async function fetchCodexCatalog(): Promise<CodexCatalog> {
  const res = await authenticatedFetch("/v1/harnesses/codex/models");
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  const body = (await res.json()) as CodexCatalogWire;
  const models: CodexCatalogModel[] = [];
  for (const row of body.models ?? []) {
    if (typeof row.id === "string" && row.id) {
      models.push({
        id: row.id,
        displayName: typeof row.display_name === "string" ? row.display_name : null,
      });
    }
  }
  return { models, defaultModel: typeof body.default_model === "string" ? body.default_model : null };
}

/**
 * The codex pre-create model catalog, or an empty catalog while loading /
 * on error / when `enabled` is false. An empty catalog makes the caller
 * hide its Model section, so failure degrades to the pre-picker behavior
 * (the launch falls back to the family's configured default model).
 */
export function useCodexCatalog(enabled: boolean): CodexCatalog {
  const { data } = useQuery({
    queryKey: ["codex-catalog-models"],
    queryFn: fetchCodexCatalog,
    enabled,
    staleTime: 300_000,
    retry: 1,
  });
  return data ?? EMPTY_CATALOG;
}
