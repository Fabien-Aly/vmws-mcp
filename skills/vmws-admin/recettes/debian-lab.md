# Recette : lab Debian 13 (serveur en IP fixe, client avec bureau)

Validée le 2026-12-09 sur le TP Architecture distribuée (client KDE + SRV WEB + SRV BDD, NAT VMnet8).
VM créées avec `recettes/creer-vm.md`, scripts lancés en `root` par `guest_exec`.

## Serveur en IP fixe (Debian 13 = ifupdown + dhcpcd)

1. **Lire le réseau, ne rien supposer** (règle 8) : sous-réseau du VMnet, puis dans la VM le bail en cours
   (`ip -4 route show default`). Sur le NAT VMnet8 de ce PC, passerelle et DNS = `.254` (lu dans
   `vmnetnat.conf`) ; ailleurs ce peut être `.2`.
   Noter aussi le DNS en cours (`cat /etc/resolv.conf`) : en IP fixe, dhcpcd ne le remplit plus.
2. **Nom de la carte** : `IF=$(ip -o -4 route show to default | awk 'NR==1 {print $5}')` (ni `| head`, ni
   `exit` dans awk : SIGPIPE sous `pipefail`, voir SKILL.md). Sur ces VM c'est `ens160` (vmxnet3), pas `ens33`.
3. **Ordre** : sauvegarder `/etc/network/interfaces`, **`ifdown "$IF" || true` avant de le réécrire** (libère le bail
   DHCP avec l'ancienne config ; après réécriture, `ifdown` ne sait plus l'arrêter proprement), écrire :
   ```
   source /etc/network/interfaces.d/*
   auto lo
   iface lo inet loopback
   allow-hotplug ens160
   iface ens160 inet static
       address 192.168.64.240/24
       gateway 192.168.64.254
   ```
   puis `printf 'nameserver %s\n' <DNS noté> > /etc/resolv.conf`, `ifup "$IF"`, `ping -c1` de la passerelle
   et `apt-get update -qq` (prouve que le DNS marche, ce que le ping ne prouve pas).
4. Vérifier de l'extérieur : `guest_ip(vm)` doit rendre la nouvelle adresse.
5. **Noms du lab sans DNS** : lignes dans `/etc/hosts` de chaque VM (supprimer les anciennes avec `sed -i`
   avant d'ajouter, pour pouvoir relancer le script).

## Client avec bureau (KDE Plasma)

1. **Taille avant de lancer** :
   `apt-get install --print-uris -qq task-kde-desktop open-vm-tools-desktop firefox-esr | awk '{s+=$3;n++} END {printf "%d paquets, %.0f Mo\n", n, s/1048576}'`
   (KDE le 2026-12-09 : 1 897 paquets, 1 470 Mo ; la donner à l'utilisateur).
2. **Installer en tâche de fond** (`background=true`, `guest_job(wait_s=600)` plusieurs fois ; 353 s au TP) avec
   `DEBIAN_FRONTEND=noninteractive`, `-o Dpkg::Options::=--force-confold` (aucune question sur les fichiers de
   config) et `| tail -3` (sortie courte) ; `open-vm-tools-desktop` pour le presse-papiers et la résolution.
3. `systemctl set-default graphical.target` (la VM créée par `new_debian_vm.py` est en `multi-user.target`) :
   sans cela, pas d'interface graphique au démarrage.
4. **Connexion automatique** : sinon la VM reste sur l'écran de connexion SDDM, sans session pour Firefox,
   `kscreen-doctor` ou des captures parlantes :
   ```bash
   mkdir -p /etc/sddm.conf.d
   printf '[Autologin]\nUser=user\nSession=plasma\n' > /etc/sddm.conf.d/autologin.conf
   ```
   puis `vm_reset(vm)` et `guest_ip(vm, wait=true)`.
5. **Capture toute noire** (`vm_screenshot`) = écran en veille (DPMS), pas une panne. En root :
   ```bash
   U=user; ID=$(id -u $U); E="XDG_RUNTIME_DIR=/run/user/$ID DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$ID/bus"
   loginctl unlock-sessions || true
   sudo -u $U env $E WAYLAND_DISPLAY=wayland-0 kscreen-doctor --dpms on || true
   sudo -u $U env $E kwriteconfig6 --file kscreenlockerrc --group Daemon --key Autolock false
   sudo -u $U env $E kwriteconfig6 --file powerdevilrc --group AC --group Display --key TurnOffDisplayWhenIdle false
   ```
   Les deux dernières lignes évitent que l'écran se verrouille ou s'éteigne pendant le lab.

### Capturer le bureau du client (validé le 2026-12-11)

Pour une procédure, une capture de Firefox sur le client vaut mieux qu'un `curl`. Le client KDE ouvre seul une
session Wayland pour `user` (autologin SDDM) ; on y lance Firefox depuis `guest_exec` (root), puis `vm_screenshot` :

```bash
E="env XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus MOZ_ENABLE_WAYLAND=1"
sudo -u user $E setsid -f firefox-esr http://wordpress.fab.local/ >/dev/null 2>&1   # 1er lancement
sudo -u user $E firefox-esr --new-tab http://wiki.fab.local/ >/dev/null 2>&1        # onglet en plus
sleep 10
```
- Profil Firefox : `~/.config/mozilla/firefox/<x>.default-esr/` (pas `~/.mozilla`). Avant les captures, y ajouter un
  `user.js` : `browser.translations.automaticallyPopup` à `false` (sinon la fenêtre de traduction cache une page en
  français) et `browser.sessionstore.resume_from_crash` à `false` (onglet `about:sessionrestore` après un `pkill`).
- Écran assombri par l'inactivité : `sudo -u user $E busctl --user call org.freedesktop.ScreenSaver /ScreenSaver
  org.freedesktop.ScreenSaver SimulateUserActivity`, puis recapturer.
- Aucune saisie de mot de passe dans une page par ce moyen : une interface qui demande une connexion se capture
  après connexion de l'utilisateur lui-même.

## Miroir Debian

Toujours `deb.debian.org`. `ftp.fr.debian.org` a servi deux fois des paquets abîmés (« Somme de contrôle de
hachage incohérente », 2026-12-07 et 2026-12-09). Sur une VM déjà installée :
`sed -i 's#ftp\.fr\.debian\.org#deb.debian.org#g' /etc/apt/sources.list`, puis
`apt-get update` et relancer l'installation (inutile de vider le cache).
`deb.debian.org` n'immunise pas totalement (un paquet abîmé le 2026-12-11 pendant 4 installations
simultanées) : c'est la relance de l'étape qui règle le problème.

## Dépôts tiers sous Debian 13

Depuis le 2026-02-01, `apt` (vérification par `sqv`) refuse les clés de dépôt liées en SHA1 : « Signing key …
is not bound … SHA1 is not considered secure ». Vu avec le dépôt apt d'OpenSearch 2.x. Ne jamais contourner
(`[trusted=yes]`, politique assouplie) : prendre le paquet `.deb` officiel du projet, vérifier l'empreinte
`.sha512` publiée et la signature `.sig` avec `LC_ALL=C gpgv --keyring <clé officielle>`, puis
`apt-get install -y /tmp/<paquet>.deb` (dépendances résolues par Debian). Exemple : `recettes/debian-ha.md`.
Pas de `python3` dans une Debian minimale : lire du JSON avec `jq` (`apt-get install -y jq`).
