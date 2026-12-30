"use client";

import Link from "next/link";
import { useState } from "react";
import { useMe } from "@/components/shell";
import { Loaded, Page, State } from "@/components/ui";
import { type Camera, type Site, useApi } from "@/lib/api";

export default function Cameras() {
  const { can } = useMe();
  const cameras = useApi<Camera[]>("/cameras?limit=1000", 5000);
  const sites = useApi<Site[]>("/sites");
  const [search, setSearch] = useState("");
  const siteName = (id: string) => sites.data?.find((s) => s.id === id)?.name ?? "";
  const manage = can("camera:manage");
  return (
    <Page title="Cameras" actions={manage && (
      <>
        <Link className="button" href="/cameras/find/">Find on the network</Link>
        <Link className="button primary" href="/cameras/new/">Add camera</Link>
      </>
    )}>
      <Loaded from={cameras}>
        {(list) => list.length === 0 ? <p>No cameras yet.</p> : (
          <>
            <input className="search" type="search" aria-label="Search cameras" placeholder="Search by name or site" value={search} onChange={(e) => setSearch(e.target.value)} />
            <table>
              <thead><tr><th>Name</th><th>State</th><th>Site</th>{manage && <th>Address</th>}{manage && <th><span className="sr">Actions</span></th>}</tr></thead>
              <tbody>
                {list.filter((c) => `${c.name} ${siteName(c.site_id)}`.toLowerCase().includes(search.toLowerCase())).map((c) => (
                  <tr key={c.id}>
                    <td><Link href={`/live/camera/?id=${c.id}`}>{c.name}</Link></td>
                    <td><State state={c.state} /></td>
                    <td>{siteName(c.site_id)}</td>
                    {manage && <td>{c.source_host ?? (c.source_type === "usb" ? "USB" : "Video file")}</td>}
                    {manage && <td><Link href={`/cameras/edit/?id=${c.id}`}>Edit<span className="sr"> {c.name}</span></Link></td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Loaded>
    </Page>
  );
}
