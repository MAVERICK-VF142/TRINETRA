"use client";

import { useSearchParams } from "next/navigation";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Incident, type Site, useApi } from "@/lib/api";

export default function NewIncident() {
  const alert = useSearchParams().get("alert");
  const sites = useApi<Site[]>("/sites");
  return (
    <Page title="Open an incident" back={alert ? { href: `/incidents/add/?alert=${alert}`, label: "choosing" } : { href: "/incidents/", label: "incidents" }}>
      <Loaded from={sites}>
        {(list) => (
          <Form
            submit="Open incident"
            then={(made) => `/incidents/view/?id=${(made as Incident).id}`}
            save={(v) => api<Incident>("/incidents", "POST", { title: v.title, note: v.note || null, ...(alert ? { alert_id: alert } : { site_id: v.site }) })}
          >
            {alert && <p>The alert is closed as real and kept with the incident.</p>}
            <Field label="What happened" hint="A few words, such as Fence cut near the car park."><input name="title" required maxLength={200} /></Field>
            {!alert && (
              <Field label="Site"><select name="site" required>{list.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
            )}
            <Field label="First note" hint="Optional."><textarea name="note" rows={4} maxLength={5000} /></Field>
          </Form>
        )}
      </Loaded>
    </Page>
  );
}
