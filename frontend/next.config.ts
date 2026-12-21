import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  // dev server only: extra host names the pages may be opened under (the UI regressions open one over plain
  // HTTP under a LAN name, where the browser has no navigator.clipboard)
  ...(process.env.OCTOFLEET_DEV_ORIGINS ? { allowedDevOrigins: process.env.OCTOFLEET_DEV_ORIGINS.split(",") } : {}),
  typescript: {
    ignoreBuildErrors: false,
  },
  experimental: {
    // Enable if needed for Docker
  },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          {
            key: "Content-Security-Policy",
            value: "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss: http: https:; img-src 'self' data: blob:; font-src 'self';",
          },
          {
            key: "X-Content-Type-Options",
            value: "nosniff",
          },
          {
            key: "X-Frame-Options",
            value: "DENY",
          },
        ],
      },
    ];
  },
};

export default nextConfig;
