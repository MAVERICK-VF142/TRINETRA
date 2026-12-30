"use client";

import Link from "next/link";
import { Loaded, Page } from "@/components/ui";
import { type User, useApi } from "@/lib/api";
import { ROLES } from "@/lib/format";

export default function People() {
  const users = useApi<User[]>("/users");
  return (
    <Page title="People" actions={<Link className="button primary" href="/people/new/">Add person</Link>}>
      <Loaded from={users}>
        {(list) => (
          <table>
            <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Two-step sign-in</th><th>Access</th></tr></thead>
            <tbody>
              {list.map((u) => (
                <tr key={u.id}>
                  <td><Link href={`/people/edit/?id=${u.id}`}>{u.display_name}</Link></td>
                  <td>{u.email}</td>
                  <td>{ROLES[u.role].label}</td>
                  <td>{u.mfa_enabled ? "On" : "Off"}</td>
                  <td>{u.is_active ? "Active" : "Suspended"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Loaded>
    </Page>
  );
}
