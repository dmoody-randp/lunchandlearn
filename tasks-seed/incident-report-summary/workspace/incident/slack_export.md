# #inc-checkout-0311 (exported)

**14:02 Priya N.** seeing elevated 5xx on checkout, looking. (pager fired a few min ago)
**14:05 Priya N.** dashboards show DB connection pool saturated on checkout-api pods. Starting to dig.
**14:09 Marcus T.** FYI we shipped checkout-api v2.41.0 at 13:30 (new promo-code lookup). Could be related?
**14:14 Priya N.** Only 2 of 12 pods were upgraded at first (canary). Error rate is across all pods though, so doubtful.
**14:18 Priya N.** Declaring SEV-2. I'm IC. Marcus, you're comms.
**14:20 Marcus T.** Status page updated: "Degraded checkout performance".
**14:26 Priya N.** Rolling back v2.41.0 -> v2.40.3 to be safe.
**14:34 Priya N.** Rollback complete on all pods. Errors NOT improving. Actually worse, payments-gw queue is growing.
**14:38 Dana K.** (payments) payments-gw is retrying failed authorizations aggressively, 3 retries w/ no backoff. Doubling load on the DB.
**14:44 Dana K.** Found it: the nightly "ledger-reconcile" cron job was moved from 02:00 to 13:40 UTC in config change CHG-5521 yesterday (timezone mistake, intended local 02:00). It holds long table locks on `payments_ledger` for ~90 min.
**14:47 Priya N.** That explains the pool saturation: checkout writes to payments_ledger and blocks on the locks.
**14:52 Dana K.** Killing the reconcile job now.
**14:55 Dana K.** Job killed, locks released. Pool recovering.
**15:03 Priya N.** Error rate falling. payments-gw still draining the retry backlog.
**15:12 Priya N.** All clear, alerts resolved. Keeping incident open for follow-ups.
**15:20 Marcus T.** Status page: resolved. Total customer-visible window per status page: 14:20-15:12.
**15:31 Priya N.** Rough impact numbers from analytics: ~18,400 checkout attempts in window, ~7,900 failed (43%). Estimated lost orders ~5,200 after customers retried (avg basket $64). Also 312 customers were double-authorized (card holds) because of the retry storm; holds auto-release in 3-5 days.
**15:40 Dana K.** Follow-ups I'd propose: (1) fix CHG-5521 schedule & add a lint for TZ in cron config, (2) payments-gw retries need exponential backoff + jitter + budget, (3) ledger-reconcile should use row-level batches instead of table locks, (4) alert on lock wait time, (5) comms: notify the 312 double-auth customers proactively.
**15:44 Priya N.** Also (6): our first-hour runbook didn't mention checking recent *config/cron* changes, only deploys. We lost ~25 min on the rollback red herring.
**15:50 Marcus T.** Support has had 640 tickets so far, mostly "payment failed" / "charged twice".
