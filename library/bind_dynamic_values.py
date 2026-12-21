#!/usr/bin/python
"""Apply explicit DNS values in one signed transaction per local primary zone."""

import ipaddress

from ansible.module_utils.basic import AnsibleModule, missing_required_lib

try:
    import dns.exception
    import dns.flags
    import dns.message
    import dns.name
    import dns.query
    import dns.rcode
    import dns.rdata
    import dns.rdataclass
    import dns.rdatatype
    import dns.tsigkeyring
    import dns.update
    from dns.rdtypes.ANY.TXT import TXT
except ImportError:
    HAS_DNS = False
else:
    HAS_DNS = True


def parse_records(zone, records):
    groups = {}
    for record in records:
        name = dns.name.from_text(record["name"], origin=zone)
        if not record["name"] or not name.is_subdomain(zone):
            raise ValueError(f"Invalid record name for {zone}")
        kind = dns.rdatatype.from_text(record["type"])
        value = record["value"]
        if kind == dns.rdatatype.TXT:
            data = TXT(dns.rdataclass.IN, kind, [value.encode("utf-8")])
        else:
            address = ipaddress.ip_address(value)
            data = dns.rdata.from_text(dns.rdataclass.IN, kind, str(address))

        desired = groups.setdefault((name, kind), {})
        if data in desired and desired[data] != record["state"]:
            raise ValueError(f"Conflicting states for the same value at {name}")
        desired[data] = record["state"]
    return groups


def read_rrset(name, kind, port):
    query = dns.message.make_query(name, kind, flags=0)
    reply = dns.query.tcp(query, "127.0.0.1", port=port, timeout=5)
    if not reply.flags & dns.flags.AA or reply.rcode() not in (dns.rcode.NOERROR, dns.rcode.NXDOMAIN):
        raise ValueError(f"No authoritative response for {name}")
    for rrset in reply.answer:
        if rrset.name == name and rrset.rdtype == dns.rdatatype.CNAME:
            raise ValueError(f"{name} is an alias, refusing to update it")
        if rrset.name == name and rrset.rdtype == kind:
            return rrset
    return None


def apply_values(params, check_mode):
    zone = dns.name.from_text(params["zone"])
    groups = parse_records(zone, params["records"])
    keyring = dns.tsigkeyring.from_text({params["key_name"]: params["key_secret"]})
    update = dns.update.Update(zone, keyring=keyring, keyalgorithm=params["key_algorithm"])
    for (name, kind), desired in groups.items():
        current = read_rrset(name, kind, params["port"])
        existing = set(current or ())
        changes = [
            rd for rd, state in desired.items()
            if (rd in existing) != (state == "present")
        ]
        if not changes:
            continue
        # Abort atomically if another writer changed the set since our read.
        if current:
            update.present(name, *current)
        else:
            update.absent(name, kind)
        for rd in changes:
            if desired[rd] == "present":
                # All values in a set share a TTL. Keep the existing one.
                update.add(name, current.ttl if current else 300, rd)
            else:
                update.delete(name, rd)

    if not update.update:
        return False
    if not check_mode:
        reply = dns.query.tcp(update, "127.0.0.1", port=params["port"], timeout=10)
        if reply.rcode() != dns.rcode.NOERROR:
            raise ValueError(f"Update rejected for {zone} ({dns.rcode.to_text(reply.rcode())}). "
                             "Check for concurrent changes and verify the update policy.")
    return True


def main():
    module = AnsibleModule(
        argument_spec=dict(
            zone=dict(type="str", required=True),
            records=dict(type="list", elements="dict", required=True, options=dict(
                name=dict(type="str", required=True),
                type=dict(type="str", required=True, choices=["A", "AAAA", "TXT"]),
                value=dict(type="str", required=True),
                state=dict(type="str", default="present", choices=["present", "absent"]),
            )),
            key_name=dict(type="str", required=True),
            key_algorithm=dict(type="str", required=True),
            key_secret=dict(type="str", required=True, no_log=True),
            port=dict(type="int", default=53),
        ),
        supports_check_mode=True,
    )
    if not HAS_DNS:
        module.fail_json(msg=missing_required_lib("dnspython"))
    try:
        changed = apply_values(module.params, module.check_mode)
    except (ValueError, OSError, dns.exception.DNSException) as exc:
        module.fail_json(msg=f"DNS update for {module.params['zone']} failed: {exc}")
    module.exit_json(changed=changed)


if __name__ == "__main__":
    main()
