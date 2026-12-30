"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useRef } from "react";
import { Player } from "@/components/player";
import { Loaded, Page, State } from "@/components/ui";
import { type Camera, type Group, type Site, useApi } from "@/lib/api";

const COLUMNS = [1, 2, 3, 4];

export default function Live() {
  const params = useSearchParams();
  const wall = useRef<HTMLUListElement>(null);
  const site = params.get("site") ?? "";
  const group = params.get("group") ?? "";
  const columns = COLUMNS.includes(Number(params.get("columns"))) ? Number(params.get("columns")) : 2;
  const page = Math.max(1, Number(params.get("page")) || 1);
  const perPage = columns * columns;

  const link = (change: Record<string, string>) => {
    const next = new URLSearchParams({ site, group, columns: String(columns), ...change });
    for (const [k, v] of [...next]) if (!v) next.delete(k);
    return `/live/?${next}`;
  };
  const sites = useApi<Site[]>("/sites");
  const groups = useApi<Group[]>(site ? `/sites/${site}/camera-groups` : null);
  const query = new URLSearchParams({ limit: "1000", ...(site && { site_id: site }), ...(group && { group_id: group }) });
  const cameras = useApi<Camera[]>(`/cameras?${query}`, 5000);

  return (
    <Page title="Live" actions={<button type="button" onClick={() => void wall.current?.requestFullscreen()}>Full screen</button>}>
      <div className="filters">
        {(sites.data?.length ?? 0) > 1 && (
          <nav aria-label="Site">
            <Link href={link({ site: "", group: "" })} aria-current={!site || undefined}>All sites</Link>
            {sites.data!.map((s) => <Link key={s.id} href={link({ site: s.id, group: "" })} aria-current={site === s.id || undefined}>{s.name}</Link>)}
          </nav>
        )}
        {(groups.data?.length ?? 0) > 0 && (
          <nav aria-label="Group">
            <Link href={link({ group: "" })} aria-current={!group || undefined}>Every camera</Link>
            {groups.data!.map((g) => <Link key={g.id} href={link({ group: g.id })} aria-current={group === g.id || undefined}>{g.name}</Link>)}
          </nav>
        )}
        <nav aria-label="Columns">
          <span>Columns</span>
          {COLUMNS.map((n) => <Link key={n} href={link({ columns: String(n) })} aria-current={columns === n || undefined}>{n}</Link>)}
        </nav>
      </div>
      <Loaded from={cameras}>
        {(all) => {
          const list = all.filter((c) => c.enabled);
          const pages = Math.ceil(list.length / perPage);
          if (!list.length) return <p>No cameras to show here. Cameras that are turned off are listed under <Link href="/cameras/">Cameras</Link>.</p>;
          return (
            <>
              <ul className="wall" ref={wall} style={{ "--columns": columns } as React.CSSProperties}>
                {list.slice((page - 1) * perPage, page * perPage).map((c) => (
                  <li key={c.id}>
                    <Player camera={c} />
                    <div className="caption">
                      <Link href={`/live/camera/?id=${c.id}`}>{c.name}</Link>
                      <State state={c.state} />
                    </div>
                  </li>
                ))}
              </ul>
              {pages > 1 && (
                <nav className="pager" aria-label="Pages">
                  {page > 1 && <Link href={link({ page: String(page - 1) })}>Previous</Link>}
                  <span>Page {page} of {pages}</span>
                  {page < pages && <Link href={link({ page: String(page + 1) })}>Next</Link>}
                </nav>
              )}
            </>
          );
        }}
      </Loaded>
    </Page>
  );
}
