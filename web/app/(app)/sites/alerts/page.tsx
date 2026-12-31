"use client";

import { useSearchParams } from "next/navigation";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Site, useApi } from "@/lib/api";

export default function AlertKeep() {
  const id = useSearchParams().get("id");
  const site = useApi<Site>(id && `/sites/${id}`);
  const back = `/sites/view/?id=${id}`;
  return (
    <Page title="How long alerts are kept" back={{ href: back, label: site.data?.name ?? "site" }}>
      <p>Alerts have pictures of people, so they are not kept forever. An incident stays while it is open; after it is closed, the same limit applies to it and its alerts.</p>
      <Loaded from={site}>
        {(s) => (
          <Form submit="Save" then={back} save={(v) => api(`/sites/${id}/alert-keep`, "PUT", { days: Number(v.days) })}>
            <Field label="Days" hint="From 1 to 365."><input name="days" type="number" min={1} max={365} required defaultValue={s.alert_keep_days} /></Field>
          </Form>
        )}
      </Loaded>
    </Page>
  );
}
