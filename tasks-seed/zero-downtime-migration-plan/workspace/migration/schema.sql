CREATE TABLE orders (
    order_id       BIGSERIAL PRIMARY KEY,
    customer_id    BIGINT       NOT NULL,
    customer_name  TEXT         NOT NULL,
    status         TEXT         NOT NULL,
    total_cents    BIGINT       NOT NULL,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX orders_customer_id_idx ON orders (customer_id);
CREATE INDEX orders_created_at_idx  ON orders (created_at);
-- updated_at is maintained by an application-side ORM hook, there is no trigger.
