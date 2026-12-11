# Recette : architecture haute dispo Debian 13 (HAProxy, réplication MariaDB, 2 serveurs web, Graylog)

Validée le 2026-12-11 (TP Architecture distribuée, partie 2) : 6 serveurs Debian 13 sur NAT VMnet8, à partir
d'un lab « 1 serveur web + 1 serveur MariaDB » déjà en place (`recettes/debian-lab.md`). Les adresses sont des
exemples (règle 8). Scripts complets du TP : `tp-architecture-distribuee/scripts/` (10 à 15).

## Ordre qui marche

1. **Créer les nouvelles VM** (`recettes/creer-vm.md`), 2 installations à la fois au plus. Même mot de passe
   que les VM existantes : l'utilisateur l'enregistre avant (`set-credential`). IP fixe et `/etc/hosts` sur
   tous les serveurs (un bloc borné `# BEGIN … # END`, remplacé à chaque relance).
2. **Recréer, ne pas cloner** le 2e serveur web et la 2e base : Debian neuve + mêmes scripts (aucune identité
   copiée : nom, IP, `machine-id`, clés SSH, `server_id`).
3. **Base principale** : `server_id = 1`, `log_bin`, `binlog_format = ROW` (fichier dans
   `/etc/mysql/mariadb.conf.d/`), compte `repl`@<IP réplique> avec `REPLICATION SLAVE, SELECT, RELOAD, LOCK TABLES,
   SHOW VIEW, EVENT, TRIGGER, BINLOG MONITOR` (de quoi faire un dump distant cohérent).
4. **Réplique** : `server_id = 2`, `log_bin`, puis depuis la réplique
   `mariadb-dump --host=<principale> --user=repl --all-databases --single-transaction --master-data=1 --gtid
   --routines --events --triggers > dump.sql`, import, `CHANGE MASTER TO … MASTER_USE_GTID=slave_pos`,
   `START SLAVE`. Contrôle : `SHOW SLAVE STATUS\G` **sans `--batch`** → `Slave_IO_Running: Yes`,
   `Slave_SQL_Running: Yes`, `Seconds_Behind_Master: 0`. Test : une ligne écrite sur la principale, relue sur
   la réplique. Si le dump bute sur « Incorrect file format » : table MyISAM abîmée par un arrêt brutal,
   `REPAIR TABLE … USE_FRM` (index de recherche MediaWiki : `php maintenance/run.php rebuildtextindex` ensuite).
5. **Comptes SQL depuis HAProxy** : derrière HAProxy, MariaDB voit l'IP de HAProxy, plus celle des serveurs
   web. Créer chaque compte applicatif aussi sur `@'<IP HAProxy>'`, plus `haproxy_check`@'<IP HAProxy>' sans
   droit ni mot de passe (pour `option mysql-check`). Créés sur la principale, ils se répliquent.
6. **HAProxy** (paquet Debian, 3.0.11 le 2026-12-11) : `frontend :80` → backend `balance roundrobin`,
   `cookie SRV insert indirect nocache`, `option httpchk GET /` ; `listen` MariaDB `:3306` en `mode tcp`,
   `option mysql-check user haproxy_check`, 2e base en `backup` ; `listen stats :8404`. Le socket
   `stats socket /run/haproxy/admin.sock` reste à ce chemin malgré `chroot` (il est créé avant). Retirer un
   serveur pas encore prêt : `echo "disable server web_servers/web2" | socat stdio /run/haproxy/admin.sock`
   (`enable` ensuite ; un redémarrage d'HAProxy remet l'état du fichier de config).
7. **Basculer les applications vers HAProxy** sur le 1er serveur web : `DB_HOST` de `wp-config.php`,
   `$wgDBserver` de `LocalSettings.php` (écrit **entre guillemets** par l'installateur MediaWiki),
   `public $dbhost` de `/etc/glpi/config_db.php`. Des `sed` qui acceptent apostrophes et guillemets, puis un test
   de connexion SQL par compte via l'IP de HAProxy.
8. **2e serveur web** : socle nginx + PHP, puis pour chaque appli seulement paquets, dossiers et vhost. **Ne
   jamais relancer l'installateur** (`maintenance/install.php`, `glpi … db:install`) : la base est partagée.
   Code, config et clés (sels de `wp-config.php`, `$wgSecretKey`, `/etc/glpi/glpicrypt.key`) arrivent du 1er
   serveur par `rsync -aH --delete` sur SSH (clé ed25519 dédiée, root par clé seulement, empreinte d'hôte
   vérifiée avant d'écrire `known_hosts`), cron chaque minute avec `flock`. Vérifier : mêmes `md5sum` des
   fichiers de config des deux côtés. `sshd -T` affiche `permitrootlogin without-password` : c'est l'ancien
   nom exact de `prohibit-password`.
9. **Graylog sur 4 Go** : MongoDB 8.0 (dépôt officiel, suite `bookworm`, pas encore de `trixie`) avec
   `cacheSizeGB: 0.25` ; OpenSearch 2.x en `.deb` officiel vérifié (le dépôt apt est refusé, voir
   `debian-lab.md`, « Dépôts tiers ») avec `OPENSEARCH_INITIAL_ADMIN_PASSWORD` exigé à l'installation même si la
   sécurité est ensuite désactivée ; Graylog 7.2 (dépôt officiel). Tas Java 768 Mo pour OpenSearch et pour
   Graylog : il reste 1,5 Go disponible. Le Data Node de Graylog demande une étape dans le navigateur au premier
   démarrage : pour un script, prendre OpenSearch. Entrée « Syslog UDP » 1514 créée par l'API REST (en-tête
   `X-Requested-By`).
10. **Journaux** : rsyslog (absent par défaut sur Debian 13) sur chaque serveur, `action(type="omfwd" …
    protocol="udp" port="1514" template="RSYSLOG_SyslogProtocol23Format" queue.type="LinkedList"
    queue.filename=… action.resumeRetryCount="-1")` (`asyncWriting` n'existe que pour omfile) ; nginx lu par
    `imfile`. Valider par `rsyslogd -N1`. Les messages envoyés avant que Graylog écoute sont perdus (UDP).
    Vérifier par l'API : `curl -u admin:… 'http://127.0.0.1:9000/api/search/universal/relative?query=…&range=900'
    | jq`.

## Tests de panne (ce qui prouve l'architecture)

- Éteindre le 1er serveur web (`vm_stop`) : HAProxy le marque `DOWN … L4TOUT`, les sites répondent avec
  `SRV=web2`.
- Éteindre la base principale : `SELECT @@hostname` via HAProxy rend la réplique. La réplique n'est pas en
  lecture seule : une écriture faite pendant la panne n'existe que sur elle (le retour à la normale d'une vraie
  panne demande de la recopier vers la principale).
- Rallumer la principale : la réplique se reconnecte seule (`Connecting` → `Yes` en moins de 70 s, nouvel
  essai toutes les 60 s) ; vérifier une ligne écrite après le retour.
- Snapshots de ces VM : à froid si elles sont sur un disque externe (règle 1 de SKILL.md).
