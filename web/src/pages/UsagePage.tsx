/**
 * Admin usage dashboard (`/settings/usage`), a Settings sub-category.
 *
 * Server-wide LLM spend for admins: summary windows (today / 7d / 30d /
 * all-time), a daily trend, the per-user roster with expandable per-model
 * breakdowns, and the server-wide model ranking. Sourced from
 * `GET /v1/usage/admin`. Window totals come from the exhaustive daily
 * rollup; model breakdowns reflect the sessions currently on the server
 * (deleted sessions drop out of the model view, never out of the windows).
 *
 * Gated on the client by an early "not an admin" check for UX only; the
 * server enforces the admin flag on the route regardless.
 */

import { useEffect, useState } from "react";
import { ChevronDownIcon, ChevronRightIcon } from "lucide-react";
import { PageScroll } from "@/components/PageScroll";
import { type AdminUsageReport, fetchAdminUsage } from "@/lib/usageApi";
import { getCurrentIsAdmin, resolveIdentity } from "@/lib/identity";

function usd(value: number): string {
  return `$${value.toFixed(2)}`;
}

function pct(value: number, total: number): number {
  return total > 0 ? (value / total) * 100 : 0;
}

/** Horizontal share bar; width is the value's share of `total`. */
function ShareBar({ value, total }: { value: number; total: number }) {
  return (
    <div className="h-1.5 w-24 overflow-hidden rounded bg-muted">
      <div
        className="h-full rounded bg-primary/70"
        style={{ width: `${Math.min(100, pct(value, total)).toFixed(1)}%` }}
      />
    </div>
  );
}

export function UsagePage() {
  const [meIsAdmin, setMeIsAdmin] = useState<boolean | null>(null);
  const [report, setReport] = useState<AdminUsageReport | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  useEffect(() => {
    void (async () => {
      const userId = await resolveIdentity();
      if (userId === null) return; // resolveIdentity redirects to login
      const isAdmin = getCurrentIsAdmin();
      setMeIsAdmin(isAdmin);
      if (!isAdmin) return;
      const data = await fetchAdminUsage();
      if (data === null) {
        setLoadError(
          "Could not load the usage report. You may not have admin permission, or the server is unreachable.",
        );
        return;
      }
      setReport(data);
    })();
  }, []);

  const toggle = (id: string) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  if (meIsAdmin === null) {
    return (
      <PageScroll contentClassName="px-8" extraBottom="2.5rem">
        <h1 className="mb-2 text-2xl font-semibold">Usage</h1>
        <p className="text-sm text-muted-foreground">Loading…</p>
      </PageScroll>
    );
  }

  if (!meIsAdmin) {
    return (
      <PageScroll contentClassName="px-8" extraBottom="2.5rem">
        <h1 className="mb-2 text-2xl font-semibold">Usage</h1>
        <p className="text-sm text-muted-foreground">
          Admin permission is required to view server-wide usage.
        </p>
      </PageScroll>
    );
  }

  const maxDaily = report ? Math.max(...report.daily.map((d) => d.cost_usd), 0) : 0;
  const modelsTotal = report ? report.models.reduce((sum, m) => sum + m.cost_usd, 0) : 0;

  return (
    <PageScroll contentClassName="px-8" extraBottom="2.5rem">
      <h1 className="mb-2 text-2xl font-semibold">Usage</h1>
      <p className="mb-6 text-sm text-muted-foreground">
        LLM spend across every user on this server. Window totals come from the daily cost
        rollup; per-model numbers reflect the sessions currently on the server.
      </p>

      {loadError !== null && <p className="mb-4 text-sm text-destructive">{loadError}</p>}

      {report !== null && (
        <>
          {/* Summary windows */}
          <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-4">
            {(
              [
                ["Today", report.cost_today],
                ["Last 7 days", report.cost_last_7d],
                ["Last 30 days", report.cost_last_30d],
                ["All time", report.total_cost_usd],
              ] as const
            ).map(([label, value]) => (
              <div key={label} className="rounded-md border border-border px-4 py-3">
                <div className="text-xs uppercase text-muted-foreground">{label}</div>
                <div className="mt-1 text-xl font-semibold">{usd(value)}</div>
              </div>
            ))}
          </div>

          {/* Daily trend */}
          {report.daily.length > 0 && (
            <div className="mb-6 rounded-md border border-border p-4">
              <div className="mb-3 text-xs font-medium uppercase text-muted-foreground">
                Daily spend (last {report.daily.length} days)
              </div>
              <div className="flex h-24 items-end gap-1">
                {report.daily.map((d) => (
                  <div
                    key={d.day_utc}
                    title={`${d.day_utc}: ${usd(d.cost_usd)}`}
                    className="min-w-2 flex-1 rounded-t bg-primary/60"
                    style={{
                      height: `${maxDaily > 0 ? Math.max(2, (d.cost_usd / maxDaily) * 100) : 2}%`,
                    }}
                  />
                ))}
              </div>
            </div>
          )}

          {/* Per user, expandable per-model breakdown */}
          <div className="mb-6 overflow-hidden rounded-md border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/40 text-left text-xs uppercase text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 font-medium">User</th>
                  <th className="px-3 py-2 font-medium">Share</th>
                  <th className="px-3 py-2 text-right font-medium">Today</th>
                  <th className="px-3 py-2 text-right font-medium">7d</th>
                  <th className="px-3 py-2 text-right font-medium">30d</th>
                  <th className="px-3 py-2 text-right font-medium">All time</th>
                </tr>
              </thead>
              <tbody>
                {report.users.map((u) => {
                  const isOpen = expanded.has(u.user_id);
                  const models = Object.entries(u.models);
                  const userModelsTotal = models.reduce((sum, [, cost]) => sum + cost, 0);
                  return (
                    <>
                      <tr
                        key={u.user_id}
                        className="cursor-pointer border-t border-border hover:bg-muted/20"
                        onClick={() => toggle(u.user_id)}
                      >
                        <td className="px-3 py-2 align-middle">
                          <span className="mr-1 inline-block align-middle text-muted-foreground">
                            {isOpen ? (
                              <ChevronDownIcon className="size-3.5" />
                            ) : (
                              <ChevronRightIcon className="size-3.5" />
                            )}
                          </span>
                          <span className="font-medium">{u.user_id}</span>
                        </td>
                        <td className="px-3 py-2 align-middle">
                          <div className="flex items-center gap-2">
                            <ShareBar value={u.total_cost_usd} total={report.total_cost_usd} />
                            <span className="text-xs text-muted-foreground">
                              {pct(u.total_cost_usd, report.total_cost_usd).toFixed(0)}%
                            </span>
                          </div>
                        </td>
                        <td className="px-3 py-2 text-right align-middle text-muted-foreground">
                          {usd(u.cost_today)}
                        </td>
                        <td className="px-3 py-2 text-right align-middle text-muted-foreground">
                          {usd(u.cost_last_7d)}
                        </td>
                        <td className="px-3 py-2 text-right align-middle text-muted-foreground">
                          {usd(u.cost_last_30d)}
                        </td>
                        <td className="px-3 py-2 text-right align-middle">
                          {usd(u.total_cost_usd)}
                        </td>
                      </tr>
                      {isOpen && (
                        <tr key={`${u.user_id}-models`} className="border-t border-border/50">
                          <td colSpan={6} className="bg-muted/10 px-3 py-2">
                            {models.length === 0 ? (
                              <span className="pl-6 text-xs text-muted-foreground">
                                No per-model data (sessions may have been deleted).
                              </span>
                            ) : (
                              <div className="flex flex-col gap-1 pl-6">
                                {models.map(([model, cost]) => (
                                  <div key={model} className="flex items-center gap-2 text-xs">
                                    <span className="w-56 truncate font-mono">{model}</span>
                                    <ShareBar value={cost} total={userModelsTotal} />
                                    <span className="text-muted-foreground">
                                      {usd(cost)} · {pct(cost, userModelsTotal).toFixed(0)}%
                                    </span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Server-wide model ranking */}
          <div className="overflow-hidden rounded-md border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/40 text-left text-xs uppercase text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 font-medium">Model</th>
                  <th className="px-3 py-2 font-medium">Share</th>
                  <th className="px-3 py-2 text-right font-medium">Cost</th>
                </tr>
              </thead>
              <tbody>
                {report.models.length === 0 && (
                  <tr className="border-t border-border">
                    <td colSpan={3} className="px-3 py-2 text-xs text-muted-foreground">
                      No per-model data yet.
                    </td>
                  </tr>
                )}
                {report.models.map((m) => (
                  <tr key={m.model} className="border-t border-border">
                    <td className="px-3 py-2 font-mono text-xs">{m.model}</td>
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-2">
                        <ShareBar value={m.cost_usd} total={modelsTotal} />
                        <span className="text-xs text-muted-foreground">
                          {pct(m.cost_usd, modelsTotal).toFixed(0)}%
                        </span>
                      </div>
                    </td>
                    <td className="px-3 py-2 text-right">{usd(m.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </PageScroll>
  );
}
