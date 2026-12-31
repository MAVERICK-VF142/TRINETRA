import type { VehicleType, Alert, CameraState, Role, Rule, RuleKind, Severity } from "./api";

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
  operator: { label: "Security operator", about: "Watches cameras, handles alerts and follows people at chosen sites" },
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

export const SEVERITY: Record<Severity, { label: string; tone: Tone }> = {
  high: { label: "Urgent", tone: "bad" },
  medium: { label: "Important", tone: "wait" },
  low: { label: "Minor", tone: "none" },
};
export const RULE_KIND: Record<RuleKind, string> = {
  enter: "Someone is in an area",
  line: "Someone crosses a line",
  loiter: "Someone stays too long",
  crowd: "Too many at once",
  camera_down: "The camera stops working",
  tamper: "The camera is covered or moved",
  plate: "A certain number plate is seen",
};
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
export const dayName = (day: number) => DAYS[day]!;

export function duration(s: number): string {
  if (s % 3600 === 0) return count(s / 3600, "hour");
  return s % 60 === 0 ? count(s / 60, "minute") : count(s, "second");
}

/** What a rule does, in one sentence. */
export function explain(r: Rule): string {
  const who = r.people && r.vehicles ? "a person or vehicle" : r.vehicles ? "a vehicle" : "a person";
  const many = r.people && r.vehicles ? "people and vehicles" : r.vehicles ? "vehicles" : "people";
  const where = r.points.length ? "in the marked area" : "anywhere in the picture";
  const what = {
    enter: `When ${who} is ${where}`,
    line: `When ${who} crosses the line${r.direction === "any" ? "" : " in the marked direction"}`,
    loiter: `When ${who} stays ${where} for ${duration(r.seconds ?? 0)}`,
    crowd: `When ${r.count} or more ${many} are ${where}`,
    camera_down: `When there is no picture for ${duration(r.seconds ?? 0)}`,
    tamper: `When the camera is covered or moved for ${duration(r.seconds ?? 0)}`,
    plate: r.plate_mode === "others" ? `When a number plate is seen that is not one of ${count(r.plates.length, "listed plate")}` : `When one of these number plates is seen: ${r.plates.slice(0, 5).join(", ")}${r.plates.length > 5 ? ` and ${r.plates.length - 5} more` : ""}`,
  }[r.kind];
  const days = r.days.length === 7 ? "" : `, on ${r.days.map(dayName).join(", ")}`;
  const hours = r.starts && r.ends ? `, from ${r.starts.slice(0, 5)} to ${r.ends.slice(0, 5)}` : "";
  return `${what}${days}${hours}.`;
}

export function alertState(a: Alert): string {
  if (a.state === "new") return "Nobody is looking at it yet";
  if (a.state === "handling") return `${a.handler} is looking at it`;
  return a.outcome === "real" ? "Closed: it was real" : "Closed: false alarm";
}

export const bytes = (n: number) =>
  n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;

/** Where to watch the recording of a moment, starting a little before it. */
export const recordingAt = (camera: string, iso: string, before = 10) =>
  `/recordings/?camera=${camera}&at=${encodeURIComponent(new Date(Date.parse(iso) - before * 1000).toISOString())}`;

/** For <input type="datetime-local">, in the viewer's own time. */
export function localInput(ms: number): string {
  const d = new Date(ms);
  return new Date(ms - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
}

export const VEHICLES: Record<VehicleType, { one: string; many: string }> = {
  car: { one: "Car", many: "Cars" },
  motorcycle: { one: "Motorcycle", many: "Motorcycles" },
  bus: { one: "Bus", many: "Buses" },
  truck: { one: "Truck", many: "Trucks" },
  bicycle: { one: "Bicycle", many: "Bicycles" },
};
export const vehicleName = (v: { type?: VehicleType | null }) => (v.type ? VEHICLES[v.type].one : "Vehicle");
