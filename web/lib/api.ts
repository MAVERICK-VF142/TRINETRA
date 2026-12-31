"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type CameraState =
  | "pending" | "connecting" | "online" | "stalled" | "offline"
  | "blocked" | "error" | "unknown" | "disabled" | "retired";

export interface Camera {
  id: string;
  site_id: string;
  location_id: string | null;
  name: string;
  vendor: string | null;
  source_type: "rtsp" | "usb" | "file";
  source_host: string | null;
  has_credentials: boolean;
  enabled: boolean;
  detect_people: boolean;
  detect_vehicles: boolean;
  record_mode: "off" | "alerts" | "always";
  recording: boolean;
  state: CameraState;
  state_detail: string | null;
  state_since: string | null;
  last_data_at: string | null;
  tracks: { codec: string; width: number | null; height: number | null }[];
}
export interface Site {
  id: string;
  organization_id: string;
  name: string;
  timezone: string;
  latitude: number | null;
  longitude: number | null;
  authorized_networks: string[];
  reid_enabled: boolean;
  reid_keep_hours: number;
  plates_enabled: boolean;
  plates_keep_hours: number;
  alert_keep_days: number;
  footage_keep_days: number;
}
export interface Gateway {
  site_id: string;
  connected: boolean;
  seen_at: string | null;
  created_at: string;
  report: {
    services?: Record<string, { seconds_ago: number; detail: Record<string, unknown> }>;
    waiting?: number;
    clock_seconds?: number;
    refused?: number;
  };
}
export interface Location {
  id: string;
  parent_id: string | null;
  kind: "building" | "floor" | "zone";
  name: string;
}
export interface Group { id: string; name: string; camera_ids: string[] }
export interface Organization { id: string; name: string }
export type Role = "super_admin" | "org_admin" | "site_admin" | "operator" | "auditor" | "viewer";
export interface User {
  id: string;
  organization_id: string | null;
  email: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  mfa_enabled: boolean;
  site_ids: string[];
}
export interface Me { user: User; permissions: string[] }
export interface Overview { cameras: number; sites: number; by_state: Partial<Record<CameraState, number>> }
export interface Service { name: string; alive: boolean; seen_at: string; detail: Record<string, string | number | boolean | null> }
export interface Timeline {
  start: string;
  end: string;
  cameras: Record<string, { at: string; state: CameraState }[]>;
}
export interface Playback { token: string; webrtc_url: string; hls_url: string }
export interface PersonSummary {
  id: string;
  site_id: string;
  number: number;
  first_seen: string;
  last_seen: string;
  sightings: number;
  cameras: number;
  picture_of: string | null;
}
export interface SimilarPerson extends PersonSummary { score: number }
export interface PersonRef { id: string; number: number }
export interface Sighting {
  id: string;
  camera_id: string;
  camera_name: string;
  started_at: string;
  ended_at: string;
  match_score: number | null;
  suggested_person: PersonRef | null;
  suggested_score: number | null;
  corrected: boolean;
}
export interface PersonDetail extends PersonSummary { path: Sighting[] }
export interface Detections {
  at: string | null;
  boxes: { box: [number, number, number, number]; sighting_id: string; kind: "person" | "vehicle"; vehicle: VehicleType | null; person: PersonRef | null }[];
}
export type Severity = "low" | "medium" | "high";
export type RuleKind = "enter" | "line" | "loiter" | "crowd" | "camera_down" | "tamper" | "plate";
export type Point = [number, number];
export interface Rule {
  id: string;
  camera_id: string;
  camera_name: string;
  site_id: string;
  name: string;
  kind: RuleKind;
  enabled: boolean;
  severity: Severity;
  points: Point[];
  people: boolean;
  vehicles: boolean;
  seconds: number | null;
  count: number | null;
  direction: "any" | "left" | "right";
  plates: string[];
  plate_mode: "listed" | "others";
  days: number[];
  starts: string | null;
  ends: string | null;
  quiet_minutes: number;
  alerts: number;
  false_alarms: number;
}
export interface Alert {
  id: string;
  site_id: string;
  camera_id: string;
  camera_name: string;
  rule_id: string | null;
  rule_name: string;
  kind: RuleKind;
  severity: Severity;
  state: "new" | "handling" | "closed";
  first_at: string;
  last_at: string;
  times: number;
  detail: string | null;
  has_picture: boolean;
  handler: string | null;
  outcome: "real" | "false_alarm" | null;
  note: string | null;
  closed_at: string | null;
  incident_id: string | null;
}
export interface AlertDetail extends Alert { incident_number: number | null; persons: PersonRef[]; events: string[] }
export interface AlertCounts { new: number; handling: number; cameras: Record<string, number> }
export interface Incident {
  id: string;
  site_id: string;
  site_name: string;
  number: number;
  title: string;
  created_at: string;
  closed_at: string | null;
  alerts: number;
}
export interface IncidentDetail extends Incident {
  entries: { at: string; author: string; kind: "opened" | "note" | "alert" | "closed" | "reopened"; text: string | null }[];
  evidence: Alert[];
}
export interface Plan { id: string; site_id: string; name: string; cameras: { camera_id: string; x: number; y: number }[] }
export interface Span { start: string; end: string }
export interface Export {
  id: string;
  camera_id: string;
  camera_name: string;
  incident_id: string | null;
  author: string;
  created_at: string;
  starts_at: string;
  ends_at: string;
  reason: string;
  state: "waiting" | "ready" | "failed";
  detail: string | null;
  sha256: string | null;
  size: number | null;
  deleted_after: string | null;
}
export interface Deleted {
  day: string;
  camera_name: string;
  because: "expired" | "no_alert" | "space" | "missing";
  files: number;
  size: number;
  oldest: string;
  newest: string;
}
export interface AuditEntry {
  id: number;
  at: string;
  actor_email: string | null;
  action: string;
  ip: string | null;
  details: Record<string, unknown>;
}

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
  }
}

export async function api<T = void>(path: string, method = "GET", body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method,
      headers: {
        "X-GodsEye-CSRF": "1",
        ...(body !== undefined && { "Content-Type": body instanceof Blob ? "application/octet-stream" : "application/json" }),
      },
      body: body === undefined || body instanceof Blob ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network", "The server cannot be reached. Check your connection.");
  }
  if (response.ok) return (response.status === 204 ? undefined : await response.json()) as T;
  const error = (await response.json().catch(() => null))?.error;
  if (response.status === 401 && error?.code === "unauthenticated") {
    const here = location.pathname + location.search;
    location.assign(`/sign-in/?next=${encodeURIComponent(here)}`);
  }
  let message = error?.message ?? `The server answered with an error (${response.status}).`;
  if (error?.details) {
    message = error.details
      .map((d: { loc: string[]; msg: string }) => `${String(d.loc.at(-1)).replaceAll("_", " ")}: ${d.msg}`)
      .join(". ");
  }
  throw new ApiError(response.status, error?.code ?? "unknown", message);
}

/** Load a resource, and reload it every `poll` ms while the page is visible. */
export function useApi<T>(path: string | null, poll?: number) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: ApiError }>({ path });
  const latest = useRef(path);
  latest.current = path;
  const load = useCallback(async () => {
    if (!path) return;
    try {
      const data = await api<T>(path);
      if (latest.current === path) setState({ path, data });
    } catch (error) {
      // Keep the last data, but the page must show that it is no longer current.
      if (latest.current === path)
        setState((s) => ({ path, data: s.path === path ? s.data : undefined, error: error as ApiError }));
    }
  }, [path]);
  useEffect(() => {
    void load();
    if (!poll) return;
    const timer = setInterval(() => document.visibilityState === "visible" && void load(), poll);
    return () => clearInterval(timer);
  }, [load, poll]);
  const current = state.path === path ? state : undefined;
  return { data: current?.data, error: current?.error, reload: load };
}

export type VehicleType = "car" | "motorcycle" | "bus" | "truck" | "bicycle";
/** One appearance on one camera. Only a number plate connects several. */
export interface Vehicle {
  id: string;
  site_id: string;
  camera_id: string;
  camera_name: string;
  type: VehicleType | null;
  started_at: string;
  ended_at: string;
  plate: string | null;
  plate_score: number | null;
  has_picture: boolean;
}
export interface VehicleDetail extends Vehicle { path: Vehicle[] }
