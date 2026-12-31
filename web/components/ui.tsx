"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { cloneElement, type FormEvent, type ReactElement, type ReactNode, useId, useState } from "react";
import { ApiError, type CameraState } from "@/lib/api";
import { STATE_LABEL, STATE_TONE } from "@/lib/format";

export function Page({ title, back, actions, children }: {
  title: string;
  back?: { href: string; label: string };
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <main id="main">
      <title>{`${title} | TRINETRA`}</title>
      {back && <Link className="back" href={back.href}>Back to {back.label}</Link>}
      <header className="page-head">
        <h1>{title}</h1>
        {actions && <div className="actions">{actions}</div>}
      </header>
      {children}
    </main>
  );
}

export function State({ state }: { state: CameraState }) {
  return <span className={`state ${STATE_TONE[state]}`}>{STATE_LABEL[state]}</span>;
}

export function Problem({ error }: { error?: ApiError | null }) {
  return error ? <p role="alert" className="problem">{error.message}</p> : null;
}

/** Shows loading and failure; once there is data, a failure means what is shown is old. */
export function Loaded<T>({ from, children }: {
  from: { data?: T; error?: ApiError };
  children: (data: T) => ReactNode;
}) {
  if (from.data === undefined) return from.error ? <Problem error={from.error} /> : <p className="quiet">Loading</p>;
  return (
    <>
      {from.error && (
        <p role="alert" className="problem">This page is no longer updating. {from.error.message}</p>
      )}
      {children(from.data)}
    </>
  );
}

export function Field({ label, hint, children }: {
  label: string;
  hint?: string;
  children: ReactElement<{ id?: string; "aria-describedby"?: string }>;
}) {
  const id = useId();
  return (
    <div className="field">
      <label className="label" htmlFor={id}>{label}</label>
      {cloneElement(children, { id, "aria-describedby": hint && `${id}-hint` })}
      {hint && <span className="hint" id={`${id}-hint`}>{hint}</span>}
    </div>
  );
}

/** A form that runs `save`, shows any error, then goes to `then`. */
export function Form({ submit, save, then, danger, wide, children }: {
  submit: string;
  save: (values: Record<string, string>, form: FormData) => Promise<unknown>;
  then?: string | ((result: unknown) => string);
  danger?: boolean;
  wide?: boolean;
  children?: ReactNode;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const values: Record<string, string> = {};
    form.forEach((v, k) => { if (typeof v === "string") values[k] = v; });
    setBusy(true);
    setError(null);
    try {
      const result = await save(values, form);
      if (then) router.push(typeof then === "function" ? then(result) : then);
      else setBusy(false);
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "client", String(e)));
      setBusy(false);
    }
  }
  return (
    <form onSubmit={onSubmit} className={wide ? "wide" : undefined}>
      {children}
      <Problem error={error} />
      <button type="submit" className={danger ? "danger" : "primary"} disabled={busy}>
        {busy ? "Working" : submit}
      </button>
    </form>
  );
}
