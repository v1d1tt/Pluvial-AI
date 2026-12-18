import type { NextConfig } from "next";

/* Plain hardening headers. React escapes all text and no page sets raw
   HTML, so these are a second line, not the main guard. No CSP yet: the
   map needs a blob: worker and remote tiles, and a wrong CSP breaks it. */
const SECURITY_HEADERS = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "same-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const nextConfig: NextConfig = {
  async headers() {
    return [{ source: "/:path*", headers: SECURITY_HEADERS }];
  },
};

export default nextConfig;
