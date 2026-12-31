"use client";

import { useState } from "react";
import { useMe } from "@/components/shell";
import { Field, Form, Page } from "@/components/ui";
import { api, type Severity, useApi } from "@/lib/api";

function AlertEmail() {
  const email = useApi<{ available: boolean; level: Severity | null }>("/alerts/email");
  const [saved, setSaved] = useState(false);
  if (!email.data) return null;
  return (
    <>
      <h2>Alerts by email</h2>
      {!email.data.available ? <p>This installation cannot send email yet. Alerts appear in the dashboard.</p> : (
        <Form submit="Save" save={async (v) => { await api("/alerts/email", "PUT", { level: v.level || null }); setSaved(true); }}>
          <Field label="Send me" hint="For the sites you can see. The emails contain no pictures.">
            <select name="level" defaultValue={email.data.level ?? ""} onChange={() => setSaved(false)}>
              <option value="">Nothing</option>
              <option value="high">Urgent alerts</option>
              <option value="medium">Urgent and important alerts</option>
              <option value="low">Every alert</option>
            </select>
          </Field>
          {saved && <p role="status">Saved.</p>}
        </Form>
      )}
    </>
  );
}

export default function Account() {
  const { user, can } = useMe();
  const [saved, setSaved] = useState(false);
  const [mfa, setMfa] = useState(user.mfa_enabled);
  const [secret, setSecret] = useState<string | null>(null);
  return (
    <Page title="Your account" actions={<button type="button" onClick={async () => { await api("/auth/logout", "POST"); location.assign("/sign-in/"); }}>Sign out</button>}>
      <p>{user.email}</p>
      <h2>Two-step sign-in</h2>
      {mfa ? <p>On. You need your authenticator app to sign in. If you lose it, an administrator can turn this off.</p> : secret ? (
        <Form submit="Turn on" save={async (v) => { await api("/auth/mfa/confirm", "POST", { code: v.code }); setMfa(true); }}>
          <p>Add this key to your authenticator app, then enter the code it shows. The key is not shown again.</p>
          <p className="secret">{secret.match(/.{1,4}/g)!.join(" ")}</p>
          <Field label="Code"><input name="code" inputMode="numeric" pattern="[0-9]{6}" autoComplete="one-time-code" required autoFocus /></Field>
        </Form>
      ) : (
        <Form submit="Set up" save={async (v) => setSecret((await api<{ secret: string }>("/auth/mfa/start", "POST", { password: v.password })).secret)}>
          <p>Off. With it on, a stolen password is not enough to get in.</p>
          <Field label="Your password"><input name="password" type="password" autoComplete="current-password" required /></Field>
        </Form>
      )}
      {can("alert:handle") && <AlertEmail />}
      <h2>Password</h2>
      {saved ? <p role="status">Password changed. Other devices have been signed out.</p> : (
        <Form submit="Change password" save={async (v) => { await api("/auth/password", "POST", { current_password: v.current, new_password: v.new }); setSaved(true); }}>
          <Field label="Current password"><input name="current" type="password" autoComplete="current-password" required /></Field>
          <Field label="New password" hint="At least 12 characters."><input name="new" type="password" autoComplete="new-password" minLength={12} maxLength={128} required /></Field>
        </Form>
      )}
    </Page>
  );
}
