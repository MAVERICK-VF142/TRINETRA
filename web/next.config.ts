import type { NextConfig } from "next";

// Built to plain files, which the backend serves. There is no Node.js server in production,
// and the browser sees one origin for pages and API.
const config: NextConfig = {
  output: "export",
  trailingSlash: true,
  // Only for `npm run dev`; ignored by the export.
  ...(process.env.NODE_ENV === "development" && {
    output: undefined,
    rewrites: async () => [
      { source: "/api/:path*", destination: "http://127.0.0.1:8000/api/:path*" },
    ],
  }),
};

export default config;
