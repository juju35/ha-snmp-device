# ha-snmp-device

<!-- ha-marketplace:exclude-start -->
[![Marketplace](https://img.shields.io/badge/Marketplace-Custom-41BDF5.svg)](https://www.home-assistant.io/integrations/marketplace/)
[![Marketplace Validation](https://github.com/juju35/ha-snmp-device/actions/workflows/hacs.yml/badge.svg)](https://github.com/juju35/ha-snmp-device/actions/workflows/hacs.yml)
[![Validate](https://github.com/juju35/ha-snmp-device/actions/workflows/validate.yml/badge.svg)](https://github.com/juju35/ha-snmp-device/actions/workflows/validate.yml)
[![Lint](https://github.com/juju35/ha-snmp-device/actions/workflows/lint.yml/badge.svg)](https://github.com/juju35/ha-snmp-device/actions/workflows/lint.yml)
[![Release](https://img.shields.io/github/v/release/juju35/ha-snmp-device)](https://github.com/juju35/ha-snmp-device/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/juju35/ha-snmp-device/blob/main/LICENSE)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/julienstep9)
<!-- ha-marketplace:exclude-end -->

<p align="center"><img src="https://raw.githubusercontent.com/juju35/ha-snmp-device/main/custom_components/snmp_device/brand/icon.png" alt="SNMP Device" width="120"></p>

<p align="center">💛 <b>Free and open source.</b> Support my work with a coffee or a <a href="https://github.com/juju35/ha-snmp-device">star on GitHub ⭐</a><br>
<a href="https://buymeacoffee.com/julienstep9"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me a Coffee" height="36"></a></p>

Home Assistant integration for SNMP devices, set up from the UI: give the address of a switch, choose its ports, and it becomes a device with the link, the traffic and the rates of each port. **No YAML and no OID to look for.** A catalogue adds what each maker has of its own: temperature, PoE, battery of a UPS, disks of a NAS…

[![Open your Home Assistant instance and open a repository inside the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=juju35&repository=ha-snmp-device&category=integration)

## Features

- **Everything from the UI**: SNMP v1, v2c and v3 (authentication up to SHA-512, encryption up to AES-256); the ports, their names and their speed are read from the device
- **One device** in Home Assistant, with its maker, model, firmware, serial number and MAC address when it gives them, and a link to its admin page when it has one (port 80, else 443)
- **Ports followed by name**: their SNMP index can change when the device restarts, each one keeps its own history
- **Totals that only go up**: a 32-bit counter goes back to zero every 4.29 GB, and every counter when the device restarts. Home Assistant would take both for a reset and lose traffic; here nothing is lost, and the totals are saved
- **64-bit counters** whenever the device has them, 32-bit ones otherwise
- **Rates** worked out at each update, and optional **totals of the day and the month**, without `utility_meter`
- **Takes over your YAML sensors**, with their entity IDs and their history
- **Catalogue** of 20 profiles for switches, access points, routers, NAS, UPS and printers, and your own YAML profiles
- **Read only**: nothing is ever written to the device
- **Light on the device**: one request at a time, tables read in bulk, and what the device does not have is not asked again at each update
- **Independent of the core SNMP integration**: it is not needed, and both can run side by side
- **Diagnostics** without the address, the credentials, the MAC address or the names you gave
- English, French, German, Spanish, Italian, Dutch, Portuguese, Polish, Serbian (Cyrillic and Latin), Romanian, Danish, Swedish, Bulgarian, Russian, Ukrainian, Hungarian, Slovak, Czech, Slovenian, Latvian and Greek

## Supported devices

**Any device that answers SNMP** gets its ports: the standard tables (IF-MIB) are enough, whatever the maker. CPU and memory come with HOST-RESOURCES-MIB.

The profiles add sensors. They are written from the MIB files of the makers; a sensor is only created when the device answers it, since not every model has them all.

| Profile | Devices | Sensors |
|---|---|---|
| `standard` | Standard MIBs: PoE (POWER-ETHERNET-MIB), UPS (RFC 1628), printers (Printer-MIB) | PoE power, PoE budget, battery charge, battery runtime, battery temperature, load, output power, input voltage, output source, printed pages |
| `apc` | APC UPS and rack PDU | Battery charge, battery runtime, battery temperature, load, output power, input voltage, output source, battery replacement, PDU power, PDU energy |
| `aruba_cx` | Aruba CX switches | Temperature |
| `cisco` | Cisco IOS switches and routers | CPU usage, temperature |
| `cisco_small_business` | Cisco Small Business and Business switches (SG, CBS) | CPU usage |
| `cyberpower` | CyberPower UPS | Battery charge, battery runtime, battery temperature, load, output power, input voltage, output source |
| `dlink` | D-Link switches | CPU usage, memory usage, temperature |
| `eaton` | Eaton UPS (XUPS-MIB) | Battery charge, battery runtime, load, output power, input voltage, output source |
| `fortinet` | Fortinet FortiGate | CPU usage, memory usage, sessions |
| `hp_procurve` | HP ProCurve and Aruba switches (ArubaOS-Switch) | CPU usage, PoE power, PoE budget |
| `linux` | Net-SNMP on Linux, and Synology DSM which answers with its sysObjectID | Temperature, hottest disk, system status, power status, fan status, DSM update, load (1 min) |
| `mikrotik` | MikroTik RouterOS and SwOS | Temperature, CPU temperature, voltage, power, fan 1, fan 2 |
| `netgear` | Netgear managed (4526.10) and smart (4526.11) switches | Temperature, PoE power |
| `powerwalker` | PowerWalker UPS | Battery charge, battery runtime, temperature |
| `qnap` | QNAP NAS | Temperature, CPU temperature, hottest disk, fan |
| `teltonika` | Teltonika routers | Modem temperature |
| `tplink` | TP-Link JetStream and Omada switches | CPU usage, memory usage, PoE power, PoE budget |
| `ubiquiti_airos` | Ubiquiti airMAX radios (airOS) | Signal |
| `ubiquiti_switch` | Ubiquiti UniFi switches and EdgeSwitch | Temperature |
| `zyxel` | Zyxel firewalls and access points (ZLD) | CPU usage, memory usage |

A device is missing, or a sensor gives a wrong value? [Open an issue](https://github.com/juju35/ha-snmp-device/issues) with its diagnostics file, or [write a profile](#your-own-profiles).

## Prerequisites

- Home Assistant 2025.8 or newer
- SNMP turned on in the settings of the device, with a read-only community or user, and Home Assistant allowed to ask if the device filters addresses
- A fixed IP address for the device (recommended)

<!-- ha-marketplace:exclude-start -->
## Installation

### Via the Marketplace (recommended)

Click the button below to add the repository directly:

[![Add to the Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=juju35&repository=ha-snmp-device&category=integration)

Then click **Install** and restart Home Assistant.

Or manually:

1. Open **Settings → Marketplace → Add from link** (top right; this needs a GitHub account connected)
2. Add `https://github.com/juju35/ha-snmp-device` — Type: **Integration**
3. Open **SNMP Device** and click **Install**
4. Restart Home Assistant

### Manual

Copy `custom_components/snmp_device/` to `/config/custom_components/snmp_device/`, then restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Configuration

**Settings → Devices & services → Add integration → SNMP Device**

| Step | Field | Description |
|---|---|---|
| Address | Host, port | IP address or host name; port 161 by default |
| | SNMP version | v2c for most devices. v1 only has 32-bit counters, v3 encrypts the requests |
| Credentials | Community | v1 and v2c: a read-only one is enough |
| | User, protocols and keys | v3: keys of 8 characters or more |
| Device found | Name | Name of the device; its entity IDs start with it |
| | Ports and interfaces | The ports are chosen, the rest (VLANs, aggregates, loopback) is not |
| | Totals of the day and the month | Four more sensors per port |
| | Take over the YAML sensors | Shown when some were found, see [below](#taking-over-yaml-sensors) |

With v1 and v2c, the community travels in clear on the network: use a read-only one, or v3.

### Options

| Option | Default | Description |
|---|---|---|
| Ports and interfaces | The ports | The entities of an interface that is no longer chosen are deleted |
| Update interval | 30 s | From 10 to 600 s. Keep 30 s or less when the device only has 32-bit counters: on a busy gigabit port, they wrap every 34 s |
| Totals of the day and the month | Off | Traffic received and sent today and this month |

The address and the credentials are changed with **Reconfigure**, in the menu of the device.

## Entities

Entity names stay in English in every language, so entity IDs do not depend on the language of Home Assistant. The ports of a switch are called `Port 1`, `Port 2`…; other interfaces keep their own name.

| Entity | Notes |
|---|---|
| `binary_sensor.<device>_port_1` | Link up or down; attributes `interface`, `alias`, `enabled`, `speed_mbps` |
| `sensor.<device>_port_1_received`, `_sent` | Total in bytes, for the long-term statistics |
| `sensor.<device>_port_1_receive_rate`, `_send_rate` | In kB/s; disabled at first on a port with nothing connected |
| `sensor.<device>_port_1_received_today`, `_sent_today`, `_received_this_month`, `_sent_this_month` | With the option |
| `sensor.<device>_port_1_speed`, `_receive_errors`, `_send_errors` | Diagnostic, disabled by default |
| `binary_sensor.<device>_online` | Whether the device answered the last update |
| `sensor.<device>_last_restart` | Diagnostic |
| `sensor.<device>_uptime` | In seconds, disabled by default: it changes at every update |
| `sensor.<device>_cpu_usage`, `_memory_usage` | When the device gives them |
| Sensors of the profiles | See [Supported devices](#supported-devices) |

### With Switch Card

[Switch Card](https://github.com/juju35/ha-switch-card) draws the front panel of the switch with these entities:

```yaml
type: custom:ha-switch-card
name: Living room switch
connectivity_entity: binary_sensor.living_room_switch_online
traffic_in_entity: sensor.living_room_switch_port_1_received
traffic_out_entity: sensor.living_room_switch_port_1_sent
port_pattern: binary_sensor.living_room_switch_port_{n}
port_on_state: "on"
```

## Taking over YAML sensors

Traffic sensors written for the core SNMP integration (`platform: snmp`, `ifInOctets`, `ifOutOctets`, `ifHCInOctets`, `ifHCOutOctets`) are found in your YAML files when you add the device with the same address.

1. Add the device and keep **Take over the YAML sensors** on. The new sensors run next to the old ones, so you can compare them; a repair issue lists what to remove.
2. When you are ready, remove these sensors from your YAML files and restart Home Assistant.
3. The new sensors take the entity IDs of the old ones and go on from their last values: same history, same statistics, no jump. Dashboards and automations need no change.

Only the traffic is taken over. A port status read in YAML (`1` or `2`) becomes a binary sensor (`on` or `off`): adapt the cards and templates that use it. Home Assistant logs once that it cannot move the history of the new sensors, a few hours old, over the old one: that is expected.

## Your own profiles

Put YAML files in `<config>/snmp_device/`, and reload the device. They win over the profiles of the catalogue, sensor by sensor (same `key`).

```yaml
# <config>/snmp_device/my_switch.yaml
match: 1.3.6.1.4.1.4526        # start of the device's sysObjectID (or a list); it is in the diagnostics
manufacturer: Netgear          # optional, like model
info:                          # optional: objects holding the model, the firmware, the serial number
  firmware: 1.3.6.1.4.1.4526.10.1.1.1.13.0
sensors:
  - key: fan
    name: Fan
    oid: 1.3.6.1.4.1.4526.10.43.1.6.1.4
    table: max
    unit: rpm
    state_class: measurement
```

| Option of a sensor | Description |
|---|---|
| `key`, `name`, `oid` | Required. `key` is unique in the device; `oid` is complete, with its final `.0`, unless `table` is set |
| `unit`, `device_class`, `state_class`, `icon`, `precision` | As in Home Assistant |
| `scale` | The value is multiplied by it: `0.1` for tenths |
| `values` | Text for each number: `{1: normal, 2: failed}` |
| `table` | The OID is a column: `first`, `max`, `sum` or `average` of its rows |
| `ignore` | What the device answers when it does not have the value: `[255, -1]` |

A file with an error is ignored, with a warning in the log.

## How it works

- Setup reads the identity (`sysObjectID`, ENTITY-MIB, MAC address of the bridge) and IF-MIB. The ports are numbered from BRIDGE-MIB, or from their names (`g1`, `g2`…)
- An update reads the uptime, then all the columns of the tables side by side: 5 requests for a switch with 8 ports and 8 aggregates (18 in v1, which reads row by row). After a silence, a host name is looked up again. Names, model, firmware and profiles are read again every hour, and after a restart of the device
- A restart of the device is an uptime shorter than the last one, or than the time gone by since, except for the wrap of the uptime itself, after 497 days. A 32-bit counter that goes down without a restart has wrapped, unless the traffic would exceed the speed of the port: then it was cleared
- After a gap (device or Home Assistant off), the traffic is added to the total, without a rate. If a 32-bit counter wrapped several times meanwhile, only one wrap can be seen
- The totals are saved in `.storage/snmp_device.<entry id>` every 5 minutes and when Home Assistant stops
- To debug:

```yaml
logger:
  logs:
    custom_components.snmp_device: debug
```

## Development

```bash
pip install -r requirements_test.txt && pytest
pre-commit run --all-files
```

The profiles of the catalogue are in `custom_components/snmp_device/profiles/`, one file per maker, in the format above.

### Releasing

1. Bump the version in `custom_components/snmp_device/manifest.json` and `const.py` (`VERSION`)
2. Add a `## <version>` section at the top of [CHANGELOG.md](https://github.com/juju35/ha-snmp-device/blob/main/CHANGELOG.md)
3. Merge to `main`, then run the **Release** workflow by hand (`gh workflow run release.yml`): it creates the tag and the GitHub release with the changelog section as notes

## Translations

The setup, the options, the repair issue and the error messages follow the language of Home Assistant. Entity names stay in English in every language, so that names and entity IDs are the same everywhere. Currently supported:

| Language | Code |
|---|---|
| Français | `fr` |
| English | `en` |
| Deutsch | `de` |
| Español | `es` |
| Italiano | `it` |
| Nederlands | `nl` |
| Português | `pt` |
| Polski | `pl` |
| Română | `ro` |
| Dansk | `da` |
| Svenska | `sv` |
| Български | `bg` |
| Русский | `ru` |
| Українська | `uk` |
| Magyar | `hu` |
| Slovenčina | `sk` |
| Čeština | `cs` |
| Slovenščina | `sl` |
| Latviešu | `lv` |
| Ελληνικά | `el` |
| Српски | `sr` |
| Srpski (latinica) | `sr-Latn` |

Contributions for additional languages are welcome!

## License

[MIT](https://github.com/juju35/ha-snmp-device/blob/main/LICENSE)

## Support

If you find this project useful, you can support its development:

<a href="https://buymeacoffee.com/julienstep9"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me a Coffee" height="50"></a>
