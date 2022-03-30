# Bind

## Modify a local zone

### Install serial hook

```
cd <ansible_nova_directory>
cp scripts/inc_serials .git/modules/roles/bind/hooks/pre-commit
```


### Modify your zone file

* Add/Delete/Modify your entry/ies in files/zones/db.<your_zone>
* commit this file at *least* localy

### Apply changes on Bind servers

```
cd <ansible_nova_directory>
ansible-playbook bind.yml -l bind -t bind-zones
```
