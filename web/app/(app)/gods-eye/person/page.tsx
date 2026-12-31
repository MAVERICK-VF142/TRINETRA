"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Portrait } from "@/components/people";
import { useMe } from "@/components/shell";
import { Loaded, Page } from "@/components/ui";
import { type PersonDetail, type Sighting, useApi } from "@/lib/api";
import { clock, count, lasted, percent, recordingAt, when } from "@/lib/format";

/** One row per camera and one mark per sighting, so the way through the site reads left to right. */
function Journey({ path }: { path: Sighting[] }) {
  const start = Math.min(...path.map((s) => Date.parse(s.started_at)));
  const end = Math.max(...path.map((s) => Date.parse(s.ended_at)));
  const span = Math.max(end - start, 1000);
  const cameras = [...new Map(path.map((s) => [s.camera_id, s.camera_name]))];
  return (
    <>
      <ol className="journey">
        {cameras.map(([id, name]) => (
          <li key={id}>
            <Link href={`/live/camera/?id=${id}`}>{name}</Link>
            <div className="lane">
              {path.filter((s) => s.camera_id === id).map((s) => (
                <a
                  key={s.id}
                  href={`#${s.id}`}
                  aria-label={`${name}, ${clock(s.started_at)}`}
                  style={{
                    left: `min(${((Date.parse(s.started_at) - start) / span) * 100}%, 100% - 8px)`,
                    width: `${((Date.parse(s.ended_at) - Date.parse(s.started_at)) / span) * 100}%`,
                  }}
                />
              ))}
            </div>
          </li>
        ))}
      </ol>
      <div className="scale lanes"><span>{clock(new Date(start).toISOString())}</span><span>{clock(new Date(end).toISOString())}</span></div>
    </>
  );
}

function reason(s: Sighting, first: boolean) {
  if (s.corrected) return "Confirmed by an operator";
  if (s.match_score !== null) return `${percent(s.match_score)} alike`;
  return first ? "First time seen" : "New";
}

export default function PersonPage() {
  const id = useSearchParams().get("id");
  const { can } = useMe();
  // Not reloaded by itself: every look at a person is recorded in the activity log.
  const person = useApi<PersonDetail>(id && `/persons/${id}`);
  const p = person.data;
  return (
    <Page
      title={p ? `Person ${p.number}` : "Person"}
      back={{ href: "/gods-eye/", label: "God's Eye" }}
      actions={
        <>
          <button type="button" onClick={() => void person.reload()}>Update</button>
          <Link className="button primary" href={`/gods-eye/similar/?id=${id}`}>Find similar people</Link>
        </>
      }
    >
      <Loaded from={person}>
        {(one) => (
          <>
            <p>Seen {count(one.sightings, "time")} on {count(one.cameras, "camera")}, from {when(one.first_seen)} to {when(one.last_seen)}.</p>
            <Journey path={one.path} />
            <h2>Sightings</h2>
            <ol className="sightings">
              {one.path.map((s, i) => (
                <li key={s.id} id={s.id}>
                  <Portrait sighting={s.id} alt={`Person ${one.number} on ${s.camera_name}`} />
                  <div>
                    <strong>{s.camera_name}</strong>
                    <p>{when(s.started_at)}, for {lasted(s.started_at, s.ended_at)}</p>
                    <p className="quiet">{reason(s, i === 0)}</p>
                    {can("footage:view") && <p><Link href={recordingAt(s.camera_id, s.started_at, 3)}>Watch the recording</Link></p>}
                    {s.suggested_person && (
                      <p><Link href={`/gods-eye/same/?id=${one.id}&with=${s.suggested_person.id}`}>May be Person {s.suggested_person.number}</Link> <span className="quiet">{percent(s.suggested_score!)} alike</span></p>
                    )}
                    {one.path.length > 1 && <p><Link href={`/gods-eye/split/?id=${one.id}&sighting=${s.id}`}>This is someone else</Link></p>}
                  </div>
                </li>
              ))}
            </ol>
            <p className="quiet">People are matched by how they look, mainly their clothes. Matches can be wrong: check the pictures before acting on them.</p>
            {can("reid:manage") && <p className="apart"><Link href={`/gods-eye/erase/?id=${id}`}>Erase this person</Link></p>}
          </>
        )}
      </Loaded>
    </Page>
  );
}
