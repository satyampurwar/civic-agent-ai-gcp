import { cookies } from "next/headers";
import type { NextRequest } from "next/server";

import { EMAIL_COOKIE, error, sameOrigin, TOKEN_COOKIE } from "@/lib/server";

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return error(403, "cross_origin");
  const store = await cookies();
  store.delete(TOKEN_COOKIE);
  store.delete(EMAIL_COOKIE);
  return Response.json({ signedIn: false });
}
