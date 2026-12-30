"use client";

import { useSearchParams } from "next/navigation";
import { Portrait } from "@/components/people";
import { Form, Loaded, Page } from "@/components/ui";
import { api, type PersonDetail, useApi } from "@/lib/api";
import { when } from "@/lib/format";

export default function Same() {
  const params = useSearchParams();
  const [id, other] = [params.get("id"), params.get("with")];
  const a = useApi<PersonDetail>(id && `/persons/${id}`);
  const b = useApi<PersonDetail>(other && `/persons/${other}`);
  return (
    <Page title="Is this the same person?" back={{ href: `/gods-eye/person/?id=${id}`, label: "person" }}>
      <Loaded from={{ data: a.data && b.data && [a.data, b.data], error: a.error ?? b.error }}>
        {([one, two]) => {
          // Keep the number that was given first.
          const [keep, drop] = one!.number < two!.number ? [one!, two!] : [two!, one!];
          return (
            <>
              <div className="compare">
                {[one!, two!].map((p) => (
                  <section key={p.id}>
                    <h2>Person {p.number}</h2>
                    <ul>{p.path.slice(0, 6).map((s) => (
                      <li key={s.id}><Portrait sighting={s.id} alt="" /><small>{s.camera_name}</small><small>{when(s.started_at)}</small></li>
                    ))}</ul>
                  </section>
                ))}
              </div>
              <Form
                submit="Yes, join them"
                then={`/gods-eye/person/?id=${keep.id}`}
                save={() => api(`/persons/${drop.id}/merge`, "POST", { into_id: keep.id })}
              >
                <p>All sightings will belong to Person {keep.number}. If they are different people, just go back.</p>
              </Form>
            </>
          );
        }}
      </Loaded>
    </Page>
  );
}
