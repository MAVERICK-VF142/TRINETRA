"use client";

import Link from "next/link";
import type { Alert, Severity } from "@/lib/api";
import { ago, alertState, count, SEVERITY, when } from "@/lib/format";

export function Level({ severity }: { severity: Severity }) {
  const { label, tone } = SEVERITY[severity];
  return <span className={`state ${tone}`}>{label}</span>;
}

export function Still({ alert, alt = "" }: { alert: Alert; alt?: string }) {
  // eslint-disable-next-line @next/next/no-img-element
  return <span className="still">{alert.has_picture && <img src={`/api/v1/alerts/${alert.id}/picture`} alt={alt} loading="lazy" />}</span>;
}

export function AlertList({ alerts }: { alerts: Alert[] }) {
  return (
    <ul className="alerts">
      {alerts.map((a) => (
        <li key={a.id}>
          <Still alert={a} />
          <div>
            <Link href={`/alerts/view/?id=${a.id}`}>{a.rule_name}</Link>
            <p>{a.camera_name}</p>
            <p className="quiet">{when(a.last_at)}, {ago(a.last_at)} ago{a.times > 1 && `. Happened ${count(a.times, "time")}`}</p>
          </div>
          <div>
            <Level severity={a.severity} />
            <p className="quiet">{alertState(a)}</p>
          </div>
        </li>
      ))}
    </ul>
  );
}
