# Security

## The local daemon

With the default http transport, agent hooks post their events to `cordon serve`, which listens
on loopback (127.0.0.1) without authentication. Any process on the machine, including other
users' processes, can reach it and write events into your run directories. This is fine on a
single-user machine. On a shared multi-user host, install the hooks with `--transport command`,
which runs one short-lived process per event and opens no port:

    cordon install-hooks --agent claude-code --transport command --write

Session ids from hook payloads name directories under the runs folder. Ids that are not plain
`[A-Za-z0-9._-]` names (path separators, `..`, drive letters) are replaced by a hash, so a
payload cannot write outside that folder.

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's security advisories:
<https://github.com/uncoalesced/cordon/security/advisories/new>. Do not open a public issue.
Include the version (`cordon --version`), your OS, and steps to reproduce.
