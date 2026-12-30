"use client";

import { useSearchParams } from "next/navigation";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Site, useApi } from "@/lib/api";

export default function Networks() {
  const id = useSearchParams().get("id");
  const site = useApi<Site>(id && `/sites/${id}`);
  const back = `/sites/view/?id=${id}`;
  return (
    <Page title="Approved camera networks" back={{ href: back, label: site.data?.name ?? "site" }}>
      <p>Approve only networks you own or have permission to use. Cameras can be searched for and added only here. Removing a network stops its cameras.</p>
      <Loaded from={site}>
        {(s) => (
          <Form
            submit="Save networks"
            then={back}
            save={(v) => api(`/sites/${id}/authorized-networks`, "PUT", {
              networks: v.networks!.split(/[\s,]+/).filter(Boolean),
              justification: v.justification,
            })}
          >
            <Field label="Networks" hint="One per line. 192.168.1.0/24 covers every address starting with 192.168.1.">
              <textarea name="networks" rows={4} defaultValue={s.authorized_networks.join("\n")} placeholder="192.168.1.0/24" />
            </Field>
            <Field label="Why these are allowed" hint="Kept in the activity log.">
              <input name="justification" required minLength={10} maxLength={500} placeholder="Our own camera network" />
            </Field>
          </Form>
        )}
      </Loaded>
    </Page>
  );
}
