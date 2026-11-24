"use client";

import { useActionState } from "react";

import { login, type LoginState } from "./actions";

const INITIAL: LoginState = { error: null };

type Labels = { email: string; password: string; submit: string; pending: string };

/** The Auth.js credentials sign-in (server action `login`); the labels come from the server. */
export function LoginForm({ callbackUrl, labels }: { callbackUrl: string; labels: Labels }) {
  const [state, action, pending] = useActionState(login, INITIAL);
  return (
    <form action={action} className="auth-form login-form">
      <input type="hidden" name="callbackUrl" value={callbackUrl} />
      <label className="auth-field">
        {labels.email}
        <input id="email" name="email" type="email" autoComplete="username" required autoFocus />
      </label>
      <label className="auth-field">
        {labels.password}
        <input id="password" name="password" type="password" autoComplete="current-password" required />
      </label>
      {state.error ? (
        <p role="alert" className="auth-error">
          {state.error}
        </p>
      ) : null}
      <button type="submit" className="login-button" disabled={pending}>
        {pending ? labels.pending : labels.submit}
        {pending ? null : <span aria-hidden="true"> ›</span>}
      </button>
    </form>
  );
}
