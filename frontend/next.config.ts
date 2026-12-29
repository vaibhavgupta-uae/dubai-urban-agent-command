import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /* config options here */
  // optional: lets a second dev server run side by side (e.g. NEXT_DIST_DIR=.next-alt next dev -p 3001)
  distDir: process.env.NEXT_DIST_DIR || ".next",
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
