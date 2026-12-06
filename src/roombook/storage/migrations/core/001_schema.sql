-- Core schema. FROZEN: change only through a CONTRACT_REQUEST.
-- Times: ISO text YYYY-MM-DDTHH:MM:SS (naive local). Money: INTEGER agorot.

CREATE TABLE id_counters (
  prefix TEXT PRIMARY KEY,
  next   INTEGER NOT NULL
);

CREATE TABLE users (
  id         TEXT PRIMARY KEY,
  email      TEXT NOT NULL UNIQUE,
  name       TEXT NOT NULL,
  role       TEXT NOT NULL CHECK (role IN ('student', 'staff', 'admin')),
  created_at TEXT NOT NULL
);

CREATE TABLE tokens (
  token      TEXT PRIMARY KEY,
  user_id    TEXT NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL,
  revoked_at TEXT
);

CREATE TABLE rooms (
  id               TEXT PRIMARY KEY,
  name             TEXT NOT NULL,
  building         TEXT NOT NULL,
  seats            INTEGER NOT NULL CHECK (seats > 0),
  whiteboard       INTEGER NOT NULL DEFAULT 0 CHECK (whiteboard IN (0, 1)),
  cleaning_minutes INTEGER NOT NULL DEFAULT 15 CHECK (cleaning_minutes >= 0),
  active           INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);

CREATE TABLE closures (
  id         TEXT PRIMARY KEY,
  room_id    TEXT REFERENCES rooms(id),   -- NULL = all rooms
  start      TEXT NOT NULL,
  end        TEXT NOT NULL CHECK (end > start),
  reason     TEXT NOT NULL,
  created_by TEXT NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL
);

CREATE TABLE bookings (
  id            TEXT PRIMARY KEY,
  room_id       TEXT NOT NULL REFERENCES rooms(id),
  user_id       TEXT NOT NULL REFERENCES users(id),
  start         TEXT NOT NULL,
  end           TEXT NOT NULL CHECK (end > start),
  status        TEXT NOT NULL CHECK (status IN
                  ('pending', 'held', 'confirmed', 'cancelled', 'expired', 'no_show', 'completed')),
  price         INTEGER NOT NULL CHECK (price >= 0),
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  expires_at    TEXT,
  checked_in_at TEXT,
  version       INTEGER NOT NULL DEFAULT 1,
  source        TEXT NOT NULL DEFAULT 'web'
);
CREATE INDEX bookings_room_start ON bookings(room_id, start);
CREATE INDEX bookings_user ON bookings(user_id, start);
CREATE INDEX bookings_status ON bookings(status, expires_at);

-- Audit log: one row per status change (written by bookings.lifecycle only).
CREATE TABLE booking_history (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  booking_id  TEXT NOT NULL REFERENCES bookings(id),
  from_status TEXT,
  to_status   TEXT NOT NULL,
  by_user_id  TEXT,
  reason      TEXT NOT NULL DEFAULT '',
  at          TEXT NOT NULL
);

-- The quote lines a booking was priced with (price = max(0, sum)).
CREATE TABLE price_lines (
  booking_id TEXT NOT NULL REFERENCES bookings(id),
  position   INTEGER NOT NULL,
  code       TEXT NOT NULL,
  label      TEXT NOT NULL,
  amount     INTEGER NOT NULL,
  PRIMARY KEY (booking_id, position)
);

-- Payment intents. key is the idempotency key sent to the gateway.
CREATE TABLE payments (
  id          TEXT PRIMARY KEY,
  booking_id  TEXT NOT NULL REFERENCES bookings(id),
  kind        TEXT NOT NULL CHECK (kind IN ('charge', 'refund')),
  key         TEXT NOT NULL UNIQUE,
  amount      INTEGER NOT NULL CHECK (amount > 0),
  status      TEXT NOT NULL CHECK (status IN ('started', 'captured', 'declined', 'unknown')),
  gateway_ref TEXT,
  attempts    INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);

-- Money that really moved. Append-only. One row per (kind, payment_key).
CREATE TABLE ledger (
  id          TEXT PRIMARY KEY,
  booking_id  TEXT NOT NULL REFERENCES bookings(id),
  kind        TEXT NOT NULL CHECK (kind IN ('charge', 'refund')),
  amount      INTEGER NOT NULL CHECK (amount > 0),
  payment_key TEXT NOT NULL,
  at          TEXT NOT NULL,
  UNIQUE (kind, payment_key)
);

CREATE TABLE outbox (
  id         TEXT PRIMARY KEY,
  to_addr    TEXT NOT NULL,
  subject    TEXT NOT NULL,
  body       TEXT NOT NULL,
  template   TEXT NOT NULL,
  booking_id TEXT,
  created_at TEXT NOT NULL,
  sent_at    TEXT
);
