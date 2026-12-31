"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Loaded, Page } from "@/components/ui";
import { type AuditEntry, useApi } from "@/lib/api";
import { when } from "@/lib/format";

const ACTIONS: Record<string, string> = {
  "auth.login": "Signed in",
  "auth.login_failed": "Failed to sign in",
  "auth.logout": "Signed out",
  "auth.password_changed": "Changed their password",
  "auth.mfa_enabled": "Turned on two-step sign-in",
  "user.created": "Added a person",
  "user.updated": "Changed a person",
  "organization.created": "Added an organisation",
  "site.created": "Added a site",
  "site.updated": "Changed a site",
  "site.networks_authorized": "Changed approved networks",
  "location.created": "Added a place",
  "location.deleted": "Removed a place",
  "camera.created": "Added a camera",
  "camera.updated": "Changed a camera",
  "camera.retired": "Retired a camera",
  "camera.discovery": "Searched for cameras",
  "camera.viewed": "Watched a camera",
  "person.viewed": "Followed someone",
  "person.searched": "Searched for similar people",
  "person.merged": "Joined two people",
  "person.split": "Separated a sighting",
  "person.erased": "Erased someone",
  "plate.searched": "Searched a number plate",
  "plate.viewed": "Followed a number plate",
  "plate.erased": "Erased a number plate",
  "footage.viewed": "Watched a recording",
  "footage.exported": "Saved footage as a file",
  "footage.downloaded": "Downloaded footage",
  "footage.export_deleted": "Deleted a saved file",
  "site.footage_keep_changed": "Changed how long footage is kept",
  "gateway.added": "Set up a gateway",
  "gateway.key_replaced": "Made a new gateway key",
  "gateway.removed": "Removed a gateway",
  "alert.viewed": "Opened an alert",
  "alert.handled": "Took on an alert",
  "alert.closed": "Closed an alert",
  "rule.created": "Added an alert rule",
  "rule.updated": "Changed an alert rule",
  "rule.deleted": "Deleted an alert rule",
  "incident.opened": "Opened an incident",
  "incident.note": "Wrote in an incident",
  "incident.alert": "Added an alert to an incident",
  "incident.closed": "Closed an incident",
  "incident.reopened": "Opened an incident again",
  "plan.created": "Added a map",
  "plan.deleted": "Deleted a map",
  "camera.placed": "Placed a camera on a map",
  "site.alert_keep_changed": "Changed how long alerts are kept",
  "site.reidentification_changed": "Changed God's Eye",
  "site.plates_changed": "Changed reading number plates",
};
const SIZE = 100;

function detail(details: Record<string, unknown>) {
  return Object.entries(details)
    .filter(([, v]) => v !== null && v !== "")
    .map(([k, v]) => `${k.replaceAll("_", " ")}: ${typeof v === "object" ? JSON.stringify(v) : v}`)
    .join(", ");
}

export default function Activity() {
  const params = useSearchParams();
  const action = params.get("action");
  const before = params.get("before");
  const query = new URLSearchParams({ limit: String(SIZE), ...(action && { action }), ...(before && { before_id: before }) });
  const entries = useApi<AuditEntry[]>(`/audit?${query}`);
  const link = (q: Record<string, string>) => `/activity/?${new URLSearchParams(q)}`;
  return (
    <Page title="Activity log">
      <div className="filters">
        <nav aria-label="Show">
          <Link href="/activity/" aria-current={!action || undefined}>Everything</Link>
          {["camera.viewed", "footage.viewed", "footage.exported", "person.viewed", "auth.login_failed", "site.networks_authorized"].map((a) => (
            <Link key={a} href={link({ action: a })} aria-current={action === a || undefined}>{ACTIONS[a]}</Link>
          ))}
        </nav>
      </div>
      <Loaded from={entries}>
        {(list) => list.length === 0 ? <p>Nothing recorded.</p> : (
          <>
            <table>
              <thead><tr><th>When</th><th>Who</th><th>What</th><th>Details</th><th>From</th></tr></thead>
              <tbody>
                {list.map((e) => (
                  <tr key={e.id}>
                    <td>{when(e.at)}</td><td>{e.actor_email ?? "Not signed in"}</td><td>{ACTIONS[e.action] ?? e.action}</td>
                    <td className="wrap">{detail(e.details)}</td><td>{e.ip}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {list.length === SIZE && <p><Link className="button" href={link({ ...(action && { action }), before: String(list.at(-1)!.id) })}>Older entries</Link></p>}
          </>
        )}
      </Loaded>
    </Page>
  );
}
