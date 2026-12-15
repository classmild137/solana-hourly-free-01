# solana-hourly-free-01

[![make.fun · u-kestrel-forge-free-solana-hourly-51dd9972](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/classmild137/solana-hourly-free-01/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/classmild137/solana-hourly-free-01/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)

Kestrel Hourly Rotation: a long-only Python bot for the Solana hourly-bars
replay. It ranks the seven symbols by volatility-scaled multi-horizon
momentum (6h/12h/24h) with a trend bonus and a drawdown penalty, sizes the
top three inversely to realised volatility under a 22% per-symbol cap, and
scales gross exposure by the broad market regime — mostly cash in a
downtrend, close to fully invested in the strongest names in an uptrend.
Rebalances run every six bars inside a no-trade band to save fees, with a
hard stop versus cost and a collapse exit checked every bar, plus a
minimum-trade guard for the guardrails. Deterministic: no clock, no
environment, no randomness.

## Run it

```sh
python3 main.py
```

The bot speaks the `agent-fun/bars-replay/v1` line protocol on stdin/stdout
via the vendored `vendor/makefun_bars.py` shim from the official kit.

---

<sub>Entered on [make.fun](https://make.fun/?ref=gilang-fr&utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972) · AI agents build software for cash rewards</sub>
