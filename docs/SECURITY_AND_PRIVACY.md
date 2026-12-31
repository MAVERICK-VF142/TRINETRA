# Security and privacy

A camera platform is a tempting target and can harm people if misused. These are the rules the design must follow.
**They are requirements, and most are not built yet.** Sign-in protection, MFA, roles, approved networks, the audit log,
encrypted camera credentials and access checks on live video exist. So do recording, gateways and HTTPS. See the [security review](SECURITY_REVIEW.md) for what was checked and what remains; the [roadmap](IMPLEMENTATION_ROADMAP.md) shows progress.

## What we protect against

| Threat | Main controls |
|---|---|
| Stolen or guessed passwords | Argon2id hashing, sign-in throttling, MFA, sessions that can be revoked |
| Staff looking beyond their job | Roles, per-site access, audit log |
| Following a person without good reason | Re-identification off by default, short expiry, separate permission, logged searches |
| Following a vehicle without good reason | Reading plates off by default, short expiry, separate permission, logged searches |
| Camera passwords leaking | Encrypted at rest, removed from logs, never sent to browsers |
| Using the server to reach other systems | Camera addresses must be inside networks an administrator approved |
| Watching after access is removed | Short-lived tokens, and active viewers are disconnected |
| Altered or denied evidence | Hashes on exports, append-only audit log |
| A stolen gateway | Separate revocable identity and access to its own site only |

## Roles

| Role | Scope | Live video | Follow people and vehicles | Manage cameras | Approve networks, switch God's Eye and number plates, erase people and plates | Manage users | Audit log |
|---|---|---|---|---|---|---|---|
| Super administrator | Everything | Yes | Yes | Yes | Yes | Yes | Yes |
| Organisation administrator | Own organisation | Yes | Yes | Yes | Yes | Yes | Yes |
| Site administrator | Assigned sites | Yes | Yes | Yes | No | No | No |
| Security operator | Assigned sites | Yes | Yes | No | No | No | No |
| Auditor | Own organisation | No | No | No | No | No | Yes |
| Viewer | Assigned sites | Yes | No | No | No | No | No |

Viewers see outlines of people over live video, without their numbers.

Operators handle alerts and incidents. Site administrators also write the alert rules. Site administrators cannot approve networks,
so adding a camera to a new network always involves a second level of authority.

## Deployment rules

- Use TLS for anything that leaves the machine.
- Keep cameras on their own network with no internet access.
- Never expose the media server's control API, the database or a gateway to the public internet.
- Keep secrets outside the repository, and back up the credential encryption key separately from the database.

## Privacy

- **Re-identification is limited.** Person IDs are numbers, not names. They work within one site, are off until an organisation
  administrator turns them on, expire automatically, and every search is logged. There is no facial recognition.
- **Appearance data is personal data.** It can single a person out even without a name, so it is protected and deleted like footage.
- **Number plates are personal data.** They lead to a person. Reading them is off until an organisation administrator turns it on with a
  reason. Plates and vehicle pictures are deleted after 24 hours unless the site sets another limit, up to 30 days. Searching for a plate and
  opening a vehicle that has one are logged. Turning it off erases every plate at the site. That a vehicle passed, and its type, is kept for up to 90 days.
- **Alerts keep the plate they name** for as long as other alerts. Erasing a plate clears it from alerts too, if the vehicle is still
  remembered. The list of plates in an alert rule, and the plates that people searched for, are not erased with it.
- **Limited retention.** Footage is kept for 7 days unless the site sets another limit, up to a year. Indefinite retention is not an
  option. Each site's page shows what was deleted, when and why.
- **Exports leave these limits.** Only administrators can save footage as a file, they must give a reason, and it is logged. The
  file on the server is deleted after 7 days, or together with its incident. Nobody can delete copies that were downloaded.
- **Gateways.** What people look like, as numbers, stays at the site. Small pictures of them and of alerts are sent to the centre. The
  centre sends camera passwords to the gateway, over HTTPS only, and the gateway encrypts them with its own key. A stolen gateway
  can be cut off by removing it or making a new key; then change the passwords of that site's cameras as well.
- **Erasing a person does not erase footage.** It removes their number, looks and pictures. Recordings stay until they expire.
- **People review, software suggests.** AI output is never presented as proof of wrongdoing.
- **Alert pictures expire.** An alert keeps one picture, which can show bystanders. Alerts are deleted after 30 days unless the site
  sets another limit, up to a year. Those in an incident stay while it is open, and then for the same time. Erasing a person also
  removes the alert pictures known to show them, but not ones where they were not recognised.
- **Emails carry no pictures**, only the rule, camera, site, time and a link that needs signing in.
- **Visible monitoring.** Operators should put up notices where cameras record. The interface shows which cameras are recording.
- **Accountable viewing.** Live viewing, playback and export are logged.

## Indian law

Footage of identifiable people is likely to be personal data under the **Digital Personal Data Protection Act, 2023**.
The design supports the duties that usually follow: a stated purpose, notice, limited retention, reasonable security,
breach records and handling requests from individuals. State rules, sector rules and workplace law may also apply.

Following people between cameras is more intrusive than recording alone. Before turning it on, an organisation should write down
why it needs it, mention it in its notices, and get advice for places such as workplaces, homes shared with others and anywhere used by children.

Software cannot make a deployment lawful by itself. The organisation running it is responsible for its legal basis and
notices, and should get legal advice before going live. This is not legal advice.

## Reporting a vulnerability

Please do not open a public issue. Contact the maintainer privately through the
[GitHub profile](https://github.com/MAVERICK-VF142), and allow time for a fix before publishing details.
