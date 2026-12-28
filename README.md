# NetBox DHCP Bridge

A [NetBox](https://github.com/netbox-community/netbox) plugin that keeps your DHCP
servers in sync with NetBox. You maintain host reservations in
[netbox-plugin-dhcp](https://github.com/sys4/netbox-plugin-dhcp), and the plugin
transfers them within seconds.

- Writes only what differs and never touches reservations it does not manage
- Stops if NetBox returns nothing or too many entries would be deleted
- Restores the previous entry if a change fails, and checks the result
- Starts by itself after a change in NetBox and at a fixed interval
- Only shows changes until you allow writing

| DHCP server           | Status                    |
|-----------------------|---------------------------|
| Technitium DNS Server | Supported, tested: 15.6.2 |

This is a release candidate. It handles DHCPv4 host reservations. Subnets, pools
and options are not transferred. The project is independent and not affiliated
with NetBox Labs, sys4 or Technitium.

## Requirements

- NetBox 4.7
- netbox-plugin-dhcp 0.2
- The `netbox-rq` service for automatic syncs

## Installation

Take the address of the version you want from the
[releases](https://github.com/elvito/netbox-plugin-dhcp-bridge/releases) and add it
to `/opt/netbox/local_requirements.txt`, so it is kept when you upgrade NetBox:

    https://github.com/elvito/netbox-plugin-dhcp-bridge/archive/refs/tags/v1.0.0rc1.zip

Install it:

    /opt/netbox/venv/bin/pip install -r /opt/netbox/local_requirements.txt

Enable it in `configuration.py`:

```python
PLUGINS = [
    "netbox_dhcp",
    "netbox_dhcp_bridge",
]
```

The plugin has no database tables, so no migration is needed.

## First steps

The commands below assume `cd /opt/netbox/netbox` and an active virtual
environment.

1. In Technitium, create a separate user and an API token. "View" on DhcpServer is
   enough for now, and new users usually have it.
2. Store the token in a file that only NetBox can read.
3. Add the server to `PLUGINS_CONFIG`. [configuration.example.py](configuration.example.py)
   shows all settings.

   ```python
   PLUGINS_CONFIG = {
       "netbox_dhcp_bridge": {
           "servers": {
               "dhcp1": {  # name of the DHCP server in NetBox
                   "type": "technitium",
                   "scopes": {"192.0.2.0/24": "lan"},  # prefix: scope name
                   "options": {
                       "url": "https://dhcp1.example.com:53443",
                       "token": {"file": "/etc/netbox/secrets/dhcp1-token"},
                   },
               },
           },
       },
   }
   ```

4. Check the connection and look at the planned changes. Both only read:

       python3 manage.py dhcp_bridge_check
       python3 manage.py dhcp_bridge_sync -v 2

5. If the changes are right, give the user "Modify" as well, set `"dry_run": False`
   for the server and run:

       python3 manage.py dhcp_bridge_sync --apply

6. Turn on the [automatic sync](#automatic-sync).

Always run `python3 manage.py check` before you restart NetBox. A typing error in
`configuration.py` keeps it from starting.

### Taking over existing reservations

Entries without the marker of the plugin are never changed. If NetBox has exactly
the same reservation, you can take the entry over:

    python3 manage.py dhcp_bridge_sync --adopt            # show
    python3 manage.py dhcp_bridge_sync --adopt --apply    # take over

Each entry is removed and added once to set the marker, which replaces an existing
comment. If the entry differs from NetBox, it is reported as a conflict and you have
to correct one side. Automatic syncs never take over entries.

## Settings

| Setting          | Default                         | Meaning                                              |
|------------------|---------------------------------|------------------------------------------------------|
| `servers`        | `{}`                            | DHCP servers, by their name in NetBox                |
| `dry_run`        | `True`                          | Only report changes                                  |
| `max_deletes`    | `5`                             | Stop if one sync would delete more entries per scope |
| `allow_empty`    | `False`                         | Allow removing the last managed entry in a scope     |
| `managed_marker` | `Managed by NetBox DHCP Bridge` | Text that marks entries owned by the plugin          |
| `interval`       | `0`                             | Minutes between automatic syncs, `0` for off         |
| `sync_on_change` | `False`                         | Sync shortly after a change in NetBox                |
| `notify`         | `None`                          | Where to report failures                             |

`dry_run`, `max_deletes`, `allow_empty` and `managed_marker` can also be set for a
single server. Do not change the marker later: the plugin would no longer recognize
its own entries.

Options and headers can be read from an environment variable with `{"env": "NAME"}`
or from a file with `{"file": "/path"}`. Use this for tokens.

### Technitium DNS Server

| Option    | Default  | Meaning                                                   |
|-----------|----------|-----------------------------------------------------------|
| `url`     | required | Address of the web console, e.g. `https://host:53443`     |
| `token`   | required | API token                                                 |
| `verify`  | `True`   | `True`, `False` or the path to a certificate or CA bundle |
| `timeout` | `10`     | Seconds to wait for an answer                             |

The comment of a reservation holds the marker, so notes added there are lost when
the plugin updates the entry.

If "Enable DNS Updates" is on for the scope, Technitium deletes the A and PTR records
of a host when its reservation is removed and creates new ones when it is added. This
also affects records written by other tools, and it happens with every update and
takeover. Turn the option off if NetBox provides your DNS records.

## Automatic sync

```python
"interval": 30,
"sync_on_change": True,
```

Use both together, then restart `netbox` and `netbox-rq`. A change in NetBox starts a
sync about ten seconds later, and the interval catches changes that were missed. Runs
appear under Operations > Jobs with their log. Servers with `dry_run` on are only
checked.

### Notifications

```python
"notify": {
    "url": "https://gotify.example.com/message",
    "headers": {"X-Gotify-Key": {"file": "/etc/netbox/secrets/gotify"}},
},
```

The plugin sends a JSON object with `title`, `message` and `priority` when an automatic
sync fails and again when it works. It cannot report that `netbox-rq` itself is down.
Conflicts and incomplete reservations are only written to the job log.

## Good to know

- **More than `max_deletes` deletions:** The sync stops and changes nothing in that
  scope. If you removed the reservations on purpose, run
  `dhcp_bridge_sync --apply --max-deletes N` once.
- **Incomplete reservations:** Without an IPv4 or hardware address, a reservation is
  skipped and reported. Its entry on the DHCP server stays.
- **One failing scope** does not stop the others.
- **If NetBox is down,** the DHCP server keeps working with its last state.

## Writing an adapter

An adapter connects one type of DHCP server. Implement `list`, `add` and `remove` as
described in [base.py](netbox_dhcp_bridge/sync/adapters/base.py).
[memory.py](netbox_dhcp_bridge/sync/adapters/memory.py) is a minimal example. Comparing,
limits and rollback are handled by the plugin. Adapters can live in their own package
and are found through the `netbox_dhcp_bridge.adapters` entry point group.

## Development

The sync engine and the adapters are tested without NetBox:

    pip install -e ".[dev]"
    ruff check .
    pytest

The tests in `tests_netbox` need NetBox with both plugins installed:

    cd /opt/netbox/netbox
    PYTHONPATH=/path/to/this/repository python3 manage.py test tests_netbox

`tests/test_technitium.py` can also run against a real server. The file explains how.

## License

[MIT](LICENSE)
