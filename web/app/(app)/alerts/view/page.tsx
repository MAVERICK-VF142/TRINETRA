"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Level, Still } from "@/components/alerts";
import { useMe } from "@/components/shell";
import { Loaded, Page, Problem } from "@/components/ui";
import { type AlertDetail, api, type ApiError, useApi } from "@/lib/api";
import { alertState, clock, count, recordingAt, RULE_KIND, when } from "@/lib/format";

export default function AlertPage() {
  const id = useSearchParams().get("id");
  const { can } = useMe();
  // Not reloaded by itself: opening an alert is recorded in the activity log.
  const alert = useApi<AlertDetail>(id && `/alerts/${id}`);
  const [error, setError] = useState<ApiError | null>(null);
  const a = alert.data;
  const handle = async () => {
    setError(null);
    try {
      await api(`/alerts/${id}/handle`, "POST");
    } catch (e) {
      setError(e as ApiError);
    }
    await alert.reload();
  };
  return (
    <Page
      title={a?.rule_name ?? "Alert"}
      back={{ href: "/alerts/", label: "alerts" }}
      actions={a && a.state !== "closed" && (
        <>
          {a.state === "new" && <button type="button" onClick={() => void handle()}>I am looking at it</button>}
          <Link className="button" href={`/incidents/add/?alert=${id}`}>Make it an incident</Link>
          <Link className="button primary" href={`/alerts/close/?id=${id}`}>Close alert</Link>
        </>
      )}
    >
      <Problem error={error} />
      <Loaded from={alert}>
        {(one) => (
          <>
            {one.has_picture && <Still alert={one} alt={`${one.camera_name} when the alert was raised`} />}
            <p className="facts">
              <Level severity={one.severity} />
              <span>{RULE_KIND[one.kind]}</span>
              <span>{alertState(one)}</span>
              {one.detail && <span>{one.detail}</span>}
            </p>
            <p>
              On <Link href={`/live/camera/?id=${one.camera_id}`}>{one.camera_name}</Link>, {when(one.first_at)}
              {one.last_at !== one.first_at && `, last at ${when(one.last_at)}`}. Happened {count(one.times, "time")}.
            </p>
            {can("footage:view") && one.kind !== "camera_down" && <p><Link className="button" href={recordingAt(one.camera_id, one.first_at)}>Watch the recording</Link></p>}
            {one.note && <p>Note: {one.note}</p>}
            {one.incident_id && <p>Part of <Link href={`/incidents/view/?id=${one.incident_id}`}>Incident {one.incident_number}</Link>.</p>}
            {!!one.persons.length && can("person:search") && (
              <>
                <h2>Who was there</h2>
                <ul className="plain">{one.persons.map((p) => <li key={p.id}><Link href={`/gods-eye/person/?id=${p.id}`}>Person {p.number}</Link></li>)}</ul>
                <p className="quiet">Open a person to see where else they went.</p>
              </>
            )}
            {one.events.length > 1 && (
              <>
                <h2>Each time it happened</h2>
                <ul className="plain row">{one.events.map((e) => <li key={e}>{clock(e)}</li>)}</ul>
              </>
            )}
          </>
        )}
      </Loaded>
    </Page>
  );
}
