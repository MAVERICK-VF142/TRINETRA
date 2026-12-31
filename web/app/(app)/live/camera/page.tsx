"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useRef } from "react";
import { Recording } from "@/components/recording-state";
import { Boxes } from "@/components/people";
import { Player } from "@/components/player";
import { useMe } from "@/components/shell";
import { Strip, StripScale } from "@/components/strip";
import { Loaded, Page, State } from "@/components/ui";
import { type Camera, type CameraState, type Timeline, useApi } from "@/lib/api";
import { STATE_LABEL, when } from "@/lib/format";

export default function CameraPage() {
  const id = useSearchParams().get("id");
  const { can } = useMe();
  const frame = useRef<HTMLDivElement>(null);
  const camera = useApi<Camera>(id && `/cameras/${id}`, 5000);
  const timeline = useApi<Timeline>(id && `/cameras/timeline?camera_id=${id}`, 30000);
  const history = useApi<{ at: string; state: CameraState; detail: string | null }[]>(id && `/cameras/${id}/history?limit=20`, 30000);
  const c = camera.data;
  return (
    <Page
      title={c?.name ?? "Camera"}
      back={can("camera:view_live") ? { href: "/live/", label: "live" } : { href: "/cameras/", label: "cameras" }}
      actions={
        <>
          {can("camera:view_live") && <button type="button" onClick={() => void frame.current?.requestFullscreen()}>Full screen</button>}
          {can("footage:view") && <Link className="button" href={`/recordings/?camera=${id}`}>Recordings</Link>}
          {can("alert:handle") && <Link className="button" href={`/alerts/rules/?camera=${id}`}>Alert rules</Link>}
          {can("camera:manage") && <Link className="button" href={`/cameras/edit/?id=${id}`}>Edit camera</Link>}
        </>
      }
    >
      <Loaded from={camera}>
        {(cam) => (
          <>
            {can("camera:view_live") && <div className="single" ref={frame}><Player camera={cam}><Boxes camera={cam} /></Player></div>}
            <p className="facts">
              <State state={cam.state} />
              <Recording camera={cam} />
              {cam.state_detail && <span>{cam.state_detail}</span>}
              {cam.tracks[0] && <span>{cam.tracks[0].codec}{cam.tracks[0].width && `, ${cam.tracks[0].width} by ${cam.tracks[0].height}`}</span>}
              {cam.detect_people && <span>Finds people</span>}
              {cam.detect_vehicles && <span>Finds vehicles</span>}
              {cam.vendor && <span>{cam.vendor}</span>}
              {cam.source_host && <span>{cam.source_host}</span>}
            </p>
            {cam.tracks[0]?.codec === "H265" && (
              <p className="problem">This camera sends H.265, which many browsers cannot play. If there is no picture, set the camera to H.264.</p>
            )}
            <h2>Last 24 hours</h2>
            <Strip timeline={timeline.data} id={cam.id} />
            <StripScale hours={24} />
          </>
        )}
      </Loaded>
      {!!history.data?.length && (
        <>
          <h2>Changes</h2>
          <table>
            <thead><tr><th>When</th><th>State</th><th>Reason</th></tr></thead>
            <tbody>
              {history.data.map((h) => (
                <tr key={h.at + h.state}><td>{when(h.at)}</td><td>{STATE_LABEL[h.state]}</td><td>{h.detail}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Page>
  );
}
