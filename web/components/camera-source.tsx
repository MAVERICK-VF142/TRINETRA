"use client";

import { useState } from "react";
import { Field } from "./ui";

const KINDS = {
  onvif: "Most IP cameras (ONVIF)",
  vendor: "Hikvision, Dahua or Axis, including recorders",
  rtsp: "RTSP address",
  usb: "USB camera on the server",
  file: "Video file, for testing",
};
export type Kind = keyof typeof KINDS;

export function sourceFrom(v: Record<string, string>) {
  const login = { username: v.username || null, password: v.password || null };
  const port = v.port ? Number(v.port) : undefined;
  switch (v.kind as Kind) {
    case "onvif": return { type: "onvif", host: v.host, port, profile_token: v.profile || null, ...login };
    case "vendor":
      return { type: "vendor", vendor: v.vendor, host: v.host, port, channel: Number(v.channel), stream: v.stream, ...login };
    case "rtsp": return { type: "rtsp", url: v.url, ...login };
    case "usb": return { type: "usb", device: v.device };
    case "file": return { type: "file", filename: v.filename };
  }
}

export function SourceFields({ initial }: { initial?: { kind?: Kind; host?: string; port?: string } }) {
  const [kind, setKind] = useState<Kind>(initial?.kind ?? "onvif");
  const network = kind === "onvif" || kind === "vendor";
  return (
    <>
      <Field label="How it connects">
        <select name="kind" value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          {Object.entries(KINDS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
      </Field>
      {kind === "vendor" && (
        <Field label="Manufacturer">
          <select name="vendor">
            <option value="hikvision">Hikvision</option>
            <option value="dahua">Dahua</option>
            <option value="axis">Axis</option>
          </select>
        </Field>
      )}
      {network && (
        <div className="pair">
          <Field label="IP address"><input name="host" required defaultValue={initial?.host} placeholder="192.168.1.20" /></Field>
          <Field label="Port" key={kind}>
            <input name="port" type="number" min={1} max={65535} defaultValue={initial?.port ?? (kind === "onvif" ? 80 : 554)} required />
          </Field>
        </div>
      )}
      {kind === "onvif" && (
        <Field label="Video profile" hint="Leave empty to use the camera's first profile.">
          <input name="profile" />
        </Field>
      )}
      {kind === "vendor" && (
        <div className="pair">
          <Field label="Channel" hint="1 for a single camera."><input name="channel" type="number" min={1} max={256} defaultValue={1} required /></Field>
          <Field label="Quality">
            <select name="stream"><option value="main">Full</option><option value="sub">Reduced, uses less network</option></select>
          </Field>
        </div>
      )}
      {kind === "rtsp" && (
        <Field label="RTSP address" hint="Use the camera's IP address, not a name.">
          <input name="url" required placeholder="rtsp://192.168.1.20:554/stream" />
        </Field>
      )}
      {(network || kind === "rtsp") && (
        <div className="pair">
          <Field label="Camera user name"><input name="username" autoComplete="off" /></Field>
          <Field label="Camera password" hint="Stored encrypted and never shown again."><input name="password" type="password" autoComplete="new-password" /></Field>
        </div>
      )}
      {kind === "usb" && <Field label="Device"><input name="device" required defaultValue="/dev/video0" /></Field>}
      {kind === "file" && (
        <Field label="File name" hint="An mp4, mkv or ts file in the server's media files folder. It plays on repeat.">
          <input name="filename" required placeholder="sample.mp4" />
        </Field>
      )}
    </>
  );
}
