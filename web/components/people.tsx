"use client";

import Link from "next/link";
import { type Camera, type Detections, type PersonSummary, useApi } from "@/lib/api";
import { ago, count, vehicleName } from "@/lib/format";

/** A person's picture. Decorative where the number stands next to it. */
export function Portrait({ sighting, alt = "" }: { sighting: string | null; alt?: string }) {
  // eslint-disable-next-line @next/next/no-img-element
  return <span className="portrait">{sighting && <img src={`/api/v1/sightings/${sighting}/picture`} alt={alt} loading="lazy" />}</span>;
}

export function PersonTile({ person, href, note }: { person: PersonSummary; href: string; note?: string }) {
  return (
    <li>
      <Link href={href}>
        <Portrait sighting={person.picture_of} />
        <strong>Person {person.number}</strong>
      </Link>
      <small>{note ?? `Seen ${ago(person.last_seen)} ago`}</small>
      <small>{count(person.cameras, "camera")}</small>
    </li>
  );
}

/** Outlines of the people and vehicles in the picture, over live video. */
export function Boxes({ camera }: { camera: Camera }) {
  const active = (camera.detect_people || camera.detect_vehicles) && camera.state === "online";
  const { data } = useApi<Detections>(active ? `/cameras/${camera.id}/detections` : null, 400);
  const width = camera.tracks[0]?.width ?? 1280;
  const height = camera.tracks[0]?.height ?? 720;
  if (!active || !data?.boxes.length) return null;
  const size = height / 22;
  return (
    <svg className="boxes" viewBox={`0 0 ${width} ${height}`} role="group" aria-label="People and vehicles in the picture">
      {data.boxes.map(({ box: [x1, y1, x2, y2], sighting_id, kind, vehicle, person }) => {
        const shape = (
          <>
            <rect x={x1 * width} y={y1 * height} width={(x2 - x1) * width} height={(y2 - y1) * height} />
            <text x={x1 * width} y={Math.max(size, y1 * height - size / 3)} fontSize={size}>{person ? `Person ${person.number}` : kind === "vehicle" ? vehicleName({ type: vehicle }) : "Person"}</text>
          </>
        );
        return person
          ? <Link key={sighting_id} href={`/gods-eye/person/?id=${person.id}`}>{shape}</Link>
          : <g key={sighting_id}>{shape}</g>;
      })}
    </svg>
  );
}
