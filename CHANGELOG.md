# Changelog

## 1.0.0rc1

First release candidate.

- Sync host reservations from netbox-plugin-dhcp to Technitium DNS Server
- Take over existing reservations with `--adopt`
- Limits on deletions, rollback of failed changes and a check after writing
- Automatic sync by interval and after changes in NetBox
- Notification when an automatic sync fails and when it works again
- Adapter interface for further DHCP servers
