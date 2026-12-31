import type { Camera } from "@/lib/api";

/** People should be able to see that a camera records, and that it fails to. */
export function Recording({ camera }: { camera: Camera }) {
  if (camera.record_mode === "off") return null;
  if (camera.recording) return <span>{camera.record_mode === "always" ? "Recording" : "Recording around alerts"}</span>;
  return camera.state === "online" ? <strong>Should be recording, but no footage is arriving</strong> : <span>Not recording now</span>;
}
