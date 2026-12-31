"use client";

import { useSearchParams } from "next/navigation";
import { Form, Page } from "@/components/ui";
import { api } from "@/lib/api";

export default function DeleteRule() {
  const id = useSearchParams().get("id");
  return (
    <Page title="Delete this rule?" back={{ href: `/alerts/rules/edit/?id=${id}`, label: "editing" }}>
      <p>It raises no more alerts. The ones it raised before are kept. To pause a rule, turn it off instead.</p>
      <Form submit="Delete rule" danger save={() => api(`/rules/${id}`, "DELETE")} then="/alerts/rules/" />
    </Page>
  );
}
