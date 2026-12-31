"use client";

import { SavedList } from "@/components/saved";
import { Loaded, Page } from "@/components/ui";
import { type Export, useApi } from "@/lib/api";

export default function Saved() {
  const saved = useApi<Export[]>("/exports", 3000);
  return (
    <Page title="Saved files" back={{ href: "/recordings/", label: "recordings" }}>
      <p>Footage that was taken out of the system. If a copy gives the same SHA-256 as shown here, it was not changed.</p>
      <Loaded from={saved}>
        {(list) => list.length ? <SavedList exports={list} /> : <p>Nothing saved. Open a recording and choose Save this as a file.</p>}
      </Loaded>
    </Page>
  );
}
