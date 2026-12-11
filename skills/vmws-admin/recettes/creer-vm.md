# Recette : créer une VM neuve depuis une ISO (installation sans clic)

Aucun outil MCP ne crée de VM : utiliser les scripts de `<dépôt>\tools\` (lancés depuis ce dossier avec
`..\.venv\Scripts\python`). Demander à l'utilisateur où sont ses ISO. Réseau par défaut : NAT (VMnet8) en DHCP.
Les VM produites sont en **français** (fr-FR, clavier AZERTY, fuseau Paris) : pour une autre langue, adapter
les scripts (`new_win11_vm.py` : `fr-FR`, `040c`, `Romance Standard Time` ; `new_debian_vm.py` : `fr_FR`, `fr`,
`latin9`, miroir `deb.debian.org`) et la carte VNC (`RemoteDisplay.vnc.keyMap`).

1. **Mot de passe court** : demander à l'utilisateur s'il veut choisir le mot de passe. Si oui, il
   l'enregistre AVANT la création, lui-même : `vmws-mcp set-credential "<NOM>" Administrateur` (Windows)
   ou `vmws-mcp set-credential "<NOM>" root` (Debian). Sinon le script en génère un de 8 caractères.
   Jamais de mot de passe dans la conversation. Pour le retrouver, l'utilisateur lance lui-même :
   `python -c "import keyring; print(keyring.get_password('vmws-mcp','<nom>|<compte>'))"`, nom de VM **et**
   compte en minuscules (`dc01|administrateur`).
2. **Windows 11** (nom d'ordinateur = nom de la VM, 15 caractères max) :
   `python new_win11_vm.py <NOM> --iso "<Win11.iso>" --memory 4096 --disk 60 --start`
   → démarre la VM et passe lui-même « Press any key to boot from CD ». Politique de mot de passe simple
   dans la VM (ni complexité, ni longueur minimale, ni expiration). Comptes : `Administrateur`, `vmws`.
   **Windows Server 2019/2022/2025** : même script, `--server standard|datacenter` (+ `--core` sans interface) :
   `python new_win11_vm.py DC01 --server standard --iso "<Server.iso>" --cpus 2 --memory 4096 --disk 60 --start`.
   L'édition est lue dans le install.wim de l'ISO ; clé générique KMS publique (installe sans activer). ~20 min.
3. **Debian sans bureau** : `python new_debian_vm.py <NOM> --hostname <nom-sans-point> --iso "<netinst.iso>"
   --memory 2048 --disk 20 --start`. Nom d'hôte : lettres, chiffres, tirets (CLONE-13.8 → clone-13-8).
   Comptes : `root`, `vmws` (sudo) ; `--user <nom>` pour un autre compte. Paquets : openssh-server, open-vm-tools,
   sudo (tasksel désactivé). Clavier de la console forcé en AZERTY. Carte réseau `ens160` (vmxnet3).
   **Un seul mot de passe** pour `root` et l'autre compte, rangé dans le coffre pour les deux. Si un script change
   ensuite le mot de passe d'un compte dans la VM (`chpasswd`), le coffre garde l'ancien : l'utilisateur relance
   `vmws-mcp set-credential "<NOM>" <compte>` (sinon `guest_exec` avec ce compte échoue).
   Bureau, IP fixe : `recettes/debian-lab.md`.
   **Plusieurs VM** : lancer les scripts de création **une VM à la fois** (le port VNC est réservé avant
   l'écriture du .vmx, qui vient après la fabrication de l'ISO) ; les installations peuvent ensuite tourner en
   parallèle. Avant de démarrer un lab, comparer la RAM des VM à la RAM libre de l'hôte et vérifier l'espace disque.
   Options communes : `--dir <dossier parent>` (défaut : dossier des VM de Workstation ; ailleurs que ce dossier
   ou `clone_dir`, aucun outil ne voit la VM, `vm_register` compris : l'utilisateur doit l'ouvrir une fois dans
   Workstation (Fichier > Ouvrir) pour l'inscrire), `--cpus N`,
   `--net nat|hostonly|vmnetN` ; Debian : `--net2` (2e carte) ; Windows : `--computer-name` (nom ≠ nom de VM).
4. **VM vide qui démarre en PXE** (cible FOG/WDS) : `python new_empty_vm.py <NOM> --os win11|debian --net vmnet1
   --cpus 2 --memory 4096 --disk 50` (UEFI + NVMe + même carte que les masters : e1000e Windows, vmxnet3 Debian).
   Elle est créée dans le dossier des VM de Workstation : `vm_start` la trouve sans inscription. Démarrage réseau :
   section « Démarrer une VM UEFI sur le réseau » ci-dessous.
   Un serveur DHCP dans une VM (FOG, Windows Server…) impose de couper le DHCP VMware de son réseau
   (recette « couper le DHCP VMware d'un VMnet » de SKILL.md).
5. **Voir l'écran pendant l'installation** (avant les VMware Tools) : le script affiche le port VNC ;
   `python vnc_shot.py <port> <fichier.png>` puis lire l'image.
   **Écran rouge « Échec d'une étape de configuration » (Choisir et installer des logiciels)** : lire la
   cause dans la console des journaux (`python vnc_ctl.py <port> key:alt+F4 wait:1 shot:<png>`). Une
   « Somme de contrôle de hachage incohérente » = paquet abîmé servi par le miroir (vu le 2026-12-07 avec
   `ftp.fr.debian.org`, d'où le passage à `deb.debian.org`) :
   revenir (`key:alt+F1`), `key:Return` (Continuer) puis `key:Return` sur l'étape surlignée pour la relancer.
   Si l'erreur revient, ne pas relancer en boucle : arrêter, changer `mirror/http/hostname` dans
   `new_debian_vm.py` et recréer la VM. Vu aussi avec `deb.debian.org` le 2026-12-11 (4 installations en même
   temps, 143 ko/s) : une relance a suffi.
   **Écran rouge « Miroir de l'archive Debian corrompu »** (journal : « mirror does not support the specified
   release », le `wget …/Release` a échoué) = réseau saturé ou coupé, pas un vrai miroir faux :
   `key:alt+F1`, `key:Return` (Continuer), puis `key:Return` deux fois (nom du miroir, puis répertoire
   `/debian`, déjà remplis) ; le téléchargement repart. Pour éviter les deux erreurs : ne pas lancer plus de
   2 installations à la fois.
   **Python** : lancer les scripts avec `..\.venv\Scripts\python.exe` (le Python du système n'a pas `pycdlib`).
   Ne jamais choisir de tâche dans tasksel (c'est ainsi qu'un bureau s'installe).
6. **Attendre la fin** : `guest_tools_state(vm)` = `running` (Windows : 15-25 min ; Debian : 10-15 min).
7. **Vérifier** avec `guest_exec` : nom, IP en DHCP, RAM, disque, Tools ; Debian : `systemctl get-default`
   doit valoir `multi-user.target`, `systemctl is-active ssh` = `active`, aucun paquet `xserver`.
8. **Finir** : `vm_stop(vm)`, puis `python finish_vm.py <NOM>` (+ le même `--dir` qu'à la création ; débranche les CD, supprime les ISO
   `vmws-*.iso` qui contiennent le mot de passe, retire VNC), puis `vm_start(vm)`, `guest_ip(vm)` et
   `snapshot_take(vm, "installation-propre")`.

## Démarrer une VM UEFI sur le réseau (PXE)

VM éteinte et sur le bon réseau (`vm_set_network`) : ajouter `bios.forceSetupOnce = "TRUE"` au .vmx, démarrer,
puis par VNC descendre sur **EFI Network** (`key:Down` x N, voir la capture) et `key:Return`. L'option s'efface
seule après un démarrage. Frappe VNC (`vnc_ctl.py type:`) : l'invité doit être en AZERTY, sinon il tape n'importe
quoi (a → q). Méthode validée sur un TP FOG complet (Kea, capture, déploiement).
