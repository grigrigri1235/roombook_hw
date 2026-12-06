# PACKAGES

<!-- Copy this file to PACKAGES.md on main, fill it in, commit it, then tag that commit
     (your pre-join tag). Format rules: docs/packages_map.md. Check it: python tools/check_tags.py -->

## Map

| role | branch | tag |
|---|---|---|
| spec | waitlist | waitlist-ready |
| open-1 | room-heatmap | heatmap-ready |
| open-2 | smart-suggest | suggest-ready |
| baseline | main | v0.1.0-baseline |
| pre-join | main | v0.9.0-pre-join |
| joined | main | v1.0.0 |

## Merge order

1. spec
2. open-1
3. open-2

## Expected clashes

- `config/plugins.txt`: every branch adds one line. Fix: keep all lines.
- `docs/app.md`: two branches add a section. Fix: keep both.
- `booking.cancelled` event: spec and open-1 both react to a freed slot. Check who runs first with
  `python -m roombook.plugins --list`.
