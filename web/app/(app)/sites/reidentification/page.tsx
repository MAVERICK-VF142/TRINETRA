"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Site, useApi } from "@/lib/api";

const KEEP = [[1, "1 hour"], [8, "8 hours"], [24, "1 day"], [72, "3 days"], [168, "7 days"], [720, "30 days"]] as const;

function Settings({ site, back }: { site: Site; back: string }) {
  const [on, setOn] = useState(site.reid_enabled);
  return (
    <Form
      submit={site.reid_enabled && !on ? "Turn off and erase" : "Save"}
      danger={site.reid_enabled && !on}
      then={back}
      save={(v) => api(`/sites/${site.id}/reidentification`, "PUT", {
        enabled: on, keep_hours: Number(v.keep ?? site.reid_keep_hours), reason: v.reason,
      })}
    >
      <label className="check"><input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} /> Follow people between this site&apos;s cameras</label>
      {on && (
        <Field label="Forget people after" hint="Counted from when they were last seen. Their pictures go at the same time.">
          <select name="keep" defaultValue={site.reid_keep_hours}>
            {KEEP.map(([hours, label]) => <option key={hours} value={hours}>{label}</option>)}
          </select>
        </Field>
      )}
      {site.reid_enabled && !on && <p className="problem">Everyone recorded at this site will be erased, with their pictures.</p>}
      <Field label="Why" hint="Kept in the activity log."><input name="reason" required minLength={10} maxLength={500} /></Field>
    </Form>
  );
}

export default function Reidentification() {
  const id = useSearchParams().get("id");
  const site = useApi<Site>(id && `/sites/${id}`);
  const back = `/sites/view/?id=${id}`;
  return (
    <Page title="God's Eye" back={{ href: back, label: site.data?.name ?? "site" }}>
      <p>Each person gets a number, and the same number when another camera at this site sees them. It compares how people look, not their faces, and never knows a name.</p>
      <p>Tell the people who use this place about it. Many countries require that, and a good reason for doing it.</p>
      <Loaded from={site}>{(s) => <Settings site={s} back={back} />}</Loaded>
    </Page>
  );
}
