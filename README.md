# BIND

## Choose who manages each zone

Set `dns_type` to `master` or `slave`. Use the same zone lists on the primary
and secondaries. For transfers, set `dns_slaves_ips` on the primary and
`dns_masters_ips` on each secondary.

| Inventory | Git file | Signed DNS updates |
| --- | --- | --- |
| `dns_zones` only | Validate and deploy the whole file | Refused |
| `dns_dynamic_zones` only | Initialize a missing primary file once | Allowed |
| Same name in both lists | Initialize once, then apply Git edits to individual record sets | Allowed |

A new primary needs an initial file with SOA and NS records. BIND creates
the journal when updates arrive. A secondary obtains its copy by transfer.

## Deploy and check two independent primaries

For two primaries such as `fr` and `ca`, set `dns_type: master` on both.
Target them in the same play with the default `strategy: linear` and a single
batch. In these examples the inventory group `bind` contains both servers.

```sh
ansible-playbook bind.yml -l bind -t bind --check
ansible-playbook bind.yml -l bind -t bind
ansible-playbook bind.yml -l bind -t bind-verify
```

The full run installs any missing BIND packages first. Check mode needs the
BIND tools already installed. Before the role writes a zone, key or configuration
file, it validates all proposed zone files, existing dynamic data including
journals, shared zone edits and the rendered configuration on the selected
hosts. A `bind-zones` run checks the installed configuration instead. A failure
during these checks stops the deployment on all selected hosts. A later
runtime failure can still leave a partial deployment. Correct it and rerun.

Both deployment tags check each local primary's SOA against its zone file
plus journal, then compare common zones across the selected primaries.
Run **`bind-verify` alone** for a read-only check. The report shows the SOA
serials and lists the record names and types that differ, including differences
in TTL. Independent serials alone are fine. `DIFFERENT` is informational.
The role leaves each primary's live records in place. A single-host run
can check only that host.

Send each external DNS update to **both primaries**. An update to
`127.0.0.1` on `ca` only changes `ca`. With a primary and secondaries, send
updates to the primary alone and let BIND transfer the zone to the secondaries.

## Edit Git records and accept live updates in one zone

For example, this serves `example.com` once and lets Git and an update
client change different records within that same zone. No delegation is
needed. Use identical spelling in both lists, retaining your other entries.

```yaml
dns_zones:
  - example.com
dns_dynamic_zones:
  - example.com
```

Each primary saves the last accepted Git records in
`/var/lib/ansible-bind/shared/db.example.com` (directory configurable via
`bind_git_state_directory`). This private copy is the baseline used to tell
which records you edited in Git. Back it up alongside the live file and journal.
A new zone gets its baseline automatically during the full `bind` run.

An **existing shared zone with a missing baseline** stops deployment. Restore
the saved baseline from backup if possible. For first adoption or recovery
without a backup, check out the **last deployed Git file** for every affected
zone first. Set aside any pending edits. Leave `bindReset` false and check
the [client key settings](#configure-dynamic-dns-updates). Run once with
explicit initialization.

```sh
ansible-playbook bind.yml -l bind -t bind -e bindInitializeBaseline=true
```

This records the starting point for each missing baseline while preserving
its live records. Existing baselines still follow the normal update rules.
Keep the flag off in inventory. Initializing from a file with pending edits
would mark those edits as already deployed.

Edit the Git file, preview the changes and deploy.

```sh
ansible-playbook bind.yml -l bind -t bind-zones --check
ansible-playbook bind.yml -l bind -t bind-zones
```

The role compares the previous Git records, edited Git records and BIND's
current file plus journal. A record set means one name and type, including
its TTL and all values. For example, changing `www A` in Git preserves a
live `www AAAA` and a live `_acme-challenge TXT`. If both sides changed
`www A` to different values, the role names the conflict and sends no
updates for that zone. To accept the live value, put it in Git and rerun.
You can then make a new edit. A change already present on both sides is safe.

The role checks the merged records with `named-checkzone` and sends one
signed `nsupdate` transaction per changed zone. An SOA prerequisite rejects
the transaction if another writer changed the zone during deployment.
The role verifies the result before advancing the baseline. BIND maintains
the serial. Git serial edits alone have no live effect. Use self-contained
zone files, keep each update within one DNS message and manage SOA settings
and DNSSEC-generated records separately.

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

Use an exact dynamic zone name. The `bind-reset-zone` tag runs only the
reset. For compatibility, `-e bindReset=true` also requests a reset during
a normal run and requires `-e bind_reset_zone=<name>`. Leave the flag false
in inventory. For a shared zone the reset also updates the Git baseline.
The role validates the Git file and compares it with the live file plus
journal. Matching records cause no change. Otherwise
BIND keeps answering queries while `rndc freeze` pauses updates and flushes
the journal. The role checks for a concurrent update, asks BIND to clean the
journal and backs up the flushed file before installing the Git records.
It advances the live SOA serial for secondaries, resumes updates with
`rndc thaw` and checks the loaded serial. The Git file stays unchanged.

The reset requires an active, unsigned dynamic primary, working local RNDC
and a self-contained Git file. After the reset, verify the records and SOA
on each authoritative server before resuming clients. The task prints the
local backup path for recovery.

## Configure dynamic DNS updates

On a primary with dynamic or shared zones the full `bind` run reuses
`/etc/bind/dns-update.key` or generates a dedicated key on first use. The
role writes the matching credentials to `/etc/bind/nsupdate.conf`. Clients
that read this file can keep the existing path. Reload clients that cache
their settings. The role never copies the RNDC administration secret into
the client file.

To manage the key in inventory instead, generate a secret once and store it
in Ansible Vault. Supplying a new secret replaces the installed update key.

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

If a client signs directly with `rndc-key`, set
`bind_allow_legacy_rndc_updates: true` on the primary during migration.
This temporarily accepts that existing key **only for zones in both lists**.
It defaults to false. Never distribute the administration key to new clients.
Move existing clients to the dedicated key, disable the compatibility setting
and run the full role again. Rotate the administration key separately if it
was shared. To check the key name in a local client file without printing
the secret, use `sudo grep '^dns_rfc2136_name' /etc/bind/nsupdate.conf`.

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
the live zones and journals first. If Git edits and live clients both need
to update the zone, [list it in both groups](#edit-git-records-and-accept-live-updates-in-one-zone)
and leave its journal intact. No manual conversion to static is required.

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

After deployment the role checks the serial served on `127.0.0.1` against
the installed file. If a previous run copied a static file but missed the
reload, a retry issues `rndc reload <zone>` for the stale zone and checks
again, even if the file is unchanged. A persistent mismatch fails the run.
Always increment the static serial. This check cannot detect different data
published under the same serial. A read-only `bind-verify` run never reloads.
