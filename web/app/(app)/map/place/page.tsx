"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Field, Form, Loaded, Page } from "@/components/ui";
import { api, type Camera, type Plan, useApi } from "@/lib/api";

function Placing({ plan, cameras, reload }: { plan: Plan; cameras: Camera[]; reload: () => Promise<void> }) {
  const spot = (id: string) => plan.cameras.find((c) => c.camera_id === id);
  const start = cameras.find((c) => !spot(c.id)) ?? cameras[0]!;
  const [id, setId] = useState(start.id);
  const [at, setAt] = useState<{ x: number; y: number } | undefined>(spot(start.id));
  const [saved, setSaved] = useState("");
  const name = (camera: string) => cameras.find((c) => c.id === camera)?.name;
  const put = (x: number, y: number) => {
    const fit = (n: number) => Math.min(1, Math.max(0, Math.round((n || 0) * 1000) / 1000));
    setAt({ x: fit(x), y: fit(y) });
    setSaved("");
  };
  const store = async (body: object, done: string) => {
    await api(`/cameras/${id}/position`, "PUT", body);
    await reload();
    setSaved(done);
  };
  return (
    <>
      <p>Choose a camera, then click where it stands.</p>
      <div className="plan placing">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={`/api/v1/plans/${plan.id}/image`}
          alt={`Plan, ${plan.name}`}
          onClick={(e) => {
            const box = e.currentTarget.getBoundingClientRect();
            put((e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height);
          }}
        />
        {plan.cameras.filter((c) => c.camera_id !== id).map((c) => (
          <span key={c.camera_id} className="pin" style={{ left: `${c.x * 100}%`, top: `${c.y * 100}%` }}>{name(c.camera_id)}</span>
        ))}
        {at && <span className="pin alarm" style={{ left: `${at.x * 100}%`, top: `${at.y * 100}%` }}>{name(id)}</span>}
      </div>
      <Form submit="Save place" save={() => store({ plan_id: plan.id, ...at }, `${name(id)} is placed.`)}>
        <Field label="Camera">
          <select value={id} onChange={(e) => { setId(e.target.value); setAt(spot(e.target.value)); setSaved(""); }}>
            {cameras.map((c) => <option key={c.id} value={c.id}>{c.name}{spot(c.id) ? " (placed)" : ""}</option>)}
          </select>
        </Field>
        <div className="pair">
          <Field label="Percent from the left"><input type="number" min={0} max={100} step={0.1} required value={at ? Math.round(at.x * 1000) / 10 : ""} onChange={(e) => put(Number(e.target.value) / 100, at?.y ?? 0.5)} /></Field>
          <Field label="Percent from the top"><input type="number" min={0} max={100} step={0.1} required value={at ? Math.round(at.y * 1000) / 10 : ""} onChange={(e) => put(at?.x ?? 0.5, Number(e.target.value) / 100)} /></Field>
        </div>
        {saved && <p role="status">{saved}</p>}
      </Form>
      {spot(id) && (
        <div className="apart">
          <Form submit={`Take ${name(id)} off the map`} save={async () => { await store({ plan_id: null }, `${name(id)} is off the map.`); setAt(undefined); }} />
        </div>
      )}
    </>
  );
}

export default function PlaceCameras() {
  const id = useSearchParams().get("id");
  const plans = useApi<Plan[]>("/plans");
  const cameras = useApi<Camera[]>("/cameras?limit=1000");
  const plan = plans.data?.find((p) => p.id === id);
  return (
    <Page title={plan ? `Place cameras on ${plan.name}` : "Place cameras"} back={{ href: `/map/?id=${id}`, label: "map" }}>
      <Loaded from={{ data: plans.data && cameras.data, error: plans.error ?? cameras.error }}>
        {(list) => {
          const here = list.filter((c) => c.site_id === plan?.site_id);
          if (!plan) return <p>This map no longer exists.</p>;
          return here.length ? <Placing plan={plan} cameras={here} reload={plans.reload} /> : <p>This site has no cameras yet.</p>;
        }}
      </Loaded>
    </Page>
  );
}
