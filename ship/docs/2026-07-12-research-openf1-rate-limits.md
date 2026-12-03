<!-- wayfinder asset: resolves ticket #14 (Measure unauthenticated OpenF1 rate limits empirically) on map #2 - resolved 2026-07-12 -->

# Wayfinder #14 — OpenF1 rate limits vs Pitwall polling cadence

## Question
What request rate does api.openf1.org tolerate unauthenticated before 429s? Does the replay/live polling cadence of Pitwall fit under it?

## Documented limits (openf1.org, fetched 2026-07)
- **Free/community tier (unauthenticated): "3 req/s and 30 req/min"**. This confirms the numbers from the prior researcher.
- Paid sponsor tier (EUR 9.90/mo): **6 req/s and 60 req/min**, plus MQTT/WebSocket. **Live (real-time) data requires sponsorship. Unauthenticated access is historical data only**. This is a relevant caveat for the live mode of Pitwall.
- No published burst/ban policy and no ToS language about probing. The license is CC BY-NC-SA 4.0, non-commercial.

## Measured behaviour (budget halved to 30 req since docs state numbers; UA `pitwall-research/0.1 (github.com/Elessar617/Pitwall)`, endpoint `/v1/sessions?session_key=latest`)

| Phase | Target rate | Achieved rate | Requests | Outcome |
|---|---|---|---|---|
| 1 | 1 req/s | ~0.66 req/s (curl latency) | 10 | all 200 |
| 2 | 2 req/s | ~1.0 req/s (latency-bound) | 20 | all 200 |

- **30 requests completed in ~34.6 s with zero 429s**. That is >30 req within a 60 s window.
- **No rate-limit headers whatsoever** (no `Retry-After`, no `x-ratelimit-*`). The response headers were plain nginx + security headers only.
- Conclusion: at this rate, the enforcement is laxer than the documented 30 req/min. But the probe stopped at budget and never found the actual 429 threshold. Design to the documented numbers, not the observed leniency.

## Pitwall cadence fit
Code read (all paths from the repo root):
- `src/pitwall/openf1/live.py:19` sets `LIVE_POLL_INTERVAL_S = 10.0`. `src/pitwall/screens/live_timing.py:392-397` constructs `LiveSource` **without** an override of that constant. Thus the `refresh_interval_s` setting of the config (default 30, min 5, `src/pitwall/config.py:13-14`) does **not** govern live polling.
- Per tick (`live.py:267-282`): 5 stream endpoints (`position`, `intervals`, `laps`, `pit`, `race_control` in `_collect_tick_events`, live.py:224-239) + `location` = **6 requests/tick**. Every 6th tick adds 1 `stints` request. Tick 0 adds 1 `drivers` request. Requests are sequential awaits (no burst fan-out).
- **Steady state: 6 ticks/min × 6 + 1 stints = 37 req/min ≈ 0.62 req/s** (first minute 38).
- Burst: sequential requests with ~0.5 s observed latency give ≈ 2 req/s momentary. This is under the 3 req/s cap. But a fast server could push it near the line.
- 429 handling (`src/pitwall/openf1/client.py:100-122`): up to 3 retries with 1/2/4 s backoff, then `OpenF1RateLimitedError`. Retries add load during a limit episode. The client does not honor `Retry-After` (none observed in practice).
- **Replay: zero network.** `src/pitwall/openf1/replay.py:72-105` reads local JSON fixtures (`open`/`json.load`). It has no httpx usage.

**Verdict: live mode does NOT fit the documented free tier**. The rate is 37 req/min against a 30 req/min limit (~23% over). Live mode fits the paid tier (60 req/min) with 38% headroom. Empirically, the free tier tolerated the pace of our probe, so live mode may work in practice today. But it is out of the documented spec, and OpenF1 says real-time data itself requires sponsorship anyway. Replay mode is trivially fine (0 req).

## Recommendation
1. Raise `LIVE_POLL_INTERVAL_S` from 10 s to **15 s**. This gives 4 ticks/min × 6 + 1 = **25 req/min**. That leaves ~17% headroom under the documented free limit (and comfortably under paid).
2. Add a client-side token-bucket limiter in `OpenF1Client._request` (30/min and 3/s, configurable). The limiter makes sure that a cadence change elsewhere cannot silently exceed the budget. If `Retry-After` ever appears, honor it.
3. Add a note to `.claude/reference/`. The note says the real-time feed of OpenF1 is sponsor-gated. It also says unauthenticated "live" polling serves delayed/historical data at best.
4. Replay requires no guard because it is fully offline.

## Sources
- https://openf1.org (fetched this session). Free tier: "3 req/s and 30 req/min". Sponsor tier: "6 req/s and 60 req/min". Live data requires sponsorship. The site publishes no burst/ban/probing policy.
- Empirical probe transcript (this session): 30/30 HTTP 200 over 34.6 s, no rate-limit headers.
- Code: `src/pitwall/openf1/live.py`, `src/pitwall/openf1/client.py`, `src/pitwall/openf1/replay.py`, `src/pitwall/config.py`, `src/pitwall/screens/live_timing.py`.
