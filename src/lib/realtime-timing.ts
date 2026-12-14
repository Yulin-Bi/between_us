// Supabase's socket backoff steps are 1, 2, 5 and 10 s. Keep their order
// and upper bound, spreading retries across a new window on each failure.
export function reconnectAfterMs(tries: number) {
  const base = [1000, 2000, 5000][tries - 1] ?? 10_000;
  return Math.round(base * (0.75 + Math.random() * 0.25));
}

// Per mounted observer, spread the first poll, then keep the one-minute
// interval. Recalculations during the same fetch must not redraw the delay.
export function minutePoll() {
  const first = 45_000 + Math.floor(Math.random() * 15_000);
  const until = Date.now() + first;
  return () => (Date.now() < until ? first : 60_000);
}
