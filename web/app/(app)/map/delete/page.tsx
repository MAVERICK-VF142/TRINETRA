"use client";

import { useSearchParams } from "next/navigation";
import { Form, Page } from "@/components/ui";
import { api } from "@/lib/api";

export default function DeleteMap() {
  const id = useSearchParams().get("id");
  return (
    <Page title="Delete this map?" back={{ href: `/map/?id=${id}`, label: "map" }}>
      <p>The picture and the places of the cameras on it are deleted. The cameras themselves stay.</p>
      <Form submit="Delete map" danger save={() => api(`/plans/${id}`, "DELETE")} then="/map/" />
    </Page>
  );
}
