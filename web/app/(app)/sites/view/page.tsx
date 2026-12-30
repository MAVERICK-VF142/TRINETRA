"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMe } from "@/components/shell";
import { Loaded, Page } from "@/components/ui";
import { type Location, type Site, useApi } from "@/lib/api";

export default function SitePage() {
  const id = useSearchParams().get("id");
  const { can } = useMe();
  const site = useApi<Site>(id && `/sites/${id}`);
  const locations = useApi<Location[]>(id && `/sites/${id}/locations`);
  const manage = can("site:manage");
  const branch = (parent: string | null, all: Location[]) => {
    const children = all.filter((l) => l.parent_id === parent);
    return children.length > 0 && (
      <ul className="tree">
        {children.map((l) => <li key={l.id}>{l.name} <span className="quiet">{l.kind}</span>{branch(l.id, all)}</li>)}
      </ul>
    );
  };
  return (
    <Page title={site.data?.name ?? "Site"} back={{ href: "/sites/", label: "sites" }}>
      <Loaded from={site}>
        {(s) => (
          <>
            <h2>Approved camera networks</h2>
            <p>{s.authorized_networks.join(", ") || "None. Network cameras can be added only after a network is approved."}</p>
            {can("network:authorize") && <p><Link className="button" href={`/sites/networks/?id=${id}`}>Change networks</Link></p>}
          </>
        )}
      </Loaded>
      <h2>Buildings, floors and zones</h2>
      <Loaded from={locations}>
        {(all) => all.length ? <>{branch(null, all)}</> : <p>None yet. They help people find a camera when there are many.</p>}
      </Loaded>
      {manage && <p><Link className="button" href={`/sites/location/?id=${id}`}>Add a place</Link></p>}
    </Page>
  );
}
