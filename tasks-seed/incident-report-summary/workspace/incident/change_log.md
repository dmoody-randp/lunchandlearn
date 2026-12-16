# Change log excerpts (UTC)

- 2026-03-10 16:05  CHG-5521  Ops (Sam R.)  Move ledger-reconcile cron to "02:00" (config interpreted as UTC-8 local in old scheduler; new scheduler is UTC) -> effective 13:40 UTC daily. Approved by: peer review skipped (marked low-risk).
- 2026-03-11 13:30  DEPLOY    checkout-api v2.41.0 canary 2/12 pods, full rollout planned 14:30 (never completed).
- 2026-03-11 14:26  ROLLBACK  checkout-api v2.40.3 all pods.
- 2026-03-11 14:52  MANUAL    ledger-reconcile job terminated by Dana K.
