"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { SourceFields, sourceFrom } from "@/components/camera-source";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Camera, type Site, useApi } from "@/lib/api";

export default function NewCamera() {
  const params = useSearchParams();
  const sites = useApi<Site[]>("/sites");
  return (
    <Page title="Add camera" back={{ href: "/cameras/", label: "cameras" }}>
      <Loaded from={sites}>
        {(list) => list.length === 0 ? <p>Add a <Link href="/sites/new/">site</Link> first. Every camera belongs to one.</p> : (
          <Form
            submit="Add camera"
            save={(v) => api<Camera>("/cameras", "POST", { site_id: v.site, name: v.name, source: sourceFrom(v) })}
            then={(c) => `/live/camera/?id=${(c as Camera).id}`}
          >
            <Field label="Name" hint="What people call the spot, such as Front gate."><input name="name" required maxLength={120} defaultValue={params.get("name") ?? ""} /></Field>
            <Field label="Site" hint="The camera's address must be in a network approved for the site.">
              <select name="site" defaultValue={params.get("site") ?? undefined}>{list.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
            </Field>
            <SourceFields initial={{ host: params.get("host") ?? undefined, port: params.get("port") ?? undefined }} />
          </Form>
        )}
      </Loaded>
    </Page>
  );
}
