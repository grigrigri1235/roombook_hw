"""Row <-> model mapping per domain. Only the owning domain imports its repo;
other domains call that domain's public functions instead.
Model fields and column names match (same names in core/models.py and 001_schema.sql),
except Mail.to <-> outbox.to_addr and bool fields stored as 0/1 (rooms.whiteboard, active)."""
