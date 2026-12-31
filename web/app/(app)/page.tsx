"use client";

import Link from "next/link";
import { useMe } from "@/components/shell";
import { Strip, StripScale } from "@/components/strip";
import { Loaded, Page, State } from "@/components/ui";
import { type Camera, type Gateway, type Overview, type Service, type Site, type Timeline, useApi } from "@/lib/api";
import { ago, count, STATE_TONE, when } from "@/lib/format";

function headline(o: Overview) {
  if (!o.cameras) return "No cameras yet";
  const active = o.cameras - (o.by_state.disabled ?? 0);
  const online = o.by_state.online ?? 0;
  if (!active) return `All ${count(o.cameras, "camera")} turned off`;
  return online === active ? `${count(online, "camera")} online, none with problems` : `${online} of ${count(active, "camera")} online`;
}

export default function OverviewPage() {
  const { can } = useMe();
  const overview = useApi<Overview>("/overview", 5000);
  const cameras = useApi<Camera[]>("/cameras?limit=1000", 5000);
  const timeline = useApi<Timeline>("/cameras/timeline?hours=24", 30000);
  const services = useApi<Service[]>("/system/services", 10000);
  const gateways = useApi<Gateway[]>("/gateways", 10000);
  const sites = useApi<Site[]>(gateways.data?.some((g) => !g.connected) ? "/sites" : null);
  const supervisor = services.data?.find((s) => s.name === "stream-supervisor");
  const problems = [
    services.data && !supervisor?.alive && "Camera monitoring is not running, so camera states are unknown. Start the supervisor on the server.",
    supervisor?.alive && supervisor.detail.media_server !== "ok" && "The media server cannot be reached, so live video is unavailable.",
    ...(gateways.data ?? []).filter((g) => !g.connected && g.seen_at).map((g) =>
      `${sites.data?.find((s) => s.id === g.site_id)?.name ?? "A site"} is not connected since ${when(g.seen_at!)}. It goes on working by itself and reports when it is back.`),
  ].filter(Boolean);

  return (
    <Page title={overview.data ? headline(overview.data) : "Overview"}>
      {problems.map((p) => <p key={String(p)} role="alert" className="problem">{p}</p>)}
      <Loaded from={cameras}>
        {(list) => list.length === 0 ? (
          <p>
            {can("camera:manage")
              ? <>Start by <Link href="/cameras/new/">adding a camera</Link>. A site and its camera network must be set up first, under <Link href="/sites/">Sites</Link>.</>
              : "Cameras appear here once an administrator adds them to your sites."}
          </p>
        ) : (
          <section aria-labelledby="day">
            <h2 id="day">Last 24 hours</h2>
            <ul className="days">
              {[...list].sort((a, b) => rank(a) - rank(b)).map((c) => (
                <li key={c.id}>
                  <Link href={`/live/camera/?id=${c.id}`}>{c.name}</Link>
                  <Strip timeline={timeline.data} id={c.id} />
                  <span>
                    <State state={c.state} />
                    {c.state_since && <small>for {ago(c.state_since)}</small>}
                  </span>
                </li>
              ))}
            </ul>
            <StripScale hours={24} />
          </section>
        )}
      </Loaded>
    </Page>
  );
}

/** Cameras with problems first; those turned off on purpose last. */
function rank(c: Camera) {
  if (c.state === "disabled") return 4;
  return { bad: 0, wait: 1, none: 2, good: 3 }[STATE_TONE[c.state]];
}
