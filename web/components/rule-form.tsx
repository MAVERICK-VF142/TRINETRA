"use client";

import { type MouseEvent, useState } from "react";
import { api, type Camera, type Point, type Rule, type RuleKind } from "@/lib/api";
import { dayName, RULE_KIND, SEVERITY } from "@/lib/format";
import { Player } from "./player";
import { Field, Form } from "./ui";

const TIMES = {
  loiter: [[10, "10 seconds"], [30, "30 seconds"], [60, "1 minute"], [300, "5 minutes"], [900, "15 minutes"], [3600, "1 hour"]],
  camera_down: [[30, "30 seconds"], [60, "1 minute"], [300, "5 minutes"], [900, "15 minutes"], [3600, "1 hour"]],
  tamper: [[10, "10 seconds"], [30, "30 seconds"], [60, "1 minute"], [300, "5 minutes"]],
} as const;
const SECONDS = {
  loiter: { label: "Stays for", usual: 60 },
  camera_down: { label: "No picture for", usual: 60 },
  tamper: { label: "Lasts for", usual: 30, hint: "Works with every camera. Switching off the lights at night can look like covering it." },
} as const;
const timed = (kind: RuleKind): kind is keyof typeof SECONDS => kind in SECONDS;
const QUIET = [[1, "1 minute"], [10, "10 minutes"], [30, "30 minutes"], [60, "1 hour"], [480, "8 hours"], [1440, "1 day"]] as const;

/** Offers the usual values, and also the current one if it was set some other way. */
function options(usual: readonly (readonly [number, string])[], current?: number | null) {
  const all = current && !usual.some(([v]) => v === current) ? [...usual, [current, `${current}`] as const] : usual;
  return all.map(([v, label]) => <option key={v} value={v}>{label}</option>);
}

/** Mark an area or a line on the live picture, by clicking or by typing positions. */
function Shape({ camera, line, direction, points, change }: {
  camera: Camera;
  line: boolean;
  direction: string;
  points: Point[];
  change: (points: Point[]) => void;
}) {
  const width = camera.tracks[0]?.width ?? 1280;
  const height = camera.tracks[0]?.height ?? 720;
  const most = line ? 2 : 20;
  const add = (event: MouseEvent<SVGSVGElement>) => {
    const matrix = event.currentTarget.getScreenCTM();
    if (!matrix || points.length >= most) return;
    const at = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    const part = (n: number, of: number) => Math.min(1, Math.max(0, Math.round((n / of) * 1000) / 1000));
    change([...points, [part(at.x, width), part(at.y, height)]]);
  };
  const move = (i: number, axis: 0 | 1, percent: string) => {
    const value = Math.min(100, Math.max(0, Number(percent) || 0)) / 100;
    change(points.map((p, n) => (n !== i ? p : axis ? [p[0], value] : [value, p[1]])));
  };
  const px = points.map(([x, y]) => [x * width, y * height] as const);
  const path = px.map((p) => p.join(",")).join(" ");
  const [a, b] = px;
  let arrow = null;
  if (line && a && b && direction !== "any") {
    const long = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    const size = (height / 8) * (direction === "right" ? 1 : -1);
    const side = [(-(b[1] - a[1]) / long) * size, ((b[0] - a[0]) / long) * size] as const;
    const along = [((b[0] - a[0]) / long) * (height / 20), ((b[1] - a[1]) / long) * (height / 20)] as const;
    const mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] as const;
    arrow = <polygon className="corner" points={`${mid[0] - along[0]},${mid[1] - along[1]} ${mid[0] + along[0]},${mid[1] + along[1]} ${mid[0] + side[0]},${mid[1] + side[1]}`} />;
  }
  return (
    <fieldset className="draw-field">
      <legend>{line ? "The line" : "The area"}</legend>
      <p className="hint">
        {line ? "Click on the picture where the line starts and where it ends. Put it on the ground, where feet and wheels cross it." : "Click on the picture to set the corners, in order. Mark the ground: someone counts as inside when their feet are. Without corners, the whole picture counts."}
      </p>
      <div className="draw">
        <Player camera={camera} />
        <svg viewBox={`0 0 ${width} ${height}`} onClick={add} role="img" aria-label={line ? "The line on the picture" : "The area on the picture"}>
          {line ? <polyline className="shape" points={path} /> : <polygon className="shape" points={path} />}
          {arrow}
          {px.map(([x, y], i) => <circle key={i} className="corner" cx={x} cy={y} r={height / 70} />)}
        </svg>
      </div>
      <ol className="corners">
        {points.map((p, i) => (
          <li key={i}>
            <span>{line ? (i ? "End" : "Start") : `Corner ${i + 1}`}</span>
            <input type="number" min={0} max={100} step={0.1} aria-label={`Point ${i + 1}, percent from the left`} value={Math.round(p[0] * 1000) / 10} onChange={(e) => move(i, 0, e.target.value)} />
            <input type="number" min={0} max={100} step={0.1} aria-label={`Point ${i + 1}, percent from the top`} value={Math.round(p[1] * 1000) / 10} onChange={(e) => move(i, 1, e.target.value)} />
          </li>
        ))}
      </ol>
      <p className="actions apart-small">
        {points.length < most && <button type="button" onClick={() => change([...points, [0.5, 0.5]])}>Add a point</button>}
        {points.length > 0 && <button type="button" onClick={() => change(points.slice(0, -1))}>Remove the last point</button>}
        {points.length > 1 && <button type="button" onClick={() => change([])}>Start again</button>}
      </p>
    </fieldset>
  );
}

export function RuleForm({ camera, rule }: { camera: Camera; rule?: Rule }) {
  const [kind, setKind] = useState<RuleKind>(rule?.kind ?? "enter");
  const [points, setPoints] = useState<Point[]>(rule?.points ?? []);
  const [direction, setDirection] = useState(rule?.direction ?? "any");
  const [always, setAlways] = useState(!rule?.starts);
  const watching = !["camera_down", "tamper", "plate"].includes(kind);
  const line = kind === "line";
  return (
    <Form
      wide
      submit={rule ? "Save changes" : "Add rule"}
      then={`/alerts/rules/?camera=${camera.id}`}
      save={(v, form) => api(rule ? `/rules/${rule.id}` : `/cameras/${camera.id}/rules`, rule ? "PUT" : "POST", {
        name: v.name,
        kind,
        enabled: v.enabled === "on",
        severity: v.severity,
        points: watching ? points : [],
        people: v.people === "on",
        vehicles: v.vehicles === "on",
        seconds: v.seconds ? Number(v.seconds) : null,
        count: v.count ? Number(v.count) : null,
        direction,
        plates: String(v.plates ?? "").split(/[\n,;]+/).map((p) => p.trim()).filter(Boolean),
        plate_mode: v.plate_mode ?? "listed",
        days: form.getAll("day").map(Number),
        starts: always ? null : v.starts,
        ends: always ? null : v.ends,
        quiet_minutes: Number(v.quiet),
      })}
    >
      <Field label="Name" hint="What people will read in the alert, such as Back gate at night."><input name="name" required maxLength={120} defaultValue={rule?.name} /></Field>
      <Field label="Raise an alert when">
        <select value={kind} onChange={(e) => {
          const next = e.target.value as RuleKind;
          // A line and an area cannot share their points.
          if ((next === "line") !== line) setPoints([]);
          setKind(next);
        }}>
          {Object.entries(RULE_KIND).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
      </Field>
      {watching && (
        <fieldset>
          <legend>Watch for</legend>
          <div className="row">
            <label className="check"><input type="checkbox" name="people" defaultChecked={rule?.people ?? true} /> People</label>
            <label className="check"><input type="checkbox" name="vehicles" defaultChecked={rule?.vehicles ?? false} /> Vehicles</label>
          </div>
        </fieldset>
      )}
      {timed(kind) && (
        <Field key={kind} label={SECONDS[kind].label} hint={kind === "tamper" ? SECONDS.tamper.hint : undefined}>
          <select name="seconds" defaultValue={rule?.kind === kind && rule.seconds ? rule.seconds : SECONDS[kind].usual}>{options(TIMES[kind], rule?.kind === kind ? rule.seconds : null)}</select>
        </Field>
      )}
      {kind === "plate" && (
        <>
          <Field label="Number plates" hint="One on each line. Spaces and dashes do not matter."><textarea name="plates" rows={5} required defaultValue={rule?.plates.join("\n")} /></Field>
          <Field label="Raise the alert for">
            <select name="plate_mode" defaultValue={rule?.plate_mode ?? "listed"}>
              <option value="listed">These plates</option>
              <option value="others">Every other plate that can be read</option>
            </select>
          </Field>
        </>
      )}
      {kind === "crowd" && <Field label="How many are too many"><input name="count" type="number" min={2} max={100} required defaultValue={rule?.count ?? 5} /></Field>}
      {line && (
        <Field label="Direction" hint="The arrow on the picture shows it.">
          <select value={direction} onChange={(e) => setDirection(e.target.value as Rule["direction"])}>
            <option value="any">Either way</option>
            <option value="right">One way</option>
            <option value="left">The other way</option>
          </select>
        </Field>
      )}
      {watching && <Shape camera={camera} line={line} direction={direction} points={points} change={setPoints} />}
      <Field label="How serious">
        <select name="severity" defaultValue={rule?.severity ?? "medium"}>
          {(["high", "medium", "low"] as const).map((s) => <option key={s} value={s}>{SEVERITY[s].label}</option>)}
        </select>
      </Field>
      <fieldset>
        <legend>Days</legend>
        <div className="row">
          {[0, 1, 2, 3, 4, 5, 6].map((d) => (
            <label className="check" key={d}><input type="checkbox" name="day" value={d} defaultChecked={rule?.days.includes(d) ?? true} /> {dayName(d)}</label>
          ))}
        </div>
      </fieldset>
      <label className="check"><input type="checkbox" checked={always} onChange={(e) => setAlways(e.target.checked)} /> All day</label>
      {!always && (
        <div className="pair">
          <Field label="From"><input name="starts" type="time" required defaultValue={rule?.starts?.slice(0, 5) ?? "22:00"} /></Field>
          <Field label="Until" hint="May be on the next day."><input name="ends" type="time" required defaultValue={rule?.ends?.slice(0, 5) ?? "06:00"} /></Field>
        </div>
      )}
      <Field label="Join repeats within" hint="If it happens again in this time, the same alert is updated instead of adding another.">
        <select name="quiet" defaultValue={rule?.quiet_minutes ?? 10}>{options(QUIET, rule?.quiet_minutes)}</select>
      </Field>
      <label className="check"><input type="checkbox" name="enabled" defaultChecked={rule?.enabled ?? true} /> The rule is on</label>
    </Form>
  );
}
