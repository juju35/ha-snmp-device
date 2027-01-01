# Changelog

## 1.1.0 - 2027-01-02

### Features
- **A link to the admin page of the device**, on its page in Home Assistant (*Visit*), when something answers at its address (port 80, else 443). The [network switch card](https://github.com/juju35/ha-switch-card) opens it too.

## 1.0.0 - 2027-01-01

### Features
- **SNMP devices set up from the UI**: address, community (v1, v2c) or user (v3), then the ports found on the device. No YAML, no OID to look for.
- **One device per switch**, with the link, the traffic received and sent and the rates of each port, its last restart, and its CPU and memory when it gives them.
- **Totals that only go up**: a 32-bit counter that wraps or a switch that restarts loses nothing, and the totals are kept when Home Assistant restarts. Optional totals of the day and the month.
- **Takes over the YAML sensors**: the traffic sensors of the core SNMP integration are found in the YAML files, and their entity IDs and history go on with the new ones.
- **Catalogue of 20 profiles** for switches, access points, routers, NAS, UPS and printers (temperature, PoE, battery, load…), completed by your own YAML files.
