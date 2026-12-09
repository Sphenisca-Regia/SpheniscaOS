// SPDX-License-Identifier: MPL-2.0
//! Trailing-edge debounce. A burst of hot-plug events (a dock brings up
//! its monitor, hub, keyboard and network one after another, and a loose
//! cable flaps) gives one reconcile, `delay` after the last event.
//!
//! A cable that never stops flapping must not starve the reconcile, so the
//! wait is capped at `cap` after the first event of a burst.
//!
//! The type holds no clock: callers pass `now`, and the tests pass made-up
//! instants.
use std::time::{Duration, Instant};

#[derive(Debug, Clone)]
pub struct Debounce {
    delay: Duration,
    cap: Duration,
    first: Option<Instant>,
    last: Option<Instant>,
}

impl Debounce {
    /// The cap is five times the delay.
    pub fn new(delay: Duration) -> Self {
        Self::with_cap(delay, delay.saturating_mul(5))
    }

    pub fn with_cap(delay: Duration, cap: Duration) -> Self {
        Self {
            delay,
            cap: cap.max(delay),
            first: None,
            last: None,
        }
    }

    /// Records an event at `now`.
    pub fn event(&mut self, now: Instant) {
        if self.first.is_none() {
            self.first = Some(now);
        }
        // Events can arrive out of order across threads; keep the latest.
        self.last = Some(self.last.map_or(now, |l| l.max(now)));
    }

    /// When the pending burst is due, if one is pending.
    pub fn deadline(&self) -> Option<Instant> {
        let first = self.first?;
        let last = self.last.unwrap_or(first);
        let trailing = last.checked_add(self.delay).unwrap_or(last);
        let capped = first.checked_add(self.cap).unwrap_or(first);
        Some(trailing.min(capped))
    }

    /// Whether a burst is due at `now`. Returns true once per burst and
    /// clears it.
    pub fn due(&mut self, now: Instant) -> bool {
        match self.deadline() {
            Some(d) if d <= now => {
                self.clear();
                true
            }
            _ => false,
        }
    }

    pub fn pending(&self) -> bool {
        self.first.is_some()
    }

    pub fn clear(&mut self) {
        self.first = None;
        self.last = None;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const S: Duration = Duration::from_secs(1);

    fn ms(n: u64) -> Duration {
        Duration::from_millis(n)
    }

    #[test]
    fn idle_is_never_due() {
        let t0 = Instant::now();
        let mut d = Debounce::new(S);
        assert_eq!(d.deadline(), None);
        assert!(!d.due(t0 + ms(10_000)));
    }

    #[test]
    fn single_event_fires_after_delay() {
        let t0 = Instant::now();
        let mut d = Debounce::new(S);
        d.event(t0);
        assert!(d.pending());
        assert!(!d.due(t0 + ms(999)));
        assert!(d.due(t0 + ms(1000)));
        // Once.
        assert!(!d.due(t0 + ms(5000)));
        assert!(!d.pending());
    }

    #[test]
    fn burst_fires_once_after_the_last_event() {
        let t0 = Instant::now();
        let mut d = Debounce::new(S);
        let mut fired = 0;
        // Events every 200 ms for 1.6 s: plug, unplug, plug... inside the
        // debounce. Check every 10 ms of fake time.
        for step in 0..=400u64 {
            let now = t0 + ms(step * 10);
            if step * 10 <= 1600 && step % 20 == 0 {
                d.event(now);
            }
            if d.due(now) {
                fired += 1;
                assert_eq!(step * 10, 2600, "fires 1 s after the last event");
            }
        }
        assert_eq!(fired, 1);
    }

    #[test]
    fn endless_flapping_is_capped() {
        let t0 = Instant::now();
        let mut d = Debounce::new(S);
        let mut fired_at = Vec::new();
        for step in 0..=2000u64 {
            let now = t0 + ms(step * 10);
            if step % 10 == 0 {
                d.event(now); // every 100 ms, forever
            }
            if d.due(now) {
                fired_at.push(step * 10);
            }
        }
        // Every 5 s at most, never starved.
        assert!(fired_at.len() >= 3, "{fired_at:?}");
        assert_eq!(fired_at.first(), Some(&5000));
        for pair in fired_at.windows(2) {
            if let [a, b] = pair {
                assert!(b - a <= 5100, "{fired_at:?}");
            }
        }
    }

    #[test]
    fn out_of_order_events() {
        let t0 = Instant::now();
        let mut d = Debounce::new(S);
        d.event(t0 + ms(500));
        d.event(t0 + ms(100));
        assert_eq!(d.deadline(), Some(t0 + ms(1500)));
    }

    #[test]
    fn zero_delay_fires_at_once() {
        let t0 = Instant::now();
        let mut d = Debounce::new(Duration::ZERO);
        d.event(t0);
        assert!(d.due(t0));
    }
}
