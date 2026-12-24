# Quartz Forever — suivi de progression de guilde WoW Forever

Projet de Gaël. Réponds en **français**. Gaël est développeur : explications
concises, pas de pédagogie de base.

## Règles de travail (demandées par Gaël)
- **Avant chaque PR et chaque merge**, mettre à jour dans le même commit :
  - `README.md` : version en tête, fonctionnement, routes, options, **historique des versions** ;
  - `CLAUDE.md` : section *État* (date, version déployée / en attente), détails techniques
    touchés, to-do. Relire les deux pour retirer ce qui est devenu faux.
- Bumper `version` dans `ha-app/quartz_forever/config.yaml` à chaque changement de l'app
  (sinon pas de mise à jour côté HA, et les images restent en cache).
- Flux habituel : PR → « oui merge » → déploiement (mise à jour de l'app HA, automatique ou lancée
  par Claude via le connecteur depuis la v1.11.0) → vérification par Claude via le connecteur HA.
- Jamais de secret commité (webhook Discord, token de l'app, secret client Discord, clés).

## Contexte
- **WoW Forever** (Blizzard) : lancement mondial le **5 novembre 2026** (minuit,
  heure de Paris). Niveau max 60, toutes les races de Classic, **paladin et chaman
  disponibles des deux côtés**.
- Guilde **Quartz Forever**, **Horde**, serveur **PvE**.
- Objectif : site public qui suit la progression des membres (race, classe,
  niveau), tableau d'honneur, annonces Discord.
- **API Blizzard** : la guilde Forever est lisible depuis le 5/11 après-midi (sans royaume) ; collecte
  par l'API (`lire_api_blizzard()`, v1.13.0 pour Forever) **et** par l'**addon en jeu** dont les membres
  envoient le fichier SavedVariables (mêmes noms « Prénom Nom », les deux se complètent).

## Architecture
```
WoW (addon « Quartz Guild Exporter », dossier GuildExport) → GuildExport.lua (SavedVariables, écrit à la déconnexion / /reload)
   → envoi-guilde.ps1 (auto) ou formulaire /contribuer (manuel), clé perso par membre
     (clé affichée sur /moi après connexion Discord ; connecté, /contribuer n'en demande pas)
   → app Flask + SQLite, app Home Assistant (HAOS) installée depuis ce dépôt (dépôt d'apps)
   → https://quartz.gawel.be via Cloudflare Tunnel
Home Assistant → rest_command → /collecter (toutes les 30 min depuis le 5/11) et /recap (9 h / 21 h) → webhook Discord
/collecter → API Blizzard (roster de guilde, si options bnet_*) sinon fichier déposé côté serveur
```

## Arborescence
- `README.md` : présentation du projet, routes, déploiement, historique des versions
  (à compléter à chaque bump de `version`).
- `ha-app/quartz_forever/` : l'app Home Assistant (config.yaml, build.yaml,
  Dockerfile, run.sh, app.py, logo.png = cristal détouré 204×256 (bord érodé de 3 px et adouci en v1.4.2 pour retirer le liseré clair),
  banniere.jpg = grotte de cristaux en fond d'en-tête, icon.png = cristal 128×128 transparent : icône
  de l'app dans la liste des apps de Home Assistant, lue par le Supervisor dans le dossier de l'app,
  pas dans l'image ; `logo.png` sert aussi de logo sur la fiche de l'app). **C'est le code du serveur.**
- L'addon WoW **Quartz Guild Exporter** (dossier et fichier `GuildExport`, nom affiché depuis l'addon 1.3.1) vit dans le dépôt séparé **gawel-code/quartz-leveling-addon**. Format qu'il exporte
  (contrat avec `analyser_export()` du serveur, à garder synchronisé) :
  `["Nom"] = "Nom;Race;Classe;Niveau"`. Dates de niveau (v1.3.0) dans la table
  `GuildExportNiveaux` : `["Nom"] = "10@horodatage,11@horodatage"` (`analyser_dates()`). Rangs
  (addon 1.3.0) dans `GuildExportRangs` : `["Nom"] = "3"` (`analyser_rangs()`, 0 = maître de guilde).
  **Noms de famille** (vu en jeu le 5/11) : sur Forever, un perso s'appelle « Prénom Nom »
  (« Gawel Zugzug », « Wagyu Steak ») ; les noms contiennent donc des **espaces** (OK pour les
  expressions du serveur, `[^"]+`). La liste de guilde donne le nom complet, `UnitName()` seulement
  le prénom : l'addon ≤ 1.3.1 notait races et `GuildExportMesPersos` au prénom (race « ? » sur le
  site, perso non associé). Corrigé dans l'addon 1.3.2 (nom complet retrouvé par GUID, sinon prénom
  unique), sans changement de format.
  Piège vu le 5/11 : envoyer `Interface\AddOns\GuildExport\GuildExport.lua` (le **code** de l'addon,
  même nom) au lieu du fichier de `WTF\…\SavedVariables\` → « Fichier vide ou invalide » (400).
- `client/` : envoi automatique pour les membres. `lancer.bat` (double-clic) lance
  `envoi-guilde.ps1` : au 1er lancement demande la clé (validée par un envoi vide → 400 = ok,
  403 = refusée), cherche `_forever_\WTF\Account\*\SavedVariables\GuildExport.lua`
  (sinon demande le chemin), retient tout dans `%APPDATA%\QuartzForever\config.json`,
  journal `envoi.log` ; renvoie le fichier dès qu'il change (sondage 30 s) ; redemande la
  clé si le site la refuse. `changer-cle.bat` = `-Reconfigurer`. Le .ps1 doit garder son
  **BOM UTF-8** (sinon accents cassés sous Windows PowerShell 5.1). Variables de test :
  `QUARTZ_SERVEUR`, `QUARTZ_UNE_FOIS`.
- `docs/README-guilde.md` : mode d'emploi non technique pour la guilde.
- `ha/configuration.yaml` : rest_command à ajouter côté Home Assistant.
- `repository.yaml` (v1.11.0) : fait du dépôt un dépôt d'apps HA (le Supervisor trouve
  `ha-app/quartz_forever/config.yaml` en parcourant le dépôt).
- `tools/verifier_api_blizzard.py` : essais de l'API Blizzard (bibliothèque standard seulement) :
  jeton `client_credentials` (`BNET_CLIENT_ID` / `BNET_CLIENT_SECRET`), index races/classes
  (`static-…`), `--royaumes` (`dynamic-…`), `--guilde` (roster → lignes `Nom;Race;Classe;Niveau`,
  forme attendue de `lire_api_blizzard()`), `--perso` (profil). `--jeu classic1x` par défaut ;
  `--jeu forever` (v1.13.0) : `--version-static 1.60.1_70399` par défaut (`VERSIONS`), pas de royaume
  (`--guilde "Quartz Forever"`, `--perso gawel-zugzug`). `--compte` (v1.13.0) : OAuth « authorization code »
  `wow.profile` (`jeton_utilisateur()` : navigateur + mini-serveur sur `http://localhost:8765/`, `--port`,
  `state` vérifié ; adresse à déclarer dans les « Redirect URLs » du client), puis `/profile/user/wow` :
  persos du compte, liens `character` / `protected_character` suivis, guilde + roster ; réponses brutes
  dans `compte-<jeu>.json` (`.gitignore`). Non testable depuis une session Claude.
- `tools/generer_cles.py` : génère/renouvelle les clés des membres dans `cles.txt`.
- `tests/test_app.py` : tests pytest du serveur (`pytest -q`).

## Serveur (app.py)
- Flask + SQLite, servi par gunicorn (1 worker) sur le port 8080.
- Tables : `personnages`, `historique` (chaque montée de niveau), `statistiques` (v1.25.0), `exploits`
  (UNIQUE palier+nom → une annonce ne part jamais deux fois), `envois`, `comptes`
  (connexion Discord, voir plus bas), `proprietaires` (personnage → joueur, v1.6.0), `inactifs`
  (v1.8.0), `rangs` (référentiel des noms de rangs, v1.10.0), `morts` (v1.14.0), `metiers`, `recettes_connues`, `recettes`, `reglages` (v1.16.0),
  `raids`, `raid_boss`, `raid_participants`, `loots`, `objets`, `boss_connus` (v1.19.0). `personnages.rang` (n° de rang,
  v1.10.0), `personnages.specialisation` / `talents` (v1.15.0) : les `INSERT` dans `personnages` nomment leurs colonnes (ne plus écrire `VALUES(?,?,?,?,?)`).
- Fusion : on garde toujours le **niveau le plus haut** ; une race connue n'est
  jamais écrasée par « ? ».
- Dates (v1.3.0) : une montée de niveau est datée par l'addon quand il l'a vue
  (`GuildExportNiveaux`), sinon par la date de réception. `dater()` garde la date la plus
  ancienne connue, la plafonne à maintenant et rend l'historique monotone (un niveau ne
  peut pas être plus récent qu'un niveau supérieur). Dates ISO à la seconde.
- Classement des paliers **par date réelle** (`reclasser()`) : les annonces d'un envoi sont
  préparées par `verifier_exploits()` puis envoyées par `annoncer()` une fois tout le fichier
  intégré, triées par date (v1.3.1, corrige deux « 1ᵉʳ » dans un même envoi) ; entre deux
  envois, le rang annoncé est celui connu à la réception ; le tableau d'honneur se corrige si une date plus
  ancienne arrive ensuite (`corriger_exploits()`, sans nouvelle annonce).
- Annonces Discord (`verifier_exploits` prépare, `annoncer()` envoie **un message par envoi**,
  une ligne par annonce avec la date réelle, puis « _— via Pseudo_ » une fois à la fin (pseudo
  de `cles.txt` ; rien pour la collecte serveur) ; découpé par lignes au-delà de ~1900 caractères) : chaque palier de 10 pour **tout le monde**,
  avec le rang (médaille pour le top 3, sinon ⭐ / 🏆 au 60) ; sans classement, tous
  les 5 niveaux dès 20 (25, 35, 45) et chaque niveau dès 50. Un envoi qui saute
  plusieurs niveaux n'annonce que les paliers de 10 franchis + le plus haut niveau
  « simple » s'il dépasse le dernier palier. Seuls les paliers de 10 sont stockés
  dans `exploits` ; le tableau d'honneur affiche le top 3 (10–50) et tous les 60.
- Routes : `/` (accueil : progression en raid, chiffres clés, fil d'activité, raccourcis), `/membres` (classement), `/progression`
  (courbe, tableau d'honneur, dernières montées), `/stats` (records, morts, donjons et raids, boss, contributeurs), `/stats/<id>` (classement complet d'un record), `/loots` (v1.28.0), `/icone/boss/<id>.jpg`, `/contribuer`
  (formulaire), `POST /envoyer` (header `X-Cle`), `/collecter`, `/recap`,
  `/export.json`, `POST /reinitialiser` (vide progression, envois, associations et exclusions — pas `comptes` ni `rangs` —, copie dans
  `<DB>.avant-reset`) — ces quatre protégées par `?token=`.
- Connexion Discord (v1.4.0, OAuth2 code, scopes `identify guilds.members.read connections`) : `/connexion`
  → Discord → `/auth/discord/callback` (vérifie `state`, être sur le serveur `discord_serveur_id`
  et avoir le rôle `discord_role_id` ; les IDs de `discord_admins` passent toujours) → session
  Flask (cookie signé par `/data/secret.key`, 30 jours). `/moi` : relier son compte à un pseudo
  (avec sa clé existante, ou en choisissant un pseudo absent de `cles.txt` → clé créée), afficher
  / régénérer sa clé. Liaison automatique (v1.4.1, `liaison_auto()`) : à la connexion, si le surnom
  sur le serveur, le nom affiché ou le nom d'utilisateur Discord est un pseudo de `cles.txt` encore
  libre (casse ignorée), le compte y est relié ; « choisir son pseudo » relie aussi un pseudo de
  `cles.txt` s'il correspond à un de ces noms. Risque assumé : un membre qui prend le surnom d'un
  autre avant lui récupère sa clé (seulement avec le rôle de la guilde ; l'admin peut délier). Table `comptes(discord_id, pseudo, cle, discord_nom, lie_le, battletag, battletag_saisi)` : `cle` NULL =
  clé de `cles.txt` ; une clé du site **remplace** celle de `cles.txt` pour ce pseudo
  (`contributeur()`). Connecté et relié, `/contribuer` n'exige plus de clé. `/admin` (admins) :
  délier un compte, voir les clés de `cles.txt` sans compte, vider la progression et les associations (pas les comptes).
  `state` (v1.10.1) : jeton `itsdangerous` signé par la clé de session (sel `discord-etat`),
  valable `ETAT_VALIDITE` = 600 s, **pas stocké en session** (`url_discord()`, `etat_valide()`) :
  l'app Discord mobile rouvre l'URL de retour dans le navigateur par défaut, qui n'a pas forcément
  le cookie de départ. Contrepartie assumée : pas de liaison au navigateur (CSRF de connexion
  théorique, limité à un compte membre de la guilde). Les liens « Connexion Discord » des templates
  appellent `url_connexion()` (contexte) → URL discord.com directe : seul un lien touché (pas une
  redirection) laisse iOS / Android ouvrir l'app ; `/connexion` reste une redirection équivalente.
  **L'app Discord ne s'ouvre pas pour la connexion, par choix de Discord** (testé par Gaël le 30/10 :
  page web sur mobile). `https://discord.com/.well-known/apple-app-site-association` exclut
  explicitement `/oauth2/authorize` avec un `response_type` (« Exclude oauth2 flows that have a
  specified response type from deep linking ») et ne prend en charge que l'ajout d'apps ou de bots
  (sans `response_type`) ; or `response_type=code` est obligatoire pour la connexion. Android
  (`assetlinks.json`, app `com.discord`) : probablement pareil, non vérifié (filtres déclarés dans
  l'app). Pas de contournement côté site : se connecter une fois à discord.com dans le navigateur
  du téléphone (ensuite un seul tap, ou aucun avec `prompt=none`), session du site de 30 jours.
  Le `state` signé reste utile (retour dans un autre navigateur).
  Secret vide = connexion désactivée (404), tout le reste marche comme avant. `URL_SITE`
  (`GUILDE_URL`, défaut https://quartz.gawel.be) sert à l'URL de redirection.
- BattleTag (v1.5.0) : scope `connections`, `GET /users/@me/connections` à chaque connexion → entrée
  `type == "battlenet"`, champ `name` (ex. `Gawel#2345`) ; stocké dans `comptes.battletag`
  (colonne ajoutée par `init_db()` sur les anciennes bases), remis à jour (ou effacé) à chaque
  connexion ; un échec de lecture ne bloque pas la connexion. Visible sur `/moi` et `/admin`
  seulement (pas sur la page publique). Le jeton OAuth n'est pas conservé : aucune lecture hors connexion.
  Saisie manuelle (v1.5.1) : sans BattleTag Discord, `/moi` propose un champ (action `battletag`,
  `BATTLETAG_VALIDE` = `Nom#1234`, vide = effacer) → colonne `comptes.battletag_saisi` (non vérifiée,
  marquée « saisi » dans `/admin`). Le BattleTag Discord prime à l'affichage ; la saisie est gardée en réserve.
- Personnages ↔ joueurs (v1.6.0) : table `proprietaires(nom PK, pseudo, source, date)`.
  `associer()` : sources `admin` (choix d'officier, remplace tout, remplacé seulement par un autre
  choix d'officier) > `blizzard` > `addon` > `manuel` (une saisie manuelle ne prend jamais le perso
  d'un autre). `addon` = table `GuildExportMesPersos` du fichier
  (`analyser_mes_persos()`, addon ≥ 1.2.0) associée au pseudo de la clé à chaque `/envoyer` et
  `/contribuer`. `proprietaires()` ajoute d'office (source `nom`, non stockée) un perso qui porte le
  nom d'un pseudo (`cles.txt` ou `comptes`). Classement : `@Pseudo` après le nom, lien
  `https://discord.com/users/<discord_id>` si le pseudo a un compte relié. `/moi` : « Mes
  personnages » (retirer les ajouts manuels, « C'est mon personnage » parmi les persos sans joueur).
  `/admin` : formulaire « Associer » (tout perso connu × tout pseudo de `joueurs()` = `cles.txt` +
  `comptes`, source `admin`), tableau de toutes les associations (y compris `nom`, non dissociable :
  l'écraser par un choix d'officier) + « Dissocier ». **Vidé par la remise à zéro** (v1.7.0 ; les
  associations se refont au premier envoi avec l'addon), inclus dans `/export.json`.
  Source `blizzard` prévue pour une connexion Battle.net (scope `wow.profile`) quand l'API Forever existera.
- Interface (v1.6.1) : blocs `.carte.bloc` + `.bloc-tete` ; `/moi` = grille 2 colonnes (Profil avec
  BattleTag, Ma clé d'envoi) + bloc « Mes personnages » (cartes `.perso` couleur de classe, retrait
  des ajouts manuels, ajout en un clic parmi les persos libres avec recherche) ; première connexion
  = deux cartes (clé existante / nouveau pseudo). `/admin` : blocs pleine largeur ; tableau de
  **tous** les persos (sans joueur d'abord), `<select form=…>` du joueur par ligne + « Enregistrer »
  (« — aucun — » = supprimer l'association enregistrée), filtres état/texte en JS. Emblèmes de classe
  = SVG maison (`EMBLEMES`, `embleme()`, `CLASSES` gère le féminin), aucune image externe ;
  `couleur()` et `embleme()` exposés à tous les templates ; macro `carte_perso` dans `PERSO`.
- Contributeurs (v1.7.0) : `contributeurs(con, limite)` agrège `envois` par pseudo (hors `serveur`) :
  `montees` = somme de `nouveautes` (persos dont le niveau a monté, ou nouveaux, dans l'envoi : la
  montée est créditée au premier envoi qui l'apprend), `envois`, `lus`, `dernier` ; tri montées,
  envois, date. Top 3 sur `/stats` (v1.22.0 ; avant sur `/`) (bloc « Meilleurs contributeurs », caché sans envoi, lien Discord si
  compte relié), liste complète dans `/admin`. Remis à zéro avec la progression (table `envois`).
- Courbe (v1.8.0) : `courbe(con, mes_noms)` → séries quotidiennes de `DEBUT_COURBE` (4/11/2026) à
  `aujourdhui()` (patchable dans les tests) ; axe jusqu'à `max(FIN_COURBE_MIN = 1/1/2027, aujourd'hui)`.
  Niveau d'un perso en fin de journée = dernier niveau de `historique` avant minuit (`bisect`).
  Séries : `n`, `moyenne`, `min`, `q1`, `mediane`, `q3` (`quantile()`, interpolation linéaire), `max`,
  + `persos` du joueur connecté (via `proprietaires()`), couleur de classe. Exclus ignorés. JSON dans
  `<script id="donnees-courbe">`, dessiné en SVG par du JS maison (`COURBE_JS`, page Progression depuis la v1.22.0) (aucune bibliothèque) :
  bande Q1–Q3, moyenne, plus haut niveau, persos avec point final et étiquette (≤ 4), réticule +
  infobulle (`textContent`), clavier (←/→), redessin au redimensionnement, tableau dans `<details>`.
- Exclusions (v1.8.0) : table `inactifs(nom PK, motif, date)`, `MOTIFS` mule/banque/autre.
  `desactiver()` supprime les exploits du perso et reclasse ; `reactiver()` les recrée depuis
  `historique` (`date_atteinte`) sans annonce. `verifier_exploits()` ignore un exclu (ni palier ni
  annonce) ; exclus filtrés de `/` (classement, stats, fil), `gains()`, `recap()`, `courbe()`. Ses
  niveaux restent suivis. `/admin` : colonne « Progression » (motif + Exclure / Réintégrer), filtre
  « Exclus ». `/moi` : pastille sur un perso exclu. Vidé par la remise à zéro, dans `/export.json`.
- API Blizzard (v1.9.0) : `lire_api_blizzard()` → `(persos, dates)`, active si `bnet_actif()` (id,
  secret, guilde ; royaume facultatif depuis v1.13.0). `bnet_get()` : jeton `client_credentials` gardé
  dans `_bnet` jusqu'à expiration, `namespace = espace_bnet()` = `{profile|dynamic|static}-{BNET_ESPACE}-
  {BNET_REGION}`, `fr_FR`, None si ≠ 200 ; statique versionné possible (v1.13.0, `static-{version}-…`).
  `libelles(type_, version_roster)` met en cache les index race/classe : essaie `BNET_VERSION_STATIC`
  (vide = sans version) puis la version citée par les liens du roster (`version_static()` ; repli
  seulement : sur Classic, `static-1.15.7_60013-classic1x-eu` cité par le roster → 404).
  `chemin_guilde()` : `/data/wow/guild/{royaume}/{guilde}`, ou sans royaume si `BNET_ROYAUME` est vide
  (Forever). `identite(c)` → (nom en base, chemin du profil) : avec `surname` (Forever) → **« Prénom Nom »**
  (espace, comme l'addon ≥ 1.3.2 : l'API met à jour les fiches de l'addon) et `/profile/wow/character/{slug}`
  (`slug` du roster, `gawel-zugzug`) ; sinon nom seul et profil par royaume. Roster → tuples
  `analyser_export()` ; homonyme = plus haut niveau. **Profil de chaque membre à chaque collecte**
  (v1.13.0 ; le roster Forever est en retard : Wagyu 15 au roster, 17 au profil le 5/11) : niveau =
  max(roster, profil). Date du niveau = `last_login_timestamp` si le profil a le même niveau et si la date ≥ `personnages.maj` (dernière
  vue à l'ancien niveau ; sinon heure de connexion d'une session en cours) ; sinon `dater()` prend
  l'heure de collecte. `collecter()` → `(mises_a_jour, source)` (`blizzard` / `fichier` / None),
  source d'envoi `serveur` (pas de « via », hors contributeurs). Erreur réseau → `([], {})` → repli fichier.
- Rangs (v1.10.0) : `lire_api_blizzard()` → `(persos, dates, rangs)`, `rangs = {nom: rank}` du roster
  (entier, 0 = maître de guilde) ; `analyser_rangs(texte)` lit le bloc `GuildExportRangs` de l'addon
  ≥ 1.3.0 (`/envoyer`, `/contribuer`, repli fichier de `/collecter`) ; `integrer(..., rangs)` met à
  jour `personnages.rang` (le dernier envoi l'emporte ; sans table, ancien addon, le rang est gardé). Table `rangs(id PK, nom)` = référentiel
  saisi dans `/admin` (action `rangs` : champs `rang_<id>`, vide = supprimer, + `nouveau_id` /
  `nouveau_nom`), **non vidée** par `reinitialiser()`, dans `/export.json`. `noms_rangs(con)`.
  Bloc admin « Rangs de la guilde » : n° connus (`rangs` ∪ `personnages.rang`) + effectifs ; mention
  (v1.10.1) quand aucun perso n'a de rang (vu en prod le 30/10 : noms saisis, colonne cachée car
  les persos de Progress venaient d'une collecte v1.9.0 et l'API était coupée).
  Page Membres (v1.22.0 ; avant l'accueil) : colonne « Rang » seulement si un perso a un rang (`avec_rangs`), nom ou « Rang N ».
  L'API ne fournit pas les noms des rangs ni les rôles (tank/soigneur/DPS).
- Morts (v1.14.0) : `lire_api_blizzard()` → `(persos, dates, rangs, morts)` ; pour chaque profil en 200
  (seulement : un profil 404 n'a pas de statistiques), `{chemin_profil}/achievements/statistics` →
  `analyser_morts()` : catégorie id `STAT_MORTS` = 122 « Morts » → `[(stat_id, catégorie, libellé, n)]`,
  catégorie « Total » pour les stats directes (id 60 = total), sinon nom de la sous-catégorie (125
  « Donjons et raids » : 321 total, 918 donjons à 5 ; 126 « En extérieur » : 112 noyade, 114 chute…) ;
  127 « Résurrection » ignorée ; pas de catégorie 122 (jamais mort) → total 0. `enregistrer_morts()`
  (appelé par `collecter()` après `integrer()`) : table `morts(nom, stat, categorie, libelle, quantite,
  maj, PK(nom, stat))`, `quantite = MAX(ancienne, nouvelle)`. `classement_morts(con)` → `(catégories,
  lignes)` hors exclus, tri par morts hors champs de bataille (v1.18.0) ; valeur d'une catégorie = sa stat « Nombre total… »
  sinon la somme (`valeur_categorie()`), ordre `ORDRE_MORTS` puis A→Z, + colonne « Autres » = total −
  catégories (`AUTRES_MORTS` dans le détail ; vu le 6/11 : la plupart des morts sont hors catégorie,
  Ooah 21 dont 1 en donjon). **Champs de bataille** (v1.18.0, demandé par Gaël le 26/11) : sous-catégorie 124
  « Champs de bataille » (`CAT_BG` ; stats 56 goulet, 57 Alterac, 59 Arathi, 64182 îles des Sombrelances, 593
  « Morts causées par Vanndar Foudrepique » ⊂ Alterac, exclue des sommes par `STATS_INCLUSES`) : lignes avec
  `bg` et `hors_bg` = total − bg, **tri par `hors_bg`** (place de la fiche aussi), affichage `hors_bg` +
  « (+N BG) », colonne gardée. Vu le 26/11 : Souledge Forever 169 dont 120 en BG, Wagyu Steak 135 dont 110.
  Page Statistiques (`/stats`, v1.22.0 ; avant l'accueil) : bloc `#morts` (💀 au 1ᵉʳ, détail en `title`), caché sans
  données ; fiche : bloc `#morts` (détail + place). Vidée par `reinitialiser()`, dans `/export.json`.
  L'API donne aussi : `experience` (XP dans le niveau, non exploitée). **Pas de temps de jeu (`/played`)
  ni d'or** nulle part dans l'API (or : vérifié le 21/12 sur les 57 profils publiés, aucune statistique de richesse).
- Statistiques, donjons et raids (v1.25.0, demandé par Gaël le 21/12) : `lire_profil()` → `detail["stats"]` =
  `analyser_statistiques()` = toutes les stats de `/achievements/statistics` **sauf la catégorie 122** (morts), catégorie =
  chemin (« Donjons et raids/Boss », « Personnage/Consommables »…) → `enregistrer_statistiques()` → table `statistiques(nom,
  stat, categorie, libelle, quantite, maj, PK(nom, stat))`, `MAX` comme les morts (vidée par `reinitialiser()`, dans
  `/export.json`). Catégorie 14807 « Donjons et raids » : `STAT_DONJONS` 932 entrées donjons à 5, 933 entrées raids à 10,
  934 raids à 20 tentés, 64184 raids à 40 tentés ; sous-catégorie 14821 « Boss » (`CAT_BOSS`) : « Morts de <boss>
  (<instance>) » = **victoires** du perso sur le boss de fin (`boss_de_stat()`, `BOSS_STAT`). `classement_donjons(con)` →
  `(lignes, boss)` hors exclus, tri par `instances` (somme des entrées), puis boss vaincus ; boss de la guilde triés par
  nombre de persos. `/stats` : blocs `#donjons` et `#boss` ; fiche : bloc `#donjons` (`table.boss-guilde` sans `min-width`).
  Vu le 21/12 : 50 persos, 3 711 instances, 27 boss ; Lendive Forever 802 donjons et 623 Theradras (Maraudon).
- Records de la guilde (v1.26.0, demandé par Gaël le 21/12) : `RECORDS` = [(groupe, [(stat, libellé court)])], 33 stats en
  6 groupes (Aventure, Joueur contre joueur, Butin et collection, Consommables, Voyages, Pour rire), **compteurs seulement**
  (pas 1489 / 1336 / 1719 / 1716 / 1339 / 1125 / 1458 : valeurs = ids). `records_guilde(con)` → groupes de records
  `{stat, libelle, total, podium}` (`PODIUM` = 3, `quantite > 0`, hors exclus, égalité A→Z), record / groupe vide omis ;
  `records_de(con, nom)` → [(libellé, valeur)] où le perso est 1ᵉʳ (égalité comprise). `/stats` : bloc `#records` en
  tête (`.records` en grille, 2 colonnes ≤ 640 px ; classes `.rec-titre`, pas `.r-titre` qui porte une flèche ailleurs) ;
  fiche : bloc `#records` avant `#donjons`. Rejoué le 21/12 : 33 records remplis, Lendive Forever en détient 7.
  Classement complet (v1.27.0, demandé par Gaël le 21/12) : route `/stats/<int:stat>` (`route_record`, 404 hors `RECORDS`),
  `classement_record(con, stat)` → `{stat, groupe, libelle, total, lignes: [{place, nom, classe, n}]}` (valeur > 0, hors
  exclus, place partagée 1, 1, 3), gabarit `RECORD_PAGE` (`<base href="../">`, `ONGLET_DE` → stats, `ARIANE` →
  Statistiques, raccourcis `.liste-records` du groupe, `table.classement-record` dont la colonne « Part » est masquée
  ≤ 640 px). Liens : `a.rec-titre` des cartes de `/stats`, records de la fiche (`records_de()` → (stat, libellé, n)).
- Spécialisations (v1.15.0) : 4ᵉ valeur de `lire_api_blizzard()` = `details = {nom: {"morts", "spe"}}`
  (profil en 200 seulement ; 3 requêtes par membre : profil, statistiques, spés, lues en parallèle par
  `lire_profil()` depuis la v1.15.1 : garder la collecte sous les 10 s du `rest_command`). `{chemin_profil}/specializations`
  → `analyser_spe()` : groupe `is_active`, arbres = `specializations[]` avec `talents[].talent_rank` (pas de
  champ « spé active » sur Forever, vu le 6/11) ; spé = arbre au plus de points (égalité : 1ᵉʳ listé),
  répartition « A 9 · B 8 » ; aucun point → None (rien d'écrit). `enregistrer_spes()` → colonnes
  `personnages.specialisation` / `talents` (ajoutées par `init_db()`), dernière lecture gagnante.
  Index Forever (`static-…/playable-specialization/index`, ids propres à Forever : 257 = Protection
  guerrier) : 27 spés, libellés fr_FR dont « Equilibre » sans accent, « Combat élémentaire »,
  « Combat farouche », « Magie de l'ombre ». Icônes maison de la v1.15.0 (`SPES`, `icone_spe()`)
  **supprimées en v1.17.0** au profit des icônes officielles (voir ci-dessous).
- Icônes officielles (v1.17.0) : `completer_icones_officielles()` (appelée par `rafraichir_metiers()`, donc
  en tâche de fond ; `metiers_a_lire()` est vrai tant que la table est vide) : médias des classes de
  `libelles("class")` (`/data/wow/media/playable-class/{id}`), index des spés puis fiche de chaque spé
  (`playable_class.id` : les noms se répètent, Protection, Restauration, Sacré) et
  `/data/wow/media/playable-specialization/{id}`. Table `icones_officielles(cle, icone)` : `classe:guerrier`,
  `spe:guerrier:protection` (`normaliser()` du nom, comme `personnages.specialisation`), `spe-id:257` (spé
  déjà lue : pas relue ; l'index n'est relu que s'il manque une classe ou aucune spé). Téléchargement commun
  `telecharger_icones()` (recettes aussi), `icone_media()`, `bnet_static()`. Affichage : `icone_perso(classe,
  spe, talents, taille)` (contexte) → `<img class="ic-off {taille}">` (spé, infobulle « Protection — 7 points »,
  sinon classe) ; sans image : rien en taille `ligne` (classement), emblème SVG maison (`embleme()`) en
  `embleme` (fiche, `carte_perso`) et `mini` (admin). Cache `_icones_off` (icônes présentes sur le disque),
  remis à None après téléchargement. Vérifié contre l'API le 16/11 : 9 classes, 27 spés, toutes les spés de
  la base ont leur icône.
- Classement (v1.17.0) : `ORDRE_CLASSEMENT` = niveau décroissant, puis date du premier passage à ce niveau
  (`MIN(historique.date)` pour `niveau >= personnages.niveau`, `'9999'` sans historique), puis nom ; utilisé
  par l'accueil, `fiche()` (place) et `recap()` (ordre des égalités de gain).
- Récap (v1.18.0) : `recap()` ne liste plus le top 15 (figé : le haut du classement est 60, demandé par Gaël le
  26/11) : en-tête (membres, niveau moyen, nombre de 60) + une ligne par membre ayant pris des niveaux sur 12 h
  (`gains(con, 12)`, plus gros gain d'abord, « 30 → 33 ») ; personne → aucun message (journal). Renvoie un booléen,
  `/recap` → `{"ok": true, "envoye": …}`. Automatisation HA inchangée (9 h / 21 h).
- Métiers (v1.16.0) : `/profile/wow/character/{slug}/professions` (`primaries` / `secondaries`, `tiers[0]` :
  `skill_points`, `max_skill_points`, `known_recipes[]`) ; **noms en anglais même en fr_FR** → libellés des
  métiers en dur (`METIERS`, ids de l'index Forever : 129 = Secourisme, 185 Cuisine, 356 Pêche…), recettes
  traduites par la fiche statique `/data/wow/recipe/{id}` (nom fr, `crafted_item`, `reagents`,
  `crafted_quantity`) + `/data/wow/item/{id}` (`quality.type`) + `/data/wow/media/recipe/{id}` (icône
  `file_data_id` + URL `render.worldofwarcraft.com/forever-eu/icons/56/…jpg`). L'id de recette n'est pas un id
  de sort : sans objet fabriqué (enchantements), lien Wowhead = recherche par nom (`lien_wowhead()`).
  Lecture quotidienne hors du chemin de `/collecter` : `metiers_a_lire()` (pas lue depuis la dernière borne
  `HEURE_METIERS` = 5 h, `reglages.metiers_lus`) → `lancer_metiers()` (thread, `_verrou_metiers` ; `METIERS_EN_FOND
  = False` dans les tests) → `rafraichir_metiers()` : roster + `/professions` en parallèle, `enregistrer_metiers()`
  (photo : hors roster supprimé, profil 404 gardé, sinon remplacé), `completer_recettes()` (fiches des
  recettes de fabrication **relues à chaque lecture** (v1.19.3 ; avant : fiches absentes du cache seulement, jamais relues ;
  vu par Gaël le 13/12 : Flacon des Titans 30/10 sur le site, 20/6 dans l'API, toujours `static-1.60.1_70399` → Blizzard
  change les composants sans changer de version statique), qualité de l'objet et icône reprises du cache (`lire_recette(…, connue)`),
  fiche en échec gardée, recettes modifiées notées dans le journal (« Recettes : composants modifiés »), puis icônes manquantes dans
  `<dossier de la base>/icones/<file_data_id>.jpg`, route `/icone/<id>.jpg`, cache 30 j ; icône absente du
  disque = pas d'`<img>`, `icones_presentes()`). Tables `metiers(nom, metier, nom_api, type, competence,
  maximum, maj)`, `recettes_connues(nom, recette, metier, nom_api)` (vidées par `reinitialiser()`, dans
  `/export.json`), `recettes` (cache, gardé), `reglages(cle, valeur)`. `fabrication(id)` = `FABRICATION`
  (ordre des onglets) ou métier inconnu. `metiers_guilde()` (onglets, recettes triées rareté puis nom,
  artisans par compétence avec @joueur et motif d'exclusion), `metiers_perso()` (fiche). Gabarits :
  `METIERS_PAGE`, macros `RECETTE` (`lien_recette`, `icone_recette`), `WOWHEAD_JS` (tooltips.js de
  `wow.zamimg.com`, `colorLinks/iconizeLinks/renameLinks: false`), liens `https://www.wowhead.com/forever/fr/item=<id>`.
  Accès : session Discord (`/metiers` → redirection vers discord.com, 404 si connexion désactivée ; bloc
  `#metiers` de la fiche absent sinon) ; lien « Métiers » dans `ENTETE` si connecté ; admin : action `metiers`.
  CSS : `[hidden]{display:none!important}` (sinon `.sec` / `.recette` l'emportent sur l'attribut `hidden`).
- Raids (v1.19.0, conçus avec Gaël le 12/12 par questions/réponses) : un raid = **une instance** (date, instance,
  rapport WCL facultatif, note). Tables `raids(id, date, instance, rapport, fin, note, cree_par, cree_le, UNIQUE(rapport,
  instance))`, `raid_boss(raid, nom, encounter, tue, wipes, heure, duree s, combat = n° du combat WCL, PK(raid, nom))`,
  `raid_participants(raid, nom, classe, boss = nb de boss affrontés ou NULL si ajouté à la main, source wcl/manuel)`,
  `loots(id, raid, objet, boss, receveur, reponse ∈ REPONSES, note, saisi_par, date)`, `objets(id, nom, qualite, icone,
  icone_url)` (cache : `lire_objet()` = `/data/wow/item/{id}` + `/data/wow/media/item/{id}` via `bnet_static()`, icône
  par `telecharger_icones()`), `boss_connus(encounter, instance,
  nom)`. **Pas vidées par `reinitialiser()`**, dans `/export.json`.
  Warcraft Logs : `wcl_requete()` (jeton `client_credentials` sur `WCL_JETON` = www.warcraftlogs.com/oauth/token, gardé
  dans `_wcl`), `WCL_API` = **`classic.warcraftlogs.com/api/v2/client`** (vu le 12/12 : `forever.warcraftlogs.com/api/v2/client`
  → 404 HTML, `www…` aussi ; un rapport Forever se lit par son code sur l'endpoint Classic, `zone` null et `gameZone`
  faux ; `guildData.guild("Quartz Forever", normal|pve|forever, EU)` → null : pas de liste auto). `REQUETE_RAPPORT` :
  `masterData.actors(type: Player)` (`name` = « Prénom Nom » complet, `subType` anglais → `CLASSES_WCL`) + `fights(killType:
  Encounters)` (`encounterID`, `kill`, `size`, temps relatifs en ms, `friendlyPlayers` = ids d'acteurs).
  `analyser_rapport(rapport, connus)` : combats `size >= TAILLE_RAID` (10), instance par `boss_de()` = table `BOSS`
  (raids de Forever **Barrow Deeps** (zone WCL 3003, raid à 10, ids 3483–3491) et **Hyjal Summit** (zone 3002, raid à 20,
  ids 3337–3349), noms anglais de WCL (journal Blizzard de Forever vide, pas de traduction connue) ; ids Blizzard des raids
  de Classic vérifiés sur le `worldData` WCL le 12/12, noms FR en dur) puis id % 10000 si ≥ 100000 (WCL : 150663, 201084,
  251118) puis `boss_connus` ; sinon zone du rapport (`zone.name`, renseignée pour les raids Forever, nulle pour les
  donjons ; v1.19.2), sinon `INSTANCE_INCONNUE`. Par boss : victoire (heure, durée,
  combat) ou dernier essai, wipes = essais ratés. `importer_rapport()` : un raid par instance, (rapport, instance) déjà
  importé ignoré, `annoncer_raid()` (un message Discord par raid créé, rien ensuite). `modifier_raid()` : actions de la
  page ; changer l'instance d'un raid aux boss inconnus de `BOSS` les inscrit dans `boss_connus`.
  Droits : `peut_editer_raids()` = admin ou `session["discord"]["raid"]` (rôle `DISCORD_ROLE_RAID`, lu dans
  `route_retour_discord()` : **se reconnecter** après avoir reçu le rôle) ou, depuis la v1.21.0 (demandé par Gaël le 13/12),
  `rang_raid()` : compte relié (`comptes.pseudo`) à un joueur qui possède (`proprietaires()`, source `nom` comprise) un perso
  dont `personnages.rang` ∈ `RANGS_RAID` (option `rangs_raid`, défaut `1,2,3` ; vide = désactivé), lu en base à chaque
  requête (pas de reconnexion ; un perso exclu compte aussi). Loots visibles seulement avec une session
  Discord (`detail_raid(..., avec_loots)`, `raids_perso()`). Gabarits `RAIDS_PAGE`, `RAID_PAGE` (`<base href="../">`,
  macros `RECETTE` réutilisées pour les objets, `WOWHEAD_JS`) ; bloc `#raids` de la fiche ; lien « Raids » dans `ENTETE`.
  Saisie des loots : 5 lignes (`objet` = lien Wowhead `item=<id>` ou id, `id_objet()`), une ligne invalide annule tout.
  Import RCLootCouncil (v1.23.0, export du 13/12 fourni par Gaël) : action `importer_rclc` (`<details class="rclc">` sous la
  saisie, rouvert après une erreur), `importer_rclc()` / `analyser_rclc()` : JSON = liste d'attributions (`player`, `itemID`,
  `date` « 2026/12/13 » + `time`, `id` « 1797200851-6 », `response`, `instance` « Hyjal Summit-20 Player » → `INSTANCE_RCLC`
  retire le suffixe, `boss` anglais, « Unknown » hors boss, `note`). Gardés : même instance (sauf raid « Instance inconnue »),
  du jour du raid 00:00 au lendemain 12:00, **épiques seulement** (demandé par Gaël : `QUALITES_RCLC` = EPIC, LEGENDARY ; l'export
  ne donne pas la qualité → `lire_objet()` de chaque objet, qualité inconnue = ignoré, recoller plus tard) ; doublon = `loots.rclc` (colonne ajoutée par `init_db()`) déjà présent dans le raid
  ou même (objet, receveur). `boss_rclc()` : nom identique (`normaliser()`) parmi les boss du raid puis de `BOSS` pour
  l'instance, sinon même premier mot (≥ 4 lettres, candidat unique ; vu : « Sylvestris and Stormwraith » ↔ WCL « Sylvestris
  Dusksong »), sinon nom RCLC. `reponse_rclc()` : motifs `REPONSES_RCLC` (réponses anglaises, personnalisables dans RCLC ;
  `isAwardReason` « Banking » → `banque`). `REPONSES` gagne `mainspec`, `mineur` (« Petite amélioration »), `banque`.
  Les receveurs ne sont pas ajoutés aux participants. Pas d'aperçu avant validation (le message donne les ignorés).
  **Boss des loots RCLC faux** (vu par Gaël le 13/12 après l'import) : RCLC note le dernier boss tué au moment de l'attribution,
  pas la source. Pas de source fiable de tables de loot (infobulle Wowhead sans source, journal Blizzard Forever vide, WCL sans
  loots) → v1.24.0 : action `boss_loot` (`<select>` par loot, envoi au changement, bouton dans `<noscript>`), table
  `loot_boss(objet PK, instance, boss, maj)` alimentée par ces corrections (Trash → ligne supprimée), consultée en premier par
  `importer_rclc()` (même instance, ou raid « Instance inconnue »). Pas vidée par la remise à zéro, dans `/export.json`.
  Remplacé en grande partie par les tables de loot de la v1.28.0 (ci-dessous).
  Nom des objets (v1.19.1) : fiche Blizzard absente pour des objets propres à Forever (278992 en 404, icône en 200) →
  `wowhead_objet()` = `nether.wowhead.com/forever/fr/tooltip/item/{id}?locale=2` (JSON `name`, `quality` 0–5 →
  `QUALITES_WOWHEAD` ; nom non traduit entre crochets, « [Barrow Bastion] », crochets retirés ; id inconnu → 404).
  Affichage `objet_affiche()` : titre « [Nom] » (sinon « [Objet n° …] ») à la couleur de la qualité.
  `completer_objets()` relit à l'affichage d'un raid les objets du cache restés sans nom.
- Loots (v1.28.0, demandé par Gaël le 24/12) : `/loots` (`route_loots`, session Discord comme les loots d'un raid ; onglet dans
  `ONGLETS_CONNECTES` = cadenas / absent sans Discord). `loots_guilde(con)` = tableau (sans `HORS_LOOTS` = désenchant) ;
  `stats_loots(con)` : persos avec ≥ `MIN_RAIDS_20` = 2 raids dont l'instance ∈ `RAIDS_20` (raids à 20 : Hyjal, ZG, AQ20 ; à
  compléter si un nouveau raid sort), hors exclus ; **raids à 20 seulement** pour les raids, loots et dates (v1.28.1, demandé
  par Gaël ; le tableau garde tous les raids), sans `HORS_STATS` = désenchant + banque (la
  banque : choix de Claude, le receveur garde l'objet pour la guilde), `dernier` = date du raid, `depuis` = raids faits après.
  **Tables de loot** : `tables_loot.json` (copié par le Dockerfile ; `{instances: {instance: {boss: [ids]}}}`, « Trash »
  compris) → `TABLES_LOOT = {objet: (instance, boss)}`. Source : pages `tavernforever.com/en/loot/{hyjal-summit,barrow-deeps}/`
  (ids Wowhead), recoupées le 24/12 avec les 35 pages BiS de `wowforeverbislist.com` (205 pièces concordantes ; 2 divergentes
  retirées : 278408, 278441). Pages Wowhead en 403, infobulles sans source : pas de lecture directe possible.
  `boss_des_objets(con, rid)` : corrections (`loot_boss`) > tables > boss RCLC ; `reattribuer_boss()` (action du même nom,
  bouton visible s'il y a des écarts) ne touche que les loots `rclc IS NOT NULL`. « Trash » est retenu dans `loot_boss` si
  l'objet est dans les tables. Umbrinoth (boss caché de Barrow Deeps) : dans les tables, pas dans `_BOSS` (id WCL inconnu).
- Progression en raid (v1.20.0, demandée par Gaël le 13/12) : `progression_raids(con)` pour `RAIDS_PROGRESSION`
  (Hyjal Summit puis Barrow Deeps, boss dans l'ordre de `_BOSS`) → par boss `kills`, `wipes`, `premier` / `dernier`
  (date = `raid_boss.heure`, sinon `raids.date`). Un combat compte par `encounter` (id ≥ 100000 ramené à id % 10000) quelle
  que soit l'instance du raid, ou, sans encounterID (boss saisi à la main), par nom (casse ignorée) dans un raid de cette
  instance. Bloc `#progression-raids` = **premier bloc de l'accueil** (avant les stats) : carte `.instance` par raid,
  `li.boss` (`.tue` = couleur et liseré or ; sinon CSS `grayscale(1)`). Portraits : `ICONE_BOSS` =
  `assets.rpglogs.com/img/warcraft/bosses/{id}-icon.jpg` (56×56, vérifiés le 13/12 pour les 21 boss ; 3488 n'existe pas),
  `icone_boss()` télécharge à la 1ʳᵉ demande dans `<dossier de la base>/icones/boss/<id>.jpg` (sous-dossier : hors
  `icones_presentes()`), échec mémorisé 1 h (`_icones_boss_echecs`) ; route `/icone/boss/<id>.jpg` limitée aux ids de
  `BOSS` ; `onerror` retire l'`<img>` (initiale du boss en repli).
- Navigation (v1.22.0, maquette validée par Gaël le 13/12 : canevas https://claude.ai/artifact/NJP12jCvnheHyT3kQnKyVM) :
  `ENTETE` commun = `<header class="accueil">` (bannière `.tete` + `.barre-nav`) sur l'accueil, `<header class="compact">`
  (`.marque` + onglets) ailleurs, puis `.titre-bloc` (fil d'Ariane `.ariane` + `<h1 class="titre-page">`, classe `cache` si
  `titre_cache`, utilisé par la fiche dont la carte d'identité sert de titre). `contexte()` fournit `navigation` (`NAVIGATION` :
  clé, lien, libellé), `nav_actif` (`ONGLET_DE[request.endpoint]`, défaut `compte` : `/moi`, `/contribuer`, `/admin`),
  `ariane` (`ARIANE` : fiche → Membres, raid → Raids) et `est_admin`. Onglet Métiers : absent sans `DISCORD_SECRET`, `CADENAS`
  (SVG, `aria-label="connexion requise"`) si déconnecté. Menu du compte = `<details class="compte">` (fermé au clic ailleurs
  par un petit script) ; déconnecté : `.connexion` « Connexion<span class="long"> Discord</span> » (« Discord » masqué
  ≤ 640 px), sans Discord : « Envoyer mes données ». `PIED` contient le lien « Envoyer mes données ». Mobile (≤ 640 px) :
  onglets sur une ligne défilante (`mask-image` en fondu), compte en avatar en haut à droite de la bannière, fil d'activité
  sur deux lignes (`--c1` = largeur de la 1ʳᵉ colonne de `ul.fil`). Gabarits `ACCUEIL`, `MEMBRES`, `PROGRESSION`, `STATS`
  (ex-`PAGE`, découpé), définis après `WOWHEAD_JS` ; `donnees_membres(con)` = classement et chiffres communs (hors exclus).
  Fil d'activité : `activite(con, avec_loots, limite=12)` mêle `historique` (montées), `premieres_victoires(con)` (1ʳᵉ victoire
  par encounterID ramené à id % 10000, sinon instance + nom ; aussi « Boss vaincus … dernier » de l'accueil), bilans de raid
  (`resume_raid`, datés par `fin` sinon `date`) et loots (connectés, datés par leur raid) ; les montées prennent au plus
  `limite // 2` places s'il y a d'autres événements. `date_fil()` : « 13/12 21:04 » ou « 13/12 ». Admin : sections
  `data-onglet` (persos, rangs, comptes, contributeurs, maintenance), onglets `#onglets-admin` en JS (dernier onglet gardé dans
  `sessionStorage`) ; sans JS, tout s'affiche.
- Fiche personnage (v1.12.0) : route `/perso/<path:nom>` (nom URL-encodé, espaces des noms de
  famille → `%20` via `|urlencode`), gabarit `FICHE` avec `<base href="../">` (liens relatifs de
  `ENTETE`/`STYLE`). `fiche(con, nom)` → None si inconnu **ou exclu** (404), sinon `perso`,
  `paliers` (date `date_atteinte()`, rang d'`exploits`, `duree` depuis le palier précédent, le 1ᵉʳ
  depuis le premier niveau vu), `historique` (récent en haut, durée depuis le niveau précédent),
  `courbe` (= `courbe(con, [nom])`), `place` / `membres` (hors exclus), `rythme` (niveaux/jour entre
  premier et dernier niveau de `historique`, None si < 24 h depuis la v1.12.1 : vu en prod le 5/11, Gawel Zugzug
  2 → 7 en 1 h 30 affichait « 73,9 niveaux par jour »), `gain24`, `joueur`, `nom_rang`. `duree()`
  formate « 45 min », « 6 h », « 1 j 12 h ». JS de la courbe partagé dans `COURBE_JS` (page Progression + fiche).
  Liens `a.lien-perso` dans le classement, le tableau d'honneur, le fil ; bouton « Fiche » sur `/moi`.
- Stockage (v1.11.0) : `GUILDE_DB=/config/guilde.db` ; `secret.key` et `guilde.db.avant-reset` à côté
  (`cle_de_session()` suit le dossier de la base). `run.sh` déplace une fois `guilde.db`,
  `guilde.db.avant-reset` et `secret.key` de `/data` vers `/config` s'ils n'y sont pas déjà.
  `/config` = `/app_configs/<slug>/` (Terminal & SSH, sauvegardes HA). `GuildExport.lua` reste dans `/data`.
- Variables d'env (posées par run.sh depuis les options de l'app) : `NOM_GUILDE`,
  `GUILDE_TOKEN`, `DISCORD_WEBHOOK`, `GUILDE_DB=/config/guilde.db`,
  `GUILDE_CLES=/config/cles.txt`, `GUILDE_EXPORT`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`,
  `DISCORD_SERVEUR_ID`, `DISCORD_ROLE_ID`, `DISCORD_ADMINS`, `BNET_CLIENT_ID`, `BNET_CLIENT_SECRET`,
  `BNET_REGION` (`eu`), `BNET_ESPACE` (`classic1x`), `BNET_VERSION_STATIC` (vide), `BNET_ROYAUME`, `BNET_GUILDE`,
  `WCL_CLIENT_ID`, `WCL_CLIENT_SECRET`, `DISCORD_ROLE_RAID` (v1.19.0), `RANGS_RAID` (v1.21.0 ; `WCL_API` surchargeable, non exposée). Webhook vide = messages
  seulement dans le journal (mode test).
- Version (v1.4.3) : `VERSION` est lue dans `config.yaml` (copié dans l'image par le Dockerfile),
  affichée en pied de page (`PIED`) et ajoutée aux URL des images (`logo.png?v=…`,
  `banniere.jpg?v=…`) : Cloudflare et les navigateurs gardent les images en cache
  (`max-age=86400`) ; sans ce suffixe, l'ancien logo à fond gris de la v1.1.0 restait affiché.

## Déploiement Home Assistant — pièges déjà rencontrés
- **App installée depuis le dépôt d'apps** (depuis le 30/10/2026) : dépôt store `ee5b467c`
  = `https://github.com/gawel-code/quartz-leveling-website` (public, sans jeton), slug
  **`ee5b467c_quartz_forever`**, hostname interne **`ee5b467c-quartz-forever`**. Options, watchdog
  et mise à jour automatique activés. Configs d'apps dans **`/app_configs`** : clés, base et clé de
  session dans `/app_configs/ee5b467c_quartz_forever/` (`cles.txt` au format `Pseudo:clé`, relu à
  chaque envoi ; `guilde.db`, `guilde.db.avant-reset`, `secret.key`).
- **Déployer** (après « oui merge », `version` bumpée) : `ha_manage_app(action="check_updates")`
  puis `ha_manage_app(slug="ee5b467c_quartz_forever", action="update")`, puis vérifier le pied de
  page ; ou attendre la mise à jour automatique (le Supervisor relit le store périodiquement).
- Ancienne app locale `local_quartz_forever` (hôte `local-quartz-forever`) : désinstallée le 30/10.
  Si le dossier `/local_apps/quartz_forever` existe encore, elle reste listée « disponible » dans le
  store (sans effet) ; le supprimer dans Terminal & SSH la fait disparaître.
- Dans Terminal & SSH, la config HA est sous **`/homeassistant`** (pas `/config`).
  Le collage peut être déformé par le *bracketed paste* (1ʳᵉ lettre mangée, `~` final) :
  taper à la main `printf '\e[?2004l'`.
- CLI dans Terminal & SSH : `ha apps install|start|restart|rebuild|logs ee5b467c_quartz_forever`,
  `ha store reload`. Le shell est **BusyBox** (pas de `ls -b`, `grep` limité).
- Fichiers créés via File editor = fins de ligne **CRLF** → casser bash.
  Toujours `sed -i 's/\r$//'` avant d'exécuter un script collé.
- Ancien déploiement (app locale, jusqu'à la v1.11.0) : script `deployer-quartz.sh` (supprimé du
  dépôt le 30/10, visible dans l'historique git) lancé dans Terminal & SSH, avec un jeton GitHub
  lecture seule `quartz_github_token` dans `/homeassistant/secrets.yaml` (ne sert plus : à retirer
  et à révoquer sur GitHub). Piège vu : `ha apps update` lancé juste après `ha store reload` ne
  voyait pas encore la nouvelle version.
- Slug d'une app de dépôt = `<SHA-1[:8] de l'URL du dépôt>_<slug>` : l'URL ne doit pas changer
  (sinon nouveau slug, nouvelle migration).
- Cloudflared (app `396f0234_cloudflared`) : `additional_hosts` contient
  `mcp.gawel.be → http://homeassistant:9583` (connecteur MCP de Claude, **ne pas
  supprimer**) et `quartz.gawel.be → http://ee5b467c-quartz-forever:8080` (depuis le 30/10 ;
  `external_hostname` = `ha.gawel.be`). Modifiable via `ha_manage_app(options=…)` en renvoyant
  **toute** la liste `additional_hosts`, puis redémarrage (le connecteur coupe ~1 min, normal).

## État au 24 décembre 2026 (v1.26.0 déployée ; v1.27.0 mergée, déploiement non confirmé ; v1.28.0 mergée, déploiement non confirmé ; v1.28.1 en attente)
- ⏳ v1.28.1 : statistiques de `/loots` sans les raids à 10 (demandé par Gaël le 24/12).
- ✅ v1.28.0 (mergée le 24/12, PR #68 ; déploiement non confirmé) : page Loots et boss des loots RCLC par tables de loot (voir *Serveur*, Loots), demandés par Gaël le 24/12. Tests
  `test_page_loots_et_statistiques`, `test_tables_de_loot_et_reattribution` ; rendu vérifié à 1280 et 390 px (données d'exemple).
  Au déploiement : `/loots`, puis « Corriger les boss » sur chaque raid déjà importé (`/raids/3`…).
- ✅ v1.27.0 (mergée, PR #67 ; déploiement non confirmé) : classement complet de chaque record (voir *Serveur*, Records), demandé par Gaël le 21/12 après avoir vu les
  records en ligne. Test dans `test_records_de_la_guilde`, rendu vérifié à 1280 et 390 px sur une collecte réelle.
- ✅ v1.26.0 (mergée le 21/12, PR #66) : records de la guilde. **Déployée** (pied « v1.26.0 » vu par Gaël le 21/12) ; les blocs
  sont apparus après une collecte forcée (`rest_command.quartz_collecter`) : la table `statistiques` ne se remplit qu'à la
  collecte. Rejouée de bout en bout contre l'API le 21/12 : collecte ≈ 22 s depuis la session (au-delà des 10 s du
  `rest_command`, qui peut répondre « Timeout » alors que la collecte aboutit).
- ✅ v1.25.0 (mergée le 21/12, PR #65 ; déployée avec la v1.26.0, blocs visibles selon Gaël) : donjons et raids par perso (voir *Serveur*, Statistiques), demandé par Gaël le 21/12. Test
  `test_donjons_et_raids_lus_par_l_api`, rejouée sur les statistiques réelles des 57 profils publiés (rendu à 1280 et 390 px).
  Au déploiement : la 1ʳᵉ collecte remplit `statistiques` ; vérifier `/stats#donjons` et une fiche.
- ✅ v1.24.0 (déployée avec les suivantes, non vérifiée) : boss d'un loot modifiable et appris (voir *Serveur*, Raids), choisi avec Gaël le 14/12 parmi édition / tables
  Wowhead / suppression. Test `test_boss_d_un_loot_corrige_et_appris`, rendu vérifié en local (1000 et 390 px). Au déploiement :
  corriger les boss des loots du raid Hyjal du 13/12 (`/raids/3`), vérifier `loot_boss` dans `/export.json`.
- ✅ v1.23.0 (mergée le 13/12, PR #63) : import des loots RCLootCouncil (voir *Serveur*, Raids), demandé par Gaël le 13/12 avec
  l'export du raid Hyjal du soir (11 attributions). **Déployée le 14/12 vers 0 h 12** (`check_updates` + `update`) : pied
  « v1.23.0 », démarrage sans erreur ; import fait par Gaël sur `/raids/3` (raid importé de WCL) : boss décalés (→ v1.24.0).
- La version installée avant ce déploiement était déjà la 1.22.0 : v1.19.3 à v1.22.0 sont donc déployées (mise à jour
  automatique), sans les vérifications listées ci-dessous (à faire à l'occasion).
- ✅ v1.22.0 (déployée, non vérifiée) : réorganisation de la navigation (voir *Serveur*, Navigation), proposée et maquettée avec Gaël le 13/12
  (choix par défaut retenus : pages Membres et Progression séparées, Métiers visible avec cadenas, « Envoyer mes données »
  dans le menu du compte et le pied de page, admin en onglets). Vérifiée en local (données d'exemple, Playwright 1280 et 390 px :
  aucun débordement, menu du compte, fil mélangé). Au déploiement : parcourir les onglets, le menu du compte (admin),
  l'accueil sur téléphone ; les liens partagés vers `/#morts` mènent à l'accueil (classement des morts sur `/stats`).
- ✅ v1.21.0 (déployée, non vérifiée) : édition des raids ouverte aux rangs de guilde 1, 2 et 3 (option `rangs_raid`, voir *Serveur*, Raids). Test
  `test_raids_editables_par_les_rangs_1_a_3`. Au déploiement : vérifier que l'option `rangs_raid` apparaît (`1,2,3`) ; un
  officier doit avoir son compte Discord relié à son pseudo et son perso associé (`/moi`, `/admin`) pour en profiter.
- ✅ v1.20.0 (déployée, non vérifiée) : progression en raid en tête de l'accueil (voir *Serveur*). Rendu vérifié en local avec des données
  d'exemple et les vrais portraits WCL. Au déploiement : vérifier l'accueil (bloc en tête, portraits servis par
  `/icone/boss/…`, journal sans « Icône de boss … » en erreur) ; la progression reflète les raids déjà saisis.
- ✅ v1.19.3 (déployée, non vérifiée) : composants des recettes relus chaque jour (voir *Serveur*, Métiers). Rejouée contre l'API sur le Flacon des
  Titans (cache 30/10 → 20/6). Au déploiement : « Relire les métiers » dans l'admin (sinon relecture à 5 h), vérifier le
  journal (« Recettes : composants modifiés ») et le Flacon des Titans sur `/metiers` (20 Gromsang, 6 Huiles).
- ✅ v1.19.2 (mergée le 12/12, PR #54) : raids de Forever. Rapports d'exemple fournis par Gaël le 12/12 (`b2FQ6BPqMRLGjZXr` Barrow Deeps,
  `XK6vAzBt8Rhg39jr` Hyjal Summit, autres guildes) : boss inconnus de la table (ids ≠ Classic) → « Instance inconnue ».
  Ajout des deux raids à `_BOSS` / `INSTANCES` et repli sur la zone du rapport ; rejoué contre l'API WCL sur les deux
  rapports (5 boss Barrow Deeps, 11 Hyjal dont Council of Thorns non tué, 21 wipes). **Déployée et vérifiée le 12/12 vers
  23 h 57** : pied « v1.19.2 », démarrage sans erreur, raid n° 1 (saisi à la main) déjà renommé « Barrow Deeps » par Gaël.
- ✅ v1.19.1 (mergée le 12/12, PR #52) : nom des loots. Vu par Gaël le 12/12 (1ᵉʳ loot saisi en prod) : « Objet n° 278992 » avec la bonne icône :
  `/data/wow/item/278992` en 404 (espaces Forever avec ou sans version, classic1x, retail) alors que
  `/data/wow/media/item/278992` répond ; 19019 a bien sa fiche. Repli `wowhead_objet()` (voir *Serveur*, Raids) ;
  affichage « [Nom] » en couleur de qualité demandé par Gaël. **Déployée le 12/12 vers 23 h 50** (`check_updates` +
  `update`) : pied « v1.19.1 », `/raids` et `/raids/1` (« The Barrow Deeps du 11/12/2026 ») en 200, journal : relecture
  de 278992 (Blizzard 404 → repli Wowhead) à l'affichage du raid ; rendu du loot à confirmer par Gaël (session nécessaire).
- ✅ v1.19.0 (mergée le 12/12, PR #50) : raids (voir *Serveur*). **Déployée et vérifiée le 12/12 vers 21 h 40**
  (`check_updates` + `update`) : pied « v1.19.0 », `/raids` en 200 (« Aucun raid enregistré »), lien « Raids » dans
  l'en-tête, accueil et fiche de Gawel Zugzug OK, démarrage sans erreur (tables créées par `init_db()`).
  **Options `wcl_client_id` / `wcl_client_secret` / `discord_role_raid` encore vides** (import WCL désactivé, édition
  réservée aux admins) : à renseigner par Gaël dans l'app HA. Décidé avec Gaël le 12/12 (questions /
  réponses) : liste publique, loots réservés aux connectés, édition admins + rôle `discord_role_raid`, import WCL par lien
  dès la v1, saisie manuelle des loots, annonce Discord à l'import, raids hors remise à zéro. **RCLootCouncil reporté**
  (pas d'export sous la main). Import rejoué contre la vraie API WCL sur un rapport Forever public (`dQmnBzMhCqTFX3vg`,
  donjons seulement → « Aucun combat de raid ») ; aucun rapport Quartz testé (ids des raids Forever
  relevés en v1.19.2). Au déploiement : renseigner `wcl_client_id` / `wcl_client_secret` (client WCL de
  Gaël, déjà dans l'environnement cloud des sessions Claude comme secret réseau de `www.warcraftlogs.com`) et
  `discord_role_raid` (ID du rôle à demander à Gaël).
- ✅ v1.18.0 (mergée le 27/11, PR #48) : classement des morts hors champs de bataille (affichées entre parenthèses) et récap Discord sans
  top 15 (seulement les progressions sur 12 h, rien si personne n'a progressé). Voir *Serveur* (Morts, Récap).
  Rejouée sur les statistiques réelles de l'API le 26/11 (3 persos avec des morts en BG). **Déployée et vérifiée
  le 27/11** (`check_updates` + `update`) : pied « v1.18.0 », « 1890 morts dans la guilde (+289 en champs de
  bataille) », Souledge Forever 49 (+161 BG), Wagyu Steak 26 (+126 BG), Gulthar Flammesang en tête (239).
  Récap non déclenché à la main (il partirait sur le vrai salon) : premier récap v1.18.0 à 9 h / 21 h.
- ✅ v1.17.0 (mergée le 16/11, PR #46) : ordre d'arrivée à niveau égal + icônes officielles de spé et de classe (voir
  *Serveur*). Demandé par Gaël le 16/11 (les 60 étaient classés par nom). Les icônes arrivent par la lecture en
  tâche de fond : au déploiement, la 1ʳᵉ `/collecter` la lance (table vide), ou « Relire les métiers » dans l'admin.
  **Déployée et vérifiée le 16/11 vers 12 h 15** : pied « v1.17.0 », collecte → `metiers: true`, 42 icônes
  officielles dans le classement (Jazeel Sorrowbane : Protection, infobulle de la répartition), `/icone/132341.jpg`
  servie, 60 dans l'ordre d'arrivée (Jazeel Sorrowbane, Lendive Forever, Ynelah Rose, Cart Forsaken) ; rendu
  (fiche, « Mon compte ») **validé par Gaël**.
- ✅ v1.16.0 (mergée le 16/11, PR #45) : métiers (voir *Serveur*). Conçue avec Gaël le 16/11 (questions/réponses) :
  onglets = fabrication + Cuisine + Secourisme (pas la récolte), icônes servies par le site, liens + infobulles
  Wowhead, qualité en couleur, composants repliables, mules/banques comprises, photo du jour. Rejouée en local
  contre la vraie API le 16/11 : 40 profils `/professions` sur 42 (jazeel-moonveil, lendy-forever en 404),
  176 métiers, 2 616 recettes connues, 620 fiches de recettes (85 sans objet : enchantements, « Désenchanter »),
  1ʳᵉ lecture ≈ 170 s, suivantes ≈ 13 s ; page `/metiers` ≈ 800 Ko. Icônes non testées (proxy de session :
  `render.worldofwarcraft.com` et Wowhead bloqués). **Déployée et vérifiée le 16/11 vers 12 h** : pied
  « v1.16.0 », collecte → `metiers: true` sans timeout, journal « Métiers lus : 40 profils sur 42 », 176 métiers
  et 2 616 recettes en base, `/icone/4777839.jpg` servie, `/metiers` sans session → Discord ; page connectée et
  infobulles Wowhead vérifiées par Gaël. Objet 11811 en 404 (recette sans qualité, en blanc).
- ✅ v1.15.1 (mergée, PR #44 ; **pied « v1.15.1 » vérifié en ligne le 16/11**) : profils lus en parallèle (`lire_profil()`, `ThreadPoolExecutor(BNET_PARALLELE = 8)`,
  la boucle de `lire_api_blizzard()` ne fait plus que la logique), gunicorn `--timeout 120` (`run.sh`).
  Vu le 6/11 après le déploiement de la v1.15.0 : `rest_command.quartz_collecter` → « Timeout when calling
  resource » (10 s par défaut côté HA ; 3 requêtes × 28 membres à la suite ≈ 12 s ; la v1.14.0 prenait
  déjà ~8 s). La collecte se termine quand même côté serveur, mais l'automatisation du récap (collecte puis
  récap, sans `continue_on_error`) s'arrête sur l'erreur. En local via le proxy de session : 59 s → 10 s.
- ✅ v1.15.0 (mergée le 6/11, PR #43) : icône de spécialisation devant la classe (voir *Serveur*). Rejouée en local
  contre la vraie API le 6/11 : 24 persos sur 26 avec une spé (Funzie Forever et Sept Entrion : profil 404).
  **Déployée et vérifiée le 6/11 vers 19 h 35** : pied « v1.15.0 », 24 icônes, Jazeel en brun, filtre sans doublons.
  Corrige aussi la couleur des classes au féminin : `COULEURS` est indexé par classe de `CLASSES`
  (`couleur(classe, defaut)`) ; vu en prod le 6/11 : Jazeel Sorrowbane et Murène Gilehjon (« Guerrière »)
  en blanc dans le classement (la classe gardée est celle de l'addon, au féminin).
  Filtre de classe de l'accueil : valeur = `cle_classe()` (clé de `CLASSES`), libellé = `NOMS_CLASSES`
  (masculin) ; `data-classe` des lignes = la clé (avant : « Guerrier » et « Guerrière » séparés).
- ✅ v1.14.0 (mergée le 6/11, PR #42) : classement des morts par l'API (voir *Serveur*). Rejouée en local
  contre la vraie API puis **déployée et vérifiée le 6/11 vers 18 h 45** (`check_updates` + `update`,
  collecte → `source: blizzard`) : pied « v1.14.0 », « 180 morts dans la guilde », Ooah Perfectoil en tête (21).
- Profils 404 (6/11) : pas un écart roster/site (mêmes 20 persos le 5/11) ni des persos inactifs (les
  trois niveaux 21 étaient en 404) ; publication différée par Blizzard : Lendive Forever et Gawel
  Zugzug sont passés en 200 ensuite. Plus que 3 profils en 404 le 6/11 (funzie-forever, sept-entrion,
  patéhenkrout-bourguignon).
- Annonces silencieuses entre 21 et 24 : normal (paliers de 10, puis 25/35/45 ; vérifié le 5/11).
- ✅ v1.13.0 (mergée le 5/11, PR #39) : API Blizzard pour Forever. Rejouée contre la
  vraie API sur une copie du classement en ligne (5/11, 15 h) : 0 doublon, 0 création (Cart Forsaken,
  absent du roster, gardé), races « ? » complétées, classes féminines gardées, rangs remplis. **Pas de
  remise à zéro** (Gaël) : la base de l'addon est mise à jour. **Déployée et vérifiée le 5/11 vers 17 h 50**
  par le connecteur : `check_updates` + `update` (pied « v1.13.0 »), options `bnet_espace = forever`,
  `bnet_royaume` vide, `bnet_guilde = Quartz Forever` (seules ces trois envoyées), redémarrage, puis
  `rest_command.quartz_collecter` → `{"source": "blizzard", "mises_a_jour": 1}`. Accueil : 20 persos
  (19 du roster + Cart Forsaken), aucun doublon, **plus aucune race « ? »**, classes féminines gardées,
  rangs et @Pseudo intacts. Journal : 9 profils encore en 404 (lendive-forever, jazeel-sorrowbane,
  olich-ier, gawel-zugzug, ooah-perfectoil, garmain-jhin, diadora-forever, nounours-forever,
  funzie-forever) → niveau du roster / de l'addon, montée datée à la collecte.
- ✅ Connexion Discord (v1.4.0, testée par Gaël) : application Discord **Quartz Forever** (Client ID
  `1565628978633515028`, redirection `https://quartz.gawel.be/auth/discord/callback`), serveur
  `801395490372583426`, rôle `1549720665844613130`, admin = Gaël `161139977328132107` (valeurs par
  défaut des options). **Secret client** renseigné dans l'option `discord_client_secret` (jamais
  commité ; le connecteur HA renvoie les options en clair, ne jamais le recopier).
  Compte de Gaël relié au pseudo `Gael`.
- ✅ v1.4.1 : liaison automatique par nom Discord ; v1.4.2 : logo redétouré, halo dans l'en-tête.
- ✅ v1.4.3 : version en pied de page, images en `?v=version` (vérifié en ligne : pied « v1.4.3 »).
- ✅ v1.5.0 : BattleTag via les connexions Discord (déployée, vérifiée : scope `connections`,
  migration sans erreur). Chacun doit se **reconnecter** (nouvelle autorisation) pour qu'il soit lu.
- ✅ v1.5.1 (mergée ; déploiement non confirmé) : saisie manuelle du BattleTag sur `/moi` ; « Mon compte » +
  « Déconnexion » (ou « Connexion Discord ») dans l'en-tête (`ENTETE`) de **toutes** les pages.
- ✅ v1.6.0 (mergée ; déploiement non confirmé) : personnages ↔ joueurs (+ addon 1.2.0 : `GuildExportMesPersos`, mergé).
- ✅ v1.6.1 (mergée ; déploiement non confirmé) : refonte visuelle de « Mon compte » et de l'admin.
- ✅ v1.7.0 (mergée ; déploiement non confirmé) : meilleurs contributeurs (top 3 sur l'accueil, liste
  complète dans l'admin) ; la remise à zéro vide aussi `proprietaires` (garde `comptes` et les sessions).
- ✅ v1.8.0 (mergée ; déploiement non confirmé) : courbe de progression sur l'accueil, exclusion des
  mules/banques dans l'admin, et `icon.png` de l'app HA (ex-PR v1.7.1, regroupée ici).
- ✅ v1.9.0 (déployée, vérifiée le 30/10) : collecte par l'API Blizzard. Pied « v1.9.0 ». Identifiants
  Battle.net de Gaël dans `bnet_client_id` / `bnet_client_secret` (jamais commités ni recopiés depuis
  le connecteur). Essai réel avec `bnet_royaume = Firemaw`, `bnet_guilde = Progress` :
  `/collecter` → `source: "blizzard"`, 6 persos (race, classe, niveau corrects), Kwindu daté par sa
  dernière connexion (27/10 18:06), annonces parties sur le canal de test.
- ✅ v1.10.0 (déployée, pied « v1.10.0 » vérifié le 30/10 ; noms de rangs saisis : Grand Chef, Petit Chef, Péon) : rangs de la guilde (n° du roster, noms dans l'admin, colonne sur
  l'accueil), lus par l'API et par l'addon 1.3.0 (mergé, à tester en jeu).
- ✅ v1.10.1 (déployée, vérifiée le 30/10 : pied « v1.10.1 », colonne « Progression », liens
  `discord.com/oauth2/authorize` avec `state` signé, `/connexion` → même URL) : connexion Discord par lien direct (app mobile) et `state` signé sans
  cookie ; « Vers 60 » → « Progression » ; mention « aucun rang connu » dans l'admin (non vérifiée :
  session admin nécessaire). Sur téléphone, la connexion reste dans le navigateur : Discord exclut
  les flux OAuth de connexion de l'ouverture dans l'app (voir *Connexion Discord*).
  Rangs vus en ligne le 30/10 (collecte ponctuelle Progress : colonne « Rang », « Rang 3 / 4 »,
  options `bnet_royaume` / `bnet_guilde` revidées ensuite).
- ✅ v1.11.0 (déployée le 30/10) : `repository.yaml` + base dans `/config`. Dernier déploiement par le
  script sur l'app locale (migration `/data` → `/config` vue dans le journal), dépôt passé en
  **public** (historique git vérifié : aucun secret), ajouté au store, app `ee5b467c_quartz_forever`
  installée, options reportées, base copiée par Gaël, démarrée (9 persos, 3 noms de rangs, comptes
  OK), Cloudflared basculé, `secrets.yaml` mis à jour par Gaël (`rest_command.quartz_collecter` →
  200 depuis la nouvelle app, l'ancienne étant arrêtée). Reste : vérifier le site dans un navigateur
  (le proxy de session Claude bloque `quartz.gawel.be`). Ancienne app désinstallée (30/10).
- ✅ Addon 1.3.1 (mergé le 3/11, doc du site mise à jour) : nom affiché **Quartz Guild Exporter** (violet,
  icône de cristal) ; dossier, fichier `GuildExport.lua` et tables inchangés (pas d'impact serveur ni `client/`).
- ✅ Addon 1.3.2 (mergé le 5/11, [release v1.3.2](https://github.com/gawel-code/quartz-leveling-addon/releases/tag/v1.3.2)) :
  noms de famille de Forever (voir *Arborescence*) ; format inchangé, pas d'impact serveur. Premier
  fichier réel de Gaël (5/11) : 8 membres, races « ? », `GuildExportMesPersos = {"Gawel"}` → association
  périmée « Gawel » dans `proprietaires` (à dissocier dans `/admin`). **Vérifié en jeu et en ligne
  le 5/11** : avec la 1.3.2, « Gawel Zugzug — Orc — Guerrier — Péon — 6 — @Gawel » sur l'accueil.
- ✅ Addon 1.3.3 (5/11) : reprise des dates de niveau notées au prénom par `PLAYER_LEVEL_UP` (≤ 1.3.1,
  exactes) sous le nom complet ; `dater()` garde la plus ancienne, l'historique de Gawel Zugzug se
  corrige au prochain envoi (≈ 1 min plus tôt).
- ✅ v1.12.0 (mergée le 5/11, PR #37) : fiche par personnage `/perso/<nom>` (voir *Serveur*),
  développée en TDD (5 tests `test_fiche_*`). **Déployée et vérifiée le 5/11** (pied « v1.12.0 », liens
  `perso/…` sur l'accueil, fiche de Gawel Zugzug OK).
- ✅ v1.12.1 (mergée le 5/11, PR #38) : rythme moyen de la fiche seulement après 24 h de données.
- ✅ Options API réglées le 5/11 (voir v1.13.0). Plus de remise à zéro : la base contient les persos réels.
- ✅ App installée et démarrée, site en ligne sur https://quartz.gawel.be
- ✅ Route Cloudflared configurée
- ✅ `cles.txt` vérifié (30 membres, 0 ligne invalide, 0 CRLF, ni pseudo ni clé en double ;
  pseudos sans espaces ni `|`, accents possibles : `Metam-Zap`, `Patéhenkrout`, `Finwë`…).
  Ligne de test `TestClaude` retirée (clé refusée → 403) ; copie dans `cles.txt.bak`.
- ✅ Automatisations HA actives depuis le lancement (collecte **toutes les 30 min** depuis le 5/11 à la demande
  de Gaël, auparavant 15 min ; récap 9 h / 21 h ; vérifié le 5/11 : dernière collecte 17 h 30), réactivées
  par `automation.quartz_reactivation_au_lancement` (`input_datetime.quartz_lancement_wow_forever`, 5/11 00:00).
  Depuis le 5/11 (v1.13.0), `/collecter` lit l'API Blizzard (repli sur le fichier si l'API échoue).
- ✅ Webhook Discord (option `discord_webhook`) sur le **vrai salon de progression** depuis le lancement
  (confirmé par Gaël ; l'URL n'est jamais commitée ni recopiée). Les annonces de la collecte par
  l'API (v1.13.0) y partent aussi, sans « — via ».
- ✅ Test de bout en bout validé (envoi direct + formulaire, fusion, annonces, récap,
  `/export.json`, script `client/` sous Windows). Données de test encore en base : voir ⚠️ ci-dessus.
- ✅ v1.2.0 : nouvelles règles d'annonce ; v1.2.1 : cristal HD détouré + bannière
- ✅ Connecteur MCP Home Assistant de Claude : URL avec chemin secret, **sans OAuth**
  (si « needs_reconnect » → supprimer et recréer le connecteur avec l'URL complète)

## API Blizzard — essais sur Classic du 30/10/2026 (`tools/verifier_api_blizzard.py`)
- Client API créé par Gaël sur develop.battle.net (identifiants chez lui, jamais commités) ;
  flux `client_credentials` OK.
- L'espace `classic1x` (EU) regroupe Classic Era, Season of Discovery, Anniversary et Season
  (`--royaumes`) ; aucun royaume Forever pour l'instant. Forever arrivera peut-être là plutôt
  que dans un nouvel espace : relancer `--royaumes` à l'approche du lancement.
- **Roster de guilde** `/data/wow/guild/{royaume}/{guilde}/roster` (`profile-…`) : marche et donne
  nom, niveau, `playable_race.id`, `playable_class.id`, rang, et le **royaume de chaque membre**
  (royaumes connectés : un membre de `<Progress>`/Firemaw est sur `gandling`). Index
  `playable-race` / `playable-class` (`static-…`, `fr_FR`) → libellés FR masculins, mêmes que le
  client (OK pour `CLASSES`, `couleur()`, `embleme()`).
- À vérifier : roster complet ? (6 membres seulement pour `<Progress>`, guilde pourtant active :
  dernière connexion d'un membre le 27/10/2026).
- Profil `/profile/wow/character/{royaume}/{nom}` : race, classe, niveau, guilde,
  `last_login_timestamp` (ms). Aucune date de montée de niveau dans l'API. En production, 5 profils
  sur 6 de `<Progress>` → **404** alors qu'ils sont dans le roster (royaumes `mograine`,
  `earthshaker`, `ashbringer`, `gandling`, `firemaw`) : sans doute des persos inactifs dont Blizzard
  ne publie plus le profil ; repli sur l'heure de collecte, comme prévu. Quotas : 36 000 req/h,
  100 req/s ; une collecte = 1 roster + 1 profil par perso qui monte.
- Branché en v1.9.0 (voir *Serveur*). À vérifier sur Forever : espace de noms, complétude du
  roster, sens exact de `last_login_timestamp` (connexion ou dernière sauvegarde ?).

## API Blizzard — WoW Forever (essais des 3 et 5/11/2026)
- 3/11 (avant lancement, piste : veille quotidienne + forum API sujet 59774, message de joueur du 2/11) :
  `static-1.60.1_70399-forever-eu` → 200, `static-forever-eu` → 403, `dynamic-forever-eu` → 200 (26
  royaumes provisoires « camwow », sans nom). Classes = celles de Classic (mêmes id, libellés FR) ; races
  = Classic + **95 « Éolide de l'Ordre suprême »** (Alliance) et **96 « Éolide sculpte-vents »** (Horde).
- 5/11 7 h 30 : `static-forever-eu` → 200 ; index des royaumes → 404 (provisoires retirés, aucun réel).
- 5/11 14 h 20 : **guilde publiée, sans royaume** : `/data/wow/guild/quartz-forever` (id 80187, Horde,
  19 membres, `ruleset` Normal) et `/roster` : `character` = `name`, `surname`, `slug`
  (`lendive-forever`), `id`, `level`, `playable_race.id`, `playable_class.id`, pas de `realm` ; `rank`
  0 à 4. Profils `/profile/wow/character/{slug}` : 200 pour une partie (anar-forever, souledge-forever,
  wagyu-steak…), 404 pour 9 membres (lendive-forever, gawel-zugzug…) ; profil complet
  (`last_login_timestamp`, équipement, quêtes…). Roster en retard sur le profil.
- Identifiants de test : variables `BNET_CLIENT_ID` / `BNET_CLIENT_SECRET` de l'environnement cloud
  des sessions Claude (API EU joignable ; `us.api.blizzard.com` bloqué par le proxy).

## Warcraft Logs — essais du 12/12/2026
- Hôtes autorisés dans l'environnement cloud des sessions : `www`, `classic`, `fresh`, `forever.warcraftlogs.com`,
  `assets.rpglogs.com`. Les pages HTML sont derrière Cloudflare (403, « Just a moment… ») : seule l'API sert.
- Identifiants : secret réseau (basic) de `www.warcraftlogs.com` injecté par le proxy → passer un id/secret bidon
  (`proxy-injected`) ; le proxy **écrase aussi l'en-tête Bearer** vers `www…`, d'où l'API appelée sur `classic…`.
- Forever : sous-domaine `forever.warcraftlogs.com` (rapports, revendication des persos) mais API GraphQL de ce
  sous-domaine en 404 ; rapports lisibles par code sur `classic`/`fresh` ; encounterIDs des donjons Forever
  (2773–2778, 3298–3311) absents du `worldData` ; joueurs « Prénom Nom », serveur « Normal ».

## Outils utiles pour Claude (via le connecteur HA)
- Appeler l'app directement : `ha_manage_app(slug="ee5b467c_quartz_forever", port=8080,
  path=..., method=...)` — permet `/export.json?token=…`, `POST /reinitialiser?token=…`,
  `POST /envoyer` (header `X-Cle`) sans passer par Cloudflare (bloqué par le proxy de session).
- `rest_command.quartz_collecter` / `quartz_recap` : `ha_call_service(..., return_response=True)`.
  `rest_command.quartz_reinitialiser` (voir `ha/configuration.yaml`) **n'est pas** configuré côté HA.
- Logs de l'app : `ha_get_logs(source="supervisor", slug="ee5b467c_quartz_forever")`.
- Le connecteur ne lit pas les fichiers (`cles.txt`, `configuration.yaml`) : passer par Terminal & SSH.
- « Clé inconnue » sur `/contribuer` alors que `cles.txt` est bon = clé mal saisie
  (ligne entière collée, autoremplissage du navigateur) ; l'app lit bien
  `/app_configs/ee5b467c_quartz_forever/cles.txt`.

## To-do
1. ~~Créer `cles.txt` avec les clés des membres.~~ ✅ fait
2. ~~Automatisations HA~~ ✅ fait (29/10) : `rest_command.quartz_collecter` / `quartz_recap`
   chargés (secrets internes, token de l'app renseigné, appels testés → 200),
   automatisations `automation.quartz_collecte_horaire` (toutes les 30 min depuis le 5/11 —
   `time_pattern` `/30`, alias « Quartz – collecte toutes les 30 min », entity_id inchangé) et
   `automation.quartz_recap_discord_9_h_21_h` (9 h / 21 h : collecte puis récap) ;
   réactivées le 5/11 (voir État).
3. ~~Webhook sur le vrai salon~~ ✅ (lancement) ; ~~remise à zéro~~ abandonnée (la base contient les persos
   réels, voir v1.13.0) ;
   nettoyage de la migration : supprimer `/local_apps/quartz_forever`, retirer `quartz_github_token`
   de `secrets.yaml` (et `/homeassistant/deployer-quartz.sh`), révoquer ce jeton sur GitHub.
4. ~~Tester de bout en bout~~ ✅ fait (29/10), base remise à zéro ensuite.
5. Vérifier le numéro `## Interface:` de l'addon sur le client Forever ; tester
   l'addon en jeu (race via cible/survol/groupe).
6. ~~Client API develop.battle.net + essais Classic Era~~ ✅ fait (30/10) : roster OK avec la race.
7. ~~API Forever en production~~ ✅ fait (5/11, v1.13.0). Reste : surveiller les profils encore en
   404 (journal de l'app ; 3 le 6/11) ; un membre qui quitte la guilde reste en base (ex. Cart Forsaken, absent du
   roster le 5/11). Avec une connexion Battle.net (OAuth `wow.profile`, liste des persos du
   compte), associer les persos avec la source `blizzard` (`associer()`).
8. **Prochaine étape** — distribuer à la guilde : addon, `client/`, `docs/README-guilde.md`,
   lien https://quartz.gawel.be/moi (connexion Discord : liaison auto si le nom Discord = pseudo,
   sinon clé en MP ou nouveau pseudo).
9. Plus tard : sauvegarde nuitière de `/export.json` par Home Assistant.
10. Plus tard : notification HA (en plus de Discord) quand un membre passe 60.
11. Raids, suite : ~~import RCLootCouncil~~ (v1.23.0, JSON seulement ; CSV et aperçu avant validation si besoin) ; liste automatique des rapports de la guilde quand l'API WCL
    Forever répondra ; statistiques de présence (% des raids, par joueur via `proprietaires`) ; tables de loot à compléter aux prochains raids ; noms français
    des raids et boss de Forever quand une source les donnera (Wowhead, journal Blizzard).
12. Idées en attente : maquette
    artefact pour présenter le projet à la guilde ; page « Toute l'activité » (fil complet) ; autres statistiques de l'API (victimes, quêtes,
    donjons/boss, `experience` pour un niveau décimal) ; métiers : alerte quand une recette rare
    arrive dans la guilde ; annonce Discord du 1ᵉʳ au classement des morts ou d'un nouveau record ; or des persos : seulement par l'addon (`GetMoney()`, persos
    du joueur), pas dans l'API.
