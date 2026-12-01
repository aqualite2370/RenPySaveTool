import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { spawn } from 'node:child_process';
import path from 'node:path';

// The browser preview calls the same core as the desktop, on loopback only.
export default defineConfig({
  plugins: [react(), {
    name: 'renpy-save-local-core',
    configureServer(server) {
      server.middlewares.use('/api/core', (req, res) => {
        const origin = req.headers.origin;
        const host = req.headers.host;
        if (req.method !== 'POST' || !host || !['127.0.0.1:1428', 'localhost:1428'].includes(host)
          || (origin && !['http://127.0.0.1:1428', 'http://localhost:1428'].includes(origin))
          || req.headers['x-renpysavetool-client'] !== 'local') {
          res.statusCode = 403; res.end('Forbidden'); return;
        }
        let body = '';
        req.on('data', chunk => { body += chunk; if (body.length > 2_000_000) req.destroy(); });
        req.on('end', () => {
          const proc = spawn(process.env.RENPY_SAVE_PYTHON || 'python', [path.resolve('core/renpy_core.py')], {
            windowsHide: true, env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
          });
          let out = ''; let err = '';
          proc.stdout.on('data', data => { out += data; });
          proc.stderr.on('data', data => { err += data; });
          proc.on('error', error => { res.statusCode = 500; res.end(JSON.stringify({ ok: false, error: error.message })); });
          proc.on('close', () => {
            if (res.writableEnded) return;
            res.setHeader('Content-Type', 'application/json; charset=utf-8');
            res.end(out || JSON.stringify({ ok: false, error: err || 'Core process ended unexpectedly' }));
          });
          proc.stdin.end(body);
        });
      });
    },
  }],
  server: { host: '127.0.0.1', port: 1428, strictPort: true },
  clearScreen: false,
});
