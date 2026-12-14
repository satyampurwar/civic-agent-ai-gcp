import { cookies } from "next/headers";
import type { NextRequest } from "next/server";

import { config, EMAIL_COOKIE, error, sameOrigin, TOKEN_COOKIE } from "@/lib/server";

const MAX_MESSAGE_CHARS = 2000;
const SESSION_ID = /^[A-Za-z0-9-]{1,64}$/;

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return error(403, "cross_origin");
  const token = request.cookies.get(TOKEN_COOKIE)?.value;
  if (!token) return error(401, "signed_out");
  const body = await request.json().catch(() => null);
  const message = typeof body?.message === "string" ? body.message.trim() : "";
  const sessionId = body?.session_id;
  if (
    !message ||
    message.length > MAX_MESSAGE_CHARS ||
    (sessionId != null && (typeof sessionId !== "string" || !SESSION_ID.test(sessionId)))
  ) {
    return error(400, "invalid_request");
  }
  const { gatewayUrl } = config();
  let response: Response;
  try {
    response = await fetch(`${gatewayUrl}/chat`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(sessionId ? { message, session_id: sessionId } : { message }),
      signal: AbortSignal.timeout(65_000),
      cache: "no-store",
    });
  } catch {
    return error(504, "gateway_unreachable");
  }
  if (response.status === 401) {
    const store = await cookies();
    store.delete(TOKEN_COOKIE);
    store.delete(EMAIL_COOKIE);
    return error(401, "signed_out");
  }
  const result = await response.json().catch(() => ({ error: "bad_gateway_response" }));
  return Response.json(result, { status: response.status });
}
