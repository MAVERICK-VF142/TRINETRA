"use client";

import { useSearchParams } from "next/navigation";
import { useMe } from "@/components/shell";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Deleted, type Site, useApi } from "@/lib/api";
import { bytes, when } from "@/lib/format";

const WHY: Record<Deleted["because"], string> = {
  expired: "Its time was over",
  no_alert: "No alert at that time",
  space: "The disk was nearly full",
  missing: "Removed outside TRINETRA",
};

export default function SiteRecordings() {
  const id = useSearchParams().get("id");
  const { can } = useMe();
  const site = useApi<Site>(id && `/sites/${id}`);
  const deleted = useApi<Deleted[]>(id && `/sites/${id}/deleted-footage`);
  const back = `/sites/view/?id=${id}`;
  return (
    <Page title="How long footage is kept" back={{ href: back, label: site.data?.name ?? "site" }}>
      <Loaded from={site}>
        {(s) => can("site:manage") ? (
          <Form submit="Save" then={back} save={(v) => api(`/sites/${id}/footage-keep`, "PUT", { days: Number(v.days) })}>
            <p>Keep it only as long as you need. A shorter time also deletes older footage that is already there, within seconds.</p>
            <Field label="Days" hint="From 1 to 365."><input name="days" type="number" min={1} max={365} required defaultValue={s.footage_keep_days} /></Field>
          </Form>
        ) : <p>{s.footage_keep_days} days.</p>}
      </Loaded>
      <h2>What was deleted</h2>
      <Loaded from={deleted}>
        {(list) => list.length === 0 ? <p>Nothing in the last 90 days.</p> : (
          <table>
            <thead><tr><th>Deleted on</th><th>Camera</th><th>Why</th><th>Recorded</th><th>Size</th></tr></thead>
            <tbody>
              {list.map((d) => (
                <tr key={d.day + d.camera_name + d.because}>
                  <td>{d.day}</td><td>{d.camera_name}</td><td>{WHY[d.because]}</td><td>{when(d.oldest)} to {when(d.newest)}</td><td>{bytes(d.size)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Loaded>
    </Page>
  );
}
