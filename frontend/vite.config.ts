import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import tailwindcss from '@tailwindcss/vite';

const proxyTarget = process.env.VITE_PROXY_TARGET || 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [tailwindcss(), svelte()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      '/api': {
        target: proxyTarget,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('proxyRes', (proxyRes, req, res) => {
            const contentType = String(proxyRes.headers['content-type'] ?? '');
            if (
              contentType.includes('text/event-stream') ||
              req.url?.includes('/events')
            ) {
              req.setTimeout(0);
              res.setTimeout(0);
              if (!proxyRes.headers['cache-control']) {
                proxyRes.headers['cache-control'] = 'no-cache, no-transform';
              }
              if (!proxyRes.headers['x-accel-buffering']) {
                proxyRes.headers['x-accel-buffering'] = 'no';
              }
            }
          });
        },
      },
      '/health': {
        target: proxyTarget,
        changeOrigin: true,
      },
    },
  },
});
