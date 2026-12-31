"use client";

import Link from "next/link";
import type { Export } from "@/lib/api";
import { bytes, clock, when } from "@/lib/format";
import { useMe } from "./shell";

export function SavedList({ exports }: { exports: Export[] }) {
  const { can } = useMe();
  return (
    <ul className="story">
      {exports.map((e) => (
        <li key={e.id}>
          <strong>{e.camera_name}</strong>, {when(e.starts_at)}, from {clock(e.starts_at)} to {clock(e.ends_at)}
          <p>{e.reason}</p>
          <p className="quiet">
            Saved by {e.author}. {e.deleted_after ? `It will be deleted on ${when(e.deleted_after)}.` : "Kept as long as its incident."}
          </p>
          {e.state === "waiting" && <p role="status">Being prepared. This takes a few seconds.</p>}
          {e.detail && <p className="problem">{e.detail}</p>}
          {e.state === "ready" && (
            <>
              <p className="quiet">SHA-256 <span className="hash">{e.sha256}</span></p>
              {can("footage:export") && (
                <p className="actions">
                  <a className="button" href={`/api/v1/exports/${e.id}/file`} download>Download, {bytes(e.size ?? 0)}</a>
                </p>
              )}
            </>
          )}
          {can("footage:export") && <p><Link href={`/recordings/delete/?id=${e.id}`}>Delete this file</Link></p>}
        </li>
      ))}
    </ul>
  );
}
