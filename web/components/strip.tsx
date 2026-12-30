"use client";

import type { CameraState, Timeline } from "@/lib/api";
import { STATE_LABEL, STATE_TONE, when } from "@/lib/format";

/** A camera's recent past as a band: what it was doing, and for how long. */
export function Strip({ timeline, id }: { timeline?: Timeline; id: string }) {
  if (!timeline) return <div className="strip" />;
  const start = Date.parse(timeline.start);
  const end = Date.parse(timeline.end);
  const segments = (timeline.cameras[id] ?? []).map((s, i, all) => ({
    state: s.state,
    from: Date.parse(s.at),
    to: all[i + 1] ? Date.parse(all[i + 1]!.at) : end,
  }));
  const recorded = segments.reduce((sum, s) => sum + s.to - s.from, 0);
  const online = segments.reduce((sum, s) => sum + (s.state === "online" ? s.to - s.from : 0), 0);
  const label = recorded
    ? `Online for ${Math.floor((online / recorded) * 100)}% of the time recorded`
    : "Nothing recorded yet";
  return (
    <div className="strip" role="img" aria-label={label} title={label}>
      {segments.map((s) => (
        <i
          key={`${s.from}${s.state}`}
          className={STATE_TONE[s.state as CameraState]}
          title={`${STATE_LABEL[s.state]} from ${when(new Date(s.from).toISOString())}`}
          style={{
            // Keeps the newest change visible when it is only seconds old.
            left: `min(${((s.from - start) / (end - start)) * 100}%, 100% - 4px)`,
            width: `${((s.to - s.from) / (end - start)) * 100}%`,
          }}
        />
      ))}
    </div>
  );
}

export function StripScale({ hours }: { hours: number }) {
  return (
    <div className="scale" aria-hidden="true">
      <span>{hours} hours ago</span>
      <span>{hours / 2} hours ago</span>
      <span>Now</span>
    </div>
  );
}
