"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { AlertList } from "@/components/alerts";
import { Loaded, Page } from "@/components/ui";
import { type Alert, type Rule, type Service, useApi } from "@/lib/api";
import { SEVERITY } from "@/lib/format";

const SIZE = 50;
const STATES = [["open", "Open"], ["new", "Not looked at"], ["closed", "Closed"]] as const;

export default function Alerts() {
  const params = useSearchParams();
  const state = params.get("state") ?? "open";
  const severity = params.get("severity") ?? "";
  const offset = Math.max(0, Number(params.get("from")) || 0);
  const link = (change: Record<string, string>) => {
    const next = new URLSearchParams({ state, severity, ...change });
    for (const [k, v] of [...next]) if (!v) next.delete(k);
    return `/alerts/?${next}`;
  };
  const query = new URLSearchParams({ state, limit: String(SIZE), offset: String(offset), ...(severity && { severity }) });
  const alerts = useApi<Alert[]>(`/alerts?${query}`, 5000);
  const rules = useApi<Rule[]>("/rules");
  const services = useApi<Service[]>("/system/services", 10000);
  const worker = services.data?.find((s) => s.name === "vision-worker");
  const watching = rules.data?.some((r) => r.enabled && r.kind !== "camera_down");
  return (
    <Page title="Alerts" actions={<Link className="button" href="/alerts/rules/">Alert rules</Link>}>
      <p>Software raised these because a rule applied. Look before you act: it can be wrong.</p>
      {rules.data?.length === 0 && <p className="problem">There are no alert rules, so nothing will appear here. <Link href="/alerts/rules/">Go to alert rules</Link></p>}
      {watching && services.data && !worker?.alive && <p role="alert" className="problem">Rules about people and vehicles are not being checked: the program that looks for them is not running on the server.</p>}
      <div className="filters">
        <nav aria-label="Show">
          {STATES.map(([s, label]) => <Link key={s} href={link({ state: s })} aria-current={state === s || undefined}>{label}</Link>)}
        </nav>
        <nav aria-label="How serious">
          <Link href={link({ severity: "" })} aria-current={!severity || undefined}>All</Link>
          {(["high", "medium", "low"] as const).map((s) => <Link key={s} href={link({ severity: s })} aria-current={severity === s || undefined}>{SEVERITY[s].label}</Link>)}
        </nav>
      </div>
      <Loaded from={alerts}>
        {(list) => (
          <>
            {list.length ? <AlertList alerts={list} /> : <p>{state === "closed" ? "No closed alerts." : "Nothing needs attention."}</p>}
            {(offset > 0 || list.length === SIZE) && (
              <nav className="pager" aria-label="Pages">
                {offset > 0 && <Link href={link({ from: String(Math.max(0, offset - SIZE)) })}>Newer</Link>}
                {list.length === SIZE && <Link href={link({ from: String(offset + SIZE) })}>Older</Link>}
              </nav>
            )}
          </>
        )}
      </Loaded>
    </Page>
  );
}
