import '@testing-library/jest-dom'

// jsdom has no IntersectionObserver — provide a safe no-op default so any
// component that observes an element (e.g. ThemeProvider's .sc-reveal
// fade-in) doesn't throw in every test that happens to render it. Tests
// that need to assert on the observer's actual callback behavior stub
// their own mock via vi.stubGlobal, which overrides this default.
class NoopIntersectionObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
}
// @ts-expect-error -- test-environment polyfill, not a spec-complete implementation
globalThis.IntersectionObserver = NoopIntersectionObserver
