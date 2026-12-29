CREATE TABLE IF NOT EXISTS draws (
    id          SERIAL PRIMARY KEY,
    lottery     TEXT NOT NULL,            -- e.g. KARUNYA
    draw_no     TEXT NOT NULL,            -- e.g. KR-720
    draw_date   DATE NOT NULL,
    source_url  TEXT NOT NULL UNIQUE,     -- lets us skip anything already imported
    source_item_id TEXT UNIQUE,           -- official listing ID used to fetch the PDF
    fetched_at  TIMESTAMPTZ DEFAULT now(),
    imported_at TIMESTAMPTZ,
    UNIQUE (lottery, draw_no)
);

ALTER TABLE draws ADD COLUMN IF NOT EXISTS source_item_id TEXT UNIQUE;
ALTER TABLE draws ADD COLUMN IF NOT EXISTS imported_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS results (
    id        SERIAL PRIMARY KEY,
    draw_id   INT NOT NULL REFERENCES draws(id) ON DELETE CASCADE,
    tier      TEXT NOT NULL,              -- '1', '2', ... '10', 'CONS'
    ticket    TEXT NOT NULL,              -- 'KN123456' or '4821' for small prizes
    last4     CHAR(4) NOT NULL,
    last3     CHAR(3) NOT NULL,
    prize_amount TEXT,
    UNIQUE (draw_id, tier, ticket)
);

ALTER TABLE results ADD COLUMN IF NOT EXISTS prize_amount TEXT;

CREATE TABLE IF NOT EXISTS predictions (
    id                  BIGSERIAL PRIMARY KEY,
    prediction_date     DATE NOT NULL,
    lottery             TEXT NOT NULL,
    target_draw_date    DATE NOT NULL,
    min_prize_amount    INTEGER NOT NULL DEFAULT 5000,
    top_n               INTEGER NOT NULL,
    digit_length        SMALLINT NOT NULL CHECK (digit_length IN (3, 4)),
    rank                INTEGER NOT NULL,
    predicted_value     TEXT NOT NULL,
    is_hit              BOOLEAN,
    evaluated_draw_no   TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    evaluated_at        TIMESTAMPTZ,
    UNIQUE (
        prediction_date,
        lottery,
        target_draw_date,
        min_prize_amount,
        top_n,
        digit_length,
        rank
    )
);

CREATE INDEX IF NOT EXISTS idx_draws_lottery ON draws(lottery, draw_date);
CREATE INDEX IF NOT EXISTS idx_predictions_target
    ON predictions(lottery, target_draw_date, is_hit);

CREATE TABLE IF NOT EXISTS first_prize_predictions (
    id                BIGSERIAL PRIMARY KEY,
    prediction_date   DATE NOT NULL,
    lottery           TEXT NOT NULL,
    target_draw_date  DATE NOT NULL,
    rank              INTEGER NOT NULL CHECK (rank > 0),
    predicted_value   CHAR(3) NOT NULL CHECK (predicted_value ~ '^[0-9]{3}$'),
    is_hit            BOOLEAN,
    evaluated_draw_no TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    evaluated_at      TIMESTAMPTZ,
    UNIQUE (prediction_date, lottery, target_draw_date, rank),
    UNIQUE (prediction_date, lottery, target_draw_date, predicted_value)
);

CREATE INDEX IF NOT EXISTS idx_first_prize_predictions_target
    ON first_prize_predictions(lottery, target_draw_date, is_hit);
