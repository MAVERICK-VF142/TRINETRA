"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Form, Loaded, Page } from "@/components/ui";
import { api, type Gateway, useApi } from "@/lib/api";

export default function GatewayKey() {
  const id = useSearchParams().get("id");
  const gateways = useApi<Gateway[]>("/gateways");
  const [key, setKey] = useState("");
  const back = { href: `/sites/gateway/?id=${id}`, label: "gateway" };
  if (key) {
    return (
      <Page title="The gateway's key" back={back}>
        <p><strong>Copy it now. It is not shown again.</strong> Whoever has it can report as this site and read its cameras&apos; passwords.</p>
        <p>Put these two lines in the settings of the machine at the site, then start TRINETRA there:</p>
        <pre className="hash">{`GODSEYE_CENTRAL_URL=${window.location.origin}\nGODSEYE_GATEWAY_KEY=${key}`}</pre>
        <p className="actions"><Link className="button primary" href={back.href}>I have copied it</Link></p>
      </Page>
    );
  }
  return (
    <Page title="Gateway key" back={back}>
      <Loaded from={gateways}>
        {(list) => {
          const has = list.some((g) => g.site_id === id);
          return (
            <Form submit={has ? "Make a new key" : "Set up the gateway"} save={async () => {
              setKey((await api<{ key: string }>(`/sites/${id}/gateway`, "POST")).key);
            }}>
              {has
                ? <p>The present key stops working at once. Do this when the machine is replaced, or when somebody else may have seen the key.</p>
                : <p>From then on this server leaves the site&apos;s cameras to the machine at the site. Until that machine connects, they show no picture.</p>}
            </Form>
          );
        }}
      </Loaded>
    </Page>
  );
}
