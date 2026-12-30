"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { chosenSites, PersonFields } from "@/components/person-fields";
import { useMe } from "@/components/shell";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Site, type User, useApi } from "@/lib/api";
import { ORG_WIDE } from "@/lib/format";

export default function EditPerson() {
  const id = useSearchParams().get("id");
  const { user: me } = useMe();
  const users = useApi<User[]>("/users");
  const sites = useApi<Site[]>("/sites");
  const user = users.data?.find((u) => u.id === id);
  return (
    <Page title={user ? `Edit ${user.display_name}` : "Edit person"} back={{ href: "/people/", label: "people" }}>
      <Loaded from={{ data: users.data && sites.data && { user, sites: sites.data }, error: users.error ?? sites.error }}>
        {({ user, sites }) => {
          if (!user) return <p>This person was not found.</p>;
          if (user.id === me.id) return <p>You cannot change your own role or access. Your password and two-step sign-in are under <Link href="/account/">your account</Link>.</p>;
          return (
            <Form
              submit="Save changes"
              then="/people/"
              save={(v, form) => api(`/users/${id}`, "PATCH", {
                display_name: v.name,
                ...(v.role !== user.role && { role: v.role }),
                ...(!ORG_WIDE.includes(v.role as User["role"]) && { site_ids: chosenSites(form) }),
                is_active: v.active === "on",
                reset_mfa: v.reset_mfa === "on",
                ...(v.password && { new_password: v.password }),
              })}
            >
              <PersonFields user={user} sites={sites.filter((s) => s.organization_id === user.organization_id)} />
              <label className="check"><input type="checkbox" name="active" defaultChecked={user.is_active} /> Can sign in</label>
              {user.mfa_enabled && <label className="check"><input type="checkbox" name="reset_mfa" /> Turn off two-step sign-in, because they lost their device</label>}
              <Field label="New password" hint="Leave empty to keep the current one. A new password signs them out everywhere.">
                <input name="password" type="password" minLength={12} maxLength={128} autoComplete="new-password" />
              </Field>
            </Form>
          );
        }}
      </Loaded>
    </Page>
  );
}
