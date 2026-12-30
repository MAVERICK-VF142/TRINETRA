"use client";

import { useState } from "react";
import { useMe } from "@/components/shell";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Organization, type Site, useApi } from "@/lib/api";

export default function NewSite() {
  const { can } = useMe();
  const everyOrg = can("org:manage");
  const orgs = useApi<Organization[]>(everyOrg ? "/organizations" : null);
  const [zone] = useState(() => (typeof window === "undefined" ? "" : Intl.DateTimeFormat().resolvedOptions().timeZone));
  return (
    <Page title="Add site" back={{ href: "/sites/", label: "sites" }}>
      <Loaded from={everyOrg ? orgs : { data: [] as Organization[] }}>
        {(list) => (
          <Form
            submit="Add site"
            then={(s) => `/sites/view/?id=${(s as Site).id}`}
            save={async (v) => {
              let organization_id = v.organization || null;
              if (everyOrg && !organization_id)
                organization_id = (await api<Organization>("/organizations", "POST", { name: v.new_organization })).id;
              return api<Site>("/sites", "POST", { name: v.name, timezone: v.timezone, organization_id });
            }}
          >
            <Field label="Name"><input name="name" required maxLength={120} placeholder="Home" /></Field>
            <Field label="Time zone"><input name="timezone" required defaultValue={zone} /></Field>
            {everyOrg && (list.length ? (
              <Field label="Organisation"><select name="organization">{list.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
            ) : (
              <Field label="Organisation" hint="The first site also creates the organisation it belongs to."><input name="new_organization" required maxLength={120} /></Field>
            ))}
          </Form>
        )}
      </Loaded>
    </Page>
  );
}
