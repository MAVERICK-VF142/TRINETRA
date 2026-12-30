import type { CameraState, Role } from "./api";

export const STATE_LABEL: Record<CameraState, string> = {
  pending: "Waiting to start",
  connecting: "Connecting",
  online: "Online",
  stalled: "No picture",
  offline: "Offline",
  blocked: "Blocked",
  error: "Error",
  unknown: "Unknown",
  disabled: "Turned off",
  retired: "Retired",
};

export type Tone = "good" | "wait" | "bad" | "none";
export const STATE_TONE: Record<CameraState, Tone> = {
  online: "good",
  pending: "wait",
  connecting: "wait",
  stalled: "wait",
  offline: "bad",
  blocked: "bad",
  error: "bad",
  unknown: "none",
  disabled: "none",
  retired: "none",
};

export const ROLES: Record<Role, { label: string; about: string }> = {
  super_admin: { label: "Super administrator", about: "Runs the whole installation" },
  org_admin: { label: "Organisation administrator", about: "Manages every site, camera and person" },
  site_admin: { label: "Site administrator", about: "Manages cameras at chosen sites" },
  operator: { label: "Security operator", about: "Watches cameras and follows people at chosen sites" },
  auditor: { label: "Auditor", about: "Reads the activity log; cannot watch video" },
  viewer: { label: "Viewer", about: "Watches cameras at chosen sites" },
};
export const ORG_WIDE: Role[] = ["super_admin", "org_admin", "auditor"];

const time = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
export const when = (iso: string) => time.format(new Date(iso));

export function ago(iso: string): string {
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  if (s < 60) return "less than a minute";
  const [n, unit] =
    s < 3600 ? [s / 60, "minute"] : s < 86400 ? [s / 3600, "hour"] : [s / 86400, "day"];
  const whole = Math.floor(n as number);
  return `${whole} ${unit}${whole === 1 ? "" : "s"}`;
}

const seconds = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
export const clock = (iso: string) => seconds.format(new Date(iso));
export const percent = (score: number) => `${Math.round(score * 100)}%`;
export function lasted(from: string, to: string): string {
  const s = Math.max(1, Math.round((Date.parse(to) - Date.parse(from)) / 1000));
  return s < 120 ? count(s, "second") : count(Math.round(s / 60), "minute");
}

export const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
