/**
 * Client for the usage-report endpoints (`/v1/usage*`).
 *
 * Split from `accountsApi` because usage is auth-mode agnostic: the admin
 * roster report works under header, accounts, and OIDC/SSO alike, while
 * `/auth/*` only exists in accounts mode.
 */

import { authenticatedFetch } from "./identity";

/** One user's cost summary from `GET /v1/usage/admin`. */
export interface AdminUserUsage {
  user_id: string;
  cost_today: number;
  cost_last_7d: number;
  cost_last_30d: number;
  total_cost_usd: number;
  /** Per-model spend for this user's sessions, highest first. */
  models: Record<string, number>;
}

/** One UTC day of server-wide spend. */
export interface AdminDailyCost {
  day_utc: string;
  cost_usd: number;
}

/** One model's server-wide spend. */
export interface AdminModelUsage {
  model: string;
  cost_usd: number;
}

/** The full admin usage report from `GET /v1/usage/admin`. */
export interface AdminUsageReport {
  cost_today: number;
  cost_last_7d: number;
  cost_last_30d: number;
  total_cost_usd: number;
  daily: AdminDailyCost[];
  models: AdminModelUsage[];
  users: AdminUserUsage[];
}

/**
 * GET /v1/usage/admin — server-wide cost report (admin only).
 *
 * Returns null on any failure (not admin, older server without the
 * endpoint, network error) so callers can degrade to not showing cost
 * data rather than breaking the page.
 */
export async function fetchAdminUsage(): Promise<AdminUsageReport | null> {
  let res: Response;
  try {
    res = await authenticatedFetch("/v1/usage/admin", { cache: "no-store" });
  } catch {
    return null;
  }
  if (!res.ok) return null;
  return (await res.json()) as AdminUsageReport;
}
