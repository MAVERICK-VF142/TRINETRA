"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMe } from "@/components/shell";
import { Loaded, Page, State } from "@/components/ui";
import { type AlertCounts, type Camera, type Plan, type Site, useApi } from "@/lib/api";

export default function MapPage() {
  const chosen = useSearchParams().get("id");
  const { can } = useMe();
  const plans = useApi<Plan[]>("/plans", 30000);
  const cameras = useApi<Camera[]>("/cameras?limit=1000", 5000);
  const sites = useApi<Site[]>("/sites");
  const alerts = useApi<AlertCounts>(can("alert:handle") ? "/alerts/counts" : null, 5000);
  const plan = plans.data?.find((p) => p.id === chosen) ?? plans.data?.[0];
  const site = (id: string) => sites.data?.find((s) => s.id === id)?.name;
  return (
    <Page
      title="Map"
      actions={
        <>
          {plan && can("camera:manage") && <Link className="button" href={`/map/place/?id=${plan.id}`}>Place cameras</Link>}
          {can("site:manage") && <Link className="button primary" href="/map/new/">Add a map</Link>}
        </>
      }
    >
      <Loaded from={{ data: plans.data && cameras.data && { all: plans.data, list: cameras.data }, error: plans.error ?? cameras.error }}>
        {({ all, list }) => !plan ? (
          <p>No map yet. {can("site:manage") ? "Add a picture of the site, such as a floor plan or a sketch, and place your cameras on it." : "An administrator can add one."}</p>
        ) : (
          <>
            {all.length > 1 && (
              <div className="filters">
                <nav aria-label="Map">
                  {all.map((p) => <Link key={p.id} href={`/map/?id=${p.id}`} aria-current={p.id === plan.id || undefined}>{site(p.site_id)}, {p.name}</Link>)}
                </nav>
              </div>
            )}
            <div className="plan">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={`/api/v1/plans/${plan.id}/image`} alt={`Plan of ${site(plan.site_id) ?? "the site"}, ${plan.name}`} />
              {plan.cameras.map(({ camera_id, x, y }) => {
                const camera = list.find((c) => c.id === camera_id);
                const open = alerts.data?.cameras[camera_id] ?? 0;
                return camera && (
                  <Link key={camera_id} className={open ? "pin alarm" : "pin"} style={{ left: `${x * 100}%`, top: `${y * 100}%` }} href={`/live/camera/?id=${camera_id}`}>
                    {camera.name} <State state={camera.state} />
                    {open > 0 && <span className="count">{open}<span className="sr"> open alerts</span></span>}
                  </Link>
                );
              })}
            </div>
            {plan.cameras.length === 0 && <p>No cameras are placed on this map yet.</p>}
            {can("site:manage") && <p className="apart"><Link href={`/map/delete/?id=${plan.id}`}>Delete this map</Link></p>}
          </>
        )}
      </Loaded>
    </Page>
  );
}
