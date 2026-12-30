"use client";

import Link from "next/link";
import { useState } from "react";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Site, useApi } from "@/lib/api";

interface Found { host: string; port: number; name: string | null }

export default function FindCameras() {
  const sites = useApi<Site[]>("/sites");
  const [result, setResult] = useState<{ site: string; found: Found[] } | null>(null);
  return (
    <Page title="Find cameras" back={{ href: "/cameras/", label: "cameras" }}>
      <p>This asks every address in the site&apos;s approved networks whether it is an ONVIF camera. Nothing outside those networks is contacted, and the search is recorded in the activity log.</p>
      <Loaded from={sites}>
        {(list) => {
          const ready = list.filter((s) => s.authorized_networks.length);
          if (!ready.length) return <p>No site has an approved camera network yet. An organisation administrator can add one under <Link href="/sites/">Sites</Link>.</p>;
          return (
            <Form submit="Search" save={async (v) => setResult({ site: v.site!, found: await api<Found[]>(`/sites/${v.site}/onvif/discover`, "POST") })}>
              <Field label="Site">
                <select name="site">{ready.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.authorized_networks.join(", ")})</option>)}</select>
              </Field>
            </Form>
          );
        }}
      </Loaded>
      {result && (
        <section aria-live="polite">
          <h2>{result.found.length ? "Cameras found" : "No cameras answered"}</h2>
          {result.found.length === 0 && <p>Some cameras have ONVIF turned off. You can still <Link href={`/cameras/new/?site=${result.site}`}>add one by its address</Link>.</p>}
          <ul className="plain">
            {result.found.map((f) => (
              <li key={f.host}>
                <span>{f.name ?? "Unnamed camera"}</span> <span className="quiet">{f.host}</span>{" "}
                <Link href={`/cameras/new/?${new URLSearchParams({ site: result.site, host: f.host, port: String(f.port), name: f.name ?? "" })}`}>Add<span className="sr"> {f.name ?? f.host}</span></Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Page>
  );
}
