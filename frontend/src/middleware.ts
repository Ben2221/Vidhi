import { NextResponse, type NextRequest } from "next/server";

/**
 * Content security policy. Only scripts that carry this request's nonce run, so text from a document that somehow
 * became markup could not run, and the page can talk to nothing but the Vidhi API.
 */
export function middleware(request: NextRequest) {
  const nonce = btoa(crypto.randomUUID());
  const api = new URL(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api").origin;
  const dev = process.env.NODE_ENV === "development"; // hot reload needs eval and a socket
  const policy = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}'${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'", // React writes style attributes
    `connect-src 'self' ${api}${dev ? " ws:" : ""}`,
    "img-src 'self' data: blob:",
    "object-src 'self' blob:", // the browser's own viewer for an opened PDF
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", policy); // Next.js reads the nonce from here
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", policy);
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("Referrer-Policy", "no-referrer");
  response.headers.set("X-Frame-Options", "DENY");
  response.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
  return response;
}

export const config = { matcher: [{ source: "/((?!_next/static|_next/image|favicon.ico).*)" }] };
