"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Location, useApi } from "@/lib/api";

const PARENTS: Record<Location["kind"], Location["kind"][]> = { building: [], floor: ["building"], zone: ["building", "floor"] };

export default function NewLocation() {
  const id = useSearchParams().get("id");
  const all = useApi<Location[]>(id && `/sites/${id}/locations`);
  const [kind, setKind] = useState<Location["kind"]>("building");
  const back = `/sites/view/?id=${id}`;
  return (
    <Page title="Add a place" back={{ href: back, label: "site" }}>
      <Loaded from={all}>
        {(list) => {
          const parents = list.filter((l) => PARENTS[kind].includes(l.kind));
          return (
            <Form submit="Add place" then={back} save={(v) => api(`/sites/${id}/locations`, "POST", { kind, name: v.name, parent_id: v.parent || null })}>
              <Field label="Type">
                <select value={kind} onChange={(e) => setKind(e.target.value as Location["kind"])}>
                  <option value="building">Building</option>
                  <option value="floor">Floor</option>
                  <option value="zone">Zone, such as a car park or lobby</option>
                </select>
              </Field>
              <Field label="Name"><input name="name" required maxLength={120} /></Field>
              {kind !== "building" && (
                <Field label="Inside" hint={kind === "floor" && !parents.length ? "Add a building first." : undefined}>
                  <select name="parent" required={kind === "floor"}>
                    {kind === "zone" && <option value="">The site itself</option>}
                    {parents.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select>
                </Field>
              )}
            </Form>
          );
        }}
      </Loaded>
    </Page>
  );
}
