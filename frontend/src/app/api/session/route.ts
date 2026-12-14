import type { NextRequest } from "next/server";

import { EMAIL_COOKIE, TOKEN_COOKIE } from "@/lib/server";

export async function GET(request: NextRequest) {
  const signedIn = request.cookies.has(TOKEN_COOKIE);
  const email = signedIn ? (request.cookies.get(EMAIL_COOKIE)?.value ?? null) : null;
  return Response.json({ signedIn, email });
}
