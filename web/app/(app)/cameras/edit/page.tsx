"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { SourceFields, sourceFrom } from "@/components/camera-source";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Camera, type Location, useApi } from "@/lib/api";

export default function EditCamera() {
  const id = useSearchParams().get("id");
  const camera = useApi<Camera>(id && `/cameras/${id}`);
  const locations = useApi<Location[]>(camera.data ? `/sites/${camera.data.site_id}/locations` : null);
  const [replace, setReplace] = useState(false);
  const view = `/live/camera/?id=${id}`;
  return (
    <Page title={camera.data ? `Edit ${camera.data.name}` : "Edit camera"} back={{ href: view, label: "camera" }}>
      <Loaded from={{ data: camera.data && locations.data && { c: camera.data, places: locations.data }, error: camera.error ?? locations.error }}>
        {({ c, places }) => (
          <>
            <Form
              submit="Save changes"
              then={view}
              save={(v) => api(`/cameras/${id}`, "PATCH", {
                name: v.name,
                location_id: v.location || null,
                enabled: v.enabled === "on",
                detect_people: v.detect === "on",
                detect_vehicles: v.vehicles === "on",
                record_mode: v.record,
                ...(replace && { source: sourceFrom(v) }),
              })}
            >
              <Field label="Name"><input name="name" required maxLength={120} defaultValue={c.name} /></Field>
              <Field label="Place">
                <select name="location" defaultValue={c.location_id ?? ""}>
                  <option value="">Not set</option>
                  {places.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.kind})</option>)}
                </select>
              </Field>
              <label className="check"><input type="checkbox" name="enabled" defaultChecked={c.enabled} /> Camera is turned on</label>
              <label className="check"><input type="checkbox" name="detect" defaultChecked={c.detect_people} /> Find people in this camera&apos;s video</label>
              <label className="check"><input type="checkbox" name="vehicles" defaultChecked={c.detect_vehicles} /> Find vehicles in this camera&apos;s video</label>
              <Field label="Recording" hint="How long footage is kept is set for the whole site.">
                <select name="record" defaultValue={c.record_mode}>
                  <option value="off">Do not record</option>
                  <option value="alerts">Keep only what surrounds an alert</option>
                  <option value="always">Keep everything</option>
                </select>
              </Field>
              <label className="check"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> Change its address or password</label>
              {replace && <SourceFields initial={{ host: c.source_host ?? undefined }} />}
            </Form>
            <p className="apart"><Link href={`/cameras/retire/?id=${id}`}>Retire this camera</Link></p>
          </>
        )}
      </Loaded>
    </Page>
  );
}
