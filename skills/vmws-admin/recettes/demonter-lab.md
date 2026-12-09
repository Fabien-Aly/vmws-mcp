# Recette : supprimer une VM / démonter un lab (validé le 2026-12-08)

1. **Inventaire du lab** : lister ce qu'il a créé (VM, clones liés, secrets `{{secret:…}}`, réseaux dont le DHCP VMware
   est coupé, sections de `config.toml`) et le faire valider par l'utilisateur (règle 7).
2. **Disque présent ?** `vm_list` : une VM « introuvable » = disque débranché ou dossier déplacé. S'arrêter et le
   dire ; ne rien supprimer à moitié. Prévenir l'utilisateur de ne pas débrancher un disque externe pendant
   l'opération (un exFAT coupé en pleine écriture finit en « Full Repair Needed »).
3. **Éteindre** chaque VM (`vm_stop`, `hard=true` si l'invité ne répond pas). Workstation peut rester ouvert :
   `vm_delete` ferme l'onglet de la VM s'il la verrouille (UI Automation + clic envoyé par message Windows, sans
   souris ni clavier ; un verrou périmé, d'un processus mort, ne bloque rien). Si Workstation est ouvert, la VM est
   notée et retirée de sa bibliothèque au premier appel d'un outil vmws après sa fermeture
   (`~/.vmws-mcp/bibliotheque-a-nettoyer.txt`).
4. **Supprimer** : clones liés d'abord (l'outil refuse le parent tant qu'un clone en dépend ; vmrun, lui, le
   laisserait faire et casserait le clone), puis `vm_delete(vm, confirm="<nom exact>")`. Lire le compte-rendu :
   « Restent dans le dossier » = fichiers non supprimés à signaler (ne pas les effacer sans accord).
   L'outil efface aussi les mots de passe propres à la VM (pas ceux enregistrés pour `"*"`) et sa section de config.
5. **Réseau** : `python vmnet_dhcp.py on vmnetN` pour chaque réseau dont le DHCP VMware avait été coupé (UAC).
6. **Secrets du lab** : `vmws-mcp delete-secret <NOM>` (n'affiche rien ; ex. `DSRM_PASSWORD`, `LAB_ADMIN`).
7. **Vérifier** : `vm_list` ne montre plus les VM, `vmnet_dhcp.py status` montre le DHCP rétabli.

Si un disque a été débranché pendant une suppression : l'utilisateur lance `chkdsk X: /f` (console administrateur),
puis on reprend à l'étape 2 ; les dossiers `X:\FOUND.nnn` créés par chkdsk sont à lui (supprimer seulement sur accord).
