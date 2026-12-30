"use client";

import { useSearchParams } from "next/navigation";
import { Portrait } from "@/components/people";
import { Form, Page } from "@/components/ui";
import { api, type PersonSummary } from "@/lib/api";

export default function Split() {
  const params = useSearchParams();
  const sighting = params.get("sighting");
  return (
    <Page title="This is someone else" back={{ href: `/gods-eye/person/?id=${params.get("id")}`, label: "person" }}>
      <Portrait sighting={sighting} alt="The sighting to separate" />
      <Form
        submit="Give them a new number"
        then={(p) => `/gods-eye/person/?id=${(p as PersonSummary).id}`}
        save={() => api<PersonSummary>(`/sightings/${sighting}/split`, "POST")}
      >
        <p>This sighting will be separated and become a new person.</p>
      </Form>
    </Page>
  );
}
