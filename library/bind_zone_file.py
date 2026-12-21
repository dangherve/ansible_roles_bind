#!/usr/bin/python
"""Deploy Git zone file edits without replacing a live dynamic primary's database."""

import os
import re
import tempfile

from ansible.module_utils.basic import AnsibleModule


def records(lines):
    """Group the full, one-record-per-line output of named-checkzone."""
    result = {}
    for line in lines:
        name, ttl, rdclass, kind, data = line.split(None, 4)
        if rdclass != "IN":
            raise ValueError("Only Internet-class zones are supported")
        result.setdefault((name.lower(), kind), (ttl, set()))[1].add(data)
    return result


def read_zone(module, source=None):
    p = module.params
    command = ["named-checkzone", "-q", "-D", "-s", "full", "-o", "-"]
    if source is None:
        command.extend(["-j", p["zone"], p["live_file"]])
    else:
        command.extend([p["zone"], "-"])
    rc, text, error = module.run_command(command, data=source, expand_user_and_vars=False)
    if rc:
        target = "live zone and journal" if source is None else "Git zone file"
        module.fail_json(msg=f"Cannot validate {target} for {p['zone']}: {error.strip()}")
    return records(text.splitlines())


def plan(zone, previous, desired, live):
    """Only edit sets changed in Git, rejecting conflicts with live data."""
    soa = (zone.rstrip(".").lower() + ".", "SOA")
    if soa not in desired or soa not in live or (previous is not None and soa not in previous):
        raise ValueError("Missing SOA at the zone apex")
    if previous is None:
        # No history yet. Live-only records are expected, missing Git values are ambiguous.
        for key, (_, values) in desired.items():
            if key != soa and (key not in live or not values <= live[key][1]):
                raise ValueError(
                    f"First deployment: {key[0]} {key[1]} differs from BIND. "
                    "Start with the last deployed Git file or reconcile it with the live zone."
                )
        return []

    def soa_settings(data):
        ttl, values = data[soa]
        fields = next(iter(values)).split()
        return ttl, fields[:2] + fields[3:]

    if soa_settings(previous) != soa_settings(desired):
        raise ValueError("Change SOA settings separately on the primary. BIND owns the serial.")

    deletes, adds = [], []
    for key in sorted((previous.keys() | desired.keys()) - {soa}):
        if previous.get(key) == desired.get(key) or desired.get(key) == live.get(key):
            continue
        name, kind = key
        if live.get(key) != previous.get(key):
            raise ValueError(f"Live and Git both changed {name} {kind}. Reconcile before retrying.")
        if kind in ("DNSKEY", "RRSIG", "NSEC", "NSEC3", "NSEC3PARAM"):
            raise ValueError(f"Refusing to edit DNSSEC-managed records at {name}")
        if key in previous:
            for value in sorted(previous[key][1]):
                deletes.append(f"update delete {name} IN {kind} {value}")
        if key in desired:
            ttl, values = desired[key]
            for value in sorted(values):
                adds.append(f"update add {name} {ttl} IN {kind} {value}")
    if not deletes and not adds:
        return []
    # BIND rejects the entire update if its SOA has changed since our read.
    live_soa = next(iter(live[soa][1]))
    return [f"prereq yxrrset {soa[0]} IN SOA {live_soa}"] + deletes + adds


def deploy(module):
    p = module.params
    zone = p["zone"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*[.]?", zone):
        raise ValueError("Invalid dynamic zone name")
    path = os.path.join(p["state_dir"], "db." + zone)
    old = None
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            old = f.read()
        if old == p["source"]:
            return False
    desired = read_zone(module, p["source"])
    previous = read_zone(module, old) if old is not None else None
    commands = plan(zone, previous, desired, read_zone(module))
    if module.check_mode:
        return True

    os.makedirs(p["state_dir"], mode=0o700, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=p["state_dir"], delete=False)
    try:
        with tmp:
            tmp.write(p["source"])
        if commands:
            request = ["server 127.0.0.1", "zone " + zone] + commands + ["send"]
            rc, out, err = module.run_command(
                ["nsupdate", "-v", "-k", p["key_file"]], data="\n".join(request)
            )
            if rc:
                module.fail_json(msg=f"Update rejected for {zone}: {err.strip() or out.strip()}")
            # BIND may ignore individual operations such as deleting the last NS.
            if plan(zone, previous, desired, read_zone(module)):
                raise ValueError("BIND did not apply all requested changes. Check the live zone.")
        os.replace(tmp.name, path)
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)
    return True


def main():
    module = AnsibleModule(
        argument_spec=dict(
            zone=dict(type="str", required=True),
            source=dict(type="str", required=True, no_log=True),
            live_file=dict(type="path", required=True),
            key_file=dict(type="path", required=True),
            state_dir=dict(type="path", required=True),
        ),
        supports_check_mode=True,
    )
    try:
        changed = deploy(module)
    except (OSError, ValueError) as exc:
        module.fail_json(msg=f"Cannot deploy {module.params['zone']}: {exc}")
    module.exit_json(changed=changed)


if __name__ == "__main__":
    main()
