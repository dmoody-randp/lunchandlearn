# Current state

**System:** "Orderly" order-management platform on AWS.

* Primary datastore: Amazon RDS PostgreSQL 13 (db.r5.4xlarge, Multi-AZ), 1.2 TB.
* The `orders` table has ~120 million rows and grows by ~400k rows/day; peak write load 900 writes/s (weekdays 09:00-12:00 US-East).
* The `orders.customer_name TEXT NOT NULL` column holds the full name ("Ada Lovelace"). Product wants first and last name as separate columns for personalisation and for a new KYC integration.
* Services touching `orders`:
  1. `order-api` (Java, 24 pods, reads + writes, deploys several times per day).
  2. `fulfilment-worker` (Python, 6 pods, reads, writes status only).
  3. `analytics-etl` (nightly Airflow job, reads everything with `SELECT *` into the warehouse).
  4. `support-console` (legacy PHP, reads, 1 deploy per quarter; cannot be changed quickly).
* Replication: 1 read replica used by `analytics-etl` and `support-console`.
* Schema changes are applied with Flyway from the `order-api` repo.
