# BIND

## Choose who manages each primary zone

Set `dns_type` to `master` or `slave`. Use the same zone lists on both servers.
A zone can appear in only one list. For zone transfers, set `dns_slaves_ips`
on the primary and `dns_masters_ips` on the secondary.

```yaml
dns_zones:
  - example.com
dns_dynamic_zones:
  - titi.example.com
```

- **Static zones** in `dns_zones` are managed in Git. The role validates each
  changed file with `named-checkzone` before replacing it. BIND refuses dynamic
  updates to these zones.
- **Dynamic zones** in `dns_dynamic_zones` accept signed updates. For a new
  zone, supply an initial `files/zones/db.<zone>` or provision its file on the
  primary first. Once the file exists, normal runs leave it and its journal
  alone. BIND manages the live records and serial.

## Keep a static name and a dynamic name side by side

Use a **delegated child zone** when Git should manage `toto.example.com` and
a live client should update `titi.example.com`. Both names stay exactly as
shown. The parent and child can use the same authoritative servers.

| Zone file | What it contains | Who changes it after setup |
| --- | --- | --- |
| [db.example.com](examples/delegated-host/files/zones/db.example.com) | `toto IN A 1.1.1.1` and the NS delegation for `titi` | Git and Ansible |
| [db.titi.example.com](examples/delegated-host/files/zones/db.titi.example.com) | `@ IN A 2.2.2.2` where `@` means `titi.example.com.` | BIND and signed DNS updates |

1. For an existing dynamic parent, follow [Upgrade an existing primary](#upgrade-an-existing-primary)
   before deploying. Adapt both example files under `files/zones/`, using
   your own domain, nameservers, addresses and serials.
2. Merge the [zone lists](examples/delegated-host/zones.yml) into the
   inventory on both servers. Put `example.com` in `dns_zones` and
   `titi.example.com` in `dns_dynamic_zones`.
3. [Configure the update key](#configure-dynamic-dns-updates) on the primary
   and run the full `bind` tag on the primary and secondaries. The role
   initializes missing dynamic files before replacing static files. It skips
   the child file once it exists.

For example, on the primary, replace the child's A record in one DNS update.

```sh
nsupdate -k /etc/bind/dns-update.key <<'EOF'
server 127.0.0.1
zone titi.example.com.
update delete titi.example.com. A
update add titi.example.com. 300 A 192.0.2.42
send
EOF
dig @127.0.0.1 +short titi.example.com. A
```

To change `toto`, edit only `files/zones/db.example.com`, increment its SOA
serial and run [the static zone deployment](#update-a-static-zone).
The live address for `titi` remains `192.0.2.42` even though the original
child file in Git still says `2.2.2.2`. Back up the live child separately.

Keep records at and below `titi` in the child, including TXT records such as
`_acme-challenge.titi.example.com`. An A record added to the parent at the
delegation cannot override the child's answer. Each independently updated
sibling needs its own delegation. For many hosts, consider one shared dynamic
zone such as `dyn.example.com` if names like `titi.dyn.example.com` work for you.

## Reset one dynamic zone to its Git file

Use this only when you intend to **discard all live changes in one zone**.
Keep the zone in `dns_dynamic_zones` and keep its parent delegation in place.
The reset restores all records from the currently checked-out
`files/zones/db.<zone>`, including records deleted by live updates. Any
records added since that file was installed disappear from the live zone.

For example, the following restores `titi.example.com` to `2.2.2.2` with the
example seed. Replace `primary` with the inventory name of your primary.
Pause update clients for this zone so they cannot immediately recreate records.
Preview the reset first.

```sh
ansible-playbook bind.yml -l primary -t bind-reset-zone -e bind_reset_zone=titi.example.com --check
```

To apply the reset, run the same command without `--check`.

```sh
ansible-playbook bind.yml -l primary -t bind-reset-zone -e bind_reset_zone=titi.example.com
```

The tag and exact zone name are both required. Normal `bind` and `bind-zones`
runs never trigger a reset. The role validates the Git file and compares it
with the live file plus journal. Matching records cause no change. Otherwise
BIND keeps answering queries while `rndc freeze` pauses updates and flushes
the journal. The role checks for a concurrent update, asks BIND to clean the
journal and backs up the flushed file before installing the Git records.
It advances the live SOA serial for secondaries, resumes updates with
`rndc thaw` and checks the loaded serial. The Git file stays unchanged.

The reset requires an active, unsigned dynamic primary, working local RNDC
and a self-contained Git file. After the reset,
verify the records and SOA on each authoritative server before resuming
clients. The task prints the local backup path for recovery.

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

To convert a dynamic parent to static management, schedule a maintenance window.

1. Pause update clients. Check `rndc zonestatus <zone>` on the primary to
   confirm the active file and that the zone is dynamic. If the zone is
   already static or BIND cannot load it, investigate the journal before proceeding.
2. Run `rndc freeze <zone>` to flush live changes. Save the frozen file and
   any remaining journal. Compare the frozen records with Git.
3. If delegating a child, move the child's current records and all names below
   it into its initial file. Add matching NS records in both zones and keep
   the other live records in the parent. For a signed delegation, coordinate
   the child's signing keys and the parent's DS records. Increment the parent
   SOA serial above the live value. Validate each file with `named-checkzone`.
4. If the journal remains, verify the backup and use `rndc sync -clean <zone>`
   on the frozen primary. Deploy the full role with the new zone lists.
   Check each zone's SOA and addresses on every authoritative server. Resume
   only the clients configured to update the new dynamic zones.

If you cancel while the original dynamic configuration and files are still
in place, run `rndc thaw <zone>` to resume updates. After a partial deployment,
verify and restore the original configuration and live files before thawing.

The role stops before copying zone files if a file it would install has an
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
