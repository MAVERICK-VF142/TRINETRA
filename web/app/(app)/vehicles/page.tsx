"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMe } from "@/components/shell";
import { Field, Loaded, Page } from "@/components/ui";
import { type Camera, type Service, type Site, useApi, type Vehicle } from "@/lib/api";
import { VEHICLES, vehicleName, when } from "@/lib/format";

const SIZE = 50;

export default function Vehicles() {
  const params = useSearchParams();
  const router = useRouter();
  const { can } = useMe();
  const [site, type, plate] = ["site", "type", "plate"].map((k) => params.get(k) ?? "") as [string, string, string];
  const offset = Math.max(0, Number(params.get("from")) || 0);
  const link = (change: Record<string, string>) => {
    const next = new URLSearchParams({ site, type, plate, ...change });
    for (const [k, v] of [...next]) if (!v) next.delete(k);
    return `/vehicles/?${next}`;
  };
  const query = new URLSearchParams({
    limit: String(SIZE), offset: String(offset),
    ...(site && { site_id: site }), ...(type && { type }), ...(plate && { plate }),
  });
  const sites = useApi<Site[]>("/sites");
  const cameras = useApi<Camera[]>("/cameras?limit=1000");
  const services = useApi<Service[]>("/system/services", 10000);
  // Every search for a plate is recorded in the activity log, so it is not repeated by itself.
  const vehicles = useApi<Vehicle[]>(`/vehicles?${query}`, plate ? undefined : 5000);

  const worker = services.data?.find((s) => s.name === "vision-worker");
  const reading = sites.data?.some((s) => s.plates_enabled);
  return (
    <Page title="Vehicles">
      <p>Cars, motorcycles, buses, trucks and bicycles that the cameras noticed.</p>
      {cameras.data && !cameras.data.some((c) => c.enabled && c.detect_vehicles)
        ? <p className="problem">No camera is looking for vehicles yet. Open a camera, choose Edit camera, and turn on finding vehicles.</p>
        : services.data && !worker?.alive
          ? <p className="problem">Nothing new will appear: the program that looks for vehicles is not running on the server.</p>
          : null}
      {sites.data && !reading && (
        <p>Number plates are not being read. {can("reid:manage") && sites.data[0]
          ? <Link href={sites.data.length === 1 ? `/sites/plates/?id=${sites.data[0].id}` : "/sites/"}>Turn it on</Link>
          : "An organisation administrator can turn it on."}</p>
      )}
      <form
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          router.push(link({ plate: String(new FormData(e.currentTarget).get("plate")).trim(), from: "" }));
        }}
      >
        <Field label="Number plate" hint="All of it, or a part. Searches are kept in the activity log.">
          <input key={plate} name="plate" type="search" minLength={2} maxLength={20} autoComplete="off" defaultValue={plate} />
        </Field>
        <button type="submit">Search</button>
      </form>
      <div className="filters">
        <nav aria-label="Type">
          <Link href={link({ type: "" })} aria-current={!type || undefined}>All</Link>
          {Object.entries(VEHICLES).map(([k, label]) => <Link key={k} href={link({ type: k })} aria-current={type === k || undefined}>{label.many}</Link>)}
        </nav>
        {(sites.data?.length ?? 0) > 1 && (
          <nav aria-label="Site">
            <Link href={link({ site: "" })} aria-current={!site || undefined}>All sites</Link>
            {sites.data!.map((s) => <Link key={s.id} href={link({ site: s.id })} aria-current={site === s.id || undefined}>{s.name}</Link>)}
          </nav>
        )}
      </div>
      <Loaded from={vehicles}>
        {(list) => (
          <>
            {list.length ? (
              <table>
                <thead><tr><th>Vehicle</th><th>Number plate</th><th>Camera</th><th>Seen</th></tr></thead>
                <tbody>
                  {list.map((v) => (
                    <tr key={v.id}>
                      <td><Link href={`/vehicles/view/?id=${v.id}`}>{vehicleName(v)}</Link></td>
                      <td>{v.plate ?? "Not read"}</td>
                      <td>{v.camera_name}</td>
                      <td>{when(v.started_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <p>{plate ? "No vehicle with this plate." : "No vehicles were seen."}</p>}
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
