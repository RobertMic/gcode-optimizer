# Time and reordering

Back to [FINDINGS.md](../FINDINGS.md).

## Time

- Prints are limited by flow: travel is about 5%. A colour change costs about 1.5 min plus purging; no prime tower saves about 7%.
- On 0.2 mm, 1 h is impossible for the card (81.5 min of pure extrusion at 2 mm³/s); on 0.4 mm, 20 min is (14 min are fixed).
- Time jumps with layer height because the number of layers with colour changes does. The search must try every layer height; stepping one at a time stopped at 0.16 mm and missed 0.24 mm.
- Grouping layers of one colour gains nothing. Letting the nozzle touch neighbours saves 4 to 8 min but counts as collisions.

## Reordering

- Without `--max-rise`, `gbench` found 4,056 toolhead collisions. Restore state comments (`LAYER_HEIGHT`, `LINE_WIDTH`) at seams. Reuse a change block only if it purges enough. The final unload is not a colour change.
