"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Camera, type Incident, useApi } from "@/lib/api";
import { localInput } from "@/lib/format";

export default function SaveFootage() {
  const params = useSearchParams();
  const id = params.get("camera");
  const [at] = useState(() => Date.parse(params.get("at") ?? "") || Date.now() - 120_000);
  const camera = useApi<Camera>(id && `/cameras/${id}`);
  const incidents = useApi<Incident[]>(camera.data ? `/incidents?state=open&limit=200&site_id=${camera.data.site_id}` : null);
  const iso = (local?: string) => new Date(local!).toISOString();
  return (
    <Page title="Save footage as a file" back={{ href: `/recordings/?camera=${id}&at=${encodeURIComponent(new Date(at).toISOString())}`, label: "recording" }}>
      <Loaded from={{ data: camera.data && incidents.data && { c: camera.data, open: incidents.data }, error: camera.error ?? incidents.error }}>
        {({ c, open }) => (
          <Form
            submit="Save"
            then={(v) => (v ? `/incidents/view/?id=${v}` : "/recordings/saved/")}
            save={async (v) => {
              await api("/exports", "POST", { camera_id: c.id, start: iso(v.start), end: iso(v.end), reason: v.reason, incident_id: v.incident || null });
              return v.incident;
            }}
          >
            <p>From {c.name}. Up to one hour at a time.</p>
            <div className="pair">
              <Field label="From"><input name="start" type="datetime-local" step={1} required defaultValue={localInput(at - 30_000)} /></Field>
              <Field label="To"><input name="end" type="datetime-local" step={1} required defaultValue={localInput(at + 30_000)} /></Field>
            </div>
            <Field label="Why" hint="Kept in the activity log."><input name="reason" required minLength={5} maxLength={500} /></Field>
            <Field label="Incident" hint="A file with an incident is kept as long as the incident. Others are deleted after 7 days.">
              <select name="incident"><option value="">None</option>{open.map((i) => <option key={i.id} value={i.id}>{i.number}: {i.title}</option>)}</select>
            </Field>
          </Form>
        )}
      </Loaded>
    </Page>
  );
}
