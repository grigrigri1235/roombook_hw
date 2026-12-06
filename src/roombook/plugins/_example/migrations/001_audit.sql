CREATE TABLE example_audit (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  booking_id TEXT NOT NULL,
  line       TEXT NOT NULL,
  at         TEXT NOT NULL
);
