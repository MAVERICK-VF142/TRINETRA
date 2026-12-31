"use client";

import { useSearchParams } from "next/navigation";
import { Form, Page } from "@/components/ui";
import { api } from "@/lib/api";

export default function DeleteSaved() {
  const id = useSearchParams().get("id");
  return (
    <Page title="Delete this file?" back={{ href: "/recordings/saved/", label: "saved files" }}>
      <p>Copies that people already downloaded are not affected. The recording itself stays until its time is over.</p>
      <Form submit="Delete file" danger save={() => api(`/exports/${id}`, "DELETE")} then="/recordings/saved/" />
    </Page>
  );
}
