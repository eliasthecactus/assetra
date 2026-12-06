/** jsdom has no ResizeObserver (PrimeNG tabs use it): a no-op stand-in for specs. */
class NoopResizeObserver {
  observe(): void {
    // Nothing is laid out in jsdom.
  }
  unobserve(): void {
    // See observe().
  }
  disconnect(): void {
    // See observe().
  }
}

export function installResizeObserver(): void {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver ??= NoopResizeObserver;
}
