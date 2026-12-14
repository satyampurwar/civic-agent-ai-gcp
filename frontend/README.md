# CivicAgent AI — local frontend

Local-only Next.js UI for the chat API behind API Gateway (ADR 0007). It is
never deployed. Sign-in and chat go through this app's route handlers:

- `POST /api/login`: Identity Platform email/password sign-in (REST); the ID
  token is stored in an httpOnly, SameSite=Strict cookie.
- `POST /api/chat`: forwards `{message, session_id}` to `<GATEWAY_URL>/chat`
  with the user's token.
- `POST /api/logout`, `GET /api/session`.

The page shows the answer, citations, analytics rows with the read-only SQL,
the snapshot and coverage badge, mock proposal cards and the trace ID.

```bash
cp .env.example .env.local   # fill IDENTITY_PLATFORM_API_KEY and GATEWAY_URL
npm ci
npm run dev                  # http://127.0.0.1:3000
npm run lint && npm run typecheck && npm run build
```

`.env.local` is gitignored. Users are created by the project owner in
Identity Platform; there is no sign-up.
