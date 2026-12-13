import { defineConfig } from 'vite';

export default defineConfig({
  server: {
    proxy: { '/chat': 'http://127.0.0.1:8080' },
  },
});
