"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { PersonTile } from "@/components/people";
import { useMe } from "@/components/shell";
import { Loaded, Page } from "@/components/ui";
import { type Camera, type PersonSummary, type Service, type Site, useApi } from "@/lib/api";

const SPANS = [[1, "Last hour"], [24, "Last 24 hours"], [168, "Last 7 days"]] as const;
const SIZE = 60;

export default function GodsEye() {
  const params = useSearchParams();
  const { can } = useMe();
  const site = params.get("site") ?? "";
  const camera = params.get("camera") ?? "";
  const hours = Number(params.get("hours")) || 24;
  const offset = Math.max(0, Number(params.get("from")) || 0);
  const link = (change: Record<string, string>) => {
    const next = new URLSearchParams({ site, camera, hours: String(hours), ...change });
    for (const [k, v] of [...next]) if (!v) next.delete(k);
    return `/gods-eye/?${next}`;
  };
  const sites = useApi<Site[]>("/sites");
  const cameras = useApi<Camera[]>("/cameras?limit=1000");
  const services = useApi<Service[]>("/system/services", 10000);
  const query = new URLSearchParams({
    hours: String(hours), limit: String(SIZE), offset: String(offset),
    ...(site && { site_id: site }), ...(camera && { camera_id: camera }),
  });
  const people = useApi<PersonSummary[]>(`/persons?${query}`, 5000);

  const on = sites.data?.filter((s) => s.reid_enabled) ?? [];
  const looking = cameras.data?.filter((c) => c.enabled && c.detect_people && on.some((s) => s.id === c.site_id)) ?? [];
  const worker = services.data?.find((s) => s.name === "vision-worker");
  const setup = sites.data && cameras.data && (
    !on.length
      ? <p className="problem">God&apos;s Eye is off at every site. {can("reid:manage") && sites.data[0]
          ? <Link href={sites.data.length === 1 ? `/sites/reidentification/?id=${sites.data[0].id}` : "/sites/"}>Turn it on</Link>
          : "An organisation administrator can turn it on."}</p>
      : !looking.length
        ? <p className="problem">No camera is looking for people yet. Open a camera, choose Edit camera, and turn on finding people.</p>
        : services.data && !worker?.alive
          ? <p className="problem">Nobody new will appear: the program that looks for people is not running on the server.</p>
          : null
  );
  return (
    <Page title="God's Eye">
      <p>Everyone the cameras noticed. Open a person to see where they went.</p>
      {setup}
      <div className="filters">
        <nav aria-label="Time">
          {SPANS.map(([h, label]) => <Link key={h} href={link({ hours: String(h) })} aria-current={hours === h || undefined}>{label}</Link>)}
        </nav>
        {on.length > 1 && (
          <nav aria-label="Site">
            <Link href={link({ site: "", camera: "" })} aria-current={!site || undefined}>All sites</Link>
            {on.map((s) => <Link key={s.id} href={link({ site: s.id, camera: "" })} aria-current={site === s.id || undefined}>{s.name}</Link>)}
          </nav>
        )}
        {looking.length > 1 && (
          <nav aria-label="Camera">
            <Link href={link({ camera: "" })} aria-current={!camera || undefined}>Every camera</Link>
            {looking.filter((c) => !site || c.site_id === site).map((c) => (
              <Link key={c.id} href={link({ camera: c.id })} aria-current={camera === c.id || undefined}>{c.name}</Link>
            ))}
          </nav>
        )}
      </div>
      <Loaded from={people}>
        {(list) => (
          <>
            {list.length
              ? <ul className="faces">{list.map((p) => <PersonTile key={p.id} person={p} href={`/gods-eye/person/?id=${p.id}`} />)}</ul>
              : <p>Nobody was seen in this time.</p>}
            {(offset > 0 || list.length === SIZE) && (
              <nav className="pager" aria-label="Pages">
                {offset > 0 && <Link href={link({ from: String(Math.max(0, offset - SIZE)) })}>Newer</Link>}
                {list.length === SIZE && <Link href={link({ from: String(offset + SIZE) })}>Older</Link>}
              </nav>
            )}
          </>
        )}
      </Loaded>
    </Page>
  );
}
