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
export interface Service { name: string; alive: boolean; seen_at: string; detail: Record<string, string> }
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
  boxes: { box: [number, number, number, number]; sighting_id: string; person: PersonRef | null }[];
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
      headers: { "X-GodsEye-CSRF": "1", ...(body !== undefined && { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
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
