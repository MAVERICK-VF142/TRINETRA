"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { FootagePlayer } from "@/components/footage-player";
import { useMe } from "@/components/shell";
import { Field, Loaded, Page } from "@/components/ui";
import { type Alert, type Camera, type Service, type Span, useApi } from "@/lib/api";
import { clock, localInput, recordingAt } from "@/lib/format";

const HOUR = 3600_000;
const date = new Intl.DateTimeFormat(undefined, { dateStyle: "full" });

function dayOf(ms: number) {
  const start = new Date(ms);
  start.setHours(0, 0, 0, 0);
  const end = new Date(start);
  end.setDate(end.getDate() + 1); // not always 24 hours
  return [start.getTime(), end.getTime()] as const;
}

function Watch({ camera, asked }: { camera: Camera; asked: number | null }) {
  const router = useRouter();
  const { can } = useMe();
  const [now] = useState(() => Date.now());
  const [start, end] = dayOf(asked ?? now);
  const span = useApi<Span[]>(`/cameras/${camera.id}/footage?${new URLSearchParams({ start: new Date(start).toISOString(), end: new Date(end).toISOString() })}`, 15000);
  const alerts = useApi<Alert[]>(can("alert:handle") ? `/alerts?state=all&limit=200&camera_id=${camera.id}` : null);
  const [playing, setPlaying] = useState<number | null>(null);
  useEffect(() => setPlaying(null), [asked]);
  const place = (ms: number) => `${Math.min(100, Math.max(0, ((ms - start) / (end - start)) * 100))}%`;
  const go = (ms: number) => router.push(`/recordings/?camera=${camera.id}&at=${encodeURIComponent(new Date(ms).toISOString())}`);
  const today = alerts.data?.filter((a) => Date.parse(a.first_at) >= start && Date.parse(a.first_at) < end) ?? [];
  const at = playing ?? asked;
  return (
    <>
      {asked !== null && <div className="single"><FootagePlayer camera={camera} at={asked} until={Math.min(asked + HOUR, now + HOUR)} onTime={setPlaying} /></div>}
      {at !== null && <p className="facts"><strong>{clock(new Date(at).toISOString())}</strong>{can("footage:export") && <Link href={`/recordings/save/?camera=${camera.id}&at=${encodeURIComponent(new Date(at).toISOString())}`}>Save this as a file</Link>}</p>}
      <h2>{date.format(start)}</h2>
      <Loaded from={span}>
        {(spans) => (
          <>
            {spans.length ? <p>Click a time to watch. Green means there is footage{today.length > 0 && ", and red marks are alerts"}.</p> : <p>Nothing was recorded on this day, or it has been deleted.</p>}
            {/* The form below does the same without a mouse. */}
            <div className="day" onClick={(e) => {
              if (e.target instanceof HTMLAnchorElement) return;
              const box = e.currentTarget.getBoundingClientRect();
              go(start + ((e.clientX - box.left) / box.width) * (end - start));
            }}>
              {spans.map((s) => (
                <i key={s.start} title={`${clock(s.start)} to ${clock(s.end)}`} style={{ left: place(Date.parse(s.start)), width: `${((Math.min(end, Date.parse(s.end)) - Math.max(start, Date.parse(s.start))) / (end - start)) * 100}%` }} />
              ))}
              {today.map((a) => <Link key={a.id} href={recordingAt(camera.id, a.first_at)} aria-label={`Alert: ${a.rule_name}, ${clock(a.first_at)}`} title={`${a.rule_name}, ${clock(a.first_at)}`} style={{ left: place(Date.parse(a.first_at)) }} />)}
              {at !== null && <span className="now" style={{ left: place(at) }} />}
            </div>
            <div className="scale" aria-hidden="true"><span>Midnight</span><span>Noon</span><span>Midnight</span></div>
          </>
        )}
      </Loaded>
      <form className="inline" key={asked} onSubmit={(e) => { e.preventDefault(); go(new Date(String(new FormData(e.currentTarget).get("time"))).getTime()); }}>
        <Field label="Go to"><input name="time" type="datetime-local" step={1} required max={localInput(now + HOUR)} defaultValue={localInput(asked ?? now - 60_000)} /></Field>
        <button type="submit" className="primary">Watch</button>
      </form>
      <nav className="pager" aria-label="Days">
        <button type="button" onClick={() => go(start - 12 * HOUR)}>Day before</button>
        {end < now && <button type="button" onClick={() => go(Math.min(now - 60_000, end + 12 * HOUR))}>Day after</button>}
      </nav>
    </>
  );
}

export default function Recordings() {
  const params = useSearchParams();
  const { can } = useMe();
  const id = params.get("camera");
  const at = Date.parse(params.get("at") ?? "");
  const cameras = useApi<Camera[]>("/cameras?limit=1000&include_retired=true");
  const services = useApi<Service[]>("/system/services", 10000);
  const recorder = services.data?.find((s) => s.name === "recorder");
  const camera = cameras.data?.find((c) => c.id === id);
  const wanted = cameras.data?.some((c) => c.record_mode !== "off" && c.enabled);
  const problem = !services.data || !wanted ? null
    : !recorder?.alive ? "The recorder is not running on the server, so new footage is not listed and old footage is not deleted on time."
      : recorder.detail.failed_deletes ? "Some old footage could not be deleted. Check the recordings folder on the server."
        : recorder.detail.low_space ? `The disk is nearly full (${recorder.detail.free_gb} GB free), so the oldest footage is deleted early.`
          : null;
  return (
    <Page
      title={camera ? `Recordings from ${camera.name}` : "Recordings"}
      back={camera && { href: "/recordings/", label: "all recordings" }}
      actions={<Link className="button" href="/recordings/saved/">Saved files</Link>}
    >
      {problem && <p role="alert" className="problem">{problem}</p>}
      <Loaded from={cameras}>
        {(list) => camera ? <Watch camera={camera} asked={Number.isNaN(at) ? null : at} /> : (
          <>
            {!wanted && <p className="problem">No camera is recording. {can("camera:manage") ? "Open a camera, choose Edit camera, and set Recording." : "An administrator can turn it on."}</p>}
            <table>
              <thead><tr><th>Camera</th><th>Recording</th></tr></thead>
              <tbody>
                {list.map((c) => (
                  <tr key={c.id}>
                    <td><Link href={`/recordings/?camera=${c.id}`}>{c.name}</Link></td>
                    <td className="wrap">{c.state === "retired" ? "Retired" : c.record_mode === "off" ? "Off" : c.recording ? (c.record_mode === "always" ? "Everything" : "Around alerts") : "On, but no footage is arriving"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Loaded>
    </Page>
  );
}
