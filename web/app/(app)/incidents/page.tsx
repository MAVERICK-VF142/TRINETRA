"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Loaded, Page } from "@/components/ui";
import { type Incident, useApi } from "@/lib/api";
import { when } from "@/lib/format";

const SIZE = 50;

export default function Incidents() {
  const params = useSearchParams();
  const state = params.get("state") === "closed" ? "closed" : "open";
  const offset = Math.max(0, Number(params.get("from")) || 0);
  const incidents = useApi<Incident[]>(`/incidents?state=${state}&limit=${SIZE}&offset=${offset}`, 10000);
  const page = (from: number) => `/incidents/?state=${state}&from=${from}`;
  return (
    <Page title="Incidents" actions={<Link className="button primary" href="/incidents/new/">Open an incident</Link>}>
      <p>What people judged to matter, with what was seen and what was done.</p>
      <div className="filters">
        <nav aria-label="Show">
          <Link href="/incidents/" aria-current={state === "open" || undefined}>Open</Link>
          <Link href="/incidents/?state=closed" aria-current={state === "closed" || undefined}>Closed</Link>
        </nav>
      </div>
      <Loaded from={incidents}>
        {(list) => (
          <>
            {list.length === 0 ? <p>{state === "open" ? "No open incidents." : "No closed incidents."}</p> : (
              <table>
                <thead><tr><th>Number</th><th>What happened</th><th>Site</th><th>Opened</th><th>Alerts</th></tr></thead>
                <tbody>
                  {list.map((i) => (
                    <tr key={i.id}>
                      <td>{i.number}</td>
                      <td className="wrap"><Link href={`/incidents/view/?id=${i.id}`}>{i.title}</Link></td>
                      <td>{i.site_name}</td><td>{when(i.created_at)}</td><td>{i.alerts}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {(offset > 0 || list.length === SIZE) && (
              <nav className="pager" aria-label="Pages">
                {offset > 0 && <Link href={page(Math.max(0, offset - SIZE))}>Newer</Link>}
                {list.length === SIZE && <Link href={page(offset + SIZE)}>Older</Link>}
              </nav>
            )}
          </>
        )}
      </Loaded>
    </Page>
  );
}
