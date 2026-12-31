# Installing and looking after TRINETRA

For Debian 13. Ubuntu 24.04 should work too, but has not been tried.

## What you need

- A computer or virtual machine with only TRINETRA on it: 64-bit, at least 2 processor cores, 4 GB of memory and 20 GB of disk, plus
  room for recordings: about 43 GB for each day of a camera that sends 4 Mbit/s.
- For more than one or two cameras, an NVIDIA graphics card with its driver. See [measured speed](AI_ENGINE.md#speed).
- A name or IP address for it that does not change, and internet access while installing.

## 1. Make a release

On a computer with Git and Node.js 20 or newer:

```bash
git clone https://github.com/MAVERICK-VF142/TRINETRA.git && cd TRINETRA
scripts/make_release.sh
```

Copy the file it made in `dist/` to the new machine.

## 2. Install

On the new machine, as root. Use your own version and address:

```bash
tar xzf trinetra-VERSION.tar.gz
cd trinetra-VERSION
./deploy/install.sh cameras.example.com        # add --gpu for an NVIDIA graphics card
trinetra create-admin you@example.com
```

Then open `https://cameras.example.com`. TRINETRA starts by itself whenever the machine starts.

**The browser warns you at first**, because the installer made its own certificate. To avoid this, put a certificate from your own
authority or from Let's Encrypt in `/etc/trinetra/tls/cert.pem` (with its chain) and `key.pem`, then run `systemctl reload nginx`.
Upgrades leave these two files alone.

**In the firewall, allow** port 443 (TCP), port 80 (TCP, only sends people on to 443) and port 8189 (TCP and UDP, live video). Allow
nothing else from outside. The machine itself must reach the cameras.

## 3. Everyday work

| Command | What it does |
|---|---|
| `trinetra status` | Shows what is running |
| `trinetra logs vision` | Shows the latest messages of one part, or of all without a name |
| `trinetra restart` | Needed after a change to `/etc/trinetra/settings.env`, where email and gateways are set up |
| `trinetra backup` | Makes a backup now |

## Backups

Every night a backup goes to `/var/backups/trinetra`, and the newest 14 are kept. **Copy them to another computer**: they do not help
if this disk breaks. A backup holds everything in the database, the settings, and the keys that open stored camera passwords, so keep it as safe as the
machine itself. **It does not hold recordings.** Copy `/var/lib/trinetra/recordings` yourself if you need them.

To restore, on this machine or a newly installed one with the same or a newer version:

```bash
trinetra restore trinetra-20270101-031512.tar
```

This replaces everything in the database. On another machine, recordings that were not copied are listed as missing.

## Upgrades

Make and copy a new release as in step 1, then:

```bash
tar xzf trinetra-NEW.tar.gz
cd trinetra-NEW
./deploy/install.sh
```

Upgrade the centre before its gateways: it understands older gateways, but not newer ones.

It makes a backup first. If the new version does not start, the old one comes back with its data. Cameras are not watched or recorded for
a short time while it switches.

## A gateway for another site

Install it the same way on a machine at that site. At the centre, open the site and choose **Set up a gateway**. Put the address and the
key it shows in `/etc/trinetra/settings.env` on the gateway, then run `trinetra restart`. If the centre uses the certificate that the
installer made, copy `/etc/trinetra/tls/cert.pem` from the centre to `/etc/trinetra/centre.pem` on the gateway and add
`GODSEYE_CENTRAL_CA_FILE=/etc/trinetra/centre.pem`.

## Removing it

This deletes everything, including recordings and backups:

```bash
trinetra stop
systemctl disable trinetra.target trinetra-backup.timer 'trinetra-api' 'trinetra-media' trinetra@{supervisor,vision,recorder,mailer,gateway}
rm -rf /opt/trinetra /etc/trinetra /var/lib/trinetra /var/backups/trinetra /usr/local/sbin/trinetra /etc/systemd/system/trinetra*
rm -f /etc/nginx/sites-enabled/trinetra /etc/nginx/sites-available/trinetra
runuser -u postgres -- dropdb trinetra; runuser -u postgres -- dropuser trinetra; userdel trinetra
```
