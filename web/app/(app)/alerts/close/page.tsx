"use client";

import { useSearchParams } from "next/navigation";
import { Field, Form, Page } from "@/components/ui";
import { api } from "@/lib/api";

export default function CloseAlert() {
  const id = useSearchParams().get("id");
  return (
    <Page title="Close alert" back={{ href: `/alerts/view/?id=${id}`, label: "alert" }}>
      <Form submit="Close alert" then="/alerts/" save={(v) => api(`/alerts/${id}/close`, "POST", { outcome: v.outcome, note: v.note || null })}>
        <fieldset>
          <legend>What was it?</legend>
          <label className="check"><input type="radio" name="outcome" value="real" required /> Real, and dealt with</label>
          <label className="check"><input type="radio" name="outcome" value="false_alarm" /> A false alarm</label>
        </fieldset>
        <Field label="Note" hint="Optional."><textarea name="note" rows={3} maxLength={2000} /></Field>
        <p className="quiet">False alarms are counted for each rule, so that bad rules can be found and fixed.</p>
      </Form>
    </Page>
  );
}
