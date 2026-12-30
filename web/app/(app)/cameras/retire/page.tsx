"use client";

import { useSearchParams } from "next/navigation";
import { Form, Loaded, Page } from "@/components/ui";
import { api, type Camera, useApi } from "@/lib/api";

export default function RetireCamera() {
  const id = useSearchParams().get("id");
  const camera = useApi<Camera>(id && `/cameras/${id}`);
  return (
    <Page title={`Retire ${camera.data?.name ?? "camera"}`} back={{ href: `/cameras/edit/?id=${id}`, label: "editing" }}>
      <Loaded from={camera}>
        {() => (
          <>
            <p>Live video stops for everyone and the stored password is erased. The camera&apos;s history is kept. This cannot be undone; to pause a camera, turn it off instead.</p>
            <Form submit="Retire camera" danger save={() => api(`/cameras/${id}`, "DELETE")} then="/cameras/" />
          </>
        )}
      </Loaded>
    </Page>
  );
}
