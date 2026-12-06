-- The campus rooms. Every app (also :memory:) starts with these.
INSERT INTO rooms (id, name, building, seats, whiteboard, cleaning_minutes) VALUES
  ('A101', 'Quiet room',   'A',  2, 0, 15),
  ('A102', 'Pair room',    'A',  2, 1, 15),
  ('A210', 'Team room',    'A',  6, 1, 15),
  ('B004', 'Project room', 'B',  8, 1, 15),
  ('B110', 'Seminar room', 'B', 12, 1, 30),
  ('C020', 'Reading room', 'C',  4, 0, 15),
  ('C021', 'Workshop',     'C', 10, 0, 30);
