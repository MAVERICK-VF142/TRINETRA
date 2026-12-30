"use client";

import { useState } from "react";
import { Field, Form } from "@/components/ui";
import { api, ApiError } from "@/lib/api";

/** Only paths on this site, so a crafted link cannot send people elsewhere after sign-in. */
function nextPath() {
  const next = new URLSearchParams(location.search).get("next") ?? "/";
  const url = new URL(next, location.origin);
  return url.origin === location.origin ? url.pathname + url.search : "/";
}

export default function SignIn() {
  const [needsCode, setNeedsCode] = useState(false);
  return (
    <main className="sign-in">
      <title>Sign in | TRINETRA</title>
      <h1>TRINETRA</h1>
      <Form
        submit="Sign in"
        save={async (v) => {
          try {
            await api("/auth/login", "POST", { email: v.email, password: v.password, code: v.code || null });
          } catch (e) {
            if (e instanceof ApiError && e.code === "mfa_required") setNeedsCode(true);
            throw e;
          }
          location.assign(nextPath());
        }}
      >
        <Field label="Email"><input name="email" type="email" autoComplete="username" required autoFocus /></Field>
        <Field label="Password"><input name="password" type="password" autoComplete="current-password" required /></Field>
        {needsCode && (
          <Field label="Code from your authenticator app">
            <input name="code" inputMode="numeric" pattern="[0-9]{6}" autoComplete="one-time-code" required autoFocus />
          </Field>
        )}
      </Form>
      <p className="quiet">Viewing and changes are recorded in the activity log.</p>
    </main>
  );
}
