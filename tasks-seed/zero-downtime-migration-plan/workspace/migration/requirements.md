# Target & constraints

## Target
`orders` gets `first_name TEXT NOT NULL` and `last_name TEXT NOT NULL`. `customer_name` is eventually removed.
Splitting rule agreed with product: last whitespace-separated token = last_name, everything before = first_name; single-token names -> first_name = the token, last_name = '' (empty string, flagged for later clean up). Names with a leading/trailing whitespace are trimmed.

## Hard constraints
1. **Zero downtime** — no maintenance window, no write outage > 1 s, SLO 99.95% on `order-api`.
2. No long locks on `orders`: any lock held longer than 2 s at peak is unacceptable (ACCESS EXCLUSIVE in particular).
3. Replication lag on the replica must stay under 30 s.
4. `support-console` cannot be changed for ~3 months and must keep working with `customer_name` throughout.
5. `analytics-etl` runs `SELECT *`; adding columns will change its output - the warehouse load fails on unknown columns unless they are coordinated.
6. Every step must be individually reversible until the final destructive step; a rollback plan is required for each phase.
7. Team: 3 backend engineers, 1 DBA. Target completion within 6 weeks.

## Deliverable
A migration plan the team can execute. It will be reviewed by the DBA and the engineering manager.
