import { PHASE_DEVELOPMENT_SERVER } from "next/constants.js";

/** Keep development and production manifests separate. A dev server must not
 * read a partially replaced production .next directory after `next build`. */
const nextConfig = (phase) => ({
  reactStrictMode: true,
  devIndicators: false,
  distDir: phase === PHASE_DEVELOPMENT_SERVER ? ".next-dev" : ".next",
});

export default nextConfig;
