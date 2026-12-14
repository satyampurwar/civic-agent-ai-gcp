"use client";

import { type FormEvent, useEffect, useState } from "react";

import type { Analytics, ChatResponse, Citation, Turn } from "@/lib/types";

const ERRORS: Record<string, string> = {
  invalid_credentials: "Email or password is incorrect.",
  too_many_attempts: "Too many sign-in attempts. Try again later.",
  signed_out: "Your sign-in expired. Please sign in again.",
  user_not_allowed: "This account is not allowed to use the assistant.",
  rate_limited: "Too many messages. Wait a minute and try again.",
  session_not_found: "That conversation is not available. Start a new one.",
  session_busy: "The previous message is still being answered.",
  deadline_exceeded: "The assistant took too long to answer. Try again.",
  gateway_unreachable: "The API gateway could not be reached.",
};

async function post(path: string, body: unknown) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  return { ok: response.ok, data };
}

export default function Home() {
  const [email, setEmail] = useState<string | null>(null);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    fetch("/api/session")
      .then((r) => r.json())
      .then((s) => setEmail(s.signedIn ? (s.email ?? "signed in") : null))
      .finally(() => setChecked(true));
  }, []);

  if (!checked) return null;
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-4 p-6">
      <header className="flex items-center justify-between border-b border-zinc-200 pb-3 dark:border-zinc-800">
        <div>
          <h1 className="text-xl font-semibold">CivicAgent AI</h1>
          <p className="text-xs text-zinc-500">
            NYC 311 assistant · local demo · ticket actions are mock only
          </p>
        </div>
        {email && (
          <button
            className="text-sm text-zinc-600 underline dark:text-zinc-400"
            onClick={async () => {
              await post("/api/logout", {});
              setEmail(null);
            }}
          >
            Sign out {email}
          </button>
        )}
      </header>
      {email ? (
        <Chat onSignedOut={() => setEmail(null)} />
      ) : (
        <SignIn onSignedIn={setEmail} />
      )}
    </main>
  );
}

function SignIn({ onSignedIn }: { onSignedIn: (email: string) => void }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    const { ok, data } = await post("/api/login", {
      email: form.get("email"),
      password: form.get("password"),
    });
    setBusy(false);
    if (ok) onSignedIn(data.email);
    else setError(ERRORS[data.error] ?? "Sign-in failed.");
  }

  return (
    <form onSubmit={submit} className="mx-auto mt-12 flex w-full max-w-sm flex-col gap-3">
      <h2 className="text-lg font-medium">Sign in</h2>
      <input name="email" type="email" required autoComplete="username" placeholder="Email" className="rounded border border-zinc-300 bg-transparent px-3 py-2 dark:border-zinc-700" />
      <input name="password" type="password" required autoComplete="current-password" placeholder="Password" className="rounded border border-zinc-300 bg-transparent px-3 py-2 dark:border-zinc-700" />
      <button disabled={busy} className="rounded bg-zinc-900 px-3 py-2 text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900">
        {busy ? "Signing in…" : "Sign in"}
      </button>
      {error && <p className="text-sm text-red-600">{error}</p>}
      <p className="text-xs text-zinc-500">
        Accounts are created by the project owner; there is no public sign-up.
      </p>
    </form>
  );
}

function Chat({ onSignedOut }: { onSignedOut: () => void }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const message = String(new FormData(form).get("message") ?? "").trim();
    if (!message || busy) return;
    form.reset();
    setTurns((t) => [...t, { role: "user", text: message }]);
    setBusy(true);
    const { ok, data } = await post("/api/chat", {
      message,
      ...(sessionId ? { session_id: sessionId } : {}),
    });
    setBusy(false);
    if (ok) {
      setSessionId(data.session_id);
      setTurns((t) => [...t, { role: "assistant", reply: data as ChatResponse }]);
      return;
    }
    if (data.error === "signed_out") onSignedOut();
    if (data.error === "session_not_found") setSessionId(null);
    setTurns((t) => [...t, { role: "error", code: data.error ?? "error", traceId: data.trace_id }]);
  }

  return (
    <>
      <div className="flex items-center justify-between text-xs text-zinc-500">
        <span>{sessionId ? `Session ${sessionId}` : "New conversation"}</span>
        <button
          className="underline"
          onClick={() => {
            setTurns([]);
            setSessionId(null);
          }}
        >
          New conversation
        </button>
      </div>
      <section className="flex flex-1 flex-col gap-4">
        {turns.map((turn, i) => (
          <TurnView key={i} turn={turn} />
        ))}
        {busy && <p className="text-sm text-zinc-500">Thinking…</p>}
      </section>
      <form onSubmit={send} className="sticky bottom-0 flex gap-2 bg-background py-3">
        <input
          name="message"
          maxLength={2000}
          autoComplete="off"
          placeholder="Ask about NYC 311 rules, request status or complaint trends"
          className="flex-1 rounded border border-zinc-300 bg-transparent px-3 py-2 dark:border-zinc-700"
        />
        <button disabled={busy} className="rounded bg-zinc-900 px-4 py-2 text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900">
          Send
        </button>
      </form>
    </>
  );
}

function TurnView({ turn }: { turn: Turn }) {
  if (turn.role === "user") {
    return (
      <div className="self-end rounded-lg bg-zinc-100 px-3 py-2 dark:bg-zinc-800">{turn.text}</div>
    );
  }
  if (turn.role === "error") {
    return (
      <div className="rounded border border-red-300 px-3 py-2 text-sm text-red-700 dark:border-red-800 dark:text-red-400">
        {ERRORS[turn.code] ?? `Request failed (${turn.code}).`}
        {turn.traceId && <span className="ml-2 font-mono text-xs">trace {turn.traceId}</span>}
      </div>
    );
  }
  const reply = turn.reply;
  return (
    <article className="flex flex-col gap-3 rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
      <p className="whitespace-pre-wrap">{reply.answer}</p>
      {reply.citations.length > 0 && <Citations citations={reply.citations} />}
      {reply.analytics && <AnalyticsView analytics={reply.analytics} />}
      {reply.proposal_id && (
        <div className="rounded border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950">
          <p className="font-medium">
            Mock ticket proposal <span className="rounded bg-amber-200 px-1 text-xs dark:bg-amber-800">MOCK</span>
          </p>
          <p>
            Status: <span className="font-mono">{reply.status}</span> · ID{" "}
            <span className="font-mono">{reply.proposal_id}</span>
          </p>
          <p className="text-xs text-zinc-600 dark:text-zinc-400">
            Nothing is sent to NYC 311. A separate approver must approve it in the action service.
          </p>
        </div>
      )}
      <footer className="flex flex-wrap gap-3 text-xs text-zinc-500">
        {reply.route && <span>route: {reply.route}</span>}
        {reply.trajectory.length > 0 && <span>tools: {reply.trajectory.join(", ")}</span>}
        <span className="font-mono">trace {reply.trace_id}</span>
      </footer>
    </article>
  );
}

function Citations({ citations }: { citations: Citation[] }) {
  return (
    <div className="text-sm">
      <p className="font-medium">Sources</p>
      <ol className="list-decimal pl-5">
        {citations.map((c) => (
          <li key={c.chunk_id}>
            <a href={c.source_url} target="_blank" rel="noreferrer noopener" className="text-blue-700 underline dark:text-blue-400">
              {c.doc_id}
            </a>{" "}
            <span className="text-xs text-zinc-500">retrieved {c.retrieved_at}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function AnalyticsView({ analytics }: { analytics: Analytics }) {
  const columns = analytics.rows.length ? Object.keys(analytics.rows[0]) : [];
  return (
    <div className="flex flex-col gap-2 text-sm">
      <p>
        <span className="rounded bg-sky-100 px-2 py-0.5 text-xs dark:bg-sky-900">
          Snapshot {analytics.snapshot_id} · {analytics.coverage}
        </span>
      </p>
      <div className="overflow-x-auto">
        <table className="min-w-full border-collapse text-left">
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c} className="border-b border-zinc-300 px-2 py-1 font-medium dark:border-zinc-700">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {analytics.rows.map((row, i) => (
              <tr key={i}>
                {columns.map((c) => (
                  <td key={c} className="border-b border-zinc-100 px-2 py-1 dark:border-zinc-800">{String(row[c] ?? "")}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details>
        <summary className="cursor-pointer text-xs text-zinc-500">Read-only SQL</summary>
        <pre className="mt-1 overflow-x-auto rounded bg-zinc-100 p-2 text-xs dark:bg-zinc-900">{analytics.sql}</pre>
      </details>
    </div>
  );
}
