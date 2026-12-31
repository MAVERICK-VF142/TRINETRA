"use client";

import { useSearchParams } from "next/navigation";
import { Field, Form, Page } from "@/components/ui";
import { api } from "@/lib/api";

export default function CloseIncident() {
  const id = useSearchParams().get("id");
  const back = `/incidents/view/?id=${id}`;
  return (
    <Page title="Close incident" back={{ href: back, label: "incident" }}>
      <p>After it is closed, it is deleted together with its alerts when the site&apos;s time limit for alerts has passed.</p>
      <Form submit="Close incident" then={back} save={(v) => api(`/incidents/${id}/close`, "POST", { summary: v.summary })}>
        <Field label="How it ended"><textarea name="summary" rows={4} required maxLength={5000} /></Field>
      </Form>
    </Page>
  );
}
