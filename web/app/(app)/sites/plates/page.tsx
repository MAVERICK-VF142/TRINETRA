"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Site, useApi } from "@/lib/api";

const KEEP = [[1, "1 hour"], [8, "8 hours"], [24, "1 day"], [72, "3 days"], [168, "7 days"], [720, "30 days"]] as const;

function Settings({ site, back }: { site: Site; back: string }) {
  const [on, setOn] = useState(site.plates_enabled);
  return (
    <Form
      submit={site.plates_enabled && !on ? "Turn off and erase" : "Save"}
      danger={site.plates_enabled && !on}
      then={back}
      save={(v) => api(`/sites/${site.id}/plates`, "PUT", {
        enabled: on, keep_hours: Number(v.keep ?? site.plates_keep_hours), reason: v.reason,
      })}
    >
      <label className="check"><input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} /> Read the number plates of vehicles at this site</label>
      {on && (
        <Field label="Forget plates after" hint="Counted from when the vehicle was last seen. Its picture goes at the same time.">
          <select name="keep" defaultValue={site.plates_keep_hours}>
            {KEEP.map(([hours, label]) => <option key={hours} value={hours}>{label}</option>)}
          </select>
        </Field>
      )}
      {site.plates_enabled && !on && <p className="problem">Every plate and vehicle picture recorded at this site will be erased.</p>}
      <Field label="Why" hint="Kept in the activity log."><input name="reason" required minLength={10} maxLength={500} /></Field>
    </Form>
  );
}

export default function Plates() {
  const id = useSearchParams().get("id");
  const site = useApi<Site>(id && `/sites/${id}`);
  const back = `/sites/view/?id=${id}`;
  return (
    <Page title="Number plates" back={{ href: back, label: site.data?.name ?? "site" }}>
      <p>Cameras that look for vehicles also read their number plates. You can then search a plate, see where else it was, and get an alert for plates you list.</p>
      <p>Tell the people who use this place about it. A number plate leads to a person, so many countries require that, and a good reason for doing it. Alerts that name a plate are kept as long as other alerts.</p>
      <Loaded from={site}>{(s) => <Settings site={s} back={back} />}</Loaded>
    </Page>
  );
}
