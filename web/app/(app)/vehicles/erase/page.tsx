"use client";

import { useSearchParams } from "next/navigation";
import { Form, Page } from "@/components/ui";
import { api } from "@/lib/api";

export default function ErasePlate() {
  const id = useSearchParams().get("id");
  return (
    <Page title="Erase this plate" back={{ href: `/vehicles/view/?id=${id}`, label: "vehicle" }}>
      <Form submit="Erase for good" danger then="/vehicles/" save={() => api(`/vehicles/${id}/plate`, "DELETE")}>
        <p>The plate and its pictures will be deleted everywhere at this site, also from alerts. It stays on record that a vehicle was there. If the cameras see it again, the plate is read again.</p>
      </Form>
    </Page>
  );
}
