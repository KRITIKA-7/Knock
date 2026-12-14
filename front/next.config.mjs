import path from 'path';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const BACKEND_URL = process.env.BACKEND_URL || process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000';

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  outputFileTracingRoot: __dirname,
  async rewrites() {
    return [
      {
        source: '/auth/:path*',
        destination: `${BACKEND_URL}/auth/:path*`,
      },
      {
        source: '/candidates/:path*',
        destination: `${BACKEND_URL}/candidates/:path*`,
      },
      {
        source: '/sessions/:path*',
        destination: `${BACKEND_URL}/sessions/:path*`,
      },
      {
        source: '/startups/:path*',
        destination: `${BACKEND_URL}/startups/:path*`,
      },
      {
        source: '/proof/:path*',
        destination: `${BACKEND_URL}/proof/:path*`,
      },
      {
        source: '/health',
        destination: `${BACKEND_URL}/health`,
      },
      {
        source: '/domains',
        destination: `${BACKEND_URL}/domains`,
      },
    ];
  },
};

export default nextConfig;
