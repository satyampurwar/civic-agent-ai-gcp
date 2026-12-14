// Server-only helpers for the route handlers. The Identity Platform API key,
// the gateway URL and the user's ID token never reach browser JavaScript.
import type { NextRequest } from "next/server";

export const TOKEN_COOKIE = "civic_id_token";
export const EMAIL_COOKIE = "civic_email";
const GATEWAY_URL = /^https:\/\/[a-z0-9-]+(\.[a-z0-9-]+)*\.gateway\.dev$/;

export function config() {
  const apiKey = process.env.IDENTITY_PLATFORM_API_KEY ?? "";
  const gatewayUrl = (process.env.GATEWAY_URL ?? "").replace(/\/$/, "");
  if (!apiKey || !GATEWAY_URL.test(gatewayUrl)) {
    throw new Error(
      "Set IDENTITY_PLATFORM_API_KEY and GATEWAY_URL (https://<host>.gateway.dev) in .env.local",
    );
  }
  return { apiKey, gatewayUrl };
}

export function cookieOptions(maxAge: number) {
  return {
    httpOnly: true,
    sameSite: "strict" as const,
    secure: false,
    path: "/",
    maxAge,
  };
}

export function sameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  if (!origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

export function error(status: number, code: string) {
  return Response.json({ error: code }, { status });
}
