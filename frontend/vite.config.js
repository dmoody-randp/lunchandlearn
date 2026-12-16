import {defineConfig} from 'vitest/config'
import react from '@vitejs/plugin-react'

// A VITE_MOCK=1 bundle auto-signs-in against an in-memory fake API and must never reach the
// site bucket. Such builds get a `.mock-build` marker file in dist/ so the deploy script
// (scripts/assert-not-mock.mjs) can refuse them. Normal builds never contain the marker.
const mockMarker = () => ({
  name: 'mock-build-marker',
  generateBundle() {
    if (process.env.VITE_MOCK === '1') {
      this.emitFile({type: 'asset', fileName: '.mock-build', source: 'built with VITE_MOCK=1; do not deploy\n'})
    }
  },
})

// Build with `vite build --base=./` so every asset URL is relative; the bundle
// can then be served from the S3/CloudFront root or any sub-path.
export default defineConfig({
  plugins: [react(), mockMarker()],
  test: {
    environment: 'jsdom',
    include: ['test/**/*.test.js'],
  },
})
