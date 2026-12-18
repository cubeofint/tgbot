BEGIN;
CREATE SCHEMA IF NOT EXISTS coint_v3;

CREATE TABLE IF NOT EXISTS coint_v3.runs (
    id BIGINT PRIMARY KEY,
    actor BIGINT NOT NULL,
    paused BOOLEAN NOT NULL DEFAULT FALSE,
    config JSONB NOT NULL CHECK (jsonb_typeof(config) = 'object'),
    results JSONB CHECK (jsonb_typeof(results) = 'object'),
    closed_at BIGINT,
    CHECK ((results IS NULL) = (closed_at IS NULL))
);

CREATE TABLE IF NOT EXISTS coint_v3.entries (
    run BIGINT NOT NULL REFERENCES coint_v3.runs(id),
    ticket INTEGER NOT NULL CHECK (ticket > 0),
    uid TEXT NOT NULL CHECK (btrim(uid) <> ''),
    player TEXT NOT NULL CHECK (btrim(player) <> ''),
    joined BIGINT NOT NULL,
    excluded BOOLEAN NOT NULL DEFAULT FALSE,
    inviter INTEGER,
    code TEXT NOT NULL UNIQUE,
    PRIMARY KEY (run, ticket),
    UNIQUE (run, uid),
    UNIQUE (run, player),
    CHECK (inviter < ticket),
    FOREIGN KEY (run, inviter) REFERENCES coint_v3.entries(run, ticket)
);
COMMIT;
