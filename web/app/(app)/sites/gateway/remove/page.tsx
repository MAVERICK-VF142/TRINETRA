"use client";

import { useSearchParams } from "next/navigation";
import { Form, Page } from "@/components/ui";
import { api } from "@/lib/api";

export default function RemoveGateway() {
  const id = useSearchParams().get("id");
  return (
    <Page title="Remove the gateway?" back={{ href: `/sites/gateway/?id=${id}`, label: "gateway" }}>
      <p>Its key stops working, and this server connects to the site&apos;s cameras itself again. Alerts and people that have already arrived stay.</p>
      <p>Recordings that are kept on that machine can no longer be watched here.</p>
      <Form submit="Remove the gateway" danger save={() => api(`/sites/${id}/gateway`, "DELETE")} then={`/sites/gateway/?id=${id}`} />
    </Page>
  );
}
