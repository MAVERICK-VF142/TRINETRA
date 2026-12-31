"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { RuleForm } from "@/components/rule-form";
import { Loaded, Page } from "@/components/ui";
import { type Camera, useApi } from "@/lib/api";

export default function NewRule() {
  const id = useSearchParams().get("camera");
  const cameras = useApi<Camera[]>("/cameras?limit=1000", 5000);
  const camera = cameras.data?.find((c) => c.id === id);
  return (
    <Page title={camera ? `Add a rule for ${camera.name}` : "Which camera is it for?"} back={{ href: `/alerts/rules/${id ? `?camera=${id}` : ""}`, label: "alert rules" }}>
      <Loaded from={cameras}>
        {(list) => camera ? <RuleForm camera={camera} /> : list.length
          ? <ul className="plain">{list.map((c) => <li key={c.id}><Link href={`/alerts/rules/new/?camera=${c.id}`}>{c.name}</Link></li>)}</ul>
          : <p>Add a camera first.</p>}
      </Loaded>
    </Page>
  );
}
