"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMe } from "@/components/shell";
import { Loaded, Page } from "@/components/ui";
import { useApi, type VehicleDetail } from "@/lib/api";
import { recordingAt, vehicleName, when } from "@/lib/format";

export default function VehiclePage() {
  const id = useSearchParams().get("id");
  const { can } = useMe();
  const vehicle = useApi<VehicleDetail>(id && `/vehicles/${id}`);
  const v = vehicle.data;
  return (
    <Page
      title={v ? v.plate ?? vehicleName(v) : "Vehicle"}
      back={{ href: "/vehicles/", label: "vehicles" }}
      actions={v?.plate && can("reid:manage") && <Link className="button" href={`/vehicles/erase/?id=${id}`}>Erase this plate</Link>}
    >
      <Loaded from={vehicle}>
        {(one) => (
          <>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            {one.has_picture && <span className="still"><img src={`/api/v1/vehicles/${one.id}/picture`} alt={`${vehicleName(one)} on ${one.camera_name}`} /></span>}
            <p>
              {vehicleName(one)} on <Link href={`/live/camera/?id=${one.camera_id}`}>{one.camera_name}</Link>, {when(one.started_at)}.{" "}
              {one.plate ? "Compare the plate with the picture: it can be misread." : "Its number plate was not read, so it cannot be followed to other cameras."}
            </p>
            {can("footage:view") && <p><Link className="button" href={recordingAt(one.camera_id, one.started_at)}>Watch the recording</Link></p>}
            {one.plate && (
              <>
                <h2>Where this plate was seen</h2>
                <ol className="plain">
                  {one.path.map((p) => (
                    <li key={p.id}>
                      {when(p.started_at)}, {p.id === one.id ? <strong>{p.camera_name}</strong> : <Link href={`/vehicles/view/?id=${p.id}`}>{p.camera_name}</Link>}
                      {p.plate !== one.plate && `, read as ${p.plate}`}
                    </li>
                  ))}
                </ol>
              </>
            )}
          </>
        )}
      </Loaded>
    </Page>
  );
}
