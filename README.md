# BIND

## Choose who manages each primary zone

Set `dns_type` to `master` or `slave`. Use the same zone lists on both servers.
A zone can appear in only one list.

```yaml
dns_zones:
  - example.com
dns_dynamic_zones:
  - dyn.example.com
```

- **Static zones** in `dns_zones` are managed in Git. The role validates each
  changed file with `named-checkzone` before replacing it. BIND refuses dynamic
  updates to these zones.
- **Dynamic zones** in `dns_dynamic_zones` accept signed updates. For a new
  zone, supply an initial `files/zones/db.<zone>` or provision its file on the
  primary first. Once the file exists, the role leaves it and its journal alone.
  BIND manages the live records and serial.

## Manage selected records in Git alongside live updates

If a zone receives updates from other clients, list it **only** in
`dns_dynamic_zones`. Keep the same zone lists on the primary and secondaries.
Commit selected A, AAAA or TXT values to your inventory under
`bind_dynamic_records`. Ansible sends signed updates to the local primary.
It never copies a Git zone file over an existing dynamic zone.

```yaml
dns_dynamic_zones:
  - example.com
bind_dynamic_records:
  example.com:
    - { name: www, type: A, value: "192.0.2.10" }
    - { name: www, type: AAAA, value: "2001:db8::10" }
    - { name: "@", type: TXT, value: "managed from Git" }
```

Use relative names or `@` for the zone apex. Each entry manages one value.
Other values at the same name and type survive. Omitting an entry leaves
that value alone. To replace an address, add the new value and mark only
the old one absent in the same run.

```yaml
bind_dynamic_records:
  example.com:
    - { name: www, type: A, value: "192.0.2.10", state: absent }
    - { name: www, type: A, value: "192.0.2.11" }
```

Existing record sets keep their TTL. New sets use 300 seconds. BIND maintains
the SOA serial. If a client changes the values in a record set being modified
between the read and the write, BIND rejects that zone's entire transaction.
Review concurrent changes before retrying.

For an existing zone with a journal, check `rndc zonestatus example.com` on
the primary. Confirm the active file matches the existing
`/var/lib/bind/db.example.com` (or the path under `bindZoneDirectory`).
If the base file is missing or the path differs, recover the live zone first.
Keep the journal. Back up the zone and journal before migration.

Configure the Vault secret below. Run the full `bind` tag first to install
`python3-dnspython` on the primary and configure updates. Subsequent
`bind-zones` runs also apply these values and need access to the Vault secret.
Use `--check -t bind-zones` on a configured host to preview changes.

## Configure dynamic DNS updates

Only a primary with entries in `dns_dynamic_zones` needs an update secret.
The full role checks this before changing the host. On the Ansible controller,
generate a new secret once and encrypt it with your inventory's Vault password.

```sh
openssl rand -base64 32 | tr -d '\n' |
  ansible-vault encrypt_string --ask-vault-pass --stdin-name vault_bind_update_key_secret
```

Save the encrypted YAML output in the primary's `host_vars`. Use your usual
Vault password source or add `--ask-vault-pass` when running the playbook.
The default key name is `dns-update` and the algorithm is `hmac-sha256`.
Override `bind_update_key_name` and `bind_update_key_algorithm` if needed.
The role also supports `hmac-sha384` and `hmac-sha512`.

The role installs the TSIG key in `/etc/bind/dns-update.key` (root:bind, 0640).
After applying the configuration it writes `/etc/bind/nsupdate.conf`
(root:root, 0600) for local RFC 2136 clients such as Certbot. The key grants
update access to **all** zones in `dns_dynamic_zones`. Keep it private.

### Migrate existing clients

1. Identify clients that used the RNDC secret. Plan to switch them during
   the full `bind` run. The old `dns_rnd_key_name` setting no longer grants
   update access. Leave BIND's `/etc/bind/rndc.key` in place for administration.
2. Run the full role with the Vault variable above. Clients using the local
   `nsupdate.conf` can keep that path. Update other clients with the new
   key name, algorithm and secret through a secure channel.
3. Verify an update on a dynamic zone and check `rndc status`. Review legacy
   credential files and backups, especially on secondaries and static-only
   primaries where the role leaves existing files alone. If the RNDC secret
   was shared, rotate it separately after migrating administrative clients.

To rotate the update key, replace the encrypted secret and repeat the full
`bind` run. A `bind-zones` run uses the installed server configuration.

## Secondary storage

The role creates `bind_slave_directory` (default `/var/cache/bind/slaves`) on
secondaries with owner `bind:bind` and mode `0750`. Debian's BIND AppArmor
profile permits writes under `/var/cache/bind`. If you choose another path,
check that BIND can write there.

Upgrade one secondary at a time while the primary is reachable. The role
leaves the old `/etc/bind/slaves` directory alone. After the full `bind` run,
verify the transferred files in the new directory and compare SOA serials
with the primary before taking another server offline.

## Upgrade an existing primary

Older versions also accepted dynamic updates to zones in `dns_zones`. Back up
the live zones and journals first. Keep zones that still receive updates in
`dns_dynamic_zones`, using the existing file names.

To convert a zone to static management, pause updates and use BIND's
`rndc freeze <zone>` to flush pending changes. A journal can remain after
freezing. After checking the backup and the frozen zone, use
`rndc sync -clean <zone>` on that frozen primary if necessary. Reconcile the
resulting zone with Git, including records added through DNS updates. Increment the SOA
serial and deploy the static configuration during the same maintenance window.
If you cancel the conversion, use `rndc thaw <zone>` to resume updates.

The role stops before writing zone files if a file it would install has an
existing journal. Recover and reconcile the zone through BIND. Never delete a
`.jnl` file manually.

Run the full role for the upgrade and whenever the zone lists change.

```sh
ansible-playbook bind.yml -l bind -t bind
```

The role checks the rendered configuration before installing it and runs
`named-checkconf -z` on the installed configuration before starting or reloading
BIND. A failed check blocks the reload. Correct the reported error and rerun
the full role. Files already installed earlier in the run are not rolled back.

## Update a static zone

If using the parent project's serial hook, install it once.

```sh
cd <ansible_nova_directory>
cp scripts/inc_serials .git/modules/roles/bind/hooks/pre-commit
```

Edit `files/zones/db.<zone>`, increment the SOA serial (or let the hook do it),
and commit the change. Deploy the files for the already configured zones.

```sh
ansible-playbook bind.yml -l bind -t bind-zones
```
