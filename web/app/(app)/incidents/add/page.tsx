"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Form, Loaded, Page } from "@/components/ui";
import { type Alert, api, type Incident, useApi } from "@/lib/api";

export default function AddToIncident() {
  const id = useSearchParams().get("alert");
  const alerts = useApi<Alert[]>("/alerts?state=open&limit=200");
  const site = alerts.data?.find((a) => a.id === id)?.site_id;
  const incidents = useApi<Incident[]>(alerts.data ? `/incidents?state=open&limit=200${site ? `&site_id=${site}` : ""}` : null);
  return (
    <Page title="Make it an incident" back={{ href: `/alerts/view/?id=${id}`, label: "alert" }}>
      <p><Link className="button primary" href={`/incidents/new/?alert=${id}`}>Open a new incident</Link></p>
      <Loaded from={incidents}>
        {(list) => list.length > 0 && (
          <>
            <h2>Or add it to an open one</h2>
            <Form
              submit="Add to this incident"
              then={(changed) => `/incidents/view/?id=${(changed as Incident).id}`}
              save={(v) => api<Incident>(`/incidents/${v.incident}/alerts`, "POST", { alert_id: id })}
            >
              <fieldset>
                <legend>Incident</legend>
                {list.map((i) => <label className="check" key={i.id}><input type="radio" name="incident" value={i.id} required /> {i.number}: {i.title}</label>)}
              </fieldset>
            </Form>
          </>
        )}
      </Loaded>
    </Page>
  );
}
