# jaredhocutt.homelab

Ansible roles and plugins that run self-hosted apps on Fedora servers as [Podman Quadlet](https://docs.podman.io/en/latest/markdown/podman-systemd.unit.5.html) units, routed by [Traefik](https://traefik.io/).

I built it for my own homelab, so its defaults fit that setup, but the roles take everything host-specific from variables. Feel free to use it or borrow from it.

## What's in it

**Apps.** One role per app: audiobookshelf, authentik, backrest, bar_assistant, bentopdf, beszel, beszel_agent, blaze, board_game_tracker, calibre_web_automated, changedetection, convertx, do_agent, dozzle, glance, go2rtc, healthchecks, homebox, immich, it_tools, karakeep, kometa, lubelogger, n8n, nocodb, open_webui, palworld, paperless, pihole, plex, postiz, profilarr, prowlarr, radarr, romm, rustdesk, sabnzbd, seerr, shelfmark, snipe_it, sonarr, tandoor, tautulli, tracearr, transfer_sh, uptime_kuma, warracker, wizarr and youtarr.

Every app role follows the same pattern:

- Each container, network and volume is a Quadlet unit, so systemd starts, stops and restarts it. Sidecars (postgres, redis, meilisearch and so on) start and stop with the app's main unit.
- Secrets become Podman secrets, and a changed secret restarts the app.
- The app gets its own network. Apps that Traefik routes also get an internal proxy network shared only with Traefik, so apps can't reach each other directly.
- Traefik labels come from the `traefik_labels` lookup, with optional [Authentik](https://goauthentik.io/) forward-auth and paths that bypass it.
- `tasks/destroy.yml` removes everything `tasks/main.yml` created.

**Ingress and tunnels.** `traefik`, plus `pangolin`, `newt`, `pangolin_cli` and `cloudflared` for publishing apps through a [Pangolin](https://github.com/fosrl/pangolin) server or a Cloudflare tunnel.

**Hosts.** `server_setup` (users and groups, sshd hardening, firewalld, dnf-automatic, fail2ban, Cockpit), `podman`, `kickstart` (renders an unattended install file), `ups_client` (NUT), `socket_proxy` (filtered access to the Podman API) and `common` (defaults shared by the other roles).

**Lookup plugins.**

- `bws` fetches a secret from [Bitwarden Secrets Manager](https://bitwarden.com/products/secrets-manager/) by name.
- `container_config` builds a container's `env`, `secrets`, `volumes`, `device`, `labels` and `quadlet_options` from the role's variables.
- `traefik_labels` builds a container's Traefik router, service and middleware labels.

## Requirements

- ansible-core 2.17 or later.
- Fedora hosts. The roles install packages with dnf and run every app as a systemd unit.
- The collections in `galaxy.yml`'s `dependencies` (`containers.podman`, `ansible.posix`, `community.crypto`). Installing this collection with `ansible-galaxy` installs them too.
- For the `bws` lookup: the `bitwarden-sdk` and `cryptography` Python packages on the control node, and `BWS_ACCESS_TOKEN` and `BWS_ORGANIZATION_ID` in its environment.

## Install

Add the collection to a `requirements.yml`:

```yaml
collections:
  - name: https://github.com/jaredhocutt/homelab-collection.git
    type: git
    version: main
```

```bash
ansible-galaxy collection install -r requirements.yml
```

## Use

Import the roles a host needs by their full name:

```yaml
- name: Deploy apps
  hosts: myserver
  tasks:
    - name: Set up the server
      ansible.builtin.import_role:
        name: jaredhocutt.homelab.server_setup

    - name: Install Traefik
      ansible.builtin.import_role:
        name: jaredhocutt.homelab.traefik

    - name: Install Karakeep
      ansible.builtin.import_role:
        name: jaredhocutt.homelab.karakeep
```

Each role's variables are in its `defaults/main.yml`. Set them in your inventory, including each app's secrets and the Traefik domain (`common_traefik_domain`). Image tags default to upstream's floating tag, such as `latest`; pin `<role>_image_tag` in your inventory to deploy a known version.

To remove an app, run its destroy tasks:

```yaml
    - name: Remove Karakeep
      ansible.builtin.import_role:
        name: jaredhocutt.homelab.karakeep
        tasks_from: destroy
```

## Development

Each role has a [Molecule](https://ansible.readthedocs.io/projects/molecule/) scenario in `extensions/molecule/<role>/`, run with the Podman driver in a privileged Fedora container with systemd. `newt` is the simplest one to copy for a new role.

The shared config looks for collections three directories above the collection, so check it out at `<dir>/ansible_collections/jaredhocutt/homelab` and install its dependencies into `<dir>`:

```bash
ansible-galaxy collection install -p <dir> containers.podman ansible.posix community.crypto
cd <dir>/ansible_collections/jaredhocutt/homelab
molecule test -s newt
```

## License

[MIT](LICENSE)
