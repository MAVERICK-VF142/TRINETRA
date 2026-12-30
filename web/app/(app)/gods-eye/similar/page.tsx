"use client";

import { useSearchParams } from "next/navigation";
import { PersonTile } from "@/components/people";
import { Loaded, Page } from "@/components/ui";
import { type SimilarPerson, useApi } from "@/lib/api";
import { percent } from "@/lib/format";

export default function Similar() {
  const id = useSearchParams().get("id");
  const similar = useApi<SimilarPerson[]>(id && `/persons/${id}/similar`);
  return (
    <Page title="Similar people" back={{ href: `/gods-eye/person/?id=${id}`, label: "person" }}>
      <p>Most alike first. Choose someone to compare the two.</p>
      <Loaded from={similar}>
        {(list) => list.length
          ? <ul className="faces">{list.map((p) => <PersonTile key={p.id} person={p} href={`/gods-eye/same/?id=${id}&with=${p.id}`} note={`${percent(p.score)} alike`} />)}</ul>
          : <p>Nobody else has been seen at this site.</p>}
      </Loaded>
    </Page>
  );
}
