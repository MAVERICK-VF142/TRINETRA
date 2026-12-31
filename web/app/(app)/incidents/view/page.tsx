"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { AlertList } from "@/components/alerts";
import { SavedList } from "@/components/saved";
import { Field, Form, Loaded, Page, Problem } from "@/components/ui";
import { api, type ApiError, type Export, type IncidentDetail, useApi } from "@/lib/api";
import { when } from "@/lib/format";

const DID = { opened: "opened the incident", note: "wrote", alert: "added an alert", closed: "closed the incident", reopened: "opened it again" };

export default function IncidentPage() {
  const id = useSearchParams().get("id");
  const incident = useApi<IncidentDetail>(id && `/incidents/${id}`, 10000);
  const saved = useApi<Export[]>(id && `/exports?incident_id=${id}`, 10000);
  const [error, setError] = useState<ApiError | null>(null);
  const i = incident.data;
  const reopen = async () => {
    setError(null);
    try {
      await api(`/incidents/${id}/reopen`, "POST");
    } catch (e) {
      setError(e as ApiError);
    }
    await incident.reload();
  };
  return (
    <Page
      title={i ? `Incident ${i.number}: ${i.title}` : "Incident"}
      back={{ href: "/incidents/", label: "incidents" }}
      actions={i && (i.closed_at
        ? <button type="button" onClick={() => void reopen()}>Open again</button>
        : <Link className="button primary" href={`/incidents/close/?id=${id}`}>Close incident</Link>)}
    >
      <Problem error={error} />
      <Loaded from={incident}>
        {(one) => (
          <>
            <p>{one.site_name}. {one.closed_at ? `Closed ${when(one.closed_at)}.` : "Open."}</p>
            <h2>What was done</h2>
            <ol className="story">
              {one.entries.map((e) => (
                <li key={e.at}>
                  <strong>{e.author}</strong> {DID[e.kind]} <small>{when(e.at)}</small>
                  {e.text && <p>{e.text}</p>}
                </li>
              ))}
            </ol>
            {!one.closed_at && (
              // A new form after each note, so that the box is empty again.
              <Form key={one.entries.length} submit="Add note" save={async (v) => { await api(`/incidents/${id}/notes`, "POST", { text: v.text }); await incident.reload(); }}>
                <Field label="Note" hint="Notes cannot be changed later."><textarea name="text" rows={3} required maxLength={5000} /></Field>
              </Form>
            )}
            {!!saved.data?.length && <><h2>Saved footage</h2><SavedList exports={saved.data} /></>}
            <h2>Alerts</h2>
            {one.evidence.length ? <AlertList alerts={one.evidence} /> : <p>None. Open an alert and choose Make it an incident to add it here.</p>}
          </>
        )}
      </Loaded>
    </Page>
  );
}
