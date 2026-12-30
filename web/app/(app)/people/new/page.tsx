"use client";

import { chosenSites, PersonFields } from "@/components/person-fields";
import { useMe } from "@/components/shell";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Organization, type Site, useApi } from "@/lib/api";

export default function NewPerson() {
  const { can } = useMe();
  const sites = useApi<Site[]>("/sites");
  const orgs = useApi<Organization[]>(can("org:manage") ? "/organizations" : null);
  return (
    <Page title="Add person" back={{ href: "/people/", label: "people" }}>
      <Loaded from={sites}>
        {(list) => (
          <Form
            submit="Add person"
            then="/people/"
            save={(v, form) => api("/users", "POST", {
              email: v.email, password: v.password, display_name: v.name, role: v.role,
              organization_id: v.role === "super_admin" ? null : v.organization || null,
              site_ids: chosenSites(form),
            })}
          >
            <Field label="Email"><input name="email" type="email" required autoComplete="off" /></Field>
            {!!orgs.data?.length && (
              <Field label="Organisation"><select name="organization">{orgs.data.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
            )}
            <PersonFields sites={list} />
            <Field label="First password" hint="At least 12 characters. Ask them to change it under their account.">
              <input name="password" type="password" minLength={12} maxLength={128} required autoComplete="new-password" />
            </Field>
          </Form>
        )}
      </Loaded>
    </Page>
  );
}
