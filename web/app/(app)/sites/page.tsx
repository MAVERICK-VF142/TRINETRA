"use client";

import Link from "next/link";
import { useMe } from "@/components/shell";
import { Loaded, Page } from "@/components/ui";
import { type Site, useApi } from "@/lib/api";

export default function Sites() {
  const { can } = useMe();
  const sites = useApi<Site[]>("/sites");
  return (
    <Page title="Sites" actions={can("site:manage") && <Link className="button primary" href="/sites/new/">Add site</Link>}>
      <Loaded from={sites}>
        {(list) => list.length === 0 ? <p>No sites yet. A site is one place with cameras, such as a house or an office.</p> : (
          <table>
            <thead><tr><th>Name</th><th>Approved camera networks</th><th>Time zone</th></tr></thead>
            <tbody>
              {list.map((s) => (
                <tr key={s.id}>
                  <td><Link href={`/sites/view/?id=${s.id}`}>{s.name}</Link></td>
                  <td>{s.authorized_networks.join(", ") || "None, so no network cameras can be added"}</td>
                  <td>{s.timezone}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Loaded>
    </Page>
  );
}
