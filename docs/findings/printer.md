# Printer

Back to [FINDINGS.md](../FINDINGS.md).

- 2026-12-18. After the last connection retry, `printer.connect` now adds a Local Network hint for
  macOS `EHOSTUNREACH`. The warning flows through `loaded` to printer.py and autoprint.py. The regression
  test simulates that error, a refused connection, and a non-macOS host without contacting a printer.

- 2026-12-18, handle follow-up. Bambu Studio showed the printer online and idle while all four
  TCP attempts from Codex immediately returned macOS error 65 (No route to host). The address matched
  Studio's established local connection. Enabling Local Network for ChatGPT, the app hosting Codex,
  restored live status in 1.2 s (olive ABS in A3, 85% left). No evidence that longer retries were needed.
  Reopening the sliced package through Studio's File > Open restored a blank preview with a disabled
  Print plate button. Confirmed smooth plate, 0.6 mm, 7.05 g total including 0.19 g support, 19m54s,
  and Print plate enabled. The physical plate still needs checking.

- MQTT over TLS, port 8883, user `bblp`, password = access code; one `pushall` request. The certificate is checked against Bambu's own. Status works in normal mode.
- Its Wi-Fi sleeps, so the first connection may fail. It cannot report the plate or the real hot end. Other brands show as plain "PLA".
- The code is in the keychain and worked on 2026-12-18 (docs/CLI.md).

- 2026-12-19. The status also has temperatures and fans: `chamber_temper`, `bed_temper`, `nozzle_temper`, and the fans from 0 to 15.
  `big_fan1` is the aux fan and `big_fan2` the chamber fan (our assumption).
  During an ABS print `big_fan1` was at 6 for the first minutes and `big_fan2` stayed 0, which agrees with it. Idle: chamber 27 °C, plate 23 °C, nozzle 27 °C, fans 0.
  There is no reading from a print yet.
- 2026-12-20. The printer's menu has no PolySonic. The slot then stays on its old setting (here PolyLite, clear). The tool ignores that setting
  and uses `[loaded]` ("Which source names a spool", below).
- 2026-12-20. How to see a Bambu tag, read from the printer with three Bambu spools and PolySonic in A4: `tag_uid` and `tray_uuid` are all zeros only for A4,
  and its `remain` is -1. Do not use `tray_is_bbl_bits`: it was `f` (all four slots), also for A4. `tray_exist_bits` was `f` with four spools in. It probably
  shows which slots are empty, but no empty slot was tested.
- 2026-12-20. A Silk Gold spool with an RFID tag reports #FFC600. The inventory has #E5B03D (delta 7.7, limit 6). `loaded()` now accepts up to 8, only for the config entry of that slot and only if no other spool fits.

## Which source names a spool (2026-12-20, the user's rules, built in `printer.loaded`)

Only an RFID tag proves what is in a slot. Each other name on the printer is a setting that a person selected, so it is never used.

| The AMS slot | `[loaded]` says | The tool |
|---|---|---|
| Has a Bambu tag | Something else | Uses the printer and says that config.toml is wrong |
| No tag | A spool of another brand | Uses config.toml, without `--use` |
| No tag | A Bambu spool | Says that config.toml is wrong, because a Bambu spool has a tag. Then as the next row |
| No tag | Nothing | Puts the slot in `unknown`. `autoprint.py` stops and tells the LLM to ask the user |
| Empty (sensor) | Any spool | Uses no spool and says that config.toml is wrong |

- When the printer is off or cannot be read, the tool uses `[loaded]` for all slots and gives a warning. The user decided this on 2026-12-20
  ("Use my config"). The code already did it.
- `--use A4=ID`, `--filament` and `--filaments project` do not stop.
- The external holder has no tag reader and no sensor. Only `[loaded]` names its spool. Without an entry, it is left out with a warning,
  because an old setting there must not stop each print. This was my choice, not the user's.
- The sensor is `tray_exist_bits`: hexadecimal, bit = 4 x AMS + slot. Seen: `f` with four spools. No empty slot was seen in a real
  report, so that row is proved only by tests with made-up reports. If the field is missing, no slot is called empty.
- Tried on the real report: A4 (PolySonic, set to PolyLite on the printer) is found without `--use`. Without its entry, the tool asks.
- `printer.py --save` writes only spools with a known id, and clears empty slots.
