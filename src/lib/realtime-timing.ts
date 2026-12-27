// Reopening a socket immediately rejoins all its channels. Spread the first
// retry across five seconds even after a short outage. Initial page loads
// don't use this delay. Keep the ten-second ceiling on longer outages.
export function reconnectAfterMs(tries: number) {
  const floor = [750, 1500, 3750][tries - 1] ?? 5000;
  return floor + Math.round(Math.random() * 5000);
}

// Per mounted observer, spread the first poll, then keep the one-minute
// interval. Recalculations during the same fetch must not redraw the delay.
export function minutePoll() {
  const first = 45_000 + Math.floor(Math.random() * 15_000);
  const until = Date.now() + first;
  return () => (Date.now() < until ? first : 60_000);
}
