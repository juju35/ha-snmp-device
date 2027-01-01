# SNMP Device — Agent Context

## Purpose
Home Assistant custom integration (domain `snmp_device`): any SNMP device set up from the UI, one device per entry, traffic totals that survive wraps and restarts. The domain `snmp` belongs to the core: never use it.

## Architecture

- `client.py` — `SnmpClient.get()` / `table()` over pysnmp (v1, v2c, v3). `table()` reads several columns side by side; a column that fails is **left out** of the answer (an empty one is a table the device does not have). One engine per set of v3 credentials and one for all the communities (`_Engines`): pysnmp mixes up the keys of two devices with the same user name. A client is closed after use. `SnmpAuthError` ≠ `SnmpError`.
- `device.py` — standard MIBs → `Identity`, `Interface`, `Reading`. Interfaces are keyed by **name**, never by index. A poll is one `get()` and one `table()`: a new column goes in `LIVE`, or in `_still` when it hardly changes. `async_probe()` keeps, for each sensor of the profiles, the first candidate the device answers.
- `traffic.py` — pure counting: `has_restarted`, `counted`, `Traffic` (saved). Each total keeps the uptime and the time of **its own** last reading: a port can be missing from some polls. No Home Assistant import.
- `coordinator.py` — polls, identity every hour, `Store` `snmp_device.<entry id>`, `_follow_yaml` while the YAML sensors are there.
- `yaml_sensors.py` + `_async_take_over` in `__init__.py` — takeover: entry data `takeover` holds interface → direction → entity ID; done once (`taken_over` in the store) when the sensors are neither in the YAML files nor in the states.
- `profiles.py` + `profiles/*.yaml` — catalogue; the user's `<config>/snmp_device/*.yaml` come first, then the longest `match`.
- `entity.py` — unique IDs `<entry id>|<interface>|<key>` (`interface_of` reads them back to delete what is no longer chosen).

## Rules
- Read only: no SET without an option off by default.
- A total never goes down and never jumps: any change in `traffic.py` comes with its test.
- A new profile sensor: OID, unit and scale checked in the maker's MIB; same `key` and `name` as the other profiles for the same thing; `ignore` for the « not supported » values; the table of the README updated (a test checks the file names).
- `pysnmp` stays a **range** in the manifest: the core pins its own version.

## Tests
`pip install -r requirements_test.txt && pytest`. `FakeSwitch` (tests/conftest.py) stands for `SnmpClient`; `extra` adds objects. CI also runs the suite on Home Assistant 2025.8.0 with pysnmp 7.1.21.
