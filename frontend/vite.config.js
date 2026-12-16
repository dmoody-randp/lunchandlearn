import {defineConfig} from 'vitest/config'
import react from '@vitejs/plugin-react'

// Build with `vite build --base=./` so every asset URL is relative; the bundle
// can then be served from the S3/CloudFront root or any sub-path.
export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    include: ['test/**/*.test.js'],
  },
})
