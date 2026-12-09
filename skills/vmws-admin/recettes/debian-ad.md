# Recette : joindre une Debian au domaine (realmd + sssd, validé le 2026-12-08)

Prérequis : domaine prêt (`lab-ad.md`, dont `<IP_DC>`), secret `LAB_ADMIN`, heure à l'heure (VMware Tools : écart
de quelques secondes). Compte invité : `root`. Snapshot avant (règle 1). Exemples : domaine `lab.local`, machine
`deb01`, à remplacer par les vrais noms.

1. **Paquets** (background) :
   `DEBIAN_FRONTEND=noninteractive apt-get install -y realmd sssd sssd-tools libnss-sss libpam-sss adcli samba-common-bin krb5-user oddjob oddjob-mkhomedir packagekit`
2. **DNS vers le DC, IP toujours en DHCP** (Debian 13 = ifupdown + dhcpcd). Trouver la carte :
   `IF=$(ip -o -4 route show default | awk '{print $5; exit}')`. Ajouter à `/etc/dhcpcd.conf`
   `static domain_name_servers=<IP_DC>`, `static domain_search=lab.local`, `static domain_name=lab.local`, puis
   `ifdown $IF; ifup $IF` (le réseau des Tools ne passe pas par l'IP : pas de coupure de `guest_exec`).
   **Piège** : `dhcpcd -n` (HUP) arrête dhcpcd et vide `resolv.conf`. Vérifier `getent hosts dc01.lab.local`
   et `realm discover lab.local`.
3. **Nom complet** : `/etc/hosts` → `127.0.1.1	deb01.lab.local deb01` (sinon `deb01.localdomain`).
4. **Jonction** : `printf '%s' '{{secret:LAB_ADMIN}}' | realm join -v --membership-software=samba --client-software=sssd --user=Administrateur lab.local`
   **Piège Windows Server 2025** : la jonction par défaut (adcli) crée le compte ordinateur puis échoue sur
   « Couldn't set password for computer account: Message stream modified » (incompatibilité connue, fiche Red Hat
   7100465). `--membership-software=samba` (`net ads join`) passe sans toucher à la sécurité du DC. Après un échec,
   supprimer le compte à moitié créé sur le DC (`Get-ADComputer DEB01 | Remove-ADObject -Recursive -Confirm:$false`).
5. **Dossier personnel** : `pam-auth-update --enable mkhomedir`.
6. **Vérifier** : `realm list` (`configured: kerberos-member`), `id administrateur@lab.local` (groupes AD),
   `su - administrateur@lab.local -c whoami` (crée `/home/administrateur@lab.local`) ; sur le DC
   `Get-ADComputer DEB01` et `Resolve-DnsName deb01.lab.local`. Les noms sont au format `nom@lab.local`.
