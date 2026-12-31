"use client";

import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Plan, type Site, useApi } from "@/lib/api";

export default function NewMap() {
  const sites = useApi<Site[]>("/sites");
  return (
    <Page title="Add a map" back={{ href: "/map/", label: "map" }}>
      <p>Use your own drawing: a floor plan, a sketch, or a photo of one. It stays on this server.</p>
      <Loaded from={sites}>
        {(list) => list.length === 0 ? <p>Add a site first.</p> : (
          <Form
            submit="Add map"
            then={(made) => `/map/place/?id=${(made as Plan).id}`}
            save={(v, form) => api<Plan>(`/sites/${v.site}/plans?name=${encodeURIComponent(v.name!)}`, "POST", form.get("picture"))}
          >
            <Field label="Site"><select name="site">{list.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
            <Field label="Name" hint="Such as Ground floor."><input name="name" required maxLength={120} /></Field>
            <Field label="Picture" hint="PNG, JPEG or WebP, up to 8 MB."><input name="picture" type="file" required accept="image/png,image/jpeg,image/webp" /></Field>
          </Form>
        )}
      </Loaded>
    </Page>
  );
}
