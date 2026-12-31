"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Level } from "@/components/alerts";
import { useMe } from "@/components/shell";
import { Loaded, Page } from "@/components/ui";
import { type Camera, type Rule, type Site, useApi } from "@/lib/api";
import { count, explain } from "@/lib/format";

/** Why a rule that is on can still never raise an alert. */
function obstacle(rule: Rule, camera?: Camera, site?: Site) {
  if (!camera || !rule.enabled) return null;
  if (!camera.enabled) return "The camera is turned off.";
  if (rule.people && !camera.detect_people) return "This camera is not looking for people.";
  if (rule.vehicles && !camera.detect_vehicles) return "This camera is not looking for vehicles.";
  if (rule.kind === "plate" && site && !site.plates_enabled) return "Number plates are not being read at this site.";
  return null;
}

export default function Rules() {
  const id = useSearchParams().get("camera");
  const { can } = useMe();
  const manage = can("rule:manage");
  const rules = useApi<Rule[]>(`/rules${id ? `?camera_id=${id}` : ""}`);
  const cameras = useApi<Camera[]>("/cameras?limit=1000");
  const sites = useApi<Site[]>("/sites");
  const camera = cameras.data?.find((c) => c.id === id);
  return (
    <Page
      title={camera ? `Alert rules for ${camera.name}` : "Alert rules"}
      back={id ? { href: `/live/camera/?id=${id}`, label: "camera" } : { href: "/alerts/", label: "alerts" }}
      actions={manage && <Link className="button primary" href={`/alerts/rules/new/${id ? `?camera=${id}` : ""}`}>Add rule</Link>}
    >
      <Loaded from={rules}>
        {(list) => list.length === 0 ? <p>No rules yet. A rule says when software should ask someone to look at a camera.</p> : (
          <table>
            <thead><tr><th>Rule</th><th>Camera</th><th>When</th><th>How serious</th><th>Last 30 days</th></tr></thead>
            <tbody>
              {list.map((r) => {
                const camera = cameras.data?.find((c) => c.id === r.camera_id);
                const problem = obstacle(r, camera, sites.data?.find((s) => s.id === r.site_id));
                return (
                  <tr key={r.id}>
                    <td>{manage ? <Link href={`/alerts/rules/edit/?id=${r.id}`}>{r.name}</Link> : r.name}{!r.enabled && <small className="quiet"> (off)</small>}</td>
                    <td>{r.camera_name}</td>
                    <td className="wrap">
                      {explain(r)}
                      {problem && <> <strong>{problem}</strong> {can("camera:manage") && <Link href={`/cameras/edit/?id=${r.camera_id}`}>Change that</Link>}</>}
                    </td>
                    <td><Level severity={r.severity} /></td>
                    <td>{count(r.alerts, "alert")}{r.false_alarms > 0 && `, ${r.false_alarms} false`}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Loaded>
    </Page>
  );
}
