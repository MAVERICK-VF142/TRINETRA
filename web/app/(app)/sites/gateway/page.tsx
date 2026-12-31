"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMe } from "@/components/shell";
import { Loaded, Page } from "@/components/ui";
import { type Gateway, type Site, useApi } from "@/lib/api";
import { count, when } from "@/lib/format";

const PARTS: [string, string][] = [
  ["stream-supervisor", "Watching the cameras"],
  ["vision-worker", "Finding people and vehicles"],
  ["recorder", "Recording"],
];

export default function GatewayPage() {
  const id = useSearchParams().get("id");
  const { can } = useMe();
  const site = useApi<Site>(id && `/sites/${id}`);
  const gateways = useApi<Gateway[]>("/gateways", 3000);
  const manage = can("site:manage");
  return (
    <Page title="Gateway" back={{ href: `/sites/view/?id=${id}`, label: site.data?.name ?? "site" }}>
      <p>
        A gateway is a machine at the site that runs TRINETRA for its cameras. It connects to this server by itself, so the
        site needs no open ports. When the connection breaks it goes on detecting, recording and raising alerts, and sends
        everything once it is back.
      </p>
      <Loaded from={gateways}>
        {(list) => {
          const g = list.find((x) => x.site_id === id);
          if (!g) return manage ? <p className="actions"><Link className="button primary" href={`/sites/gateway/key/?id=${id}`}>Set up a gateway</Link></p> : <p>This site has none.</p>;
          const { services = {}, waiting = 0, clock_seconds: clock = 0, refused = 0 } = g.report;
          return (
            <>
              <h2>{g.connected ? "Connected" : g.seen_at ? "Not connected" : "Not connected yet"}</h2>
              {!g.connected && <p className="problem">{g.seen_at ? `Last heard from ${when(g.seen_at)}. Check the power and internet connection at the site.` : "Start TRINETRA on the machine at the site with the key it was given."}</p>}
              {g.connected && Math.abs(clock) > 5 && <p className="problem">Its clock differs from this server by {count(Math.round(Math.abs(clock)), "second")}, so times from this site are wrong. Turn on automatic time there.</p>}
              {refused > 0 && <p className="problem">{count(refused, "report")} from the site could not be stored. The log of this server says why.</p>}
              {g.connected && (
                <>
                  <p>{waiting ? `${count(waiting, "report")} still to come.` : "Everything from the site has arrived."}</p>
                  <table>
                    <thead><tr><th>At the site</th><th>State</th></tr></thead>
                    <tbody>
                      {PARTS.map(([name, label]) => (
                        <tr key={name}><td>{label}</td><td>{!services[name] ? "Never started" : services[name].seconds_ago < 30 ? "Running" : "Stopped"}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
              {manage && (
                <p className="actions">
                  <Link className="button" href={`/sites/gateway/key/?id=${id}`}>Make a new key</Link>
                  <Link className="button" href={`/sites/gateway/remove/?id=${id}`}>Remove the gateway</Link>
                </p>
              )}
            </>
          );
        }}
      </Loaded>
    </Page>
  );
}
