"use client";

import { useSearchParams } from "next/navigation";
import { Form, Page } from "@/components/ui";
import { api } from "@/lib/api";

export default function Erase() {
  const id = useSearchParams().get("id");
  return (
    <Page title="Erase this person" back={{ href: `/gods-eye/person/?id=${id}`, label: "person" }}>
      <Form submit="Erase for good" danger then="/gods-eye/" save={() => api(`/persons/${id}`, "DELETE")}>
        <p>Their number, pictures and every sighting will be deleted and cannot be brought back. If the cameras see them again, they get a new number.</p>
      </Form>
    </Page>
  );
}
