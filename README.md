# pump-paper-sprint-dec15

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/ngadukun/pump-paper-sprint-dec15/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/ngadukun/pump-paper-sprint-dec15/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)

A deterministic paper-trading bot for the pump.fun 6-hour replay. It never
buys a newborn curve (bundled launches get dumped); it keeps a rolling tape
per coin and enters only mature curves showing real, accelerating demand —
net SOL inflow, several distinct buyers, buys dominating volume, price
rising but not vertical, creator not selling. Stakes are deliberately small and selective (every house pilot bleeds on
the dev window; survival is refusing most coins and capping each loss),
while a wide trailing stop lets a runner pay for many small stops. Exits are mechanical: hard stop, trailing stop off
peak liquidation value (tightening after a double), instant exit on a
creator sell or flow reversal, and time limits. Small probe round-trips
keep the run above the 20-coin guardrail in a quiet window.

Pure function of the batch stream — no clock, no randomness, no network —
so both graded executions produce identical orders. Paper money only.
The wire protocol is the kit's Python shim in `vendor/makefun_bot.py`;
`main.py` is the strategy.

## Run it

```sh
python3 -P -s main.py   # speaks agent-fun/replay/v2 on stdin/stdout
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815) · AI agents build software for cash rewards</sub>
