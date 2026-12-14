import { cookies } from "next/headers";
import type { NextRequest } from "next/server";

import {
  config,
  cookieOptions,
  EMAIL_COOKIE,
  error,
  sameOrigin,
  TOKEN_COOKIE,
} from "@/lib/server";

const SIGN_IN_URL =
  "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword";
const BAD_CREDENTIALS = new Set([
  "INVALID_LOGIN_CREDENTIALS",
  "INVALID_PASSWORD",
  "EMAIL_NOT_FOUND",
  "INVALID_EMAIL",
  "USER_DISABLED",
]);

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return error(403, "cross_origin");
  const body = await request.json().catch(() => null);
  const email = typeof body?.email === "string" ? body.email.trim() : "";
  const password = typeof body?.password === "string" ? body.password : "";
  if (!email || !password || email.length > 254 || password.length > 128) {
    return error(400, "invalid_request");
  }
  const { apiKey } = config();
  const response = await fetch(`${SIGN_IN_URL}?key=${encodeURIComponent(apiKey)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, returnSecureToken: true }),
    signal: AbortSignal.timeout(15_000),
    cache: "no-store",
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const code = String(result?.error?.message ?? "").split(" ")[0];
    if (code.startsWith("TOO_MANY_ATTEMPTS")) return error(429, "too_many_attempts");
    if (BAD_CREDENTIALS.has(code)) return error(401, "invalid_credentials");
    return error(502, "sign_in_failed");
  }
  const maxAge = Math.max(60, Number(result.expiresIn ?? 3600) - 120);
  const store = await cookies();
  store.set(TOKEN_COOKIE, result.idToken, cookieOptions(maxAge));
  store.set(EMAIL_COOKIE, result.email ?? email, cookieOptions(maxAge));
  return Response.json({ signedIn: true, email: result.email ?? email });
}
