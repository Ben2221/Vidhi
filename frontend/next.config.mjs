/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // Browser tests build into their own folder, so they never disturb a running dev server.
  ...(process.env.VIDHI_E2E ? { distDir: `.next-e2e${process.env.VIDHI_E2E_PART ?? ""}` } : { output: "standalone" }),
};
export default nextConfig;
