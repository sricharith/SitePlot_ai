const base = (process.env.SITEPILOT_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
export default {
  poweredByHeader: false,
  experimental: { proxyClientMaxBodySize: "50mb" },
  async rewrites() {
    return [{ source: "/api/:path*", destination: base + "/api/:path*" }];
  }
};
