"use client";

import { useState } from "react";
import type { Role, Site, User } from "@/lib/api";
import { ORG_WIDE, ROLES } from "@/lib/format";
import { useMe } from "./shell";
import { Field } from "./ui";

export function PersonFields({ user, sites }: { user?: User; sites: Site[] }) {
  const { user: me } = useMe();
  const [role, setRole] = useState<Role>(user?.role ?? "viewer");
  const choices = (Object.keys(ROLES) as Role[]).filter(
    (r) => r === user?.role || (r === "super_admin" ? me.role === r && !user : r === "org_admin" ? me.role === "super_admin" : user?.role !== "super_admin"),
  );
  return (
    <>
      <Field label="Name"><input name="name" required maxLength={120} defaultValue={user?.display_name} /></Field>
      <Field label="Role" hint={ROLES[role].about}>
        <select name="role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
          {choices.map((r) => <option key={r} value={r}>{ROLES[r].label}</option>)}
        </select>
      </Field>
      {!ORG_WIDE.includes(role) && (
        <fieldset>
          <legend>Sites they can see</legend>
          {sites.map((s) => (
            <label key={s.id} className="check"><input type="checkbox" name="site" value={s.id} defaultChecked={user?.site_ids.includes(s.id)} /> {s.name}</label>
          ))}
          {!sites.length && <p className="quiet">There are no sites yet.</p>}
        </fieldset>
      )}
    </>
  );
}

export const chosenSites = (form: FormData) => form.getAll("site") as string[];
