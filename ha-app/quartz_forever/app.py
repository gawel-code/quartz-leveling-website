# Quartz Forever — suivi de progression de guilde (WoW Forever)
import os, re, json, hmac, secrets, sqlite3, datetime, bisect, unicodedata, threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, quote
import requests
from flask import Flask, render_template_string, request, abort, jsonify, send_file, session, redirect
from markupsafe import Markup, escape
from itsdangerous import URLSafeTimedSerializer, BadSignature

# ---------- Configuration ----------
DB = os.getenv("GUILDE_DB", "guilde.db")
EXPORT = Path(os.getenv("GUILDE_EXPORT", "GuildExport.lua"))
FICHIER_CLES = Path(os.getenv("GUILDE_CLES", "cles.txt"))
WEBHOOK = os.getenv("DISCORD_WEBHOOK", "")
TOKEN = os.getenv("GUILDE_TOKEN", "change-moi")
NOM_GUILDE = os.getenv("NOM_GUILDE", "Quartz Forever")
# Version de l'app (config.yaml copié dans l'image) : affichée en pied de page et ajoutée aux URL
# des images pour que navigateurs et Cloudflare reprennent les nouvelles après un déploiement.
_config = Path(__file__).with_name("config.yaml")
_version = re.search(r'^version:\s*"?([^"\n]+)', _config.read_text(encoding="utf-8"), re.M) if _config.exists() else None
VERSION = _version.group(1).strip() if _version else "dev"
URL_SITE = os.getenv("GUILDE_URL", "https://quartz.gawel.be").rstrip("/")
# Connexion Discord (OAuth2) : active seulement si l'identifiant et le secret sont renseignés.
DISCORD_ID = os.getenv("DISCORD_CLIENT_ID") or "1565628978633515028"
DISCORD_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
DISCORD_SERVEUR = os.getenv("DISCORD_SERVEUR_ID") or "801395490372583426"
DISCORD_ROLE = os.getenv("DISCORD_ROLE_ID", "1549720665844613130")  # vide = tout membre du serveur
ADMINS = {i.strip() for i in (os.getenv("DISCORD_ADMINS") or "161139977328132107").split(",") if i.strip()}
API_DISCORD = "https://discord.com/api/v10"
# API Blizzard (v1.9.0) : roster de la guilde lu à chaque /collecter ; active si les quatre sont renseignés.
BNET_ID = os.getenv("BNET_CLIENT_ID", "")
BNET_SECRET = os.getenv("BNET_CLIENT_SECRET", "")
BNET_REGION = os.getenv("BNET_REGION") or "eu"
BNET_ESPACE = os.getenv("BNET_ESPACE") or "classic1x"  # Classic Era ; « forever » pour Forever
# Forever (v1.13.0) : l'espace statique n'existe qu'avec la version du jeu (static-1.60.1_70399-forever-eu ;
# static-forever-eu → 403). Vide : sans version, puis repli sur la version citée par le roster.
BNET_VERSION_STATIC = os.getenv("BNET_VERSION_STATIC", "")
BNET_ROYAUME = os.getenv("BNET_ROYAUME", "")
BNET_GUILDE = os.getenv("BNET_GUILDE", "")
# Raids (v1.19.0) : rapports Warcraft Logs lus par l'API v2 (client_credentials : rapports publics ou non
# listés). L'endpoint de forever.warcraftlogs.com ne répond pas encore en GraphQL : les rapports Forever se
# lisent par leur code sur celui de Classic. Rôle Discord qui peut créer et modifier les raids (en plus des admins).
WCL_ID = os.getenv("WCL_CLIENT_ID", "")
WCL_SECRET = os.getenv("WCL_CLIENT_SECRET", "")
WCL_API = os.getenv("WCL_API") or "https://classic.warcraftlogs.com/api/v2/client"
WCL_JETON = "https://www.warcraftlogs.com/oauth/token"
WCL_SITE = "https://forever.warcraftlogs.com"
DISCORD_ROLE_RAID = os.getenv("DISCORD_ROLE_RAID", "")
# Rangs de la guilde (n° du roster, 0 = maître de guilde) qui peuvent aussi créer et modifier les raids (v1.21.0) :
# un compte relié dont un perso a l'un de ces rangs. Lu en base à chaque requête (pas besoin de se reconnecter).
RANGS_RAID = {int(x) for x in re.findall(r"\d+", os.getenv("RANGS_RAID", "1,2,3"))}
PSEUDO_VALIDE = re.compile(r"^[^\s:|#]{2,24}$")
BATTLETAG_VALIDE = re.compile(r"^[^\W\d_]\w{1,11}#\d{4,6}$")  # Nom#1234 : 2 à 12 caractères, pas d'espace
PALIERS = [10, 20, 30, 40, 50, 60]
MEDAILLES = {1: "🥇", 2: "🥈", 3: "🥉"}
COULEURS = {  # par classe de CLASSES : le libellé (masculin de l'API, féminin de l'addon) passe par CLASSES
    "guerrier": "#C69B6D", "mage": "#3FC7EB", "pretre": "#FFFFFF", "voleur": "#FFF468", "druide": "#FF7C0A",
    "chasseur": "#AAD372", "demoniste": "#8788EE", "paladin": "#F48CBA", "chaman": "#2E8FEF",
}


# Emblèmes de classe dessinés pour le site (SVG 24×24, trait) : aucune image externe.
EMBLEMES = {
    "guerrier": "M5 19 19 5M14 5h5v5M5 5l14 14M5 14v5h5",
    "mage": "M12 3v18M3 12h18M6 6l12 12M18 6 6 18",
    "pretre": "M12 3v18M6 9h12",
    "voleur": "M12 3l2 10h-4zM8 13h8M12 13v5M10.5 21h3",
    "druide": "M5 19C5 10 11 5 20 4c-1 9-6 15-15 15zM5 19l8-8",
    "chasseur": "M7 3a13 13 0 0 1 0 18M7 3v18M3 12h17M17 9l3 3-3 3",
    "demoniste": "M12 3c1 4 6 6 6 11a6 6 0 0 1-12 0c0-3 2-4 2-7 2 1 3 3 3 5 1-2 1-6 1-9z",
    "paladin": "M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6zM12 8v8M9 11h6",
    "chaman": "M13 2 5 14h6l-1 8 8-12h-6z",
}
CLASSES = {"Guerrier": "guerrier", "Guerrière": "guerrier", "Mage": "mage", "Prêtre": "pretre",
           "Prêtresse": "pretre", "Voleur": "voleur", "Voleuse": "voleur", "Druide": "druide",
           "Druidesse": "druide", "Chasseur": "chasseur", "Chasseresse": "chasseur",
           "Démoniste": "demoniste", "Paladin": "paladin", "Chaman": "chaman", "Chamane": "chaman"}


def normaliser(texte):
    return unicodedata.normalize("NFD", (texte or "").casefold()).encode("ascii", "ignore").decode().strip()


NOMS_CLASSES = {cle: nom for nom, cle in reversed(list(CLASSES.items()))}  # libellé masculin (1ᵉʳ de CLASSES)


def cle_classe(classe):
    """Classe sans genre (« Guerrière » → guerrier) ; libellé inconnu gardé tel quel."""
    return CLASSES.get(classe or "", classe or "")


def couleur(classe, defaut="#8a9ab5"):
    """Couleur de classe du jeu, quel que soit le genre du libellé (« Guerrière » : brun, comme « Guerrier »)."""
    return COULEURS.get(CLASSES.get(classe or ""), defaut)


def embleme(classe):
    """Emblème SVG de la classe (point d'interrogation si inconnue)."""
    trace = EMBLEMES.get(CLASSES.get(classe or ""), "M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17.5v.5")
    return Markup('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="%s"/></svg>' % trace)


# Icônes officielles (v1.17.0) : spés et classes, lues une fois sur l'API et servies par le site.
_icones_off = None  # {clé: file_data_id} des icônes présentes sur le disque ; rechargé après téléchargement


def icones_officielles():
    global _icones_off
    if _icones_off is None:
        with db() as con:
            presentes = icones_presentes()
            _icones_off = {r[0]: r[1] for r in con.execute("SELECT cle, icone FROM icones_officielles") if r[1] in presentes}
    return _icones_off


def icone_perso(classe, spe=None, detail="", taille="ligne"):
    """Icône officielle de la spé (infobulle : répartition des talents), sinon de la classe. Sans image :
    emblème maison (taille « embleme » / « mini ») ou rien (« ligne », dans le texte)."""
    off, cle = icones_officielles(), CLASSES.get(classe or "")
    icone = off.get(f"spe:{cle}:{normaliser(spe)}") if spe else None
    if icone:
        if detail and " · " not in detail:  # un seul arbre : « Protection — 7 points »
            detail = detail.rsplit(" ", 1)[-1] + " points"
        titre = spe + (f" — {detail}" if detail else "")
    else:
        icone, titre = off.get(f"classe:{cle}"), classe or ""
    if icone:
        return Markup('<img class="ic-off %s" src="icone/%s.jpg" alt="%s" title="%s" loading="lazy">') % (
            taille, icone, titre, titre)
    if taille == "ligne":
        return Markup("")
    return Markup('<span class="embleme%s">%s</span>') % (" mini" if taille == "mini" else "", embleme(classe))


def maintenant():
    return datetime.datetime.now().isoformat(timespec="seconds")


def depuis_epoch(ts):
    return datetime.datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def date_lisible(iso):
    return datetime.datetime.fromisoformat(iso).strftime("le %d/%m à %H h %M")


def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS personnages(
            nom TEXT PRIMARY KEY, race TEXT, classe TEXT, niveau INTEGER, maj TEXT);
        CREATE TABLE IF NOT EXISTS historique(
            nom TEXT, niveau INTEGER, date TEXT);
        CREATE TABLE IF NOT EXISTS exploits(
            palier INTEGER, nom TEXT, rang INTEGER, date TEXT, UNIQUE(palier, nom));
        CREATE TABLE IF NOT EXISTS envois(
            pseudo TEXT, date TEXT, personnages INTEGER, nouveautes INTEGER);
        CREATE TABLE IF NOT EXISTS comptes(
            discord_id TEXT PRIMARY KEY, pseudo TEXT UNIQUE COLLATE NOCASE,
            cle TEXT UNIQUE, discord_nom TEXT, lie_le TEXT);
        """)
        con.execute("""CREATE TABLE IF NOT EXISTS inactifs(
            nom TEXT PRIMARY KEY, motif TEXT, date TEXT)""")  # v1.8.0 : mules, banques… hors progression
        con.execute("""CREATE TABLE IF NOT EXISTS proprietaires(
            nom TEXT PRIMARY KEY, pseudo TEXT, source TEXT, date TEXT)""")  # v1.6.0 : perso → joueur
        con.execute("""CREATE TABLE IF NOT EXISTS rangs(
            id INTEGER PRIMARY KEY, nom TEXT)""")  # v1.10.0 : noms des rangs, gardés par la remise à zéro
        con.execute("""CREATE TABLE IF NOT EXISTS morts(
            nom TEXT, stat INTEGER, categorie TEXT, libelle TEXT, quantite INTEGER, maj TEXT,
            PRIMARY KEY(nom, stat))""")  # v1.14.0 : statistiques de morts de l'API Blizzard
        con.execute("""CREATE TABLE IF NOT EXISTS statistiques(
            nom TEXT, stat INTEGER, categorie TEXT, libelle TEXT, quantite INTEGER, maj TEXT,
            PRIMARY KEY(nom, stat))""")  # v1.25.0 : les autres statistiques du profil (donjons, quêtes…)
        con.executescript("""
        CREATE TABLE IF NOT EXISTS metiers(
            nom TEXT, metier INTEGER, nom_api TEXT, type TEXT, competence INTEGER, maximum INTEGER, maj TEXT,
            PRIMARY KEY(nom, metier));
        CREATE TABLE IF NOT EXISTS recettes_connues(
            nom TEXT, recette INTEGER, metier INTEGER, nom_api TEXT, PRIMARY KEY(nom, recette));
        CREATE TABLE IF NOT EXISTS recettes(
            id INTEGER PRIMARY KEY, nom TEXT, objet INTEGER, nom_objet TEXT, quantite INTEGER, qualite TEXT,
            icone INTEGER, icone_url TEXT, composants TEXT);
        CREATE TABLE IF NOT EXISTS reglages(cle TEXT PRIMARY KEY, valeur TEXT);
        CREATE TABLE IF NOT EXISTS icones_officielles(cle TEXT PRIMARY KEY, icone INTEGER);
        """)  # v1.16.0 : métiers et recettes connues (API, une fois par jour), fiches de recettes en cache ;
        # v1.17.0 : icônes officielles, clés « classe:guerrier », « spe:guerrier:protection », « spe-id:257 » (spé lue)
        con.executescript("""
        CREATE TABLE IF NOT EXISTS raids(
            id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, instance TEXT, rapport TEXT, fin TEXT, note TEXT,
            cree_par TEXT, cree_le TEXT, UNIQUE(rapport, instance));
        CREATE TABLE IF NOT EXISTS raid_boss(
            raid INTEGER, nom TEXT, encounter INTEGER, tue INTEGER, wipes INTEGER, heure TEXT, duree INTEGER,
            combat INTEGER, PRIMARY KEY(raid, nom));
        CREATE TABLE IF NOT EXISTS raid_participants(
            raid INTEGER, nom TEXT, classe TEXT, boss INTEGER, source TEXT, PRIMARY KEY(raid, nom));
        CREATE TABLE IF NOT EXISTS loots(
            id INTEGER PRIMARY KEY AUTOINCREMENT, raid INTEGER, objet INTEGER, boss TEXT, receveur TEXT,
            reponse TEXT, note TEXT, saisi_par TEXT, date TEXT);
        CREATE TABLE IF NOT EXISTS objets(
            id INTEGER PRIMARY KEY, nom TEXT, qualite TEXT, icone INTEGER, icone_url TEXT);
        CREATE TABLE IF NOT EXISTS boss_connus(encounter INTEGER PRIMARY KEY, instance TEXT, nom TEXT);
        CREATE TABLE IF NOT EXISTS loot_boss(objet INTEGER PRIMARY KEY, instance TEXT, boss TEXT, maj TEXT);
        """)  # v1.19.0 : raids (Warcraft Logs + saisie), loots, fiches d'objets en cache, boss appris
        colonnes = {c[1] for c in con.execute("PRAGMA table_info(personnages)")}
        if "rang" not in colonnes:
            con.execute("ALTER TABLE personnages ADD COLUMN rang INTEGER")  # v1.10.0 : n° lu dans le roster
        if "specialisation" not in colonnes:  # v1.15.0 : arbre de talents principal (API) et répartition
            con.execute("ALTER TABLE personnages ADD COLUMN specialisation TEXT")
            con.execute("ALTER TABLE personnages ADD COLUMN talents TEXT")
        colonnes = {c[1] for c in con.execute("PRAGMA table_info(comptes)")}
        if "battletag" not in colonnes:
            con.execute("ALTER TABLE comptes ADD COLUMN battletag TEXT")  # v1.5.0 : lu sur Discord
        if "battletag_saisi" not in colonnes:
            con.execute("ALTER TABLE comptes ADD COLUMN battletag_saisi TEXT")  # v1.5.1 : saisi sur /moi
        if "rclc" not in {c[1] for c in con.execute("PRAGMA table_info(loots)")}:
            con.execute("ALTER TABLE loots ADD COLUMN rclc TEXT")  # v1.23.0 : id de l'attribution RCLootCouncil


# ---------- Discord ----------
def discord(message):
    if not WEBHOOK:
        print("[Discord désactivé]", message, flush=True)
        return
    try:
        requests.post(WEBHOOK, json={"content": message}, timeout=10)
    except requests.RequestException as e:
        print("Erreur Discord :", e, flush=True)


# ---------- Exploits (annoncés une seule fois) ----------
def ordinal(n):
    return "1ᵉʳ" if n == 1 else f"{n}ᵉ"


def niveau_annonce(niveau):
    """Niveaux annoncés sans classement : tous les 5 dès 20, chaque niveau dès 50."""
    return niveau >= 50 or (niveau >= 20 and niveau % 5 == 0)


def date_atteinte(con, nom, niveau):
    """Date à laquelle un personnage a atteint un niveau : la plus ancienne connue à ce niveau ou au-delà."""
    return con.execute("SELECT MIN(date) FROM historique WHERE nom=? AND niveau>=?", (nom, niveau)).fetchone()[0]


def reclasser(con, palier):
    """Rangs d'un palier selon la date réelle d'atteinte (et non l'ordre de réception)."""
    rows = con.execute("SELECT rowid FROM exploits WHERE palier=? ORDER BY date, nom", (palier,)).fetchall()
    for rang, r in enumerate(rows, 1):
        con.execute("UPDATE exploits SET rang=? WHERE rowid=?", (rang, r[0]))


def noms_rangs(con):
    """{n° de rang: nom} défini dans l'admin (référentiel, pas vidé par la remise à zéro)."""
    return {r["id"]: r["nom"] for r in con.execute("SELECT id, nom FROM rangs")}


def inactifs(con):
    """Personnages exclus de la progression (mules, banques…) : {nom: motif}."""
    return {r[0]: r[1] for r in con.execute("SELECT nom, motif FROM inactifs")}


MOTIFS = {"mule": "Mule", "banque": "Banque", "autre": "Autre"}


def desactiver(con, nom, motif):
    """Exclut un personnage : il sort du classement, du tableau d'honneur, des annonces, du récap et
    de la courbe. Ses niveaux continuent d'être enregistrés."""
    con.execute("INSERT OR REPLACE INTO inactifs VALUES(?,?,?)", (nom, motif, maintenant()))
    paliers = [r[0] for r in con.execute("SELECT palier FROM exploits WHERE nom=?", (nom,))]
    con.execute("DELETE FROM exploits WHERE nom=?", (nom,))
    for palier in paliers:
        reclasser(con, palier)


def reactiver(con, nom):
    """Réintègre un personnage : ses paliers reprennent leur rang selon leur date réelle, sans annonce."""
    con.execute("DELETE FROM inactifs WHERE nom=?", (nom,))
    row = con.execute("SELECT niveau FROM personnages WHERE nom=?", (nom,)).fetchone()
    for palier in PALIERS:
        date = date_atteinte(con, nom, palier) if row and row["niveau"] >= palier else None
        if date:
            con.execute("INSERT OR IGNORE INTO exploits VALUES(?,?,?,?)", (palier, nom, 0, date))
            reclasser(con, palier)


def verifier_exploits(con, nom, classe, ancien, nouveau, annonces):
    """Enregistre les paliers franchis et prépare les annonces (envoyées par annoncer())."""
    if con.execute("SELECT 1 FROM inactifs WHERE nom=?", (nom,)).fetchone():
        return  # mule, banque… : ni palier ni annonce
    # Paliers de 10 : annoncés pour tout le monde, avec le rang (médaille pour le top 3).
    dernier = None
    for palier in PALIERS:
        if not (ancien < palier <= nouveau):
            continue
        dernier = palier
        if con.execute("SELECT 1 FROM exploits WHERE palier=? AND nom=?", (palier, nom)).fetchone():
            continue
        date = date_atteinte(con, nom, palier)
        con.execute("INSERT INTO exploits VALUES(?,?,?,?)", (palier, nom, 0, date))
        reclasser(con, palier)
        annonces.append({"date": date, "nom": nom, "classe": classe, "palier": palier})
    # Autres niveaux, sans classement : seulement le plus haut franchi, s'il dépasse le palier annoncé
    # (un envoi qui saute plusieurs niveaux ne produit pas une rafale de messages).
    autres = [n for n in range(ancien + 1, nouveau + 1) if n not in PALIERS and niveau_annonce(n)]
    if autres and (dernier is None or autres[-1] > dernier):
        n = autres[-1]
        annonces.append({"date": date_atteinte(con, nom, n), "nom": nom, "classe": classe, "niveau": n})


def annoncer(con, annonces, source="serveur"):
    """Annonces d'un envoi, en un seul message Discord (une ligne par annonce, dans l'ordre
    chronologique), une fois tout le fichier intégré : les rangs tiennent compte de tous les
    personnages du même envoi. (Entre deux envois, un rang déjà annoncé peut encore être
    corrigé sur le tableau d'honneur.) Le membre qui a envoyé les données est cité une fois
    à la fin (sauf collecte serveur)."""
    lignes = []
    for a in sorted(annonces, key=lambda a: a["date"]):  # tri stable : ordre du fichier à date égale
        nom, classe, quand = a["nom"], a["classe"], date_lisible(a["date"])
        if "niveau" in a:
            lignes.append(f"⬆️ **{nom}** ({classe}) passe **niveau {a['niveau']}** ({quand}) !")
            continue
        palier = a["palier"]
        rang = con.execute("SELECT rang FROM exploits WHERE palier=? AND nom=?", (palier, nom)).fetchone()[0]
        medaille = MEDAILLES.get(rang, "🏆" if palier == 60 else "⭐")
        if palier == 60:
            lignes.append(f"{medaille} **{nom}** ({classe}) atteint le **niveau 60** {quand} ! "
                          f"{ordinal(rang)} de la guilde à toucher le sommet. Félicitations !")
        else:
            lignes.append(f"{medaille} **{nom}** ({classe}) est le {ordinal(rang)} de la guilde "
                          f"à atteindre le **niveau {palier}** ({quand}) !")
    if not lignes:
        return
    if source != "serveur":
        lignes.append("_— via " + re.sub(r"([\\*_~`|>])", r"\\\1", source) + "_")
    # Discord limite un message à 2000 caractères : découpe par lignes si besoin.
    bloc = ""
    for ligne in lignes:
        if bloc and len(bloc) + 1 + len(ligne) > 1900:
            discord(bloc)
            bloc = ""
        bloc = f"{bloc}\n{ligne}" if bloc else ligne
    discord(bloc)


def corriger_exploits(con, nom):
    """Avance la date d'un palier déjà enregistré si une date plus ancienne est connue, puis reclasse."""
    for e in con.execute("SELECT palier, date FROM exploits WHERE nom=?", (nom,)).fetchall():
        date = date_atteinte(con, nom, e["palier"])
        if date and date < e["date"]:
            con.execute("UPDATE exploits SET date=? WHERE palier=? AND nom=?", (date, e["palier"], nom))
            reclasser(con, e["palier"])


# ---------- Contributeurs ----------
def cles_fichier():
    """Clés de cles.txt (lignes Pseudo:clé) : {pseudo: clé}."""
    if not FICHIER_CLES.exists():
        return {}
    cles = {}
    for ligne in FICHIER_CLES.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith("#") and ":" in ligne:
            pseudo, c = ligne.split(":", 1)
            cles[pseudo.strip()] = c.strip()
    return cles


def contributeur(cle):
    """Renvoie le pseudo associé à une clé, ou None. Une clé créée ou régénérée depuis le site
    (table comptes) remplace celle de cles.txt pour ce pseudo."""
    if not cle or not cle.strip():
        return None
    cle = cle.strip()
    with db() as con:
        r = con.execute("SELECT pseudo FROM comptes WHERE cle=?", (cle,)).fetchone()
        if r:
            return r[0]
        remplacees = {p.casefold() for (p,) in con.execute("SELECT pseudo FROM comptes WHERE cle IS NOT NULL")}
    for pseudo, c in cles_fichier().items():
        if hmac.compare_digest(c.encode(), cle.encode()) and pseudo.casefold() not in remplacees:
            return pseudo
    return None


def cle_du_compte(compte):
    return compte["cle"] or cles_fichier().get(compte["pseudo"]) or next(
        (c for p, c in cles_fichier().items() if p.casefold() == compte["pseudo"].casefold()), None)


def pseudo_du_fichier(nom):
    """Pseudo de cles.txt correspondant à nom (sans tenir compte de la casse), ou None."""
    return next((p for p in cles_fichier() if p.casefold() == nom.casefold()), None)


def lier(con, d, pseudo, cle=None):
    con.execute("INSERT INTO comptes(discord_id, pseudo, cle, discord_nom, lie_le, battletag) VALUES(?,?,?,?,?,?)",
                (d["id"], pseudo, cle, d["nom"], maintenant(), d.get("battletag")))


def liaison_auto(con, d):
    """Relie le compte Discord au pseudo de cles.txt identique à l'un de ses noms Discord
    (surnom sur le serveur, nom affiché, nom d'utilisateur), si ce pseudo est encore libre."""
    for nom in d.get("noms", [d["nom"]]):
        pseudo = pseudo_du_fichier(nom)
        if pseudo and not con.execute("SELECT 1 FROM comptes WHERE pseudo=?", (pseudo,)).fetchone():
            lier(con, d, pseudo)
            return pseudo
    return None


def nouvelle_cle(con):
    prises = set(cles_fichier().values())
    while True:
        cle = secrets.token_urlsafe(18)
        if cle not in prises and not con.execute("SELECT 1 FROM comptes WHERE cle=?", (cle,)).fetchone():
            return cle


# ---------- Collecte ----------
def analyser_export(texte):
    """Extrait (nom, race, classe, niveau) d'un fichier GuildExport.lua."""
    persos = []
    for l in re.findall(r'\["[^"]+"\]\s*=\s*"([^"]+)"', texte):
        morceaux = l.split(";")
        if len(morceaux) == 4 and morceaux[3].isdigit():
            nom, race, classe, niveau = morceaux
            persos.append((nom, race, classe, int(niveau)))
    return persos


def analyser_mes_persos(texte):
    """Personnages du compte WoW qui a écrit le fichier (table GuildExportMesPersos, addon ≥ 1.2.0) :
    SavedVariables est commun à tous les personnages d'un compte."""
    bloc = re.search(r"GuildExportMesPersos\s*=\s*\{(.*?)\}", texte, re.S)
    return re.findall(r'\["([^"]+)"\]', bloc.group(1)) if bloc else []


def analyser_rangs(texte):
    """{nom: n° de rang} de la table GuildExportRangs (addon ≥ 1.3.0, 0 = maître de guilde)."""
    bloc = re.search(r"GuildExportRangs\s*=\s*\{(.*?)\}", texte, re.S)
    return {nom: int(r) for nom, r in re.findall(r'\["([^"]+)"\]\s*=\s*"(\d{1,2})"', bloc.group(1))} if bloc else {}


# Sources d'association personnage → joueur. « admin » (choix d'un officier) l'emporte sur tout ;
# « blizzard » est réservée à une future connexion Battle.net (liste des persos du compte).
SOURCES = {"admin": "attribué par un officier", "blizzard": "vérifié par Battle.net",
           "addon": "détecté par l'addon", "manuel": "ajouté à la main", "nom": "même nom que le pseudo"}


def associer(con, pseudo, noms, source):
    """Associe des personnages à un joueur. « admin » remplace tout et n'est remplacé que par un
    autre choix d'officier ; « blizzard » remplace l'addon et les saisies ; l'addon remplace les
    saisies ; une saisie manuelle ne prend jamais le perso d'un autre."""
    for nom in noms:
        r = con.execute("SELECT pseudo, source FROM proprietaires WHERE nom=?", (nom,)).fetchone()
        if r and source != "admin" and (
                r["source"] == "admin"
                or r["source"] == "blizzard" and source != "blizzard"
                or source == "manuel" and (r["source"] != "manuel" or r["pseudo"] != pseudo)):
            continue
        con.execute("INSERT OR REPLACE INTO proprietaires VALUES(?,?,?,?)", (nom, pseudo, source, maintenant()))


def contributeurs(con, limite=None):
    """Classement des membres qui envoient des fichiers : montées de niveau signalées (premier
    à les transmettre), puis nombre d'envois. La collecte serveur n'est pas comptée."""
    discord_de = {c["pseudo"].casefold(): c["discord_id"] for c in con.execute("SELECT pseudo, discord_id FROM comptes")}
    lignes = con.execute("""SELECT pseudo, COUNT(*) envois, SUM(nouveautes) montees, SUM(personnages) lus,
        MAX(date) dernier FROM envois WHERE pseudo != 'serveur' GROUP BY pseudo
        ORDER BY montees DESC, envois DESC, dernier DESC""" + (f" LIMIT {int(limite)}" if limite else "")).fetchall()
    return [{**dict(l), "discord": discord_de.get(l["pseudo"].casefold())} for l in lignes]


def joueurs(con):
    """Pseudos connus (cles.txt et comptes reliés), triés."""
    return sorted(set(cles_fichier()) | {r[0] for r in con.execute("SELECT pseudo FROM comptes")}, key=str.casefold)


def proprietaires(con, noms):
    """{nom du perso: {pseudo, discord, source}} : table proprietaires, sinon perso du même nom qu'un pseudo."""
    pseudos = {p.casefold(): p for p in cles_fichier()}
    discord_de = {}
    for c in con.execute("SELECT pseudo, discord_id FROM comptes"):
        pseudos[c["pseudo"].casefold()] = c["pseudo"]
        discord_de[c["pseudo"].casefold()] = c["discord_id"]
    lignes = {r["nom"]: r for r in con.execute("SELECT * FROM proprietaires")}
    res = {}
    for nom in noms:
        if nom in lignes:
            pseudo, source = lignes[nom]["pseudo"], lignes[nom]["source"]
        elif nom.casefold() in pseudos:
            pseudo, source = pseudos[nom.casefold()], "nom"
        else:
            continue
        res[nom] = {"pseudo": pseudo, "discord": discord_de.get(pseudo.casefold()), "source": source}
    return res


def analyser_dates(texte):
    """Extrait {nom: {niveau: date ISO}} de la table GuildExportNiveaux ("10@horodatage,11@…",
    horodatages en secondes de l'horloge du serveur WoW)."""
    dates = {}
    for nom, valeur in re.findall(r'\["([^"]+)"\]\s*=\s*"(\d+@\d+(?:,\d+@\d+)*)"', texte):
        for paire in valeur.split(","):
            niveau, ts = map(int, paire.split("@"))
            if 1 <= niveau <= 60 and 0 < ts < 4102444800:  # avant 2100
                dates.setdefault(nom, {})[niveau] = depuis_epoch(ts)
    return dates


def dater(con, nom, connues, plafond, nouveau=None):
    """Enregistre les dates de passage de niveau dans l'historique : la plus ancienne connue gagne,
    jamais dans le futur ; sans date fournie, le nouveau niveau prend la date de réception."""
    limite = maintenant()
    for niveau, date in connues.items():
        if niveau > plafond:
            continue
        date = min(date, limite)
        row = con.execute("SELECT date FROM historique WHERE nom=? AND niveau=?", (nom, niveau)).fetchone()
        if row is None:
            con.execute("INSERT INTO historique VALUES(?,?,?)", (nom, niveau, date))
        elif date < row["date"]:
            con.execute("UPDATE historique SET date=? WHERE nom=? AND niveau=?", (date, nom, niveau))
    if nouveau is not None and not con.execute(
            "SELECT 1 FROM historique WHERE nom=? AND niveau=?", (nom, nouveau)).fetchone():
        con.execute("INSERT INTO historique VALUES(?,?,?)", (nom, nouveau, limite))
    # Un niveau ne peut pas avoir été atteint après un niveau supérieur.
    plus_tot = None
    for r in con.execute("SELECT rowid, date FROM historique WHERE nom=? ORDER BY niveau DESC",
                         (nom,)).fetchall():
        if plus_tot is not None and r["date"] > plus_tot:
            con.execute("UPDATE historique SET date=? WHERE rowid=?", (plus_tot, r["rowid"]))
        else:
            plus_tot = r["date"]


def integrer(persos, source="serveur", dates=None, rangs=None):
    """Fusionne des données : garde toujours le niveau le plus haut, complète les races
    et date les montées de niveau (dates de l'addon si fournies, sinon date de réception).
    rangs = {nom: n° de rang dans la guilde} (API Blizzard) ; sans, le rang connu est gardé."""
    dates = dates or {}
    nouveaux, annonces = 0, []
    with db() as con:
        for nom, race, classe, niveau in persos:
            row = con.execute("SELECT niveau, race, classe FROM personnages WHERE nom=?", (nom,)).fetchone()
            race_connue = race not in (None, "", "?")
            if row and row["classe"] not in (None, "", "?"):
                classe = row["classe"]  # une classe ne change pas ; garde le féminin de l'addon (l'API est au masculin)
            if row and niveau < row["niveau"]:
                if race_connue and row["race"] in (None, "?"):
                    con.execute("UPDATE personnages SET race=? WHERE nom=?", (race, nom))
                dater(con, nom, dates.get(nom, {}), row["niveau"])
                corriger_exploits(con, nom)
                continue
            if row and not race_connue:
                race = row["race"]
            ancien = row["niveau"] if row else 1
            monte = row is None or niveau > row["niveau"]
            dater(con, nom, dates.get(nom, {}), niveau, niveau if monte else None)
            corriger_exploits(con, nom)
            if monte:
                verifier_exploits(con, nom, classe, ancien, niveau, annonces)
                nouveaux += 1
            con.execute("""INSERT INTO personnages(nom, race, classe, niveau, maj) VALUES(?,?,?,?,?)
                ON CONFLICT(nom) DO UPDATE SET race=excluded.race, classe=excluded.classe,
                niveau=excluded.niveau, maj=excluded.maj""",
                        (nom, race, classe, niveau, maintenant()))
        for nom, rang in (rangs or {}).items():
            con.execute("UPDATE personnages SET rang=? WHERE nom=?", (rang, nom))
        con.execute("INSERT INTO envois VALUES(?,?,?,?)", (source, maintenant(), len(persos), nouveaux))
        annoncer(con, annonces, source)
    return nouveaux


# ---------- API Blizzard ----------
_bnet = {"jeton": None, "expire": 0, "race": {}, "class": {}}


def slug(texte):
    return texte.strip().lower().replace("'", "").replace(" ", "-")


def bnet_actif():
    """Royaume facultatif (v1.13.0) : sur Forever, les guildes n'en ont pas."""
    return bool(BNET_ID and BNET_SECRET and BNET_GUILDE)


def chemin_guilde():
    """Classic : /data/wow/guild/{royaume}/{guilde} ; Forever (royaume vide) : /data/wow/guild/{guilde}."""
    return "/data/wow/guild/" + (f"{slug(BNET_ROYAUME)}/" if BNET_ROYAUME else "") + slug(BNET_GUILDE)


def identite(c):
    """(nom en base, chemin du profil) d'un membre du roster. Forever : « Prénom Nom » comme dans le jeu
    et l'addon ≥ 1.3.2 (« Gawel Zugzug », profil /profile/wow/character/gawel-zugzug) ; le prénom seul y
    est partagé (7 « … Forever » chez nous le 05/11). Classic : nom seul, profil par royaume du membre."""
    nom = c.get("name")
    if c.get("surname"):
        return f"{nom} {c['surname']}", f"/profile/wow/character/{c.get('slug') or slug(nom + '-' + c['surname'])}"
    royaume = c.get("realm", {}).get("slug") or slug(BNET_ROYAUME)
    return nom, f"/profile/wow/character/{royaume}/{(nom or '').lower()}"


def espace_bnet(espace, version=""):
    """Espace de noms complet : profile-forever-eu, dynamic-forever-eu, static-1.60.1_70399-forever-eu
    (version : celle de l'espace statique, ignorée pour profile et dynamic)."""
    if espace == "static" and version:
        return f"static-{version}-{BNET_ESPACE}-{BNET_REGION}"
    return f"{espace}-{BNET_ESPACE}-{BNET_REGION}"


def version_static(roster):
    """Version du jeu lue dans les liens playable_race / playable_class du roster
    (…?namespace=static-1.60.1_70399-forever-eu → 1.60.1_70399) ; "" si absente."""
    motif = re.compile(rf"namespace=static-(.+?)-{re.escape(BNET_ESPACE)}-{re.escape(BNET_REGION)}(?:&|$)")
    for m in roster.get("members", []):
        for cle in ("playable_race", "playable_class"):
            trouve = motif.search(m.get("character", {}).get(cle, {}).get("key", {}).get("href", ""))
            if trouve:
                return trouve.group(1)
    return ""


def bnet_get(chemin, espace, version=""):
    """GET sur l'API (jeton client_credentials gardé jusqu'à son expiration) ; None si échec."""
    if not _bnet["jeton"] or _bnet["expire"] < datetime.datetime.now().timestamp():
        r = requests.post("https://oauth.battle.net/token", data={"grant_type": "client_credentials"},
                          auth=(BNET_ID, BNET_SECRET), timeout=15)
        if r.status_code != 200:
            print("API Blizzard : jeton refusé", r.status_code, flush=True)
            return None
        d = r.json()
        _bnet["jeton"] = d["access_token"]
        _bnet["expire"] = datetime.datetime.now().timestamp() + d.get("expires_in", 3600) - 60
    r = requests.get(f"https://{BNET_REGION}.api.blizzard.com{chemin}",
                     params={"namespace": espace_bnet(espace, version), "locale": "fr_FR"},
                     headers={"Authorization": f"Bearer {_bnet['jeton']}"}, timeout=15)
    if r.status_code != 200:
        print("API Blizzard :", chemin, r.status_code, flush=True)
        return None
    return r.json()


def libelles(type_, version_roster=""):
    """{id: nom français} des races ou classes jouables, lu une fois par démarrage. Espace statique :
    l'option bnet_version_static (ou sans version), puis la version citée par le roster. Forever n'a
    pas d'espace statique sans version (403) ; sur Classic, la version citée par le roster peut ne
    pas exister (404 vu le 03/11 pour 1.15.7_60013) : elle ne sert que de repli."""
    if not _bnet[type_]:
        for version in dict.fromkeys([BNET_VERSION_STATIC, version_roster]):
            d = bnet_get(f"/data/wow/playable-{type_}/index", "static", version) or {}
            _bnet[type_] = {x["id"]: x["name"] for x in d.get("races" if type_ == "race" else "classes", [])}
            if _bnet[type_]:
                break
    return _bnet[type_]


BNET_PARALLELE = 8  # requêtes simultanées (quota Blizzard : 100 par seconde)


def lire_profil(chemin_profil):
    """(profil, {"morts", "stats", "spe"} ou None) d'un membre ; un profil non publié (404) n'a pas de
    statistiques ni de spé : elles ne sont pas demandées."""
    profil = bnet_get(chemin_profil, "profile") or {}
    if not profil:
        return {}, None
    stats = bnet_get(chemin_profil + "/achievements/statistics", "profile")
    spes = bnet_get(chemin_profil + "/specializations", "profile")
    return profil, {"morts": analyser_morts(stats) if stats else None,
                    "stats": analyser_statistiques(stats) if stats else None,
                    "spe": analyser_spe(spes) if spes else None}


def lire_api_blizzard():
    """Roster de la guilde via l'API → (persos au format d'analyser_export(), dates, rangs). Niveau = le
    plus haut du roster et du profil (le roster Forever est en retard). Une montée de
    niveau est datée par la dernière connexion du perso (profil), borne haute plus juste que l'heure
    de collecte, si elle est postérieure à la dernière fois qu'on l'a vu à l'ancien niveau (sinon
    c'est l'heure de connexion d'une session encore en cours). 4e valeur : {nom: {"morts": analyser_morts()
    (v1.14.0), "spe": analyser_spe() (v1.15.0)}} lus pour les profils publiés.
    ([], {}, {}, {}) si inactif ou en échec."""
    if not bnet_actif():
        return [], {}, {}, {}
    try:
        d = bnet_get(chemin_guilde() + "/roster", "profile")
        if not d:
            return [], {}, {}, {}
        version = version_static(d)
        races, classes = libelles("race", version), libelles("class", version)
        persos = {}
        for m in d.get("members", []):
            c = m.get("character", {})
            if not c.get("name"):
                continue
            nom, profil = identite(c)
            niveau = c.get("level") or 0
            if nom in persos and persos[nom][3] >= niveau:
                continue  # homonyme sur un royaume connecté (Classic) : le plus haut niveau l'emporte
            persos[nom] = (nom, races.get(c.get("playable_race", {}).get("id"), "?"),
                           classes.get(c.get("playable_class", {}).get("id"), "?"), niveau,
                           profil, m.get("rank"))
        dates, details = {}, {}
        with db() as con:
            # Profil, statistiques et spé de chaque membre, lus en parallèle (v1.15.1 : à la suite, 3
            # requêtes × 28 membres dépassaient les 10 s du rest_command de Home Assistant).
            with ThreadPoolExecutor(BNET_PARALLELE) as pool:
                lus = dict(zip(persos, pool.map(lire_profil, [p[4] for p in persos.values()])))
            for nom, (_, race, classe, niveau, chemin_profil, rang) in list(persos.items()):
                # Profil de chaque membre (v1.13.0) : le roster Forever est en retard sur le profil
                # (05/11 : Wagyu 15 au roster, 17 au profil).
                profil, detail = lus[nom]
                if detail:
                    details[nom] = detail
                if (profil.get("level") or 0) > niveau:
                    niveau = profil["level"]
                    persos[nom] = (nom, race, classe, niveau, chemin_profil, rang)
                ts = profil.get("last_login_timestamp")
                if not ts or profil.get("level") != niveau:
                    continue
                row = con.execute("SELECT niveau, maj FROM personnages WHERE nom=?", (nom,)).fetchone()
                if row and niveau <= row["niveau"]:
                    continue
                date = depuis_epoch(ts / 1000)
                if row is None or date >= row["maj"]:
                    dates[nom] = {niveau: date}
        rangs = {p[0]: p[5] for p in persos.values() if isinstance(p[5], int)}
        return [p[:4] for p in persos.values()], dates, rangs, details
    except (requests.RequestException, ValueError, KeyError) as e:
        print("API Blizzard : erreur", e, flush=True)
        return [], {}, {}, {}


def collecter():
    """Intègre l'API Blizzard si elle répond, sinon le fichier déposé côté serveur.
    Renvoie (nombre de mises à jour, source lue ou None)."""
    persos, dates, rangs, details = lire_api_blizzard()
    source = "blizzard" if persos else None
    if not persos and EXPORT.exists():
        texte = EXPORT.read_text(encoding="utf-8")
        persos, dates, rangs = analyser_export(texte), analyser_dates(texte), analyser_rangs(texte)
        source = "fichier" if persos else None
    mises_a_jour = integrer(persos, "serveur", dates, rangs) if persos else 0
    enregistrer_morts({n: d["morts"] for n, d in details.items() if d.get("morts") is not None})
    enregistrer_statistiques({n: d["stats"] for n, d in details.items() if d.get("stats")})
    enregistrer_spes({n: d["spe"] for n, d in details.items() if d.get("spe")})
    return mises_a_jour, source


# ---------- Métiers (v1.16.0) ----------
# Libellés français (index /data/wow/profession de Forever) ; le profil les donne en anglais même en fr_FR.
METIERS = {171: "Alchimie", 197: "Couture", 333: "Enchantement", 164: "Forge", 202: "Ingénierie",
           165: "Travail du cuir", 185: "Cuisine", 129: "Secourisme",
           186: "Minage", 182: "Herboristerie", 393: "Dépeçage", 356: "Pêche"}
FABRICATION = [171, 197, 333, 164, 202, 165, 185, 129]  # onglets de /metiers, dans cet ordre
QUALITES = {"POOR": "#9d9d9d", "COMMON": "#ffffff", "UNCOMMON": "#1eff00", "RARE": "#0070dd",
            "EPIC": "#a335ee", "LEGENDARY": "#ff8000"}  # couleurs du jeu ; ordre = rareté croissante
HEURE_METIERS = 5          # lecture quotidienne : première collecte après 5 h
METIERS_EN_FOND = True     # lecture dans un thread (les tests la font en direct)
_verrou_metiers = threading.Lock()


def nom_metier(id_, nom_api=""):
    return METIERS.get(id_) or nom_api or f"Métier {id_}"


def fabrication(id_):
    """Métier dont on affiche les recettes ; la récolte (minage, pêche…) n'a que des recettes techniques."""
    return id_ in FABRICATION or id_ not in METIERS


def analyser_metiers(reponse):
    """/professions → [{metier, nom_api, type, competence, maximum, recettes: [(id, nom anglais)]}]."""
    res = []
    for cle, type_ in (("primaries", "primaire"), ("secondaries", "secondaire")):
        for m in reponse.get(cle, []):
            tiers = m.get("tiers") or []
            res.append({"metier": m["profession"]["id"], "nom_api": m["profession"].get("name", ""), "type": type_,
                        "competence": max((t.get("skill_points") or 0 for t in tiers), default=m.get("skill_points") or 0),
                        "maximum": max((t.get("max_skill_points") or 0 for t in tiers), default=m.get("max_skill_points") or 0),
                        "recettes": [(r["id"], r.get("name", "")) for t in tiers for r in t.get("known_recipes", [])]})
    return res


def reglage(con, cle, valeur=None):
    if valeur is not None:
        con.execute("INSERT INTO reglages VALUES(?,?) ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur", (cle, valeur))
    r = con.execute("SELECT valeur FROM reglages WHERE cle=?", (cle,)).fetchone()
    return r[0] if r else None


def metiers_a_lire():
    """Vrai si les métiers n'ont pas été lus depuis la dernière borne de HEURE_METIERS h."""
    if not bnet_actif():
        return False
    now = datetime.datetime.now()
    borne = now.replace(hour=HEURE_METIERS, minute=0, second=0, microsecond=0)
    if now < borne:
        borne -= datetime.timedelta(days=1)
    with db() as con:
        lu = reglage(con, "metiers_lus")
        sans_icones = not con.execute("SELECT 1 FROM icones_officielles LIMIT 1").fetchone()  # 1ʳᵉ fois (v1.17.0)
    return lu is None or lu < borne.isoformat(timespec="seconds") or sans_icones


def lancer_metiers():
    """Lance la lecture des métiers (en tâche de fond : ~40 profils et, la 1ʳᵉ fois, ~650 fiches de
    recettes ne tiennent pas dans les 10 s du rest_command). False si l'API est inactive ou si une
    lecture est déjà en cours."""
    if not bnet_actif() or _verrou_metiers.locked():
        return False
    if METIERS_EN_FOND:
        threading.Thread(target=rafraichir_metiers, daemon=True).start()
    else:
        rafraichir_metiers()
    return True


def rafraichir_metiers():
    if not _verrou_metiers.acquire(blocking=False):
        return
    try:
        roster = bnet_get(chemin_guilde() + "/roster", "profile")
        if not roster:
            return
        membres = dict(identite(m["character"]) for m in roster.get("members", []) if m.get("character", {}).get("name"))
        with ThreadPoolExecutor(BNET_PARALLELE) as pool:
            lus = dict(zip(membres, pool.map(lambda ch: bnet_get(ch + "/professions", "profile"), membres.values())))
        enregistrer_metiers(list(membres), {n: analyser_metiers(r) for n, r in lus.items() if r is not None})
        completer_icones_officielles(version_static(roster))
        completer_recettes(version_static(roster))
        print(f"Métiers lus : {sum(r is not None for r in lus.values())} profils sur {len(lus)}", flush=True)
    except (requests.RequestException, ValueError, KeyError, sqlite3.Error) as e:
        print("Métiers : erreur", e, flush=True)
    finally:
        _verrou_metiers.release()


def enregistrer_metiers(roster, metiers):
    """Photo du jour : un perso absent du roster est retiré ; un profil non publié (absent de
    metiers) garde ses dernières données ; les autres sont remplacés."""
    with db() as con:
        for table in ("metiers", "recettes_connues"):
            con.execute(f"DELETE FROM {table} WHERE nom NOT IN ({','.join('?' * len(roster))})", roster)
        for nom, liste in metiers.items():
            con.execute("DELETE FROM metiers WHERE nom=?", (nom,))
            con.execute("DELETE FROM recettes_connues WHERE nom=?", (nom,))
            for m in liste:
                con.execute("INSERT INTO metiers VALUES(?,?,?,?,?,?,?)", (nom, m["metier"], m["nom_api"], m["type"],
                            m["competence"], m["maximum"], maintenant()))
                con.executemany("INSERT OR IGNORE INTO recettes_connues VALUES(?,?,?,?)",
                                [(nom, i, m["metier"], n) for i, n in m["recettes"]])
        reglage(con, "metiers_lus", maintenant())


def dossier_icones():
    return Path(DB).with_name("icones")


def lire_recette(id_, versions, connue=None):
    """Fiche statique d'une recette en français : nom, objet fabriqué (qualité), composants, icône.
    connue = ligne déjà en cache : sa qualité (même objet) et son icône sont reprises sans relecture."""
    for v in versions:
        r = bnet_get(f"/data/wow/recipe/{id_}", "static", v)
        if r:
            break
    else:
        return None
    connue = connue or {}
    objet = r.get("crafted_item") or {}
    if objet.get("id") and objet["id"] == connue.get("objet") and connue.get("qualite"):
        qualite = connue["qualite"]
    else:
        item = bnet_get(f"/data/wow/item/{objet['id']}", "static", v) if objet.get("id") else None
        qualite = ((item or {}).get("quality") or {}).get("type")
    if connue.get("icone"):
        icone, icone_url = connue["icone"], connue["icone_url"]
    else:
        icone, icone_url = icone_media(bnet_get(f"/data/wow/media/recipe/{id_}", "static", v))
    composants = [(c["reagent"].get("name", ""), c.get("quantity", 1)) for c in r.get("reagents", []) if c.get("reagent")]
    quantite = (r.get("crafted_quantity") or {}).get("value") or (r.get("crafted_quantity") or {}).get("minimum") or 1
    return (id_, r.get("name"), objet.get("id"), objet.get("name"), int(quantite), qualite, icone, icone_url,
            json.dumps(composants, ensure_ascii=False))


def completer_recettes(version_roster=""):
    """Relit à chaque lecture des métiers les fiches de toutes les recettes de fabrication connues (v1.19.3 :
    Blizzard change des composants sans changer de version statique, ex. Flacon des Titans 30/10 → 20/6 ;
    une fiche illisible garde sa version en cache), puis télécharge les icônes manquantes dans
    <dossier de la base>/icones/."""
    with db() as con:  # recettes des métiers de fabrication seulement (pas les fontes du minage…)
        ids = sorted({r[0] for r in con.execute("SELECT recette, metier FROM recettes_connues") if fabrication(r[1])})
        cache = {r["id"]: dict(r) for r in con.execute("SELECT * FROM recettes")}
    versions = list(dict.fromkeys([BNET_VERSION_STATIC, version_roster]))
    with ThreadPoolExecutor(BNET_PARALLELE) as pool:
        fiches = [f for f in pool.map(lambda i: lire_recette(i, versions, cache.get(i)), ids) if f]
    changees = [f[1] for f in fiches if f[0] in cache and json.loads(f[8]) != json.loads(cache[f[0]]["composants"] or "[]")]
    if changees:
        print(f"Recettes : composants modifiés ({len(changees)}) : {', '.join(changees[:10])}", flush=True)
    with db() as con:
        con.executemany("INSERT OR REPLACE INTO recettes VALUES(?,?,?,?,?,?,?,?,?)", fiches)
        icones = {r[0]: r[1] for r in con.execute("SELECT DISTINCT icone, icone_url FROM recettes WHERE icone IS NOT NULL")}
    telecharger_icones(icones)


def bnet_static(chemin, versions):
    """GET dans l'espace statique : première version qui répond."""
    for v in versions:
        r = bnet_get(chemin, "static", v)
        if r:
            return r
    return None


def icone_media(media):
    """(file_data_id, URL) de l'icône d'une réponse /data/wow/media/… ; (None, None) sans icône."""
    a = next((a for a in (media or {}).get("assets", []) if a.get("key") == "icon"), {})
    return a.get("file_data_id"), a.get("value")


def completer_icones_officielles(version_roster=""):
    """Icônes officielles des classes et des spés (v1.17.0), lues une fois : la classe d'une spé vient de
    sa fiche (les noms se répètent : Protection, Restauration, Sacré), notée « spe-id:<id> » une fois lue."""
    global _icones_off
    versions = list(dict.fromkeys([BNET_VERSION_STATIC, version_roster]))
    with db() as con:
        connues = {r[0] for r in con.execute("SELECT cle FROM icones_officielles")}
    classes = libelles("class", version_roster)
    a_lire = [(f"classe:{cle_classe(nom)}", f"/data/wow/media/playable-class/{id_}", None)
              for id_, nom in classes.items() if f"classe:{cle_classe(nom)}" not in connues]
    if a_lire or not any(c.startswith("spe-id:") for c in connues):  # index lu tant qu'il manque quelque chose
        index = bnet_static("/data/wow/playable-specialization/index", versions) or {}
    else:
        index = {}
    spes = [s for s in index.get("character_specializations", []) if f"spe-id:{s['id']}" not in connues]

    def lire(s):
        d = bnet_static(f"/data/wow/playable-specialization/{s['id']}", versions) or {}
        classe = classes.get((d.get("playable_class") or {}).get("id"))
        if not classe:
            return None
        return (f"spe:{cle_classe(classe)}:{normaliser(d.get('name') or s['name'])}",
                f"/data/wow/media/playable-specialization/{s['id']}", s["id"])
    with ThreadPoolExecutor(BNET_PARALLELE) as pool:
        a_lire += [x for x in pool.map(lire, spes) if x]
        medias = list(pool.map(lambda x: icone_media(bnet_static(x[1], versions)), a_lire))
    with db() as con:
        for (cle, _, id_spe), (icone, _) in zip(a_lire, medias):
            if icone:
                con.execute("INSERT OR REPLACE INTO icones_officielles VALUES(?,?)", (cle, icone))
                if id_spe:
                    con.execute("INSERT OR REPLACE INTO icones_officielles VALUES(?,?)", (f"spe-id:{id_spe}", icone))
    telecharger_icones({i: u for i, u in medias if i and u})
    _icones_off = None  # rechargées au prochain affichage


def telecharger_icones(icones):
    """{file_data_id: URL} → <dossier de la base>/icones/<id>.jpg pour celles qui manquent."""
    dossier = dossier_icones()
    dossier.mkdir(exist_ok=True)
    manquantes = [(i, u) for i, u in icones.items() if u and not (dossier / f"{i}.jpg").exists()]

    def telecharger(icone):
        i, url = icone
        try:
            r = requests.get(url, timeout=15)
            if r.status_code == 200 and r.content:
                (dossier / f"{i}.jpg").write_bytes(r.content)
        except requests.RequestException as e:
            print("Icône", i, e, flush=True)
    with ThreadPoolExecutor(BNET_PARALLELE) as pool:
        list(pool.map(telecharger, manquantes))


def lien_wowhead(r):
    """Fiche Wowhead (Forever, en français) de l'objet fabriqué ; sans objet (enchantements) : recherche par nom."""
    if r.get("objet"):
        return f"https://www.wowhead.com/forever/fr/item={r['objet']}"
    return "https://www.wowhead.com/forever/fr/search?q=" + quote(r.get("nom") or "")


def icones_presentes():
    """Icônes déjà téléchargées (une icône manquante n'est pas affichée : pas d'image cassée)."""
    try:
        return {int(f.stem) for f in dossier_icones().glob("*.jpg") if f.stem.isdigit()}
    except OSError:
        return set()


def recette_affichee(r, icones=frozenset()):
    """Ligne de recettes LEFT JOIN recettes_connues → dict pour les gabarits (repli sur le nom anglais)."""
    qualite = r["qualite"] or "COMMON"
    d = {"id": r["recette"], "nom": r["nom"] or r["nom_api"], "objet": r["objet"], "nom_objet": r["nom_objet"],
         "quantite": r["quantite"] or 1, "qualite": qualite, "couleur": QUALITES.get(qualite, "#ffffff"),
         "rarete": list(QUALITES).index(qualite) if qualite in QUALITES else 1,
         "icone": r["icone"] if r["icone"] in icones else None,
         "composants": json.loads(r["composants"]) if r["composants"] else []}
    d["titre"] = d["nom_objet"] or d["nom"]
    d["wowhead"] = lien_wowhead(d)
    return d


SQL_RECETTES = """SELECT k.nom AS perso, k.recette, k.metier, k.nom_api, r.* FROM recettes_connues k
                  LEFT JOIN recettes r ON r.id = k.recette"""


def tri_recettes(recettes):
    return sorted(recettes, key=lambda r: (-r["rarete"], normaliser(r["titre"])))


def metiers_guilde(con):
    """Onglets de /metiers : métiers de fabrication avec leurs recettes et, pour chacune, les artisans
    (du plus compétent au moins compétent). Les persos exclus (banques, mules) restent : ils fabriquent."""
    persos = {r["nom"]: r for r in con.execute("SELECT nom, classe FROM personnages")}
    exclus = inactifs(con)
    competences = {(r["nom"], r["metier"]): r for r in con.execute("SELECT * FROM metiers")}
    joueurs_ = proprietaires(con, list({n for n, _ in competences}))
    icones, onglets = icones_presentes(), {}
    for r in con.execute(SQL_RECETTES):
        if not fabrication(r["metier"]):
            continue
        m = competences.get((r["perso"], r["metier"]))
        o = onglets.setdefault(r["metier"], {"id": r["metier"], "nom": nom_metier(r["metier"], m["nom_api"] if m else ""),
                                              "recettes": {}, "artisans": set()})
        rec = o["recettes"].setdefault(r["recette"], {**recette_affichee(r, icones), "artisans": []})
        info = persos.get(r["perso"])
        rec["artisans"].append({"nom": r["perso"], "classe": info["classe"] if info else "",
                                "competence": m["competence"] if m else None, "maximum": m["maximum"] if m else None,
                                "joueur": joueurs_.get(r["perso"]), "exclu": exclus.get(r["perso"])})
        o["artisans"].add(r["perso"])
    res = []
    for id_ in sorted(onglets, key=lambda i: (FABRICATION.index(i) if i in FABRICATION else len(FABRICATION), i)):
        o = onglets[id_]
        for rec in o["recettes"].values():
            rec["artisans"].sort(key=lambda a: (-(a["competence"] or 0), a["nom"]))
        res.append({"id": id_, "nom": o["nom"], "artisans": len(o["artisans"]), "recettes": tri_recettes(o["recettes"].values())})
    return res


def metiers_perso(con, nom):
    """Métiers d'un perso pour sa fiche : {"primaires": [...], "secondaires": [...]} ; recettes pour les
    métiers de fabrication seulement."""
    recettes, icones = {}, icones_presentes()
    for r in con.execute(SQL_RECETTES + " WHERE k.nom=?", (nom,)):
        recettes.setdefault(r["metier"], []).append(recette_affichee(r, icones))
    res = {"primaires": [], "secondaires": []}
    for m in con.execute("SELECT * FROM metiers WHERE nom=? ORDER BY competence DESC", (nom,)):
        res["primaires" if m["type"] == "primaire" else "secondaires"].append({
            "id": m["metier"], "nom": nom_metier(m["metier"], m["nom_api"]), "competence": m["competence"],
            "maximum": m["maximum"], "fabrication": fabrication(m["metier"]),
            "recettes": tri_recettes(recettes.get(m["metier"], [])) if fabrication(m["metier"]) else []})
    return res


# ---------- Spécialisations (v1.15.0) ----------
def analyser_spe(reponse):
    """/specializations (Forever, comme Classic : arbres de talents du groupe actif avec leurs talents
    et rangs) → (spé principale = arbre le plus fourni, répartition « Discipline 6 · Magie de l'ombre 6 »),
    None sans talent."""
    groupe = next((g for g in reponse.get("specialization_groups", []) if g.get("is_active")), None)
    arbres = [(a["specialization"]["name"], sum(t.get("talent_rank", 0) for t in a.get("talents", [])))
              for a in (groupe or {}).get("specializations", []) if a.get("specialization", {}).get("name")]
    arbres = [a for a in arbres if a[1] > 0]
    if not arbres:
        return None
    principale = max(arbres, key=lambda a: a[1])[0]  # égalité : le premier arbre listé
    return principale, " · ".join(f"{n} {pts}" for n, pts in arbres)


def enregistrer_spes(spes):
    """{nom: (spé, répartition)} → personnages (la dernière lecture l'emporte)."""
    if not spes:
        return
    with db() as con:
        for nom, (spe, talents) in spes.items():
            con.execute("UPDATE personnages SET specialisation=?, talents=? WHERE nom=?", (spe, talents, nom))


# ---------- Morts (v1.14.0) ----------
STAT_MORTS = 122       # catégorie « Morts » des statistiques de succès
STAT_RESURRECTION = 127  # sous-catégorie « Résurrection » : ce ne sont pas des morts
STAT_TOTAL_MORTS = 60  # « Nombre total de morts »
AUTRES_MORTS = "Autres morts (créatures en extérieur…)"  # total moins les catégories de Blizzard
ORDRE_MORTS = ["Donjons et raids", "En extérieur"]  # colonnes du classement ; autres catégories ensuite (A→Z)
CAT_BG = "Champs de bataille"  # sous-catégorie 124 : affichée, mais hors du classement des morts (v1.18.0)
STATS_INCLUSES = {593}  # « Morts causées par Vanndar Foudrepique » ⊂ morts dans la vallée d'Alterac : pas dans les sommes


def analyser_morts(stats):
    """Statistiques de morts d'un profil (/achievements/statistics) → [(id, catégorie, libellé, nombre)].
    Catégorie « Total » pour le total, sinon le nom de la sous-catégorie (« Donjons et raids »,
    « En extérieur »…). Un perso jamais mort n'a pas de catégorie « Morts » : total à 0."""
    cat = next((c for c in stats.get("categories", []) if c.get("id") == STAT_MORTS), None)
    if cat is None:
        return [(STAT_TOTAL_MORTS, "Total", "Nombre total de morts", 0)]
    res = [(s["id"], "Total", s["name"], int(s.get("quantity") or 0)) for s in cat.get("statistics", [])]
    for sous in cat.get("sub_categories", []):
        if sous.get("id") != STAT_RESURRECTION:
            res += [(s["id"], sous["name"], s["name"], int(s.get("quantity") or 0)) for s in sous.get("statistics", [])]
    return res


def enregistrer_morts(morts):
    """{nom: analyser_morts()} → table morts. Un compteur ne baisse jamais (profil publié en retard)."""
    if not morts:
        return
    with db() as con:
        for nom, lignes in morts.items():
            for stat, categorie, libelle, quantite in lignes:
                con.execute("""INSERT INTO morts(nom, stat, categorie, libelle, quantite, maj) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(nom, stat) DO UPDATE SET categorie=excluded.categorie, libelle=excluded.libelle,
                    quantite=MAX(quantite, excluded.quantite), maj=excluded.maj""",
                            (nom, stat, categorie, libelle, quantite, maintenant()))


def valeur_categorie(stats):
    """Morts d'une catégorie : sa statistique « Nombre total… » si elle en a une (les autres en sont
    le détail : « Morts dans des donjons à 5 » ⊂ « Nombre total de morts en donjons et raids »),
    sinon la somme (« En extérieur » : noyade + chute…)."""
    total = [s["quantite"] for s in stats if s["libelle"].startswith("Nombre total")]
    return total[0] if total else sum(s["quantite"] for s in stats if s["stat"] not in STATS_INCLUSES)


def classement_morts(con):
    """(catégories en colonnes, lignes triées par morts hors champs de bataille) ; persos exclus ignorés.
    Dernière colonne « Autres » = total − catégories (Blizzard ne classe que donjons/raids, champs de
    bataille et chute, noyade…). Ligne : nom, classe, total (tout compris), bg (champs de bataille),
    hors_bg (= total − bg, sert au classement), par_categorie {catégorie: nombre}, detail [(libellé, nombre)]."""
    lignes, ordre = {}, {}
    for r in con.execute("""SELECT m.*, p.classe FROM morts m JOIN personnages p ON p.nom = m.nom
                            WHERE m.nom NOT IN (SELECT nom FROM inactifs) ORDER BY m.stat"""):
        l = lignes.setdefault(r["nom"], {"nom": r["nom"], "classe": r["classe"], "total": 0, "stats": {}})
        if r["categorie"] == "Total":
            l["total"] = max(l["total"], r["quantite"]) if r["stat"] == STAT_TOTAL_MORTS else l["total"]
        else:
            l["stats"].setdefault(r["categorie"], []).append(dict(r))
            ordre[r["categorie"]] = True
    categories = sorted(ordre, key=lambda c: (ORDRE_MORTS.index(c) if c in ORDRE_MORTS else len(ORDRE_MORTS), c))
    res = []
    for l in lignes.values():
        par_categorie = {c: valeur_categorie(s) for c, s in l["stats"].items()}
        autres = max(0, l["total"] - sum(par_categorie.values()))  # surtout les créatures en extérieur
        detail = [(s["libelle"], s["quantite"]) for c in categories for s in l["stats"].get(c, [])]
        if autres and detail:
            detail.append((AUTRES_MORTS, autres))
        bg = min(par_categorie.get(CAT_BG, 0), l["total"])
        res.append({"nom": l["nom"], "classe": l["classe"], "total": l["total"], "bg": bg, "hors_bg": l["total"] - bg,
                    "par_categorie": {**par_categorie, "Autres": autres}, "detail": detail})
    res.sort(key=lambda l: (-l["hors_bg"], l["nom"]))
    return (categories + ["Autres"] if res else []), res


# ---------- Statistiques du profil, donjons et raids (v1.25.0) ----------
# Toutes les statistiques de /achievements/statistics sauf les morts (table morts) : catégorie = chemin
# « Donjons et raids/Boss ». Vu le 21/12 sur 57 profils : pas de statistique d'or dans l'API.
STAT_DONJONS = {932: "donjons", 933: "raids10", 934: "raids20", 64184: "raids40"}  # « Nombre d'entrées… », « … tentés »
CAT_BOSS = "Donjons et raids/Boss"  # sous-catégorie 14821 : « Morts de <boss> (<instance>) » = boss tués par le perso
BOSS_STAT = re.compile(r"^Morts (?:de la |de l[’']|du |des |d[’']|de )(.+?) \((.+)\)$")


def analyser_statistiques(stats):
    """Statistiques d'un profil hors catégorie « Morts » → [(id, chemin de catégorie, libellé, nombre)]."""
    res = []

    def parcourir(cat, chemin):
        chemin = f"{chemin}/{cat.get('name', '')}" if chemin else cat.get("name", "")
        res.extend((s["id"], chemin, s["name"], int(s.get("quantity") or 0)) for s in cat.get("statistics", []))
        for sous in cat.get("sub_categories", []):
            parcourir(sous, chemin)
    for cat in stats.get("categories", []):
        if cat.get("id") != STAT_MORTS:
            parcourir(cat, "")
    return res


def enregistrer_statistiques(stats):
    """{nom: analyser_statistiques()} → table statistiques ; comme les morts, un compteur ne baisse jamais."""
    if not stats:
        return
    with db() as con:
        for nom, lignes in stats.items():
            for stat, categorie, libelle, quantite in lignes:
                con.execute("""INSERT INTO statistiques(nom, stat, categorie, libelle, quantite, maj) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(nom, stat) DO UPDATE SET categorie=excluded.categorie, libelle=excluded.libelle,
                    quantite=MAX(quantite, excluded.quantite), maj=excluded.maj""",
                            (nom, stat, categorie, libelle, quantite, maintenant()))


def majuscule(texte):
    return texte[:1].upper() + texte[1:]


def boss_de_stat(libelle):
    """« Morts de l’archimage Arugal (donjon d’Ombrecroc) » → ("Archimage Arugal", "Donjon d’Ombrecroc")."""
    m = BOSS_STAT.match(libelle)
    return (majuscule(m[1]), majuscule(m[2])) if m else (libelle, "")


def classement_donjons(con):
    """(lignes, boss) hors exclus. Ligne : nom, classe, donjons / raids10 / raids20 / raids40 (entrées),
    instances (= leur somme, sert au classement), boss (boss finaux tués), detail [(instance, boss, n)].
    Boss : [{stat, boss, instance, total, persos, record (nom, n)}], du plus partagé au moins partagé."""
    lignes, boss = {}, {}
    for r in con.execute("""SELECT s.*, p.classe FROM statistiques s JOIN personnages p ON p.nom = s.nom
                            WHERE s.nom NOT IN (SELECT nom FROM inactifs)
                            AND (s.stat IN (932, 933, 934, 64184) OR s.categorie = ?) ORDER BY s.stat""", (CAT_BOSS,)):
        l = lignes.setdefault(r["nom"], {"nom": r["nom"], "classe": r["classe"], "donjons": 0, "raids10": 0,
                                         "raids20": 0, "raids40": 0, "boss": 0, "detail": []})
        if r["stat"] in STAT_DONJONS and r["categorie"] != CAT_BOSS:
            l[STAT_DONJONS[r["stat"]]] = r["quantite"]
        elif r["quantite"] > 0:
            nom_boss, instance = boss_de_stat(r["libelle"])
            l["boss"] += r["quantite"]
            l["detail"].append((instance, nom_boss, r["quantite"]))
            b = boss.setdefault(r["stat"], {"stat": r["stat"], "boss": nom_boss, "instance": instance,
                                            "total": 0, "persos": 0, "record": None})
            b["total"] += r["quantite"]
            b["persos"] += 1
            if b["record"] is None or r["quantite"] > b["record"][1]:
                b["record"] = (r["nom"], r["quantite"])
    res = []
    for l in lignes.values():
        l["instances"] = l["donjons"] + l["raids10"] + l["raids20"] + l["raids40"]
        l["detail"].sort(key=lambda d: (-d[2], d[0]))
        if l["instances"] or l["boss"]:
            res.append(l)
    res.sort(key=lambda l: (-l["instances"], -l["boss"], l["nom"]))
    return res, sorted(boss.values(), key=lambda b: (-b["persos"], -b["total"], b["instance"]))


# Records de la guilde (v1.26.0) : statistiques de la table statistiques, par groupe. Seuls les compteurs : pas les
# stats dont la valeur est un id (« Continent où… », « Type de créature le plus tué », « Bandage le plus utilisé »…).
RECORDS = [
    ("Aventure", [(98, "Quêtes achevées"), (107, "Créatures tuées"), (1487, "Coups fatals"), (108, "Bestioles tuées"),
                  (94, "Quêtes abandonnées")]),
    ("Joueur contre joueur", [(588, "Victoires honorables"), (840, "Champs de bataille gagnés"), (839, "Champs de bataille joués"),
                              (319, "Duels gagnés"), (320, "Duels perdus")]),
    ("Butin et collection", [(342, "Objets épiques obtenus"), (339, "Montures"), (377, "Réputations exaltées"),
                             (931, "Factions rencontrées"), (181, "Objets désenchantés"), (1456, "Prises de pêche")]),
    ("Consommables", [(345, "Potions de soins"), (922, "Potions de mana"), (923, "Élixirs"), (811, "Flacons"),
                      (344, "Bandages"), (347, "Denrées mangées"), (346, "Boissons bues"), (812, "Pierres de soins")]),
    ("Voyages", [(349, "Trajets aériens"), (353, "Pierre de foyer"), (350, "Portails de mage"), (2277, "Invocations acceptées")]),
    ("Pour rire", [(64222, "Campements"), (1042, "Câlins"), (1066, "MDR"), (1045, "Acclamations"), (1065, "Signes de la main")]),
]
PODIUM = 3


def records_guilde(con):
    """[{groupe, records: [{stat, libelle, total, podium: [{nom, classe, n}]}]}] hors exclus ; un record sans
    valeur positive est omis, un groupe vide aussi. Égalité : ordre alphabétique."""
    par_stat = {}
    for r in con.execute("""SELECT s.stat, s.nom, s.quantite, p.classe FROM statistiques s JOIN personnages p ON p.nom = s.nom
                            WHERE s.quantite > 0 AND s.nom NOT IN (SELECT nom FROM inactifs)
                            ORDER BY s.quantite DESC, s.nom"""):
        par_stat.setdefault(r["stat"], []).append({"nom": r["nom"], "classe": r["classe"], "n": r["quantite"]})
    res = []
    for groupe, stats in RECORDS:
        records = [{"stat": stat, "libelle": libelle, "total": sum(l["n"] for l in par_stat[stat]),
                    "podium": par_stat[stat][:PODIUM]} for stat, libelle in stats if stat in par_stat]
        if records:
            res.append({"groupe": groupe, "records": records})
    return res


def classement_record(con, stat):
    """Classement complet d'une statistique de RECORDS (v1.27.0) : {stat, groupe, libelle, total, lignes: [{place, nom,
    classe, n}]} hors exclus, valeurs > 0, place partagée en cas d'égalité (1, 1, 3) ; None si la stat n'est pas un record."""
    groupe, libelle = next(((g, l) for g, stats in RECORDS for sid, l in stats if sid == stat), (None, None))
    if groupe is None:
        return None
    lignes = []
    for r in con.execute("""SELECT s.nom, s.quantite, p.classe FROM statistiques s JOIN personnages p ON p.nom = s.nom
                            WHERE s.stat = ? AND s.quantite > 0 AND s.nom NOT IN (SELECT nom FROM inactifs)
                            ORDER BY s.quantite DESC, s.nom""", (stat,)):
        place = lignes[-1]["place"] if lignes and lignes[-1]["n"] == r["quantite"] else len(lignes) + 1
        lignes.append({"place": place, "nom": r["nom"], "classe": r["classe"], "n": r["quantite"]})
    return {"stat": stat, "groupe": groupe, "libelle": libelle, "lignes": lignes, "total": sum(l["n"] for l in lignes)}


def records_de(con, nom):
    """Records détenus par un perso : [(stat, libellé, valeur)] où il est 1ᵉʳ (seul ou à égalité)."""
    return [(r["stat"], r["libelle"], r["podium"][0]["n"]) for g in records_guilde(con) for r in g["records"]
            if any(p["nom"] == nom and p["n"] == r["podium"][0]["n"] for p in r["podium"])]


# ---------- Récapitulatif ----------
def gains(con, heures):
    limite = (datetime.datetime.now() - datetime.timedelta(hours=heures)).isoformat(timespec="seconds")
    res = {}
    for p in con.execute("SELECT nom, niveau FROM personnages WHERE nom NOT IN (SELECT nom FROM inactifs)").fetchall():
        avant = con.execute("""SELECT niveau FROM historique WHERE nom=? AND date<=?
                               ORDER BY date DESC LIMIT 1""", (p["nom"], limite)).fetchone()
        if avant is None:
            avant = con.execute("SELECT MIN(niveau) AS niveau FROM historique WHERE nom=?",
                                (p["nom"],)).fetchone()
        base = avant["niveau"] if avant and avant["niveau"] is not None else p["niveau"]
        res[p["nom"]] = p["niveau"] - base
    return res


DEBUT_COURBE = datetime.date(2026, 11, 4)   # veille du lancement de WoW Forever
FIN_COURBE_MIN = datetime.date(2027, 1, 1)  # l'axe s'allonge tout seul au-delà


def aujourdhui():
    return datetime.date.today()


def quantile(valeurs, q):
    """Quantile par interpolation linéaire (valeurs triées)."""
    if not valeurs:
        return None
    pos = (len(valeurs) - 1) * q
    bas = int(pos)
    haut = min(bas + 1, len(valeurs) - 1)
    return round(valeurs[bas] + (valeurs[haut] - valeurs[bas]) * (pos - bas), 2)


def courbe(con, mes_noms=()):
    """Séries quotidiennes de la courbe de progression, du 4 novembre à aujourd'hui (fin de journée) :
    nombre de persos, moyenne, quartiles, min, max, et la courbe de chaque perso de mes_noms.
    Les personnages exclus (mules, banques) ne comptent pas."""
    exclus = inactifs(con)
    hist = {}
    for r in con.execute("SELECT nom, niveau, date FROM historique ORDER BY date"):
        if r["nom"] not in exclus:
            h = hist.setdefault(r["nom"], ([], []))
            h[0].append(r["date"])
            h[1].append(max(r["niveau"], h[1][-1] if h[1] else 0))  # niveau atteint, jamais en baisse
    jour = aujourdhui()
    fin = max(FIN_COURBE_MIN, jour)
    jours, d = [], DEBUT_COURBE
    while d <= min(jour, fin):
        jours.append(d)
        d += datetime.timedelta(days=1)
    series = {k: [] for k in ("n", "moyenne", "min", "q1", "mediane", "q3", "max")}
    persos = {n: [] for n in mes_noms if n in hist}
    for j in jours:
        borne = (j + datetime.timedelta(days=1)).isoformat() + "T00:00:00"
        niveaux = {}
        for nom, (dates, nivs) in hist.items():
            i = bisect.bisect_left(dates, borne)
            if i:
                niveaux[nom] = nivs[i - 1]
        v = sorted(niveaux.values())
        series["n"].append(len(v))
        series["moyenne"].append(round(sum(v) / len(v), 2) if v else None)
        series["min"].append(v[0] if v else None)
        series["max"].append(v[-1] if v else None)
        for k, q in (("q1", .25), ("mediane", .5), ("q3", .75)):
            series[k].append(quantile(v, q))
        for nom in persos:
            persos[nom].append(niveaux.get(nom))
    classes = {r["nom"]: r["classe"] for r in con.execute("SELECT nom, classe FROM personnages")}
    return {"debut": DEBUT_COURBE.isoformat(), "fin": fin.isoformat(), "jours": [j.isoformat() for j in jours],
            **series, "persos": [{"nom": n, "classe": classes.get(n, ""), "couleur": couleur(classes.get(n)),
                                  "niveaux": niv} for n, niv in persos.items()]}


# Classement (v1.17.0) : niveau, puis ordre d'arrivée à ce niveau (date réelle de l'historique), puis nom.
ORDRE_CLASSEMENT = """niveau DESC, COALESCE((SELECT MIN(h.date) FROM historique h WHERE h.nom = personnages.nom
                      AND h.niveau >= personnages.niveau), '9999'), nom"""


def duree(debut, fin):
    """Durée lisible entre deux dates ISO : « 45 min », « 6 h », « 1 j 12 h »."""
    minutes = int((datetime.datetime.fromisoformat(fin) - datetime.datetime.fromisoformat(debut)).total_seconds() // 60)
    jours, heures = minutes // 1440, minutes % 1440 // 60
    if jours:
        return f"{jours} j {heures} h" if heures else f"{jours} j"
    return f"{heures} h" if heures else f"{minutes} min" if minutes else "< 1 min"


def fiche(con, nom):
    """Récapitulatif du leveling d'un personnage (None s'il est inconnu ou exclu)."""
    perso = con.execute("""SELECT * FROM personnages WHERE nom=?
                           AND nom NOT IN (SELECT nom FROM inactifs)""", (nom,)).fetchone()
    if perso is None:
        return None
    debut = con.execute("SELECT MIN(date) FROM historique WHERE nom=?", (nom,)).fetchone()[0]
    rangs = {r["palier"]: r["rang"] for r in con.execute("SELECT palier, rang FROM exploits WHERE nom=?", (nom,))}
    paliers, avant = [], debut
    for palier in PALIERS:
        date = date_atteinte(con, nom, palier) if perso["niveau"] >= palier else None
        paliers.append({"palier": palier, "date": date, "rang": rangs.get(palier),
                        "duree": duree(avant, date) if date and avant else None})
        avant = date
    classement = [r[0] for r in con.execute(f"""SELECT nom FROM personnages WHERE nom NOT IN
                  (SELECT nom FROM inactifs) ORDER BY {ORDRE_CLASSEMENT}""")]
    extremes = con.execute("""SELECT MIN(niveau) n0, MIN(date) d0, MAX(niveau) n1, MAX(date) d1
                              FROM historique WHERE nom=?""", (nom,)).fetchone()
    jours = ((datetime.datetime.fromisoformat(extremes["d1"]) - datetime.datetime.fromisoformat(extremes["d0"]))
             .total_seconds() / 86400) if extremes["d0"] else 0
    rythme = round((extremes["n1"] - extremes["n0"]) / jours, 1) if jours >= 1 else None  # moins de 24 h : extrapolation trompeuse
    historique, avant = [], None
    for h in con.execute("SELECT niveau, date FROM historique WHERE nom=? ORDER BY niveau", (nom,)):
        historique.insert(0, {"niveau": h["niveau"], "date": h["date"], "duree": duree(avant, h["date"]) if avant else None})
        avant = h["date"]
    categories, cl_morts = classement_morts(con)
    place_morts = next((i for i, l in enumerate(cl_morts, 1) if l["nom"] == nom), None)
    morts = cl_morts[place_morts - 1] if place_morts else None
    cl_donjons = classement_donjons(con)[0]
    place_donjons = next((i for i, l in enumerate(cl_donjons, 1) if l["nom"] == nom), None)
    return {"morts": morts, "place_morts": place_morts, "nb_morts": len(cl_morts),
            "donjons": cl_donjons[place_donjons - 1] if place_donjons else None,
            "place_donjons": place_donjons, "nb_donjons": len(cl_donjons), "records": records_de(con, nom),
            "perso": dict(perso), "paliers": paliers, "historique": historique, "courbe": courbe(con, [nom]), "place": classement.index(nom) + 1,
            "membres": len(classement), "rythme": rythme, "gain24": gains(con, 24).get(nom, 0),
            "joueur": proprietaires(con, [nom]).get(nom),
            "nom_rang": None if perso["rang"] is None else noms_rangs(con).get(perso["rang"]) or f"Rang {perso['rang']}"}


def recap():
    """Récap Discord (9 h / 21 h) : depuis la v1.18.0, plus de top 15 (figé : tous au 60), seulement les
    membres qui ont pris des niveaux sur 12 h ; aucun message si personne n'a progressé."""
    with db() as con:
        persos = con.execute(f"""SELECT * FROM personnages WHERE nom NOT IN (SELECT nom FROM inactifs)
                                 ORDER BY {ORDRE_CLASSEMENT}""").fetchall()
        g = gains(con, 12)
    progres = sorted((p for p in persos if g.get(p["nom"], 0) > 0), key=lambda p: -g[p["nom"]])  # tri stable
    if not progres:
        print("Récap : aucune progression sur 12 h, pas de message", flush=True)
        return False
    moyenne = sum(p["niveau"] for p in persos) / len(persos)
    au_max = sum(1 for p in persos if p["niveau"] >= 60)
    lignes = [f"📜 **Progression de {NOM_GUILDE}** — {len(persos)} membres, niveau moyen {moyenne:.1f}, {au_max} au niveau 60",
              "Ces 12 dernières heures :"]
    for p in progres:
        lignes.append(f"`+{g[p['nom']]:<2}` **{p['nom']}** — {p['classe']} {p['niveau'] - g[p['nom']]} → {p['niveau']}")
    discord("\n".join(lignes))
    return True


# ---------- Raids (v1.19.0) ----------
# Instances de raid et boss connus : encounterID Blizzard (ceux de Warcraft Logs pour Classic, vérifiés le
# 12/12/2026) → (instance, nom affiché). WCL préfixe parfois l'id (150663, 201084, 251118 : Season of
# Discovery, Fresh…) : on se ramène à l'id de base (id % 10000). Un boss inconnu (contenu propre à Forever)
# est rangé dans « Instance inconnue » ; l'instance choisie ensuite par un officier est retenue (boss_connus).
INSTANCES = ["Barrow Deeps", "Hyjal Summit", "Cœur du Magma", "Repaire d'Onyxia", "Repaire de l'Aile noire", "Zul'Gurub",
             "Ruines d'Ahn'Qiraj", "Temple d'Ahn'Qiraj", "Naxxramas"]
INSTANCE_INCONNUE = "Instance inconnue"
_BOSS = {
    # Raids propres à Forever (zones WCL 3003 et 3002, ids vérifiés le 12/12) : noms anglais de Warcraft Logs,
    # faute de traduction connue (journal Blizzard de Forever vide).
    "Barrow Deeps": {3491: "Chillhowl", 3484: "Amethrax", 3489: "Khalith the Dreadspinner", 3483: "Well of Sorrow",
                     3486: "Elder Tangleclaw", 3485: "Ravus and Darlissa", 3487: "Del'lynar Songwood",
                     3490: "Sonya Darkhollow"},
    "Hyjal Summit": {3337: "Bandalar, Summit Guardian", 3344: "Ancient of Decay", 3338: "Old Gloomlurker",
                     3345: "Gharalis the Abyssal", 3346: "Kathris the Haunted", 3341: "Anara Chillwind",
                     3342: "Elder Minderel", 3343: "Tracker Stillwind", 3339: "Time-Lost Battalion",
                     3340: "Sylvestris Dusksong", 3347: "Council of Thorns", 3348: "Nythus the Dreambound",
                     3349: "The Wild King"},
    "Cœur du Magma": {663: "Lucifron", 664: "Magmadar", 665: "Gehennas", 666: "Garr", 667: "Shazzrah",
                      668: "Baron Geddon", 669: "Messager de Sulfuron", 670: "Golemagg l'Incinérateur",
                      671: "Chambellan Executus", 672: "Ragnaros"},
    "Repaire d'Onyxia": {1084: "Onyxia"},
    "Repaire de l'Aile noire": {610: "Razorgore l'Indompté", 611: "Vaelastrasz le Corrompu",
                                612: "Seigneur des couvées Lashlayer", 613: "Gueule-de-feu", 614: "Rochébène",
                                615: "Flamegor", 616: "Chromaggus", 617: "Nefarian", 631: "Rochébène et Flamegor"},
    "Zul'Gurub": {784: "Grand prêtre Venoxis", 785: "Grande prêtresse Jeklik", 786: "Grande prêtresse Mar'li",
                  787: "Seigneur sanglant Mandokir", 788: "Bord de la folie", 789: "Grand prêtre Thekal",
                  790: "Gahz'ranka", 791: "Grande prêtresse Arlokk", 792: "Jin'do le Maléficieur", 793: "Hakkar",
                  794: "Hakkar (difficile)"},
    "Ruines d'Ahn'Qiraj": {718: "Kurinnaxx", 719: "Général Rajaxx", 720: "Moam", 721: "Buru Grandgosier",
                           722: "Ayamiss le Chasseur", 723: "Ossirian l'Intouché"},
    "Temple d'Ahn'Qiraj": {709: "Le Prophète Skeram", 710: "Famille royale silithide", 711: "Garde de bataille Sartura",
                           712: "Fankriss l'Inflexible", 713: "Viscidus", 714: "Princesse Huhuran",
                           715: "Empereurs jumeaux", 716: "Ouro", 717: "C'Thun"},
    "Naxxramas": {1107: "Anub'Rekhan", 1108: "Gluth", 1109: "Gothik le Moissonneur", 1110: "Grande veuve Faerlina",
                  1111: "Grobbulus", 1112: "Heigan l'Impur", 1113: "Instructeur Razuvious", 1114: "Kel'Thuzad",
                  1115: "Horreb", 1116: "Maexxna", 1117: "Noth le Porte-peste", 1118: "Le Recousu",
                  1119: "Saphiron", 1120: "Thaddius", 1121: "Les Quatre Cavaliers"},
}
BOSS = {eid: (instance, nom) for instance, boss in _BOSS.items() for eid, nom in boss.items()}
TAILLE_RAID = 10  # combats à moins de 10 joueurs (donjons) ignorés
CLASSES_WCL = {"Warrior": "Guerrier", "Mage": "Mage", "Priest": "Prêtre", "Rogue": "Voleur", "Druid": "Druide",
               "Hunter": "Chasseur", "Warlock": "Démoniste", "Paladin": "Paladin", "Shaman": "Chaman"}
REPONSES = {"bis": "BiS", "mainspec": "Mainspec", "upgrade": "Upgrade", "mineur": "Petite amélioration", "offspec": "Offspec",
            "banque": "Banque", "desenchant": "Désenchant", "autre": "Autre"}
# Réponses de RCLootCouncil (anglais, personnalisables) → REPONSES ; premier motif trouvé dans le texte normalisé.
REPONSES_RCLC = [("bis", "bis"), ("minor", "mineur"), ("mineur", "mineur"), ("main", "mainspec"), ("need", "mainspec"),
                 ("upgrade", "upgrade"), ("off", "offspec"), ("greed", "offspec"), ("bank", "banque"), ("banque", "banque"),
                 ("disenchant", "desenchant"), ("desenchant", "desenchant")]
QUALITES_RCLC = ("EPIC", "LEGENDARY")  # seuls les loots épiques (ou mieux) sont importés de RCLootCouncil
INSTANCE_RCLC = re.compile(r"-\d+ Player$")  # « Hyjal Summit-20 Player » → « Hyjal Summit »
TRASH = "Trash"
CODE_RAPPORT = re.compile(r"(?:reports/)?([A-Za-z0-9]{16})(?:[/?#]|$)")
LIEN_OBJET = re.compile(r"item[=/](\d+)|^\s*(\d{1,7})\s*$")
_wcl = {"jeton": None, "expire": 0}


def wcl_actif():
    return bool(WCL_ID and WCL_SECRET)


def boss_de(eid, connus):
    """(instance, nom) d'un encounterID : table du site, puis boss appris ; (None, None) si inconnu."""
    for e in (eid, eid % 10000 if eid and eid >= 100000 else None):
        if e in BOSS:
            return BOSS[e]
        if e in connus:
            return connus[e]
    return None, None


def code_rapport(lien):
    """Code d'un rapport WCL (16 caractères) dans un lien ou tel quel ; None sinon."""
    m = CODE_RAPPORT.search((lien or "").strip())
    return m.group(1) if m else None


def wcl_requete(requete, variables):
    """POST GraphQL sur l'API WCL (jeton client_credentials gardé jusqu'à expiration) ; None si échec."""
    try:
        if not _wcl["jeton"] or _wcl["expire"] < datetime.datetime.now().timestamp():
            r = requests.post(WCL_JETON, data={"grant_type": "client_credentials"}, auth=(WCL_ID, WCL_SECRET), timeout=15)
            if r.status_code != 200:
                print("Warcraft Logs : jeton refusé", r.status_code, flush=True)
                return None
            d = r.json()
            _wcl["jeton"] = d["access_token"]
            _wcl["expire"] = datetime.datetime.now().timestamp() + d.get("expires_in", 3600) - 60
        r = requests.post(WCL_API, json={"query": requete, "variables": variables},
                          headers={"Authorization": f"Bearer {_wcl['jeton']}"}, timeout=30)
        d = r.json() if r.status_code == 200 else {}
    except (requests.RequestException, ValueError, KeyError) as e:
        print("Warcraft Logs : erreur", e, flush=True)
        return None
    if d.get("errors") or not d.get("data"):
        print("Warcraft Logs :", r.status_code, d.get("errors"), flush=True)
        return None
    return d["data"]


REQUETE_RAPPORT = """query($code: String!) { reportData { report(code: $code) {
  title startTime endTime zone { id name }
  masterData { actors(type: "Player") { id name subType } }
  fights(killType: Encounters) { id encounterID name kill size startTime endTime friendlyPlayers } } } }"""


def lire_rapport(code):
    d = wcl_requete(REQUETE_RAPPORT, {"code": code})
    return ((d or {}).get("reportData") or {}).get("report")


def analyser_rapport(rapport, connus):
    """Rapport WCL → raids, un par instance : {instance, date, fin, boss: [...], participants: {nom: {classe,
    boss}}}. Seuls les combats de boss à TAILLE_RAID joueurs ou plus comptent ; un boss = victoire (heure,
    durée, n° du combat) ou dernier essai, et le nombre de wipes. Boss inconnu du site : zone du rapport
    (renseignée par WCL pour les raids de Forever, nulle pour les donjons), sinon INSTANCE_INCONNUE."""
    zone = (rapport.get("zone") or {}).get("name") or INSTANCE_INCONNUE
    debut_ms = rapport.get("startTime") or 0
    acteurs = {a["id"]: a for a in (rapport.get("masterData") or {}).get("actors") or []}
    instants = lambda ms: depuis_epoch((debut_ms + (ms or 0)) / 1000)
    groupes = {}
    for f in rapport.get("fights") or []:
        joueurs_ = f.get("friendlyPlayers") or []
        if not f.get("encounterID") or (f.get("size") or len(joueurs_)) < TAILLE_RAID:
            continue
        instance, nom = boss_de(f["encounterID"], connus)
        g = groupes.setdefault(instance or zone, {"boss": {}, "participants": {}, "debut": None, "fin": None})
        nom = nom or f.get("name") or f"Boss {f['encounterID']}"
        b = g["boss"].setdefault(nom, {"nom": nom, "encounter": f["encounterID"], "tue": False, "wipes": 0,
                                        "heure": None, "duree": None, "combat": None})
        if f.get("kill"):
            b.update(tue=True, heure=instants(f["startTime"]), duree=round(((f.get("endTime") or 0) - (f.get("startTime") or 0)) / 1000),
                     combat=f["id"])
        else:
            b["wipes"] += 1
            if not b["tue"]:
                b.update(heure=instants(f["startTime"]), combat=f["id"])
        g["debut"] = min(filter(None, [g["debut"], instants(f["startTime"])]))
        g["fin"] = max(filter(None, [g["fin"], instants(f.get("endTime"))]))
        for i in joueurs_:
            a = acteurs.get(i)
            if not a or not a.get("name"):
                continue
            p = g["participants"].setdefault(a["name"], {"classe": CLASSES_WCL.get(a.get("subType"), ""), "boss": set()})
            p["boss"].add(nom)
    return [{"instance": inst, "date": g["debut"], "fin": g["fin"],
             "boss": sorted(g["boss"].values(), key=lambda b: b["heure"] or ""),
             "participants": {n: {"classe": p["classe"], "boss": len(p["boss"])} for n, p in g["participants"].items()}}
            for inst, g in sorted(groupes.items(), key=lambda x: x[1]["debut"] or "")]


def boss_appris(con):
    return {r["encounter"]: (r["instance"], r["nom"]) for r in con.execute("SELECT * FROM boss_connus")}


def importer_rapport(code, auteur):
    """Importe un rapport WCL : un raid par instance (déjà importé : ignoré). Renvoie (ids créés, message
    d'erreur ou None). Annonce Discord pour chaque raid créé."""
    rapport = lire_rapport(code)
    if not rapport:
        return [], "Rapport introuvable ou privé (Warcraft Logs ne répond pas, ou le lien est faux)."
    with db() as con:
        raids = analyser_rapport(rapport, boss_appris(con))
        if not raids:
            return [], "Aucun combat de raid (10 joueurs ou plus) dans ce rapport."
        crees = []
        for r in raids:
            if con.execute("SELECT 1 FROM raids WHERE rapport=? AND instance=?", (code, r["instance"])).fetchone():
                continue
            cur = con.execute("INSERT INTO raids(date, instance, rapport, fin, note, cree_par, cree_le) VALUES(?,?,?,?,?,?,?)",
                              (r["date"], r["instance"], code, r["fin"], "", auteur, maintenant()))
            rid = cur.lastrowid
            con.executemany("INSERT INTO raid_boss VALUES(?,?,?,?,?,?,?,?)",
                            [(rid, b["nom"], b["encounter"], int(b["tue"]), b["wipes"], b["heure"], b["duree"], b["combat"])
                             for b in r["boss"]])
            con.executemany("INSERT INTO raid_participants VALUES(?,?,?,?,?)",
                            [(rid, n, p["classe"], p["boss"], "wcl") for n, p in r["participants"].items()])
            crees.append(rid)
    for rid in crees:
        annoncer_raid(rid)
    return crees, None if crees else "Ce rapport a déjà été importé."


def date_courte(iso):
    return datetime.datetime.fromisoformat(iso).strftime("%d/%m/%Y") if iso else "?"


def resume_raid(con, rid):
    """Raid avec ses compteurs : boss tués / total, participants."""
    r = con.execute("SELECT * FROM raids WHERE id=?", (rid,)).fetchone()
    if r is None:
        return None
    b = con.execute("SELECT COUNT(*) n, COALESCE(SUM(tue), 0) t FROM raid_boss WHERE raid=?", (rid,)).fetchone()
    n = con.execute("SELECT COUNT(*) FROM raid_participants WHERE raid=?", (rid,)).fetchone()[0]
    return {**dict(r), "boss_total": b["n"], "boss_tues": b["t"], "participants": n,
            "lien_wcl": f"{WCL_SITE}/reports/{r['rapport']}" if r["rapport"] else None}


def annoncer_raid(rid):
    with db() as con:
        r = resume_raid(con, rid)
    if r:
        discord(f"⚔️ **{r['instance']}** du {date_courte(r['date'])} : {r['boss_tues']}/{r['boss_total']} boss tués, "
                f"{r['participants']} participants — {URL_SITE}/raids/{rid}")


def liste_raids(con):
    return [resume_raid(con, r[0]) for r in con.execute("SELECT id FROM raids ORDER BY date DESC, id DESC")]


# Progression de la guilde dans les raids de Forever (v1.20.0) : bloc en tête de l'accueil, une carte par boss
# (icône en couleur une fois tué, en gris sinon). Icônes de boss de Warcraft Logs (portraits 56×56 par
# encounterID, vérifiés le 13/12 pour les 21 boss), téléchargées à la première demande.
RAIDS_PROGRESSION = ["Hyjal Summit", "Barrow Deeps"]
ICONE_BOSS = "https://assets.rpglogs.com/img/warcraft/bosses/{}-icon.jpg"
_icones_boss_echecs = {}  # encounterID → horodatage du dernier échec (nouvel essai après une heure)


def progression_raids(con):
    """[{instance, tues, total, boss: [{encounter, nom, kills, premier, dernier, wipes}]}] pour
    RAIDS_PROGRESSION, boss dans l'ordre de _BOSS. Un combat compte par encounterID (id WCL préfixé ramené
    à l'id de base), ou par nom (casse ignorée) pour un boss saisi à la main dans un raid de cette instance.
    Date d'un kill = heure du combat, sinon date du raid."""
    lignes = con.execute("""SELECT b.nom, b.encounter, b.tue, b.wipes, COALESCE(b.heure, r.date) AS quand, r.instance
                            FROM raid_boss b JOIN raids r ON r.id = b.raid""").fetchall()
    resultat = []
    for instance in RAIDS_PROGRESSION:
        boss = []
        for eid, nom in _BOSS[instance].items():
            kills, wipes = [], 0
            for l in lignes:
                e = l["encounter"]
                if e is not None and e >= 100000:
                    e %= 10000
                if e == eid or (e is None and l["instance"] == instance and l["nom"].casefold() == nom.casefold()):
                    wipes += l["wipes"] or 0
                    if l["tue"] and l["quand"]:
                        kills.append(l["quand"])
            boss.append({"encounter": eid, "nom": nom, "kills": len(kills), "wipes": wipes,
                         "premier": min(kills, default=None), "dernier": max(kills, default=None)})
        resultat.append({"instance": instance, "boss": boss, "total": len(boss),
                         "tues": sum(1 for b in boss if b["kills"])})
    return resultat


def icone_boss(eid):
    """Chemin de l'icône d'un boss (téléchargée si besoin) ; None si indisponible."""
    f = dossier_icones() / "boss" / f"{eid}.jpg"
    if f.exists():
        return f
    if datetime.datetime.now().timestamp() - _icones_boss_echecs.get(eid, 0) < 3600:
        return None
    try:
        r = requests.get(ICONE_BOSS.format(eid), timeout=10)
        if r.status_code == 200 and r.content and r.headers.get("content-type", "").startswith("image/"):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(r.content)
            return f
        print("Icône de boss", eid, r.status_code, flush=True)
    except requests.RequestException as e:
        print("Icône de boss", eid, e, flush=True)
    _icones_boss_echecs[eid] = datetime.datetime.now().timestamp()
    return None


QUALITES_WOWHEAD = ["POOR", "COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY"]


def wowhead_objet(id_):
    """(nom, qualité) d'un objet par l'API d'infobulles de Wowhead (Forever, français) : repli pour les objets
    propres à Forever dont la fiche Blizzard est en 404 alors que l'icône existe (vu le 12/12 : 278992). Un nom
    pas encore traduit arrive entre crochets (« [Barrow Bastion] ») : crochets retirés, le site les remet."""
    try:
        r = requests.get(f"https://nether.wowhead.com/forever/fr/tooltip/item/{id_}", params={"locale": 2}, timeout=10)
        d = r.json() if r.status_code == 200 else {}
    except (requests.RequestException, ValueError) as e:
        print("Wowhead, objet", id_, e, flush=True)
        return None, None
    nom = (d.get("name") or "").strip()
    if nom.startswith("[") and nom.endswith("]"):
        nom = nom[1:-1].strip()
    q = d.get("quality")
    return nom or None, QUALITES_WOWHEAD[q] if isinstance(q, int) and 0 <= q < len(QUALITES_WOWHEAD) else None


def completer_objets(ids):
    """Relit les objets du cache restés sans nom (API indisponible au moment de la saisie)."""
    with db() as con:
        manquants = [r[0] for r in con.execute(
            f"SELECT id FROM objets WHERE nom IS NULL AND id IN ({','.join('?' * len(ids))})", list(ids))] if ids else []
    for i in manquants:
        lire_objet(i)


def lire_objet(id_):
    """Fiche d'un objet (nom français, qualité, icône) : cache, sinon API Blizzard (espace statique), et
    Wowhead pour le nom et la qualité si la fiche Blizzard manque."""
    with db() as con:
        r = con.execute("SELECT * FROM objets WHERE id=?", (id_,)).fetchone()
    if r and r["nom"]:
        return dict(r)
    nom = qualite = icone = icone_url = None
    if BNET_ID and BNET_SECRET:
        versions = list(dict.fromkeys([BNET_VERSION_STATIC, ""]))
        try:
            item = bnet_static(f"/data/wow/item/{id_}", versions) or {}
            nom, qualite = item.get("name"), (item.get("quality") or {}).get("type")
            icone, icone_url = icone_media(bnet_static(f"/data/wow/media/item/{id_}", versions))
            if icone and icone_url:
                telecharger_icones({icone: icone_url})
        except (requests.RequestException, ValueError) as e:
            print("Objet", id_, e, flush=True)
    if not nom:
        nom, qualite_wh = wowhead_objet(id_)
        qualite = qualite or qualite_wh
    with db() as con:
        con.execute("INSERT OR REPLACE INTO objets VALUES(?,?,?,?,?)", (id_, nom, qualite, icone, icone_url))
    return {"id": id_, "nom": nom, "qualite": qualite, "icone": icone, "icone_url": icone_url}


def id_objet(texte):
    """Id d'un objet dans un lien Wowhead (…/item=19019/…) ou tel quel ; None sinon."""
    m = LIEN_OBJET.search(texte or "")
    return int(m.group(1) or m.group(2)) if m else None


def reponse_rclc(texte):
    t = normaliser(texte)
    return next((cle for motif, cle in REPONSES_RCLC if motif in t), "autre")


def boss_rclc(nom, candidats):
    """Boss d'un loot RCLootCouncil → nom d'un boss du raid ou de l'instance : identique (casse et accents ignorés),
    sinon même premier mot (« Sylvestris and Stormwraith » → « Sylvestris Dusksong ») ; « Unknown » → Trash."""
    nom = nom_libre(nom, 60)
    if normaliser(nom) in ("", "unknown", "inconnu"):
        return TRASH
    for c in candidats:
        if normaliser(c) == normaliser(nom):
            return c
    mot = normaliser(nom).split()[0]
    proches = [c for c in candidats if normaliser(c).split()[:1] == [mot]]
    return proches[0] if len(mot) >= 4 and len(proches) == 1 else nom


def tables_loot():
    """{objet: (instance, boss)} des tables de loot livrées avec l'app (tables_loot.json, ids Wowhead)."""
    try:
        d = json.loads(Path(__file__).with_name("tables_loot.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print("Tables de loot illisibles :", e, flush=True)
        return {}
    return {o: (instance, boss) for instance, table in d["instances"].items() for boss, objets in table.items() for o in objets}


TABLES_LOOT = tables_loot()


def boss_du_raid(con, rid):
    """Noms de boss possibles pour un raid : les siens, puis ceux connus de son instance."""
    instance = con.execute("SELECT instance FROM raids WHERE id=?", (rid,)).fetchone()[0]
    noms = [r[0] for r in con.execute("SELECT nom FROM raid_boss WHERE raid=?", (rid,))]
    return noms + [n for i, n in BOSS.values() if i == instance and n not in noms]


def boss_des_objets(con, rid):
    """{objet: boss} connus pour l'instance du raid (toutes si elle est inconnue) : tables de loot, puis corrections
    des éditeurs (loot_boss), qui l'emportent."""
    instance = con.execute("SELECT instance FROM raids WHERE id=?", (rid,)).fetchone()[0]
    candidats = boss_du_raid(con, rid)
    res = {o: TRASH if b == TRASH else boss_rclc(b, candidats) for o, (i, b) in TABLES_LOOT.items()
           if instance in (i, INSTANCE_INCONNUE)}
    res.update({l["objet"]: l["boss"] for l in con.execute("SELECT * FROM loot_boss")
                if instance in (l["instance"], INSTANCE_INCONNUE)})
    return res


def reattribuer_boss(con, rid):
    """Range les loots importés de RCLootCouncil sous leur boss (boss_des_objets()) → nombre de loots corrigés."""
    connus, n = boss_des_objets(con, rid), 0
    for l in con.execute("SELECT id, objet, boss FROM loots WHERE raid=? AND rclc IS NOT NULL", (rid,)).fetchall():
        if connus.get(l["objet"], l["boss"]) != l["boss"]:
            con.execute("UPDATE loots SET boss=? WHERE id=?", (connus[l["objet"]], l["id"]))
            n += 1
    return n


def analyser_rclc(texte):
    """Export JSON de RCLootCouncil (liste d'attributions) → liste de dict ; None si le texte n'en est pas un."""
    try:
        donnees = json.loads(texte or "")
    except ValueError:
        return None
    if isinstance(donnees, dict):
        donnees = [donnees]
    if not isinstance(donnees, list):
        return None
    res = []
    for e in donnees:
        if not isinstance(e, dict):
            continue
        try:
            quand = datetime.datetime.strptime(f"{e.get('date', '')} {e.get('time', '')}", "%Y/%m/%d %H:%M:%S")
        except ValueError:
            quand = None
        res.append({"id": str(e.get("id") or "")[:40] or None, "objet": id_objet(str(e.get("itemID") or "")),
                    "receveur": nom_libre(str(e.get("player") or "")), "boss": str(e.get("boss") or ""),
                    "instance": INSTANCE_RCLC.sub("", str(e.get("instance") or "")).strip(),
                    "reponse": reponse_rclc(e.get("response")), "note": nom_libre(str(e.get("note") or ""), 100), "quand": quand})
    return res


def importer_rclc(con, rid, texte, auteur):
    """Loots épiques d'un export RCLootCouncil rattachés au raid : même instance (sauf raid à l'instance inconnue), du
    jour du raid à midi le lendemain ; qualité lue par lire_objet() (inconnue = ignoré) ; une attribution déjà importée (id RCLC) ou déjà saisie (objet + receveur) est
    ignorée. Boss : celui de l'objet dans boss_des_objets() (corrections, tables de loot), sinon celui de RCLC rapproché
    par boss_rclc() (souvent faux : RCLC note le dernier boss tué au moment de l'attribution). → (message, classe)."""
    entrees = analyser_rclc(texte)
    if not entrees:
        return "Export RCLootCouncil illisible : colle le JSON exporté (liste entre crochets).", "err"
    raid = con.execute("SELECT date, instance FROM raids WHERE id=?", (rid,)).fetchone()
    debut = datetime.datetime.fromisoformat(raid["date"]).replace(hour=0, minute=0, second=0)
    fin = debut + datetime.timedelta(days=1, hours=12)
    candidats, connus = boss_du_raid(con, rid), boss_des_objets(con, rid)
    deja = {r["rclc"] for r in con.execute("SELECT rclc FROM loots WHERE raid=? AND rclc IS NOT NULL", (rid,))}
    saisis = {(r["objet"], normaliser(r["receveur"])) for r in con.execute("SELECT objet, receveur FROM loots WHERE raid=?", (rid,))}
    a_ajouter, doublons, hors_raid, invalides = [], 0, 0, 0
    for e in entrees:
        if not e["objet"] or not e["receveur"]:
            invalides += 1
        elif (raid["instance"] != INSTANCE_INCONNUE and e["instance"] and normaliser(e["instance"]) != normaliser(raid["instance"])) \
                or (e["quand"] and not debut <= e["quand"] < fin):
            hors_raid += 1
        elif (e["id"] and e["id"] in deja) or (e["objet"], normaliser(e["receveur"])) in saisis:
            doublons += 1
        else:
            deja.add(e["id"])
            saisis.add((e["objet"], normaliser(e["receveur"])))
            a_ajouter.append((rid, e["objet"], connus.get(e["objet"]) or boss_rclc(e["boss"], candidats), e["receveur"], e["reponse"], e["note"] or None,
                              auteur, maintenant(), e["id"]))
    con.commit()  # lire_objet() ouvre sa propre connexion
    qualites = {id_: lire_objet(id_)["qualite"] for id_ in dict.fromkeys(l[1] for l in a_ajouter)}
    pas_epiques = sum(1 for l in a_ajouter if qualites[l[1]] and qualites[l[1]] not in QUALITES_RCLC)
    inconnues = sum(1 for l in a_ajouter if not qualites[l[1]])
    a_ajouter = [l for l in a_ajouter if qualites[l[1]] in QUALITES_RCLC]
    ignores = doublons + hors_raid + invalides + pas_epiques + inconnues
    details = [f"{n} {t}" for n, t in ((pas_epiques, "pas épique" + ("s" if pas_epiques > 1 else "")),
                                        (inconnues, "de qualité inconnue"),
                                        (doublons, "déjà présent" + ("s" if doublons > 1 else "")),
                                        (hors_raid, "d'un autre raid ou d'un autre jour"),
                                        (invalides, "sans objet ou receveur")) if n]
    if not a_ajouter:
        return "Aucun loot importé" + (f" ({', '.join(details)})." if details else "."), "err"
    con.executemany("""INSERT INTO loots(raid, objet, boss, receveur, reponse, note, saisi_par, date, rclc)
                       VALUES(?,?,?,?,?,?,?,?,?)""", a_ajouter)
    n = len(a_ajouter)
    return f"{n} loot{'s' if n > 1 else ''} importé{'s' if n > 1 else ''} depuis RCLootCouncil" + \
        (f" ({', '.join(details)} ignoré{'s' if ignores > 1 else ''})." if details else "."), "ok"


def objet_affiche(o, icones):
    qualite = o["qualite"] or "COMMON"
    return {"id": o["id"], "titre": f"[{o['nom'] or 'Objet n° ' + str(o['id'])}]", "couleur": QUALITES.get(qualite, "#ffffff"),
            "icone": o["icone"] if o["icone"] in icones else None, "quantite": 1,
            "wowhead": f"https://www.wowhead.com/forever/fr/item={o['id']}"}


def loots_raid(con, rid, icones=None):
    icones = icones_presentes() if icones is None else icones
    res = []
    for l in con.execute("""SELECT l.*, o.nom, o.qualite, o.icone FROM loots l LEFT JOIN objets o ON o.id = l.objet
                            WHERE l.raid=? ORDER BY l.id""", (rid,)):
        res.append({"id": l["id"], "boss": l["boss"], "receveur": l["receveur"], "reponse": REPONSES.get(l["reponse"], ""),
                    "note": l["note"], "objet": objet_affiche({"id": l["objet"], "nom": l["nom"], "qualite": l["qualite"],
                                                               "icone": l["icone"]}, icones)})
    return res


def detail_raid(con, rid, avec_loots):
    """Page d'un raid : boss, participants par classe (@joueur, lien vers la fiche), loots par boss."""
    r = resume_raid(con, rid)
    if r is None:
        return None
    boss = [dict(b) for b in con.execute("SELECT * FROM raid_boss WHERE raid=? ORDER BY COALESCE(heure, '9999'), nom", (rid,))]
    for b in boss:
        b["duree_txt"] = f"{b['duree'] // 60} min {b['duree'] % 60:02d} s" if b["duree"] else None
        b["lien"] = f"{r['lien_wcl']}#fight={b['combat']}" if r["lien_wcl"] and b["combat"] else None
    persos = {p["nom"]: p for p in con.execute("SELECT nom, classe, niveau FROM personnages")}
    exclus = inactifs(con)
    lignes = con.execute("SELECT * FROM raid_participants WHERE raid=? ORDER BY nom", (rid,)).fetchall()
    joueurs_ = proprietaires(con, [p["nom"] for p in lignes])
    classes = {}
    for p in lignes:
        info = persos.get(p["nom"])
        classe = (info["classe"] if info else None) or p["classe"] or ""
        classes.setdefault(NOMS_CLASSES.get(cle_classe(classe), classe) or "Classe inconnue", []).append({
            "nom": p["nom"], "classe": classe, "boss": p["boss"], "source": p["source"],
            "fiche": bool(info) and p["nom"] not in exclus, "joueur": joueurs_.get(p["nom"])})
    loots = loots_raid(con, rid) if avec_loots else []
    par_boss = {}
    for l in loots:
        par_boss.setdefault(l["boss"] or TRASH, []).append(l)
    ordre = [b["nom"] for b in boss] + [TRASH]
    return {"raid": r, "boss": boss, "classes": sorted(classes.items(), key=lambda c: (c[0] == "Classe inconnue", c[0])),
            "loots": sorted(par_boss.items(), key=lambda x: ordre.index(x[0]) if x[0] in ordre else len(ordre)),
            "nb_loots": len(loots), "noms_boss": [b["nom"] for b in boss],
            "inconnus": [b for b in boss if b["encounter"] and boss_de(b["encounter"], {})[0] is None]}


def raids_perso(con, nom, avec_loots):
    """Bloc « Raids » de la fiche : nombre de raids, les 5 derniers, loots reçus (membres connectés)."""
    ids = [r[0] for r in con.execute("""SELECT r.id FROM raids r JOIN raid_participants p ON p.raid = r.id
                                        WHERE p.nom=? ORDER BY r.date DESC, r.id DESC""", (nom,))]
    loots = []
    if avec_loots:
        icones = icones_presentes()
        for l in con.execute("""SELECT l.*, o.nom, o.qualite, o.icone, r.instance, r.date AS date_raid FROM loots l
                                JOIN raids r ON r.id = l.raid LEFT JOIN objets o ON o.id = l.objet
                                WHERE l.receveur=? ORDER BY r.date DESC, l.id DESC""", (nom,)):
            loots.append({"raid": l["raid"], "instance": l["instance"], "date": l["date_raid"], "boss": l["boss"],
                          "reponse": REPONSES.get(l["reponse"], ""), "objet": objet_affiche(
                              {"id": l["objet"], "nom": l["nom"], "qualite": l["qualite"], "icone": l["icone"]}, icones)})
    return {"nombre": len(ids), "derniers": [resume_raid(con, i) for i in ids[:5]], "loots": loots}


# Page Loots (v1.28.0). Un désenchantement n'est pas un loot reçu : ignoré partout. Un objet mis en banque reste
# dans le tableau, mais n'est pas compté pour la personne qui le garde pour la guilde.
RAIDS_20 = {"Hyjal Summit", "Zul'Gurub", "Ruines d'Ahn'Qiraj"}
MIN_RAIDS_20 = 2  # raids à 20 joueurs pour entrer dans les statistiques
HORS_LOOTS, HORS_STATS = {"desenchant"}, {"desenchant", "banque"}


def loots_guilde(con):
    """Tous les loots attribués (hors désenchantement), du plus récent au plus ancien."""
    icones, exclus = icones_presentes(), inactifs(con)
    persos = {normaliser(p["nom"]): p for p in con.execute("SELECT nom, classe FROM personnages")}
    res = []
    for l in con.execute("""SELECT l.*, o.nom, o.qualite, o.icone, r.instance, r.date AS date_raid FROM loots l
                            JOIN raids r ON r.id = l.raid LEFT JOIN objets o ON o.id = l.objet
                            ORDER BY r.date DESC, r.id DESC, l.id DESC"""):
        if l["reponse"] in HORS_LOOTS:
            continue
        p = persos.get(normaliser(l["receveur"]))
        res.append({"raid": l["raid"], "instance": l["instance"], "date": l["date_raid"], "boss": l["boss"] or TRASH,
                    "receveur": p["nom"] if p else l["receveur"], "classe": p["classe"] if p else "",
                    "fiche": bool(p) and p["nom"] not in exclus, "cle_reponse": l["reponse"],
                    "reponse": REPONSES.get(l["reponse"], ""), "objet": objet_affiche(
                        {"id": l["objet"], "nom": l["nom"], "qualite": l["qualite"], "icone": l["icone"]}, icones)})
    return res


def stats_loots(con):
    """Loots par perso ayant fait au moins MIN_RAIDS_20 raids à 20 (hors exclus) : raids, loots de tous les raids,
    dernier loot (date du raid) et raids faits depuis (tous ses raids s'il n'a jamais rien reçu)."""
    persos = {normaliser(p["nom"]): p for p in con.execute("SELECT nom, classe FROM personnages")}
    exclus = {normaliser(n) for n in inactifs(con)}
    lignes = {}
    for p in con.execute("""SELECT p.nom, p.classe, r.id, r.date, r.instance FROM raid_participants p
                            JOIN raids r ON r.id = p.raid ORDER BY r.date, r.id"""):
        cle = normaliser(p["nom"])
        if cle in exclus:
            continue
        info = persos.get(cle)
        l = lignes.setdefault(cle, {"nom": info["nom"] if info else p["nom"], "fiche": bool(info), "raids": [], "raids20": 0,
                                    "classe": (info["classe"] if info else "") or p["classe"] or "", "loots": 0, "dernier": None})
        l["raids"].append((p["date"], p["id"]))
        l["raids20"] += p["instance"] in RAIDS_20
    for l in con.execute("""SELECT l.receveur, l.reponse, r.id, r.date FROM loots l JOIN raids r ON r.id = l.raid
                            ORDER BY r.date, r.id"""):
        ligne = lignes.get(normaliser(l["receveur"]))
        if ligne and l["reponse"] not in HORS_STATS:
            ligne["loots"] += 1
            ligne["dernier"] = (l["date"], l["id"])
    res = []
    for l in lignes.values():
        if l["raids20"] < MIN_RAIDS_20:
            continue
        dernier = l["dernier"]
        res.append({**l, "raids": len(l["raids"]), "dernier": dernier[0] if dernier else None,
                    "depuis": sum(1 for x in l["raids"] if dernier is None or x > dernier),
                    "ratio": l["loots"] / len(l["raids"])})
    return sorted(res, key=lambda l: (-l["loots"], l["raids"], normaliser(l["nom"])))


def peut_editer_raids():
    """Admin, rôle Discord `discord_role_raid`, ou compte relié à un joueur dont un perso a un rang de RANGS_RAID."""
    d = session.get("discord")
    if not (DISCORD_SECRET and d):
        return False
    if d["id"] in ADMINS or d.get("raid"):
        return True
    return bool(RANGS_RAID) and rang_raid(d["id"])


def rang_raid(discord_id):
    """Vrai si le compte Discord est relié à un pseudo qui possède un perso d'un rang de RANGS_RAID."""
    with db() as con:
        compte = con.execute("SELECT pseudo FROM comptes WHERE discord_id=?", (discord_id,)).fetchone()
        if not compte:
            return False
        marques = ",".join("?" * len(RANGS_RAID))
        noms = [r[0] for r in con.execute(f"SELECT nom FROM personnages WHERE rang IN ({marques})", sorted(RANGS_RAID))]
        pseudo = compte["pseudo"].casefold()
        return any(p["pseudo"].casefold() == pseudo for p in proprietaires(con, noms).values())


def date_saisie(texte):
    """Date du formulaire (AAAA-MM-JJ ou AAAA-MM-JJTHH:MM) → ISO à la seconde ; None si invalide."""
    try:
        return datetime.datetime.fromisoformat((texte or "").strip()).isoformat(timespec="seconds")
    except ValueError:
        return None


def nom_libre(texte, longueur=40):
    return re.sub(r"\s+", " ", (texte or "").strip())[:longueur]


# ---------- Web ----------
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # 2 Mo max par envoi


def cle_de_session():
    """Clé de signature des cookies de session, créée une fois à côté de la base."""
    f = Path(DB).with_name("secret.key")
    if not f.exists():
        f.write_text(secrets.token_hex(32))
    return f.read_text().strip()


app.secret_key = cle_de_session()
app.config.update(SESSION_COOKIE_SECURE=URL_SITE.startswith("https"), SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=30))

STYLE = """
<link rel="icon" href="logo.png?v={{ version }}">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Sora:wght@500;600;700&family=Manrope:wght@400;500;600;700&display=swap">
<style>
:root{--nuit:#070b14;--nuit2:#0c1322;--verre:rgba(148,196,255,.05);--verre2:rgba(148,196,255,.09);
--trait:rgba(148,196,255,.12);--trait2:rgba(148,196,255,.22);--texte:#e6eefb;--doux:#8a9ab5;--pale:#5d6b85;
--cristal:#5fd8f5;--cristal2:#a7b8ff;--givre:#d9f6ff;--or:#f0c35a;--argent:#c9d3e3;--bronze:#d68f5c;
--vert:#5ee3a6;--rouge:#ff8a7a;--alerte:#ffb454;
--f-titre:"Sora","Manrope",system-ui,sans-serif;--f-corps:"Manrope",system-ui,-apple-system,"Segoe UI",sans-serif;
color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--nuit);color:var(--texte);font-family:var(--f-corps);font-size:15px;line-height:1.5;
background-image:radial-gradient(900px 480px at 15% -10%,rgba(95,216,245,.13),transparent 60%),
radial-gradient(700px 420px at 95% 0%,rgba(167,184,255,.10),transparent 60%);background-repeat:no-repeat}
.page{max-width:1080px;margin:0 auto;padding:28px 16px 56px;display:flex;flex-direction:column;gap:40px}
h1,h2,h3{font-family:var(--f-titre);margin:0}
h2{font-size:1.15rem;font-weight:600;display:flex;align-items:baseline;gap:10px}
h2 small{font-family:var(--f-corps);font-size:.8rem;color:var(--doux);font-weight:500}
a{color:var(--cristal);text-decoration:none}
.num{font-variant-numeric:tabular-nums}
small.bg{color:var(--doux);font-weight:500;white-space:nowrap}
table.boss-guilde,.bloc table.boss-guilde{min-width:0}table.boss-guilde td small{display:block;color:var(--doux)}
.groupe-records{margin:1rem 0 .5rem;font-size:.95rem;color:var(--doux);font-weight:600}
.records{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px}
.record{padding:12px 14px;display:flex;flex-direction:column;gap:2px;min-width:0}
.record .rec-titre{color:var(--doux);font-size:.85rem}.record a.rec-titre:hover{color:var(--cristal);text-decoration:underline}
.records-perso a{color:inherit}.records-perso a:hover{text-decoration:underline}
.liste-records{display:flex;flex-wrap:wrap;gap:6px;margin:.4rem 0 1rem}
.liste-records a{padding:4px 10px;border:1px solid var(--trait);border-radius:999px;font-size:.82rem;color:var(--doux)}
.liste-records a[aria-current]{color:var(--texte);border-color:var(--cristal)}
table.classement-record{min-width:0}table.classement-record .barre{min-width:60px}
@media (max-width:640px){table.classement-record th:last-child,table.classement-record td:last-child{display:none}}
.record .r-valeur{font:700 1.5rem var(--f-titre);color:var(--or)}
.record .r-nom{font-weight:600;overflow-wrap:anywhere}
.record .r-suite{margin:.3rem 0 0;padding-left:1.4rem;font-size:.85rem;color:var(--doux)}
.record .r-suite a{color:var(--texte)}
.record .r-total{color:var(--pale);margin-top:.3rem}
@media (max-width:640px){.records{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.record{padding:10px 11px}.record .r-valeur{font-size:1.2rem}.record .r-suite{padding-left:1.1rem;font-size:.78rem}}
.record .r-suite small{color:var(--pale)}
.filtres-loots{display:flex;gap:8px;flex-wrap:wrap}.bloc .filtres-loots select,.bloc .filtres-loots input{width:auto;flex:1 1 150px;max-width:260px}
.records.trois{grid-template-columns:repeat(3,minmax(0,1fr))}
@media (max-width:640px){.records.trois{grid-template-columns:minmax(0,1fr)}.bloc .filtres-loots select,.bloc .filtres-loots input{max-width:none;flex-basis:100%}}
.objet-ligne{display:flex;align-items:center;gap:8px}
.records-perso{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:6px 18px}
.chiffres-donjons{display:flex;flex-wrap:wrap;gap:.6rem 1.6rem;margin:.2rem 0 .8rem}
.chiffres-donjons .chiffre{display:flex;flex-direction:column}
.chiffres-donjons .chiffre b{font-size:1.4rem}
.chiffres-donjons .chiffre small{color:var(--doux)}
.sec{display:flex;flex-direction:column;gap:14px}
.carte{background:var(--verre);border:1px solid var(--trait);border-radius:16px}
/* En-tête et navigation (v1.22.0) : bannière sur l'accueil, barre compacte ailleurs */
header{position:relative;border:1px solid var(--trait2);border-radius:18px;background:var(--nuit2);
box-shadow:0 18px 60px rgba(0,0,0,.45),0 0 60px rgba(95,216,245,.08)}
header.accueil{border-radius:20px;background:linear-gradient(90deg,rgba(7,11,20,.92) 0%,rgba(7,11,20,.7) 45%,rgba(7,11,20,.15) 100%),
linear-gradient(0deg,rgba(7,11,20,.55),transparent 40%),url(banniere.jpg?v={{ version }}) center 40%/cover no-repeat,var(--nuit2)}
@media (min-width:861px){header.accueil{
background:linear-gradient(90deg,rgba(7,11,20,1) 0%,rgba(7,11,20,.96) 30%,rgba(7,11,20,.55) 55%,rgba(7,11,20,.05) 100%),
linear-gradient(0deg,rgba(7,11,20,.5),transparent 35%),url(banniere.jpg?v={{ version }}) right 58%/72% auto no-repeat,var(--nuit)}
header.accueil .tete{min-height:200px}}
.tete{display:flex;align-items:center;gap:22px;flex-wrap:wrap;padding:clamp(22px,4vw,40px);overflow:hidden;border-radius:19px 19px 0 0}
.barre-nav{display:flex;align-items:center;gap:6px;padding:8px 10px;flex-wrap:wrap}
header.accueil .barre-nav{border-top:1px solid rgba(148,196,255,.14);background:rgba(7,11,20,.72);border-radius:0 0 19px 19px}
.marque{display:flex;align-items:center;gap:10px;font:700 1.02rem var(--f-titre);color:var(--givre);padding:4px 10px 4px 6px;white-space:nowrap}
.marque img{width:28px;height:auto}
.onglets-nav{display:flex;gap:2px;flex:1 1 auto;min-width:0;overflow-x:auto;scrollbar-width:none}
.onglets-nav::-webkit-scrollbar{display:none}
.onglets-nav a{flex:0 0 auto;display:inline-flex;align-items:center;gap:6px;font:600 .88rem var(--f-titre);color:var(--doux);
padding:9px 13px;border-radius:10px;white-space:nowrap}
.onglets-nav a:hover{color:var(--texte);background:var(--verre2)}
.onglets-nav a[aria-current=page]{color:var(--nuit);background:linear-gradient(135deg,var(--givre),var(--cristal))}
.cadenas{width:12px;height:12px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round}
details.compte{position:relative;flex:0 0 auto;margin-left:auto}
details.compte summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:8px;font:600 .86rem var(--f-titre);
border:1px solid var(--trait2);border-radius:10px;padding:6px 10px 6px 6px;background:var(--verre);min-height:40px}
details.compte summary::-webkit-details-marker{display:none}
details.compte[open] summary,details.compte.actif summary{border-color:var(--cristal)}
.avatar{width:26px;height:26px;border-radius:50%;display:grid;place-items:center;background:#5865f2;color:#fff;font-size:.75rem}
.chevron{width:12px;height:12px;fill:none;stroke:currentColor;stroke-width:2.5}
.menu-compte{position:absolute;right:0;top:calc(100% + 8px);z-index:20;width:230px;background:var(--nuit2);border:1px solid var(--trait2);
border-radius:14px;box-shadow:0 18px 40px rgba(0,0,0,.6);padding:6px;display:flex;flex-direction:column}
.menu-compte a{color:var(--texte);padding:10px 12px;border-radius:8px;font-weight:600;font-size:.9rem}
.menu-compte a:hover,.menu-compte a[aria-current=page]{background:var(--verre2)}
.menu-compte a.admin{color:var(--or)}.menu-compte a.sortie{color:var(--doux)}
.menu-compte hr{border:0;border-top:1px solid var(--trait);margin:4px 6px}
.connexion{flex:0 0 auto;margin-left:auto}.connexion.cta{padding:9px 14px}
.titre-bloc{display:flex;flex-direction:column;gap:4px;margin:-14px 0 -12px}
.ariane{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:.85rem;color:var(--doux)}
.ariane span[aria-current]{color:var(--texte)}
.titre-page{font-size:clamp(1.4rem,3.5vw,1.9rem)}
.cache{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
@media (max-width:640px){.tete{padding:18px 70px 16px 18px;gap:14px}.tete .logo{width:56px}header.accueil h1{font-size:1.5rem}
.marque{flex:1 1 auto}.onglets-nav{order:3;flex-basis:100%;padding-right:28px;
-webkit-mask-image:linear-gradient(90deg,#000 82%,transparent);mask-image:linear-gradient(90deg,#000 82%,transparent)}
header.accueil .compte,header.accueil .connexion{position:absolute;top:14px;right:14px}.compte .nom,.connexion .long{display:none}}
.logo{flex:0 0 auto;width:clamp(72px,11vw,120px);position:relative}
.logo::before{content:"";position:absolute;inset:-35% -45%;border-radius:50%;pointer-events:none;
background:radial-gradient(closest-side,rgba(95,216,245,.32),rgba(95,216,245,.08) 55%,transparent)}
.logo img{position:relative;display:block;width:100%;height:auto;filter:drop-shadow(0 6px 14px rgba(0,0,0,.55))}
.titre{flex:1 1 260px;min-width:0}
h1{font-size:clamp(1.6rem,4vw,2.2rem);font-weight:700;letter-spacing:-.02em;
background:linear-gradient(100deg,var(--givre),var(--cristal) 55%,var(--cristal2));-webkit-background-clip:text;background-clip:text;color:transparent}
.meta{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.tag{font-size:.75rem;font-weight:600;color:var(--doux);border:1px solid var(--trait);border-radius:999px;padding:3px 10px;background:var(--verre)}
.tag.horde{color:var(--rouge);border-color:rgba(255,138,122,.3)}
.tag.live{color:var(--vert);border-color:rgba(94,227,166,.3)}
.tag.live::before{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--vert);margin-right:6px;vertical-align:1px;box-shadow:0 0 6px var(--vert)}
.cta,button{font-family:var(--f-titre);font-weight:600;font-size:.88rem;color:var(--nuit);background:linear-gradient(135deg,var(--givre),var(--cristal));
padding:10px 16px;border:0;border-radius:12px;box-shadow:0 6px 24px rgba(95,216,245,.25);white-space:nowrap;cursor:pointer}
a:focus-visible,button:focus-visible,select:focus-visible,input:focus-visible,textarea:focus-visible{outline:2px solid var(--cristal);outline-offset:2px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}
.stat{padding:16px 18px;display:flex;flex-direction:column;gap:2px}
.stat b{font-family:var(--f-titre);font-size:1.9rem;font-weight:600;letter-spacing:-.02em}
.stat span{color:var(--doux);font-size:.8rem;font-weight:500}
.stat em{font-style:normal;font-size:.75rem;color:var(--vert);font-weight:600}
@media (max-width:680px){.stats{grid-template-columns:repeat(2,1fr)}}
.p60{padding:18px;display:grid;grid-template-columns:auto 1fr;gap:18px;align-items:center;
background:linear-gradient(120deg,rgba(240,195,90,.12),rgba(240,195,90,.02) 60%),var(--verre);border-color:rgba(240,195,90,.3)}
.p60 h3{font-size:1rem;color:var(--or);font-weight:600;line-height:1.25}
.p60 h3 small{display:block;font-family:var(--f-corps);color:var(--doux);font-size:.75rem;font-weight:500}
.p60 .liste{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.heros{display:flex;align-items:center;gap:10px;background:rgba(7,11,20,.45);border:1px solid var(--trait);border-radius:12px;padding:10px 12px;min-width:0}
.heros .r{font-family:var(--f-titre);font-weight:700;color:var(--or);font-size:.9rem;min-width:22px}
.heros div,.e div{display:flex;flex-direction:column;min-width:0}
.heros b,.e b{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600}
.heros small{color:var(--doux);font-size:.74rem}
@media (max-width:720px){.p60{grid-template-columns:1fr}.p60 .liste{grid-template-columns:1fr}}
.paliers{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}
.palier{padding:14px;display:flex;flex-direction:column;gap:8px;min-width:0}
.palier h3{font-size:.72rem;text-transform:uppercase;letter-spacing:.1em;color:var(--doux);font-family:var(--f-corps);font-weight:700}
.palier h3 b{font-family:var(--f-titre);font-size:1.4rem;color:var(--texte);margin-left:4px}
.e{display:grid;grid-template-columns:18px 1fr;gap:8px;align-items:start;font-size:.86rem}
.e .m{width:18px;height:18px;border-radius:50%;margin-top:2px;display:grid;place-items:center;font:700 .62rem var(--f-titre);color:var(--nuit)}
.m1{background:var(--or)}.m2{background:var(--argent)}.m3{background:var(--bronze)}
.e small{color:var(--pale);font-size:.72rem}
.vide{color:var(--pale);font-size:.82rem}
@media (max-width:860px){.paliers{grid-template-columns:repeat(2,1fr)}}
.barre-outils{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between}
select,input,textarea{background:var(--nuit2);color:var(--texte);border:1px solid var(--trait);border-radius:10px;padding:8px 10px;font:500 .88rem var(--f-corps)}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;min-width:640px}
th,td{padding:10px 12px;text-align:left;font-size:.88rem;white-space:nowrap}
th{color:var(--pale);font-weight:700;font-size:.7rem;text-transform:uppercase;letter-spacing:.09em;border-bottom:1px solid var(--trait)}
tbody tr+tr td{border-top:1px solid rgba(148,196,255,.06)}
tbody tr:hover{background:var(--verre2)}
td.rang{color:var(--pale);font-weight:700;width:36px}
td.nom{font-weight:700}
.joueur{font:500 .78rem var(--f-corps);color:var(--doux);margin-left:6px;text-decoration:none;white-space:nowrap}
.rang-guilde{color:var(--doux);font-size:.85rem;white-space:nowrap}
a.joueur:hover{color:var(--cristal);text-decoration:underline}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:8px;vertical-align:1px}
.niv{display:inline-grid;place-items:center;min-width:36px;padding:3px 8px;border-radius:8px;font:700 .9rem var(--f-titre);background:var(--verre2);border:1px solid var(--trait)}
.niv.max{color:var(--nuit);background:linear-gradient(135deg,#ffe29a,var(--or));border-color:transparent}
.barre{background:rgba(148,196,255,.08);border-radius:99px;height:6px;width:110px;overflow:hidden}
.barre i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,var(--cristal2),var(--cristal))}
.barre i.max{background:linear-gradient(90deg,#ffe29a,var(--or))}
.gain{color:var(--vert);font-weight:700;font-size:.82rem;background:rgba(94,227,166,.1);border-radius:6px;padding:2px 6px}
.instances{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.instance{padding:16px;display:flex;flex-direction:column;gap:12px;min-width:0}
.instance h3{font-size:1.05rem;font-weight:600}
.compte-boss{color:var(--doux);font-size:.85rem}.compte-boss b{color:var(--texte);font-family:var(--f-titre);font-size:1.1rem}
.compte-boss.fini b{color:var(--or)}
.barre.large{width:100%}
ul.boss-grille{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.boss{display:flex;flex-direction:column;gap:6px;padding:8px;border-radius:12px;background:rgba(7,11,20,.45);border:1px solid var(--trait);min-width:0}
.boss-tete{display:flex;gap:9px;align-items:center;min-width:0}
.boss-tete b{font-size:.82rem;font-weight:600;line-height:1.25;overflow-wrap:break-word;min-width:0}
.boss-ic{flex:0 0 40px;width:40px;height:40px;border-radius:10px;overflow:hidden;display:grid;place-items:center;
background:var(--nuit2);border:1px solid var(--trait2);filter:grayscale(1) brightness(.6);position:relative}
.boss-ic::before{content:attr(data-initiale);font:700 1.1rem var(--f-titre);color:var(--doux);position:absolute}
.boss-ic img{width:100%;height:100%;display:block;position:relative}
.boss.tue{border-color:rgba(240,195,90,.35);background:linear-gradient(135deg,rgba(240,195,90,.1),rgba(7,11,20,.45) 70%)}
.boss.tue .boss-ic{filter:none;border-color:rgba(240,195,90,.6);box-shadow:0 0 10px rgba(240,195,90,.25)}
.boss:not(.tue) .boss-tete b{color:var(--doux)}
.boss-stats{display:flex;flex-direction:column;font-size:.72rem;color:var(--doux);line-height:1.35}
.boss-stats>span{white-space:nowrap}
.boss-stats .pas-tue{color:var(--pale);white-space:normal}
@media (max-width:860px){.instances{grid-template-columns:1fr}}
.fil-carte{padding:18px}
ul.fil{list-style:none;margin:0;padding:0}
ul.fil li{display:grid;grid-template-columns:44px 1fr auto;gap:12px;align-items:center;padding:8px 0;font-size:.88rem}
ul.fil li+li{border-top:1px solid rgba(148,196,255,.06)}
ul.fil .nv{font:700 .85rem var(--f-titre);text-align:center;border-radius:8px;padding:3px 0;background:var(--verre2)}
ul.fil .nv.max{background:linear-gradient(135deg,#ffe29a,var(--or));color:var(--nuit)}
ul.fil small{color:var(--pale);font-size:.75rem}
footer{color:var(--pale);font-size:.78rem;display:flex;align-items:center;gap:10px}
footer img{width:16px;opacity:.7}
.formulaire{padding:22px;display:flex;flex-direction:column;gap:16px;max-width:560px}
.formulaire label{display:flex;flex-direction:column;gap:6px;font-weight:600;font-size:.88rem}
.formulaire small{color:var(--doux);font-weight:500;overflow-wrap:anywhere}
.msg{padding:10px 14px;border-radius:10px;font-size:.9rem;border:1px solid}
.ok{color:var(--vert);background:rgba(94,227,166,.08);border-color:rgba(94,227,166,.3)}
.err{color:var(--rouge);background:rgba(255,138,122,.08);border-color:rgba(255,138,122,.3)}
.actions,.boutons{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.cta.sec,button.sec{background:transparent;color:var(--texte);border:1px solid var(--trait2);box-shadow:none}
.formulaire form{display:flex;flex-direction:column;gap:12px}
.formulaire h2{margin:0}
.formulaire p{margin:0}
.formulaire a:not(.cta){color:var(--cristal)}
.bloc{padding:20px 22px;display:flex;flex-direction:column;gap:14px;min-width:0}
.bloc>p,.bloc form p{margin:0}
.bloc label{display:flex;flex-direction:column;gap:6px;font-weight:600;font-size:.88rem}
.bloc small,.bloc .aide{color:var(--doux);font-size:.8rem;font-weight:500;overflow-wrap:anywhere}
.bloc form{display:flex;flex-direction:column;gap:12px}
.bloc-tete{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;
padding-bottom:12px;border-bottom:1px solid var(--trait)}
.bloc-tete h2 .ic{display:inline-grid;place-items:center;width:28px;height:28px;border-radius:9px;background:var(--verre2);
border:1px solid var(--trait);font-size:.9rem}
.grille2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media (max-width:760px){.grille2{grid-template-columns:1fr}}
.infos{display:grid;grid-template-columns:auto 1fr;gap:8px 14px;margin:0;font-size:.9rem}
.infos dt{color:var(--doux);font-weight:500}.infos dd{margin:0;font-weight:600;overflow-wrap:anywhere}
.puce{display:inline-block;font-size:.7rem;font-weight:700;letter-spacing:.02em;border-radius:999px;padding:2px 8px;
border:1px solid var(--trait);color:var(--doux);background:var(--verre);white-space:nowrap}
.puce.verifie{color:var(--vert);border-color:rgba(94,227,166,.3)}
.puce.admin{color:var(--or);border-color:rgba(240,195,90,.35)}
.ligne{display:flex;gap:8px;align-items:stretch;flex-wrap:wrap}.ligne input{flex:1 1 200px;min-width:0}
.persos,.bloc form.persos{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px}
.perso{--c:#8a9ab5;display:flex;align-items:center;gap:12px;padding:10px 12px;border-radius:14px;min-width:0;text-align:left;
background:linear-gradient(90deg,color-mix(in srgb,var(--c) 14%,transparent),transparent 70%),rgba(7,11,20,.45);
border:1px solid color-mix(in srgb,var(--c) 30%,transparent);border-left:3px solid var(--c);color:var(--texte);font:inherit}
.embleme{flex:0 0 auto;display:grid;place-items:center;width:38px;height:38px;border-radius:11px;
background:color-mix(in srgb,var(--c) 22%,var(--nuit2));border:1px solid color-mix(in srgb,var(--c) 55%,transparent);
box-shadow:0 0 14px color-mix(in srgb,var(--c) 25%,transparent)}
.embleme svg{width:22px;height:22px;fill:none;stroke:var(--c);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.embleme.mini{width:26px;height:26px;border-radius:8px}.embleme.mini svg{width:15px;height:15px}
.ic-off{display:inline-block;width:1.75em;height:1.75em;border-radius:6px;vertical-align:-.55em;margin-right:.45em;
 border:1px solid rgba(232,200,120,.55);box-shadow:0 1px 2px rgba(0,0,0,.4);object-fit:cover}
.ic-off.embleme{width:38px;height:38px;border-radius:11px;margin:0;border-color:color-mix(in srgb,var(--c) 55%,transparent)}
.ic-off.mini{width:26px;height:26px;border-radius:8px;margin:0;vertical-align:middle}
.perso-id{display:flex;flex-direction:column;min-width:0;flex:1}
.perso-id b{font-family:var(--f-titre);font-weight:600;color:var(--c);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.perso-id small{color:var(--doux);font-size:.76rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.perso .niv{font-size:.8rem;min-width:30px;padding:2px 6px}
.perso form{margin:0}
.retirer{display:grid;place-items:center;width:28px;height:28px;padding:0;border-radius:8px;font-size:1rem;line-height:1}
button.perso{cursor:pointer;box-shadow:none;white-space:normal;transition:transform .12s,border-color .12s}
button.perso:hover{transform:translateY(-1px);border-color:var(--c)}
button.perso .plus{font:700 1.1rem var(--f-titre);color:var(--c);opacity:.8}
.vide-etat{padding:18px;border:1px dashed var(--trait2);border-radius:14px;color:var(--doux);font-size:.88rem;text-align:center}
.recherche{width:220px;max-width:100%}
.filtres{display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end}
@media (max-width:600px){.recherche,.filtres{width:100%}.filtres>*{flex:1}}
.bloc .table-wrap{margin:0 -22px;padding:0 22px}
.bloc table{min-width:700px}
a.lien-perso{color:inherit}a.lien-perso:hover{text-decoration:underline}
.cta.fiche{padding:4px 10px;font-size:.75rem}
.identite{padding:16px 18px;font-size:1rem}.identite .perso-id b{font-size:1.25rem}
.identite .perso-id small{font-size:.85rem;white-space:normal}
.niv.gros{font-size:1.3rem;min-width:56px;padding:6px 10px}
.paliers.perso6{grid-template-columns:repeat(6,1fr)}
@media (max-width:860px){.paliers.perso6{grid-template-columns:repeat(3,1fr)}}
@media (max-width:520px){.paliers.perso6{grid-template-columns:repeat(2,1fr)}}
.palier.non{opacity:.5}
.palier .quand{font-size:.8rem}.palier .rang-palier{font-weight:700;font-size:.85rem}
.palier .duree{color:var(--doux);font-size:.75rem}
td .persoligne{display:flex;align-items:center;gap:10px}
td .persoligne b{font-family:var(--f-titre);font-weight:600;color:var(--c)}
td .persoligne small{color:var(--doux);font-size:.74rem;display:block;font-weight:500}
.danger{border-color:rgba(255,138,122,.3);background:linear-gradient(120deg,rgba(255,138,122,.07),transparent 60%),var(--verre)}
button.danger-btn{background:linear-gradient(135deg,#ffc2b8,var(--rouge));box-shadow:0 6px 24px rgba(255,138,122,.2)}
.puces{display:flex;flex-wrap:wrap;gap:6px}
.ligne-form,.bloc form.ligne-form{display:flex;flex-direction:row;gap:6px;align-items:center}
.puce.exclu{color:var(--alerte);border-color:rgba(255,180,84,.35)}
tr.exclu td:first-child,tr.exclu td:nth-child(2){opacity:.55}
.contribs{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.courbe-carte{position:relative}
.courbe{width:100%;min-height:240px}
.courbe svg{display:block;overflow:visible}
.courbe .grille{stroke:rgba(148,196,255,.1);stroke-width:1}
.courbe .axe{fill:var(--pale);font:500 11px var(--f-corps)}
.courbe .etiquette{fill:var(--texte);font:600 11.5px var(--f-corps)}
.courbe .aujourdhui{stroke:rgba(148,196,255,.25);stroke-width:1}
.courbe .reticule{stroke:var(--givre);stroke-width:1;opacity:.55}
.courbe .vide-courbe{fill:var(--doux);font:500 14px var(--f-corps)}
.legende{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:.78rem;color:var(--doux)}
.legende span{display:inline-flex;align-items:center;gap:6px}
.legende i.trait{display:inline-block;width:14px;height:3px;border-radius:2px}
.legende i.bande{display:inline-block;width:14px;height:10px;border-radius:3px}
.infobulle{position:absolute;z-index:2;pointer-events:none;background:rgba(7,11,20,.96);border:1px solid var(--trait2);
border-radius:10px;padding:8px 10px;font-size:.78rem;color:var(--doux);box-shadow:0 10px 30px rgba(0,0,0,.45);min-width:150px}
.infobulle>b{display:block;color:var(--texte);font-family:var(--f-titre);font-weight:600;margin-bottom:4px}
.infobulle div{display:flex;align-items:center;gap:6px;white-space:nowrap}
.infobulle i{display:inline-block;width:12px;height:3px;border-radius:2px;flex:0 0 auto}
.infobulle strong{color:var(--texte);font-variant-numeric:tabular-nums}
.donnees summary{cursor:pointer;color:var(--doux);font-size:.82rem}
.donnees .table-wrap{max-height:280px;overflow:auto;margin-top:8px}
.donnees table{min-width:520px}
@media (max-width:720px){.contribs{grid-template-columns:1fr}}
.contrib{display:flex;align-items:center;gap:12px;padding:14px 16px;min-width:0}
.contrib .m{flex:0 0 auto;width:30px;height:30px;border-radius:50%;display:grid;place-items:center;font:700 .85rem var(--f-titre);color:var(--nuit)}
.contrib div{display:flex;flex-direction:column;min-width:0}
.contrib>div>b{font-family:var(--f-titre);font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.contrib>div>b a{color:var(--texte)}.contrib>div>b a:hover{color:var(--cristal)}
.contrib small{color:var(--doux);font-size:.78rem}.contrib small b{color:var(--texte)}
/* Accueil (v1.22.0) */
.or{color:var(--or)}.alerte{color:var(--alerte)}
.accueil-bas{display:flex;flex-wrap:wrap;gap:24px;align-items:flex-start}
.activite-carte{flex:999 1 520px;min-width:0}
.activite-carte .bloc-tete small{color:var(--doux);font-size:.78rem}
ul.fil li{grid-template-columns:var(--c1,44px) minmax(0,1fr) auto}
ul.fil.activite{--c1:62px}
ul.fil .type{font:700 .64rem var(--f-corps);text-transform:uppercase;letter-spacing:.06em;text-align:center;border-radius:999px;padding:3px 0}
.t-niveau{color:var(--vert);background:rgba(94,227,166,.12)}.t-boss{color:var(--or);background:rgba(240,195,90,.12)}
.t-raid{color:var(--cristal);background:rgba(95,216,245,.12)}.t-loot{color:#c58cf2;background:rgba(163,53,238,.16)}
.explorer{flex:1 1 280px;min-width:0;display:flex;flex-direction:column;gap:12px}
a.raccourci{display:flex;flex-direction:column;gap:6px;padding:14px 16px;color:var(--texte);transition:border-color .12s}
a.raccourci:hover{border-color:rgba(95,216,245,.45)}
.r-titre{display:flex;justify-content:space-between;font:600 1rem var(--f-titre)}.r-titre::after{content:"→";color:var(--cristal)}
.r-desc{font-size:.82rem;color:var(--doux)}.r-info{font-size:.86rem}
.raccourci ol{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:4px;font-size:.86rem}
.raccourci ol .m{display:inline-grid;place-items:center;width:18px;height:18px;border-radius:50%;font:700 .62rem var(--f-titre);color:var(--nuit);margin-right:4px}
.raccourci ol small{color:var(--pale)}
@media (max-width:640px){ul.fil li{grid-template-columns:var(--c1,44px) minmax(0,1fr);row-gap:2px}ul.fil li>small{grid-column:2}}
/* Métiers (v1.16.0) */
[hidden]{display:none!important}
.onglets{display:flex;flex-wrap:wrap;gap:6px}
.onglets button{background:var(--verre);color:var(--texte);border:1px solid var(--trait);box-shadow:none;padding:7px 12px;font-size:.82rem}
.onglets button small{color:var(--doux);font:500 .72rem var(--f-corps);margin-left:4px}
.onglets button[aria-selected=true]{background:linear-gradient(135deg,var(--givre),var(--cristal));color:var(--nuit);border-color:transparent}
.onglets button[aria-selected=true] small{color:var(--nuit)}
.recherche-metiers{flex:1 1 220px;max-width:340px;background:rgba(7,11,20,.6);color:var(--texte);border:1px solid var(--trait2);
border-radius:12px;padding:9px 12px;font:500 .9rem var(--f-corps)}
.recettes{display:flex;flex-direction:column;gap:8px}
.recette{display:grid;grid-template-columns:36px 1fr;gap:12px;align-items:start;padding:10px 12px;border:1px solid var(--trait);
border-radius:12px;background:rgba(7,11,20,.35);min-width:0}
.ic-objet{width:36px;height:36px;border-radius:7px;border:1px solid var(--q,var(--trait2));display:block;background:var(--nuit2)}
.ic-objet.petite{width:22px;height:22px;border-radius:5px;flex:0 0 auto}
.r-corps{display:flex;flex-direction:column;gap:6px;min-width:0}
.r-nom{font-weight:600;overflow-wrap:anywhere}.r-nom:hover{text-decoration:underline}
.r-nom small,.r-sous{color:var(--doux);font-weight:500;font-size:.76rem}
.artisans{display:flex;flex-wrap:wrap;gap:6px}
.artisan{--c:#8a9ab5;display:inline-flex;align-items:center;gap:6px;font-size:.78rem;font-weight:600;color:var(--c);
border:1px solid color-mix(in srgb,var(--c) 35%,transparent);border-radius:999px;padding:2px 9px;background:rgba(7,11,20,.5)}
.artisan .num{color:var(--doux);font-weight:500}
.artisan .puce{font-size:.66rem;padding:0 6px}
.recette details summary,.metier details summary{cursor:pointer;color:var(--doux);font-size:.78rem}
.recette details ul{margin:4px 0 0;padding-left:18px;color:var(--doux);font-size:.8rem}
.titre-metier{display:none;font-size:1rem}
.cherche .titre-metier{display:block}
.metiers-perso{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px}
.metier{display:flex;flex-direction:column;gap:8px;padding:12px 14px;border:1px solid var(--trait);border-radius:12px;background:rgba(7,11,20,.35);min-width:0}
.metier .m-tete{display:flex;justify-content:space-between;gap:8px;align-items:baseline}
.metier .m-tete b{font-family:var(--f-titre);font-weight:600}
.metier .barre{width:100%}
.metier.secondaire{padding:10px 12px}
.recettes-perso{list-style:none;margin:6px 0 0;padding:0;display:flex;flex-direction:column;gap:5px;max-height:360px;overflow:auto}
.recettes-perso li{display:flex;align-items:center;gap:8px;font-size:.84rem;min-width:0;flex-wrap:wrap}
/* Raids (v1.19.0) */
.recette{position:relative}
.bloc form.suppr{position:absolute;top:10px;right:10px}
.artisan form{margin:0}.artisan .retirer{width:18px;height:18px;font-size:.75rem;border-radius:6px}
.bloc form.ajout-boss input[name=nom]{flex:1 1 220px;min-width:0}
.bloc form.boss-loot select{padding:3px 8px;font-size:.76rem;max-width:100%}
details.rclc{margin-top:14px}details.rclc summary{cursor:pointer;font-weight:600}
details.rclc textarea{width:100%;box-sizing:border-box;font:500 .78rem ui-monospace,monospace;resize:vertical}
.case{display:inline-flex;align-items:center;gap:6px;font-size:.88rem;color:var(--doux)}
.bloc .case label{display:inline;font-weight:500}
</style>
"""

PIED = """<footer><img src="logo.png?v={{ version }}" alt="">{{ guilde }} · <a href="contribuer">Envoyer mes données</a> · v{{ version }}</footer>"""

# En-tête de toutes les pages (v1.22.0) : barre de navigation commune ; bannière sur l'accueil seulement.
# `nav_actif`, `ariane`, `est_admin` viennent de contexte() (endpoint de la requête).
CADENAS = ('<svg class="cadenas" viewBox="0 0 24 24" role="img" aria-label="connexion requise">'
           '<rect x="5" y="11" width="14" height="10" rx="2"></rect><path d="M8 11V7a4 4 0 0 1 8 0v4"></path></svg>')
ENTETE = """<header class="{{ 'accueil' if nav_actif == 'accueil' else 'compact' }}">
{% if nav_actif == 'accueil' %}<div class="tete"><div class="logo"><img src="logo.png?v={{ version }}" alt="Logo {{ guilde }}"></div>
<div class="titre"><h1>{{ guilde }}</h1>
<div class="meta"><span class="tag horde">Horde</span><span class="tag">WoW Forever · PvE</span>
{% if maj %}<span class="tag live">Mis à jour {{ maj }}</span>{% endif %}</div></div></div>{% endif %}
<nav class="barre-nav" aria-label="Navigation principale">
{% if nav_actif != 'accueil' %}<a class="marque" href="./"><img src="logo.png?v={{ version }}" alt="">{{ guilde }}</a>{% endif %}
<div class="onglets-nav">{% for cle, lien, nom in navigation %}{% if cle not in onglets_connectes or discord_actif %}
<a href="{{ lien }}"{% if nav_actif == cle %} aria-current="page"{% endif %}>{{ nom }}{% if cle in onglets_connectes and not session.discord %}""" + CADENAS + """{% endif %}</a>{% endif %}{% endfor %}</div>
{% if session.discord %}<details class="compte{{ ' actif' if nav_actif == 'compte' }}"><summary aria-label="Menu du compte de {{ session.discord.nom }}">
<span class="avatar" aria-hidden="true">{{ session.discord.nom[:1]|upper }}</span><span class="nom">{{ session.discord.nom }}</span>
<svg class="chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg></summary>
<div class="menu-compte"><a href="moi">Mon compte</a><a href="contribuer">Envoyer mes données</a>
{% if est_admin() %}<a class="admin" href="admin">Administration</a>{% endif %}<hr><a class="sortie" href="deconnexion">Déconnexion</a></div></details>
{% elif discord_actif %}<a class="cta sec connexion" href="{{ url_connexion() }}">Connexion<span class="long"> Discord</span></a>
{% else %}<a class="cta sec connexion" href="contribuer">Envoyer mes données</a>{% endif %}
</nav></header>
{% if nav_actif != 'accueil' %}<div class="titre-bloc">{% if ariane %}<nav class="ariane" aria-label="Fil d'Ariane">{% for lien, nom in ariane %}<a href="{{ lien }}">{{ nom }}</a><span aria-hidden="true">›</span>{% endfor %}
<span aria-current="page">{{ titre }}</span></nav>{% endif %}
<h1 class="titre-page{{ ' cache' if titre_cache }}">{{ titre }}</h1></div>{% endif %}
<script>document.addEventListener("click",function(e){document.querySelectorAll("details.compte[open]").forEach(function(d){
 if(!d.contains(e.target))d.open=false;});});</script>"""

COURBE_JS = """// ---------- Courbe de progression (SVG dessiné à la main, aucune bibliothèque) ----------
(function(){
 var D=JSON.parse(document.getElementById("donnees-courbe").textContent),
  boite=document.getElementById("courbe"),bulle=document.getElementById("infobulle"),NS="http://www.w3.org/2000/svg",
  MOIS=["janv.","févr.","mars","avr.","mai","juin","juil.","août","sept.","oct.","nov.","déc."],
  JOUR=864e5,t0=Date.parse(D.debut),t1=Date.parse(D.fin),CRISTAL="#5fd8f5";
 function el(n,a,p){var e=document.createElementNS(NS,n);for(var k in a)e.setAttribute(k,a[k]);if(p)p.appendChild(e);return e;}
 function txt(n,a,t,p){var e=el(n,a,p);e.textContent=t;return e;}
 function date(i){return new Date(t0+i*JOUR);}
 function court(d){return d.getUTCDate()+" "+MOIS[d.getUTCMonth()];}
 function fr(v){return v===""?"":String(Math.round(v*10)/10).replace(".",",");}
 var series=[{nom:"Moyenne",cle:"moyenne",couleur:CRISTAL,epais:2.5},{nom:"Plus haut niveau",cle:"max",couleur:"#8a9ab5",epais:1.5}];
 // Légende : clés en trait, texte en couleur de texte
 var leg=document.getElementById("legende");
 function cle(nom,couleur,bande){var s=document.createElement("span");var k=document.createElement("i");
  k.className=bande?"bande":"trait";k.style.background=couleur;s.appendChild(k);s.appendChild(document.createTextNode(nom));leg.appendChild(s);}
 cle("Moyenne",CRISTAL);cle("50 % des membres (Q1–Q3)","rgba(95,216,245,.35)",true);cle("Plus haut niveau","#8a9ab5");
 D.persos.forEach(function(p){cle(p.nom,p.couleur);});
 function dessiner(){
  boite.textContent="";var L=boite.clientWidth,H=L<560?240:320,g={h:14,d:D.persos.length&&D.persos.length<=4?84:18,b:30,gauche:34};
  var svg=el("svg",{width:L,height:H,viewBox:"0 0 "+L+" "+H},boite),W=L-g.gauche-g.d,Hh=H-g.h-g.b;
  function X(i){return g.gauche+(t0+i*JOUR-t0)/(t1-t0)*W;}
  function Y(v){return g.h+Hh-(v/60)*Hh;}
  for(var v=0;v<=60;v+=10){el("line",{x1:g.gauche,x2:g.gauche+W,y1:Y(v),y2:Y(v),"class":"grille"},svg);
   txt("text",{x:g.gauche-8,y:Y(v)+4,"text-anchor":"end","class":"axe"},v,svg);}
  var nb=Math.round((t1-t0)/JOUR),pas=7*Math.max(1,Math.ceil(60/(W/(nb/7))));
  for(var i=0;i<=nb;i+=pas){el("line",{x1:X(i),x2:X(i),y1:g.h+Hh,y2:g.h+Hh+4,"class":"grille"},svg);
   txt("text",{x:X(i),y:H-8,"text-anchor":"middle","class":"axe"},court(date(i)),svg);}
  var n=D.jours.length;
  if(!n||!D.n.some(function(x){return x>0;})){
   txt("text",{x:g.gauche+W/2,y:g.h+Hh/2,"text-anchor":"middle","class":"vide-courbe"},
    n?"Pas encore de données.":"La courbe démarre le 4 novembre, veille du lancement.",svg);return;}
  // Aujourd'hui
  el("line",{x1:X(n-1),x2:X(n-1),y1:g.h,y2:g.h+Hh,"class":"aujourdhui"},svg);
  // Bande Q1–Q3
  var haut=[],bas=[];for(var i=0;i<n;i++)if(D.q1[i]!==null){haut.push(X(i)+","+Y(D.q3[i]));bas.unshift(X(i)+","+Y(D.q1[i]));}
  if(haut.length>1)el("polygon",{points:haut.concat(bas).join(" "),fill:CRISTAL,"fill-opacity":.13},svg);
  function ligne(vals,couleur,epais){var d="",lev=true;vals.forEach(function(v,i){if(v===null){lev=true;return;}
   d+=(lev?"M":"L")+X(i).toFixed(1)+" "+Y(v).toFixed(1);lev=false;});
   return el("path",{d:d,fill:"none",stroke:couleur,"stroke-width":epais,"stroke-linejoin":"round","stroke-linecap":"round"},svg);}
  ligne(D.max,"#8a9ab5",1.5);ligne(D.moyenne,CRISTAL,2.5);
  // Personnages du joueur connecté : trait couleur de classe, point final cerclé, étiquette
  var etiquettes=[];
  D.persos.forEach(function(p){ligne(p.niveaux,p.couleur,2);var j=-1;p.niveaux.forEach(function(v,i){if(v!==null)j=i;});
   if(j<0)return;el("circle",{cx:X(j),cy:Y(p.niveaux[j]),r:4.5,fill:p.couleur,stroke:"#0c1322","stroke-width":2},svg);
   etiquettes.push({x:X(j)+8,y:Y(p.niveaux[j])+4,t:p.nom+" · "+p.niveaux[j]});});
  if(D.persos.length<=4){etiquettes.sort(function(a,b){return a.y-b.y;});
   etiquettes.forEach(function(e,k){if(k&&e.y-etiquettes[k-1].y<13)e.y=etiquettes[k-1].y+13;
    txt("text",{x:e.x,y:e.y,"class":"etiquette"},e.t,svg);});}
  // Survol : réticule + infobulle avec toutes les séries du jour
  var reticule=el("line",{y1:g.h,y2:g.h+Hh,"class":"reticule",visibility:"hidden"},svg),
   zone=el("rect",{x:g.gauche,y:g.h,width:W,height:Hh,fill:"transparent",tabindex:0},svg);
  function montrer(i){i=Math.max(0,Math.min(n-1,i));reticule.setAttribute("x1",X(i));reticule.setAttribute("x2",X(i));
   reticule.setAttribute("visibility","visible");bulle.textContent="";
   var t=document.createElement("b");t.textContent=court(date(i))+" · "+D.n[i]+" membre"+(D.n[i]>1?"s":"");bulle.appendChild(t);
   function rang(nom,v,couleur){if(v===null||v===undefined)return;var r=document.createElement("div");
    var k=document.createElement("i");k.style.background=couleur;r.appendChild(k);
    var s=document.createElement("strong");s.textContent=fr(v);r.appendChild(s);
    r.appendChild(document.createTextNode(" "+nom));bulle.appendChild(r);}
   D.persos.forEach(function(p){rang(p.nom,p.niveaux[i],p.couleur);});
   rang("moyenne",D.moyenne[i],CRISTAL);rang("médiane",D.mediane[i],"rgba(95,216,245,.5)");
   if(D.q1[i]!==null)rang("50 % des membres entre "+fr(D.q1[i])+" et "+fr(D.q3[i]),"","rgba(95,216,245,.35)");
   rang("plus haut",D.max[i],"#8a9ab5");rang("plus bas",D.min[i],"#5d6b85");
   bulle.hidden=false;var bx=X(i)+14,lb=bulle.offsetWidth;if(bx+lb>L)bx=X(i)-14-lb;
   bulle.style.left=(boite.offsetLeft+Math.max(0,bx))+"px";bulle.style.top=(boite.offsetTop+g.h+8)+"px";}
  function cacher(){reticule.setAttribute("visibility","hidden");bulle.hidden=true;}
  function indice(ev){var r=svg.getBoundingClientRect();return Math.round((ev.clientX-r.left-g.gauche)/W*(t1-t0)/JOUR);}
  zone.addEventListener("pointermove",function(ev){montrer(indice(ev));});
  zone.addEventListener("pointerleave",cacher);
  var focus=n-1;zone.addEventListener("focus",function(){montrer(focus);});zone.addEventListener("blur",cacher);
  zone.addEventListener("keydown",function(ev){if(ev.key==="ArrowLeft")focus=Math.max(0,focus-1);
   else if(ev.key==="ArrowRight")focus=Math.min(n-1,focus+1);else return;ev.preventDefault();montrer(focus);});
 }
 dessiner();var att;window.addEventListener("resize",function(){clearTimeout(att);att=setTimeout(dessiner,120);});
})();
"""

RECETTE = """{% macro lien_recette(r, petite=False) -%}
<a class="r-nom" href="{{ r.wowhead }}" target="_blank" rel="noopener" style="color:{{ r.couleur }}">{{ r.titre }}{% if r.quantite > 1 %} <small>×{{ r.quantite }}</small>{% endif %}</a>
{%- endmacro %}
{% macro icone_recette(r, petite=False) -%}
{% if r.icone %}<img class="ic-objet{{ ' petite' if petite }}" style="--q:{{ r.couleur }}" src="icone/{{ r.icone }}.jpg" alt="" loading="lazy" width="36" height="36">
{%- else %}<span class="ic-objet{{ ' petite' if petite }}" style="--q:{{ r.couleur }}"></span>{% endif %}
{%- endmacro %}"""

# Infobulles Wowhead au survol des liens (sans renommer les liens ni ajouter d'icônes : le site a les siennes).
WOWHEAD_JS = """<script>const whTooltips = {colorLinks: false, iconizeLinks: false, renameLinks: false};</script>
<script src="https://wow.zamimg.com/js/tooltips.js" async></script>"""

# Pages publiques (v1.22.0) : l'ancienne page unique est découpée en Accueil, Membres, Progression et Statistiques.
ACCUEIL = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ guilde }}</title>""" + STYLE + WOWHEAD_JS + """</head><body><div class="page">
""" + ENTETE + """
<section class="sec" id="progression-raids">
<h2>Progression en raid <small><a href="raids">tous les raids</a></small></h2>
<div class="instances">
{% for i in progression %}<div class="carte instance">
<div class="bloc-tete"><h3>{{ i.instance }}</h3><span class="compte-boss{{ ' fini' if i.tues == i.total }}"><b class="num">{{ i.tues }}</b>/{{ i.total }} boss</span></div>
<div class="barre large"><i class="{{ 'max' if i.tues == i.total }}" style="width:{{ (i.tues / i.total * 100)|round|int }}%"></i></div>
<ul class="boss-grille">
{% for b in i.boss %}<li class="boss{{ ' tue' if b.kills else '' }}" title="{{ b.nom }}{% if b.wipes %} — {{ b.wipes }} wipe{{ 's' if b.wipes > 1 }}{% endif %}">
<div class="boss-tete"><span class="boss-ic" data-initiale="{{ b.nom[:1] }}"><img src="icone/boss/{{ b.encounter }}.jpg?v={{ version }}" alt="" width="56" height="56" loading="lazy" onerror="this.remove()"></span>
<b>{{ b.nom }}</b></div>
<div class="boss-stats">{% if b.kills %}<span><span class="num">{{ b.kills }}</span> kill{{ 's' if b.kills > 1 }}</span>
<span>1ᵉʳ : {{ date_courte(b.premier) }}</span>{% if b.kills > 1 %}<span>Dernier : {{ date_courte(b.dernier) }}</span>{% endif %}
{% else %}<span class="pas-tue">Pas encore tué{% if b.wipes %} · {{ b.wipes }} wipe{{ 's' if b.wipes > 1 }}{% endif %}</span>{% endif %}</div></li>
{% endfor %}</ul></div>
{% endfor %}</div>
</section>

<section class="stats">
 <div class="carte stat"><span>Membres suivis</span><b class="num">{{ persos|length }}</b><em>{{ actifs }} actif{{ "s" if actifs > 1 }} en 24 h</em></div>
 <div class="carte stat"><span>Niveau 60</span><b class="num">{{ nb60 }}</b><em>niveau moyen {{ moyenne }}</em></div>
 <div class="carte stat"><span>Boss vaincus</span><b class="num">{{ boss_tues }}<small>/{{ boss_total }}</small></b><em>{% if dernier_boss %}dernier : {{ dernier_boss.boss }}, {{ date_fil(dernier_boss.date)[:5] }}{% else %}&nbsp;{% endif %}</em></div>
 <div class="carte stat"><span>Raids ce mois-ci</span><b class="num">{{ raids_mois }}</b><em>{% if dernier_raid %}dernier : {{ date_courte(dernier_raid.date)[:5] }}{% else %}&nbsp;{% endif %}</em></div>
</section>

<div class="accueil-bas">
<section class="carte fil-carte sec activite-carte">
<div class="bloc-tete"><h2>Activité de la guilde</h2><small>boss, raids, {{ "loots, " if connecte }}niveaux</small></div>
<ul class="fil activite">
{% for a in activite %}<li><span class="type t-{{ a.type }}">{{ types_activite[a.type] }}</span>
<span>{% if a.type == "niveau" %}<b style="color:{{ couleur(a.classe) }}"><a class="lien-perso" href="perso/{{ a.nom|urlencode }}">{{ a.nom }}</a></b>
{{ "atteint le niveau 60" if a.niveau == 60 else "passe niveau " ~ a.niveau }}
{%- elif a.type == "boss" %}<b class="or">{{ a.boss }}</b> vaincu pour la première fois · <a href="raids/{{ a.raid }}">{{ a.instance }}</a>
{%- elif a.type == "raid" %}Raid <a href="raids/{{ a.id }}">{{ a.instance }}</a> : {{ a.boss_tues }}/{{ a.boss_total }} boss, {{ a.participants }} participant{{ "s" if a.participants > 1 }}
{%- else %}<b style="color:{{ couleur(a.classe) }}">{% if a.fiche %}<a class="lien-perso" href="perso/{{ a.receveur|urlencode }}">{{ a.receveur }}</a>{% else %}{{ a.receveur }}{% endif %}</b>
reçoit <a href="{{ a.objet.wowhead }}" style="color:{{ a.objet.couleur }}" data-wowhead="item={{ a.objet.id }}&amp;domain=fr.forever">{{ a.objet.titre }}</a>{{ " — " ~ a.reponse if a.reponse }}{% endif %}</span>
<small>{{ date_fil(a.date) }}</small></li>{% else %}<li><small>Rien pour l'instant.</small></li>{% endfor %}
</ul>
</section>

<aside class="explorer" aria-labelledby="explorer"><h2 id="explorer">Explorer</h2>
<a class="carte raccourci" href="membres"><span class="r-titre">Membres</span><span class="r-desc">Classement, rangs et fiche de chaque personnage</span>
{% if persos %}<ol>{% for p in persos[:3] %}<li><b class="m m{{ loop.index }}">{{ loop.index }}</b> <span style="color:{{ couleur(p.classe) }}">{{ p.nom }}</span> <small class="num">{{ p.niveau }}</small></li>{% endfor %}</ol>{% endif %}</a>
<a class="carte raccourci" href="progression"><span class="r-titre">Progression</span><span class="r-desc">Courbe de la guilde, tableau d'honneur, dernières montées</span>
<span class="r-info">Niveau moyen <b>{{ moyenne }}</b> · <span class="or">{{ nb60 }} au Panthéon du 60</span></span></a>
<a class="carte raccourci" href="stats"><span class="r-titre">Statistiques</span><span class="r-desc">Morts et meilleurs contributeurs</span>
{% if mort_un %}<span class="r-info">Le plus de morts : <b>{{ mort_un.nom }}</b> ({{ mort_un.hors_bg }})</span>{% endif %}</a>
{% if discord_actif %}<a class="carte raccourci" href="metiers"><span class="r-titre">Métiers</span><span class="r-desc">Qui sait fabriquer quoi dans la guilde{% if nb_recettes %} : {{ nb_recettes }} recettes connues{% endif %}</span>
{% if not connecte %}<span class="r-info alerte">Connexion Discord requise</span>{% endif %}</a>{% endif %}
</aside>
</div>
""" + PIED + """</div></body></html>"""

MEMBRES = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Membres — {{ guilde }}</title>""" + STYLE + """</head><body><div class="page">
""" + ENTETE + """
<section class="sec">
<div class="barre-outils"><h2>Classement <small id="compte">{{ persos|length }} membres</small></h2>
<select id="filtre" aria-label="Filtrer par classe" onchange="filtrer(this.value)"><option value="">Toutes les classes</option>
{% for cle, nom in liste_classes %}<option value="{{ cle }}">{{ nom }}</option>{% endfor %}</select></div>
<div class="carte table-wrap"><table><thead><tr><th>#</th><th>Personnage</th><th>Race</th><th>Classe</th>{% if avec_rangs %}<th>Rang</th>{% endif %}<th>Niveau</th><th>Progression</th><th>24 h</th></tr></thead><tbody>
{% for p in persos %}
<tr data-classe="{{ cle_classe(p.classe) }}"><td class="rang num">{{ loop.index }}</td>
<td class="nom" style="color:{{ couleur(p.classe) }}"><span class="dot" style="background:{{ couleur(p.classe) }}"></span><a class="lien-perso" href="perso/{{ p.nom|urlencode }}">{{ p.nom }}</a>
{%- set pr = proprios.get(p.nom) %}{% if pr %} {% if pr.discord %}<a class="joueur" href="https://discord.com/users/{{ pr.discord }}" target="_blank" rel="noopener" title="Profil Discord de {{ pr.pseudo }}">@{{ pr.pseudo }}</a>{% else %}<span class="joueur">@{{ pr.pseudo }}</span>{% endif %}{% endif %}</td>
<td>{{ p.race }}</td><td class="classe">{{ icone_perso(p.classe, p.specialisation, p.talents) }}{{ p.classe }}</td>
{% if avec_rangs %}<td class="rang-guilde">{% if p.rang is not none %}{{ rangs.get(p.rang) or "Rang " ~ p.rang }}{% endif %}</td>{% endif %}
<td><span class="niv num{{ ' max' if p.niveau == 60 else '' }}">{{ p.niveau }}</span></td>
<td><div class="barre"><i class="{{ 'max' if p.niveau == 60 else '' }}" style="width:{{ (p.niveau / 60 * 100)|round|int }}%"></i></div></td>
<td>{% if g24.get(p.nom, 0) > 0 %}<span class="gain num">+{{ g24[p.nom] }}</span>{% endif %}</td></tr>
{% else %}<tr><td colspan="{{ 8 if avec_rangs else 7 }}">Aucune donnée pour l'instant. Envoie ton fichier GuildExport.lua !</td></tr>{% endfor %}
</tbody></table></div>
</section>

""" + PIED + """</div>
<script>function filtrer(c){var n=0;document.querySelectorAll("tbody tr[data-classe]").forEach(function(tr){
 var ok=!c||tr.dataset.classe===c;tr.style.display=ok?"":"none";if(ok)n++;});
 document.getElementById("compte").textContent=n+" membre"+(n>1?"s":"");}</script></body></html>"""

PROGRESSION = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Progression — {{ guilde }}</title>""" + STYLE + """</head><body><div class="page">
""" + ENTETE + """
<section class="stats">
 <div class="carte stat"><span>Membres suivis</span><b class="num">{{ persos|length }}</b><em>{{ actifs }} actif{{ "s" if actifs > 1 }} en 24 h</em></div>
 <div class="carte stat"><span>Niveau moyen</span><b class="num">{{ moyenne }}</b><em>&nbsp;</em></div>
 <div class="carte stat"><span>Niveau 60</span><b class="num">{{ nb60 }}</b><em>&nbsp;</em></div>
 <div class="carte stat"><span>Niveaux gagnés en 24 h</span><b class="num">+{{ total24 }}</b><em>&nbsp;</em></div>
</section>

<section class="carte bloc courbe-carte">
<div class="bloc-tete"><h2>Progression de la guilde <small>niveau de chaque membre, jour après jour</small></h2>
<div class="legende" id="legende" aria-hidden="true"></div></div>
<div class="courbe" id="courbe" role="img" aria-label="Courbe de progression des niveaux de la guilde depuis le 4 novembre"></div>
<div class="infobulle" id="infobulle" hidden></div>
{% if not connecte and discord_actif %}<small><a href="{{ url_connexion() }}">Connecte-toi</a> pour voir tes personnages sur la courbe.</small>{% endif %}
<details class="donnees"><summary>Voir les données</summary><div class="table-wrap"><table><thead><tr><th>Jour</th><th>Persos</th><th>Moyenne</th>
<th>Q1</th><th>Médiane</th><th>Q3</th><th>Min</th><th>Max</th>{% for c in donnees_courbe.persos %}<th>{{ c.nom }}</th>{% endfor %}</tr></thead><tbody>
{% for j in donnees_courbe.jours %}{% set i = loop.index0 %}<tr><td>{{ j[8:] }}/{{ j[5:7] }}</td><td class="num">{{ donnees_courbe.n[i] }}</td>
{% for k in ("moyenne", "q1", "mediane", "q3", "min", "max") %}<td class="num">{{ donnees_courbe[k][i] if donnees_courbe[k][i] is not none else "—" }}</td>{% endfor %}
{% for c in donnees_courbe.persos %}<td class="num">{{ c.niveaux[i] if c.niveaux[i] is not none else "—" }}</td>{% endfor %}</tr>
{% else %}<tr><td colspan="8">La courbe démarre le 4 novembre.</td></tr>{% endfor %}</tbody></table></div></details>
<script type="application/json" id="donnees-courbe">{{ donnees_courbe|tojson }}</script>
</section>

<section class="sec">
<h2>Tableau d'honneur <small>les trois premiers à chaque palier</small></h2>
<div class="carte p60"><h3>Panthéon du niveau 60<small>chaque membre qui atteint 60</small></h3><div class="liste">
{% for e in exploits.get(60, []) %}
 <div class="heros"><span class="r">{{ e.rang }}</span><div><b style="color:{{ couleur(classes.get(e.nom, '')) }}"><a class="lien-perso" href="perso/{{ e.nom|urlencode }}">{{ e.nom }}</a></b>
 <small>{{ classes.get(e.nom, '') }} · {{ e.date[:16].replace("T", " ") }}</small></div></div>
{% else %}<span class="vide">Personne pour l'instant…</span>{% endfor %}
</div></div>
<div class="paliers">
{% for p in paliers if p != 60 %}
 <div class="carte palier"><h3>Niveau<b>{{ p }}</b></h3>
 {% for e in exploits.get(p, [])[:3] %}
  <div class="e"><span class="m m{{ e.rang }}">{{ e.rang }}</span><div><b style="color:{{ couleur(classes.get(e.nom, '')) }}"><a class="lien-perso" href="perso/{{ e.nom|urlencode }}">{{ e.nom }}</a></b>
  <small>{{ e.date[:16].replace("T", " ") }}</small></div></div>
 {% else %}<span class="vide">Personne pour l'instant…</span>{% endfor %}
 </div>
{% endfor %}
</div>
</section>

<section class="carte fil-carte sec" id="montees">
<h2>Dernières montées de niveau</h2>
<ul class="fil">
{% for r in recents %}<li><span class="nv num{{ ' max' if r.niveau == 60 else '' }}">{{ r.niveau }}</span>
<span><b style="color:{{ couleur(classes.get(r.nom, '')) }}"><a class="lien-perso" href="perso/{{ r.nom|urlencode }}">{{ r.nom }}</a></b>
{{ "atteint le niveau max" if r.niveau == 60 else "passe niveau " ~ r.niveau }}</span>
<small>{{ r.date[:16].replace("T", " ") }}</small></li>{% else %}<li><small>Rien pour l'instant.</small></li>{% endfor %}
</ul>
</section>

""" + PIED + """</div>
<script>
""" + COURBE_JS + """</script></body></html>"""

STATS = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Statistiques — {{ guilde }}</title>""" + STYLE + """</head><body><div class="page">
""" + ENTETE + """
{% if records %}<section class="sec" id="records">
<h2>Records de la guilde <small>les 3 premiers de chaque statistique, classement complet en cliquant sur son nom · statistiques Blizzard</small></h2>
{% for g in records %}<h3 class="groupe-records">{{ g.groupe }}</h3>
<div class="records">{% for r in g.records %}{% set p1 = r.podium[0] %}
<div class="carte record"><a class="rec-titre" href="stats/{{ r.stat }}" title="Classement complet">{{ r.libelle }}</a>
<b class="r-valeur num">{{ "{:,}".format(p1.n).replace(",", " ") }}</b>
<a class="lien-perso r-nom" href="perso/{{ p1.nom|urlencode }}" style="color:{{ couleur(p1.classe) }}">{{ p1.nom }}</a>
{% if r.podium|length > 1 %}<ol class="r-suite" start="2">{% for p in r.podium[1:] %}<li><a class="lien-perso" href="perso/{{ p.nom|urlencode }}">{{ p.nom }}</a> <span class="num">{{ "{:,}".format(p.n).replace(",", " ") }}</span></li>{% endfor %}</ol>{% endif %}
<small class="r-total">Guilde : <span class="num">{{ "{:,}".format(r.total).replace(",", " ") }}</span></small></div>
{% endfor %}</div>{% endfor %}
</section>{% endif %}

{% if morts %}<section class="sec" id="morts">
{% set bg_guilde = morts|sum(attribute="bg") %}
<h2>Classement des morts <small>{{ morts|sum(attribute="hors_bg") }} morts dans la guilde{% if bg_guilde %} (+{{ bg_guilde }} en champs de bataille, hors classement){% endif %} · statistiques Blizzard</small></h2>
<div class="carte table-wrap"><table class="morts"><thead><tr><th>#</th><th>Personnage</th><th>Morts</th>
{% for c in categories_morts %}<th>{{ c }}</th>{% endfor %}</tr></thead><tbody>
{% for m in morts %}<tr><td class="rang num">{{ "💀" if loop.first and m.hors_bg > 0 else loop.index }}</td>
<td class="nom" style="color:{{ couleur(m.classe) }}"><span class="dot" style="background:{{ couleur(m.classe) }}"></span><a class="lien-perso" href="perso/{{ m.nom|urlencode }}">{{ m.nom }}</a></td>
<td><b class="num"{% if m.detail %} title="{% for l, n in m.detail %}{{ l }} : {{ n }}{{ "&#10;"|safe if not loop.last }}{% endfor %}"{% endif %}>{{ m.hors_bg }}</b>{% if m.bg %} <small class="bg" title="Morts en champs de bataille, hors classement">(+{{ m.bg }} BG)</small>{% endif %}</td>
{% for c in categories_morts %}<td class="num">{{ m.par_categorie.get(c) or "" }}</td>{% endfor %}</tr>
{% endfor %}</tbody></table></div>
<small>Lu sur le profil Blizzard de chaque perso : un profil pas encore publié n'apparaît pas. Les morts en champs de bataille sont affichées entre parenthèses, mais ne comptent pas pour le classement.</small>
</section>{% endif %}

{% if donjons %}<section class="sec" id="donjons">
{% set raids40 = donjons|sum(attribute="raids40") %}
<h2>Donjons et raids <small>{{ donjons|sum(attribute="instances") }} instances lancées dans la guilde · statistiques Blizzard</small></h2>
<div class="carte table-wrap"><table class="donjons"><thead><tr><th>#</th><th>Personnage</th><th title="Entrées en donjon et en raid">Instances</th>
<th>Donjons à 5</th><th>Raids à 10</th><th>Raids à 20</th>{% if raids40 %}<th>Raids à 40</th>{% endif %}<th title="Boss de fin d'instance vaincus">Boss vaincus</th></tr></thead><tbody>
{% for d in donjons %}<tr><td class="rang num">{{ "🗝️" if loop.first else loop.index }}</td>
<td class="nom" style="color:{{ couleur(d.classe) }}"><span class="dot" style="background:{{ couleur(d.classe) }}"></span><a class="lien-perso" href="perso/{{ d.nom|urlencode }}#donjons">{{ d.nom }}</a></td>
<td><b class="num">{{ d.instances }}</b></td><td class="num">{{ d.donjons or "" }}</td><td class="num">{{ d.raids10 or "" }}</td><td class="num">{{ d.raids20 or "" }}</td>
{% if raids40 %}<td class="num">{{ d.raids40 or "" }}</td>{% endif %}
<td class="num"{% if d.detail %} title="{% for i, b, n in d.detail %}{{ b }} ({{ i }}) : {{ n }}{{ "&#10;"|safe if not loop.last }}{% endfor %}"{% endif %}>{{ d.boss or "" }}</td></tr>
{% endfor %}</tbody></table></div>
<small>Blizzard compte les entrées dans une instance (ou les tentatives pour les raids à 20 et 40), pas les instances terminées : les boss de fin vaincus donnent les instances menées au bout.</small>
</section>{% endif %}

{% if boss %}<section class="sec" id="boss">
<h2>Boss de fin d'instance <small>{{ boss|length }} boss vaincus par la guilde · du plus fréquenté au plus rare</small></h2>
<div class="carte table-wrap"><table class="boss-guilde"><thead><tr><th>Boss</th><th>Victoires</th><th>Persos</th><th>Record</th></tr></thead><tbody>
{% for b in boss %}<tr><td>{{ b.boss }}<small>{{ b.instance }}</small></td><td class="num">{{ b.total }}</td><td class="num">{{ b.persos }}</td>
<td><a class="lien-perso" href="perso/{{ b.record[0]|urlencode }}#donjons">{{ b.record[0] }}</a> <small class="num">{{ b.record[1] }}</small></td></tr>
{% endfor %}</tbody></table></div>
</section>{% endif %}

{% if top %}<section class="sec">
<h2>Meilleurs contributeurs <small>merci pour vos envois !</small></h2>
<div class="contribs">{% for c in top %}
 <div class="carte contrib"><span class="m m{{ loop.index }}">{{ loop.index }}</span>
 <div><b>{% if c.discord %}<a href="https://discord.com/users/{{ c.discord }}" target="_blank" rel="noopener">{{ c.pseudo }}</a>{% else %}{{ c.pseudo }}{% endif %}</b>
 <small><b class="num">{{ c.montees }}</b> montée{{ "s" if c.montees > 1 }} de niveau signalée{{ "s" if c.montees > 1 }} · {{ c.envois }} envoi{{ "s" if c.envois > 1 }}</small></div></div>
{% endfor %}</div>
</section>{% endif %}

{% if not morts and not donjons and not records and not top %}<p class="vide-etat">Pas encore de statistiques : elles arrivent avec la collecte par l'API Blizzard et les envois de l'addon.</p>{% endif %}
""" + PIED + """</div></body></html>"""

RECORD_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<base href="../"><title>{{ titre }} — {{ guilde }}</title>""" + STYLE + """</head><body><div class="page">
""" + ENTETE + """
<nav class="liste-records" aria-label="Records : {{ r.groupe }}">{% for sid, libelle in autres %}<a href="stats/{{ sid }}"{% if sid == r.stat %} aria-current="page"{% endif %}>{{ libelle }}</a>{% endfor %}</nav>
<section class="sec" id="classement-record">
<h2>{{ r.groupe }} <small>{{ r.lignes|length }} perso{{ "s" if r.lignes|length > 1 }} · guilde : <span class="num">{{ nombre(r.total) }}</span> · statistiques Blizzard</small></h2>
{% if r.lignes %}{% set haut = r.lignes[0].n %}
<div class="carte table-wrap"><table class="classement-record"><thead><tr><th>#</th><th>Personnage</th><th>Nombre</th><th>Part</th></tr></thead><tbody>
{% for l in r.lignes %}<tr><td class="rang num">{{ "🏅" if l.place == 1 else l.place }}</td>
<td class="nom" style="color:{{ couleur(l.classe) }}"><span class="dot" style="background:{{ couleur(l.classe) }}"></span><a class="lien-perso" href="perso/{{ l.nom|urlencode }}">{{ l.nom }}</a></td>
<td><b class="num">{{ nombre(l.n) }}</b></td>
<td><div class="barre" title="{{ (l.n / r.total * 100)|round(1) }} % de la guilde"><i style="width:{{ (l.n / haut * 100)|round|int }}%"></i></div></td></tr>
{% endfor %}</tbody></table></div>
{% else %}<p class="vide-etat">Personne n'a encore de valeur pour cette statistique.</p>{% endif %}
<small>Lu sur le profil Blizzard de chaque perso ; les persos exclus (mules, banques) ne comptent pas.</small>
</section>
""" + PIED + """</div></body></html>"""

METIERS_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Métiers — {{ guilde }}</title>""" + STYLE + WOWHEAD_JS + """</head><body>""" + RECETTE + """<div class="page">
""" + ENTETE + """
<section class="carte bloc">
<div class="bloc-tete"><h2>Recettes connues dans la guilde <small>{{ "lues " ~ lu if lu else "pas encore lues" }} · mises à jour une fois par jour</small></h2>
<input class="recherche-metiers" id="recherche" type="search" placeholder="Qui sait fabriquer…" aria-label="Chercher une recette, un objet, un composant ou un artisan"></div>
{% if onglets %}
<div class="onglets" role="tablist" id="onglets" hidden>{% for o in onglets %}
<button type="button" role="tab" data-onglet="m-{{ o.id }}" aria-selected="{{ 'true' if loop.first else 'false' }}">{{ o.nom }}<small>{{ o.recettes|length }} · {{ o.artisans }} artisan{{ "s" if o.artisans > 1 }}</small></button>{% endfor %}</div>
<div id="panneaux">{% for o in onglets %}
<section class="panneau sec" id="m-{{ o.id }}" role="tabpanel"><h3 class="titre-metier">{{ o.nom }}</h3><div class="recettes">
{% for r in o.recettes %}<div class="recette" data-q="{{ normaliser(r.titre ~ ' ' ~ r.nom ~ ' ' ~ (r.artisans|map(attribute='nom')|join(' ')) ~ ' ' ~ (r.composants|map('first')|join(' '))) }}">
{{ icone_recette(r) }}<div class="r-corps"><span>{{ lien_recette(r) }}{% if r.nom_objet and r.nom != r.nom_objet %} <span class="r-sous">· {{ r.nom }}</span>{% endif %}</span>
<div class="artisans">{% for a in r.artisans %}<{{ 'a href="perso/' ~ (a.nom|urlencode) ~ '"' if not a.exclu else 'span' }} class="artisan" style="--c:{{ couleur(a.classe) }}"
 title="{{ a.nom }}{{ ' (@' ~ a.joueur.pseudo ~ ')' if a.joueur }}{{ ' — ' ~ a.competence ~ '/' ~ a.maximum if a.competence is not none }}">{{ a.nom }}{% if a.competence is not none %} <span class="num">{{ a.competence }}</span>{% endif %}{% if a.exclu %} <span class="puce">{{ a.exclu }}</span>{% endif %}</{{ 'a' if not a.exclu else 'span' }}>{% endfor %}</div>
{% if r.composants %}<details><summary>Composants</summary><ul>{% for n, q in r.composants %}<li>{{ q }} × {{ n }}</li>{% endfor %}</ul></details>{% endif %}
</div></div>{% endfor %}
</div></section>{% endfor %}</div>
<p class="vide" id="aucun" hidden>Aucune recette ne correspond.</p>
{% else %}<div class="vide-etat">Les métiers n'ont pas encore été lus : ils le sont une fois par jour par l'API Blizzard.</div>{% endif %}
<small>Métiers de fabrication, Cuisine et Secourisme. Liens et infobulles : Wowhead. Le nombre à côté d'un artisan est sa compétence.</small>
</section>
""" + PIED + """</div>
<script>
(function(){
 var onglets=document.getElementById("onglets");if(!onglets)return;
 var boutons=onglets.querySelectorAll("button"),panneaux=document.querySelectorAll(".panneau"),
  champ=document.getElementById("recherche"),aucun=document.getElementById("aucun"),actif=boutons[0].dataset.onglet;
 function norm(t){return t.normalize("NFD").replace(/[\\u0300-\\u036f]/g,"").toLowerCase().trim();}
 function afficher(){
  var q=norm(champ.value),total=0;
  document.getElementById("panneaux").classList.toggle("cherche",!!q);
  onglets.hidden=!!q;
  panneaux.forEach(function(p){var n=0;
   p.querySelectorAll(".recette").forEach(function(r){var ok=!q||r.dataset.q.indexOf(q)>=0;r.hidden=!ok;if(ok)n++;});
   p.hidden=q?n===0:p.id!==actif;total+=q?n:0;});
  aucun.hidden=!q||total>0;}
 boutons.forEach(function(b){b.addEventListener("click",function(){actif=b.dataset.onglet;
  boutons.forEach(function(x){x.setAttribute("aria-selected",x===b?"true":"false");});
  try{history.replaceState(null,"","#"+actif);}catch(e){}afficher();});});
 var h=location.hash.slice(1);boutons.forEach(function(b){if(b.dataset.onglet===h){actif=h;
  boutons.forEach(function(x){x.setAttribute("aria-selected",x===b?"true":"false");});}});
 champ.addEventListener("input",afficher);onglets.hidden=false;afficher();
})();
</script></body></html>"""

FICHE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<base href="../"><title>{{ perso.nom }} — {{ guilde }}</title>""" + STYLE + WOWHEAD_JS + """</head><body>""" + RECETTE + """<div class="page">
""" + ENTETE + """
<section class="carte perso identite" style="--c:{{ couleur(perso.classe) }}">
{{ icone_perso(perso.classe, perso.specialisation, perso.talents, "embleme") }}
<span class="perso-id"><b>{{ perso.nom }}</b><small>{{ perso.race ~ ' · ' if perso.race and perso.race != '?' }}{{ perso.classe }}{{ ' ' ~ perso.specialisation if perso.specialisation }}
{%- if nom_rang %} · {{ nom_rang }}{% endif %}
{%- if joueur %} · {% if joueur.discord %}<a class="joueur" href="https://discord.com/users/{{ joueur.discord }}" target="_blank" rel="noopener" title="Profil Discord de {{ joueur.pseudo }}">@{{ joueur.pseudo }}</a>{% else %}<span class="joueur">@{{ joueur.pseudo }}</span>{% endif %}{% endif %}</small></span>
<span class="niv gros num{{ ' max' if perso.niveau == 60 else '' }}">{{ perso.niveau }}</span>
</section>

<section class="stats">
 <div class="carte stat"><span>Niveau</span><b class="num">{{ perso.niveau }}<small>/60</small></b>
 <div class="barre"><i class="{{ 'max' if perso.niveau == 60 else '' }}" style="width:{{ (perso.niveau / 60 * 100)|round|int }}%"></i></div></div>
 <div class="carte stat"><span>Place au classement</span><b class="num">{{ ordinal(place) }}</b><em>sur {{ membres }} membre{{ "s" if membres > 1 }}</em></div>
 <div class="carte stat"><span>Rythme moyen</span><b class="num">{{ ("%.1f"|format(rythme)).replace(".", ",") if rythme is not none else "—" }}</b><em>niveaux par jour{{ " (après 24 h de données)" if rythme is none }}</em></div>
 <div class="carte stat"><span>Niveaux gagnés en 24 h</span><b class="num">{{ "+" ~ gain24 if gain24 > 0 else "0" }}</b><em>&nbsp;</em></div>
</section>

<section class="sec">
<h2>Paliers <small>date réelle, rang dans la guilde et temps depuis le palier précédent</small></h2>
<div class="paliers perso6">
{% for p in paliers %}
 <div class="carte palier{{ '' if p.date else ' non' }}"><h3>Niveau {{ p.palier }}</h3>
 {% if p.date %}<span class="quand">{{ date_lisible(p.date) }}</span>
 {% if p.rang %}<span class="rang-palier">{{ medailles.get(p.rang, "🏆" if p.palier == 60 else "⭐") }} {{ ordinal(p.rang) }} de la guilde</span>{% endif %}
 {% if p.duree %}<span class="duree">en {{ p.duree }}</span>{% endif %}
 {% else %}<span class="vide">Pas encore…</span>{% endif %}
 </div>
{% endfor %}
</div>
</section>

<section class="carte bloc courbe-carte">
<div class="bloc-tete"><h2>Progression <small>{{ perso.nom }} face au reste de la guilde</small></h2>
<div class="legende" id="legende" aria-hidden="true"></div></div>
<div class="courbe" id="courbe" role="img" aria-label="Courbe de progression de {{ perso.nom }} comparée à la guilde"></div>
<div class="infobulle" id="infobulle" hidden></div>
<script type="application/json" id="donnees-courbe">{{ courbe|tojson }}</script>
</section>

{% if morts %}<section class="carte bloc" id="morts">
<div class="bloc-tete"><h2>Morts <small>{{ morts.hors_bg }} au total{% if morts.bg %} (+{{ morts.bg }} en champs de bataille){% endif %} · {{ ordinal(place_morts) }} sur {{ nb_morts }} au <a href="stats#morts">classement des morts</a></small></h2></div>
{% if morts.detail %}<div class="table-wrap"><table><thead><tr><th>Statistique</th><th>Nombre</th></tr></thead><tbody>
{% for l, n in morts.detail %}<tr><td>{{ l }}</td><td class="num">{{ n }}</td></tr>{% endfor %}
</tbody></table></div>{% else %}<span class="vide">{{ "Aucune mort, bravo !" if morts.total == 0 else "Pas de détail par catégorie." }}</span>{% endif %}
</section>{% endif %}

{% if records %}<section class="carte bloc" id="records">
<div class="bloc-tete"><h2>Records de la guilde <small>{{ records|length }} record{{ "s" if records|length > 1 }} détenu{{ "s" if records|length > 1 }} · <a href="stats#records">tous les records</a></small></h2></div>
<ul class="records-perso">{% for st, l, n in records %}<li>🏅 <a href="stats/{{ st }}">{{ l }}</a> <b class="num">{{ "{:,}".format(n).replace(",", " ") }}</b></li>{% endfor %}</ul>
</section>{% endif %}

{% if donjons %}<section class="carte bloc" id="donjons">
<div class="bloc-tete"><h2>Donjons et raids <small>{{ donjons.instances }} instance{{ "s" if donjons.instances > 1 }} · {{ ordinal(place_donjons) }} sur {{ nb_donjons }} au <a href="stats#donjons">classement</a></small></h2></div>
<div class="chiffres-donjons">{% for cle, libelle in (("donjons", "Donjons à 5"), ("raids10", "Raids à 10"), ("raids20", "Raids à 20"), ("raids40", "Raids à 40"), ("boss", "Boss vaincus")) %}{% if donjons[cle] or cle in ("donjons", "boss") %}
<div class="chiffre"><b class="num">{{ donjons[cle] }}</b><small>{{ libelle }}</small></div>{% endif %}{% endfor %}</div>
{% if donjons.detail %}<div class="table-wrap"><table class="boss-guilde"><thead><tr><th>Boss de fin</th><th>Victoires</th></tr></thead><tbody>
{% for i, b, n in donjons.detail %}<tr><td>{{ b }}<small>{{ i }}</small></td><td class="num">{{ n }}</td></tr>{% endfor %}
</tbody></table></div>{% else %}<span class="vide">Aucun boss de fin d'instance vaincu pour l'instant.</span>{% endif %}
</section>{% endif %}

{% if metiers is not none %}<section class="carte bloc" id="metiers">
<div class="bloc-tete"><h2>Métiers <small>{{ "lus " ~ metiers_lus if metiers_lus else "pas encore lus" }} · visible des membres connectés</small></h2>
<a class="cta sec fiche" href="metiers">Tous les métiers</a></div>
{% if metiers.primaires or metiers.secondaires %}
<div class="metiers-perso">{% for m in metiers.primaires %}<div class="metier">
 <div class="m-tete"><b>{{ m.nom }}</b><span class="num">{{ m.competence }}/{{ m.maximum }}</span></div>
 <div class="barre"><i class="{{ 'max' if m.competence >= 300 else '' }}" style="width:{{ (m.competence / (m.maximum or 300) * 100)|round|int if m.maximum else 0 }}%"></i></div>
 {% if m.recettes %}<details open><summary>{{ m.recettes|length }} recette{{ "s" if m.recettes|length > 1 }}</summary><ul class="recettes-perso">
 {% for r in m.recettes %}<li>{{ icone_recette(r, True) }}{{ lien_recette(r) }}</li>{% endfor %}</ul></details>
 {% elif not m.fabrication %}<small>Métier de récolte</small>{% endif %}
</div>{% endfor %}</div>
{% if metiers.secondaires %}<div class="metiers-perso">{% for m in metiers.secondaires %}<div class="metier secondaire">
 <div class="m-tete"><b>{{ m.nom }}</b><span class="num">{{ m.competence }}/{{ m.maximum }}</span></div>
 {% if m.recettes %}<details><summary>{{ m.recettes|length }} recette{{ "s" if m.recettes|length > 1 }}</summary><ul class="recettes-perso">
 {% for r in m.recettes %}<li>{{ icone_recette(r, True) }}{{ lien_recette(r) }}</li>{% endfor %}</ul></details>{% endif %}
</div>{% endfor %}</div>{% endif %}
{% else %}<span class="vide">Aucun métier connu pour ce personnage.</span>{% endif %}
</section>{% endif %}

{% if raids.nombre %}<section class="carte bloc" id="raids">
<div class="bloc-tete"><h2>Raids <small>{{ raids.nombre }} raid{{ "s" if raids.nombre > 1 }}</small></h2>
<a class="cta sec fiche" href="raids">Tous les raids</a></div>
<div class="table-wrap"><table><thead><tr><th>Date</th><th>Instance</th><th>Boss tués</th></tr></thead><tbody>
{% for r in raids.derniers %}<tr><td class="num">{{ date_courte(r.date) }}</td><td><a class="lien-perso" href="raids/{{ r.id }}">{{ r.instance }}</a></td>
<td class="num">{{ r.boss_tues }}/{{ r.boss_total }}</td></tr>{% endfor %}</tbody></table></div>
{% if raids.loots %}<h3 class="r-sous">Loots reçus · {{ raids.loots|length }}</h3><ul class="recettes-perso">
{% for l in raids.loots %}<li>{{ icone_recette(l.objet, True) }}{{ lien_recette(l.objet) }}<span class="r-sous">{{ l.boss }} · <a href="raids/{{ l.raid }}">{{ l.instance }} du {{ date_courte(l.date) }}</a>{% if l.reponse %} · {{ l.reponse }}{% endif %}</span></li>{% endfor %}</ul>{% endif %}
</section>{% endif %}

<section class="carte bloc">
<div class="bloc-tete"><h2>Historique des niveaux <small>{{ historique|length }} montée{{ "s" if historique|length > 1 }} datée{{ "s" if historique|length > 1 }}</small></h2></div>
<div class="table-wrap"><table><thead><tr><th>Niveau</th><th>Date</th><th>Depuis le niveau précédent</th></tr></thead><tbody>
{% for h in historique %}<tr><td><span class="niv num{{ ' max' if h.niveau == 60 else '' }}">{{ h.niveau }}</span></td>
<td>{{ date_lisible(h.date) }}</td><td>{{ h.duree or "—" }}</td></tr>
{% else %}<tr><td colspan="3">Aucune montée de niveau enregistrée.</td></tr>{% endfor %}
</tbody></table></div>
<small>Dates de l'addon quand il a vu la montée, sinon date de réception des données.</small>
</section>
""" + PIED + """</div>
<script>""" + COURBE_JS + """</script></body></html>"""

FORMULAIRE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Envoyer mes données</title>""" + STYLE + """</head><body><div class="page">
""" + ENTETE + """
{% if message %}<div class="msg {{ classe }}">{{ message }}</div>{% endif %}
<form class="carte formulaire" method="post" enctype="multipart/form-data">
{% if pseudo %}<p>Envoi au nom de <b>{{ pseudo }}</b> (connecté avec Discord) · <a href="moi">Mon compte</a></p>
{% else %}<label for="cle">Ta clé personnelle<input id="cle" type="password" name="cle" required>
{% if discord_actif %}<small>ou <a href="{{ url_connexion() }}">connecte-toi avec Discord</a> pour ne plus la saisir</small>{% endif %}</label>{% endif %}
<label for="fichier">Ton fichier GuildExport.lua<input id="fichier" type="file" name="fichier" accept=".lua" required>
<small>Il se trouve dans World of Warcraft\\_forever_\\WTF\\Account\\TON_COMPTE\\SavedVariables\\</small></label>
<div><button type="submit">Envoyer</button></div>
</form>""" + PIED + """</div></body></html>"""

# Carte d'un personnage : emblème de classe, nom à la couleur de la classe, race, classe, niveau.
PERSO = """{% macro carte_perso(nom, info) -%}
{{ icone_perso(info.classe if info else '', info.specialisation if info else None, info.talents if info else '', "embleme") }}
<span class="perso-id"><b>{{ nom }}</b><small>{% if info %}{{ info.race ~ ' · ' if info.race and info.race != '?' }}{{ info.classe }}{{ ' ' ~ info.specialisation if info.specialisation }}{% else %}hors de la guilde{% endif %}</small></span>
{%- if info %}<span class="niv num{{ ' max' if info.niveau == 60 else '' }}">{{ info.niveau }}</span>{% endif %}
{%- endmacro %}"""

COMPTE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mon compte</title>""" + STYLE + """</head><body>""" + PERSO + """<div class="page">
""" + ENTETE + """
{% if message %}<div class="msg {{ classe }}">{{ message }}</div>{% endif %}
{% if not session.discord %}
<section class="carte bloc"><div class="bloc-tete"><h2><span class="ic">🔑</span>Connexion</h2></div>
 <p>Connecte-toi avec ton compte Discord : il faut être sur le serveur de la guilde, avec le rôle de la guilde.</p>
 <div><a class="cta" href="{{ url_connexion() }}">Connexion Discord</a></div></section>
{% elif not compte %}
<section class="carte bloc"><div class="bloc-tete"><h2><span class="ic">👋</span>Bienvenue {{ session.discord.nom }}</h2>
 {% if admin %}<a class="cta sec" href="admin">Administration</a>{% endif %}</div>
 <p>Première connexion : relie ton compte Discord à ton pseudo de guilde, avec l'une des deux options.</p></section>
<div class="grille2">
 <section class="carte bloc"><div class="bloc-tete"><h2><span class="ic">🔑</span>J'ai déjà une clé</h2></div>
 <form method="post"><input type="hidden" name="action" value="lier">
 <label for="ancienne">Clé reçue en message privé<input id="ancienne" type="password" name="cle" required></label>
 <div><button type="submit">Relier avec ma clé</button></div></form></section>
 <section class="carte bloc"><div class="bloc-tete"><h2><span class="ic">✨</span>Je n'ai pas de clé</h2></div>
 <form method="post"><input type="hidden" name="action" value="creer">
 <label for="pseudo">Choisis ton pseudo
 <input id="pseudo" name="pseudo" required maxlength="24" value="{{ session.discord.nom }}"></label>
 <small>2 à 24 caractères, sans espace ni « : ». Une clé est créée pour toi.</small>
 <div><button type="submit">Créer ma clé</button></div></form></section>
</div>
{% else %}
<div class="grille2">
 <section class="carte bloc"><div class="bloc-tete"><h2><span class="ic">👤</span>Profil</h2>
 {% if admin %}<a class="cta sec" href="admin">Administration</a>{% endif %}</div>
 <dl class="infos"><dt>Pseudo</dt><dd>{{ compte.pseudo }}</dd>
 <dt>Discord</dt><dd>{{ session.discord.nom }}</dd>
 <dt>BattleTag</dt><dd>{% if compte.battletag %}{{ compte.battletag }} <span class="puce verifie">lié à Discord</span>
 {% elif compte.battletag_saisi %}{{ compte.battletag_saisi }} <span class="puce">saisi</span>{% else %}<span class="aide">non renseigné</span>{% endif %}</dd></dl>
 {% if not compte.battletag %}
 <form method="post"><input type="hidden" name="action" value="battletag">
 <label for="battletag">{{ "Modifier mon BattleTag" if compte.battletag_saisi else "Ajouter mon BattleTag" }}</label>
 <div class="ligne"><input id="battletag" name="battletag" maxlength="20" placeholder="Nom#1234" value="{{ compte.battletag_saisi or '' }}">
 <button class="sec" type="submit">Enregistrer</button></div>
 <small>Ou lie Battle.net à Discord (Paramètres → Connexions) puis reconnecte-toi : il sera lu automatiquement. Vide = effacer.</small></form>
 {% endif %}
 </section>
 <section class="carte bloc"><div class="bloc-tete"><h2><span class="ic">🔑</span>Ma clé d'envoi</h2></div>
 {% if cle %}
 <label for="cle">À coller dans le script d'envoi automatique
 <div class="ligne"><input id="cle" type="text" value="{{ cle }}" readonly onclick="this.select()">
 <button type="button" onclick="navigator.clipboard.writeText(document.getElementById('cle').value);this.textContent='Copiée !'">Copier</button></div></label>
 {% else %}<p>Aucune clé active : génère-en une.</p>{% endif %}
 <div class="boutons"><a class="cta sec" href="contribuer">Envoyer mes données</a>
 <form method="post" onsubmit="return confirm('L\\'ancienne clé ne fonctionnera plus : relance changer-cle.bat sur ton PC. Continuer ?')">
 <input type="hidden" name="action" value="regenerer"><button class="sec" type="submit">Générer une nouvelle clé</button></form></div>
 <small>Garde-la pour toi : elle permet d'envoyer des données en ton nom.</small>
 </section>
</div>
<section class="carte bloc"><div class="bloc-tete"><h2><span class="ic">⚔️</span>Mes personnages <small>{{ mes_persos|length }}</small></h2></div>
 {% if mes_persos %}<div class="persos">
 {% for m in mes_persos %}{% set info = infos.get(m.nom) %}
 <div class="perso" style="--c:{{ couleur(info.classe if info else '') }}">{{ carte_perso(m.nom, info) }}
 {% if info and m.nom not in exclus %}<a class="cta sec fiche" href="perso/{{ m.nom|urlencode }}" title="Fiche de {{ m.nom }}">Fiche</a>{% endif %}
 {% if m.nom in exclus %}<span class="puce exclu" title="Exclu de la progression par un officier">{{ motifs.get(exclus[m.nom], "exclu") }}</span>{% endif %}
 {% if m.source == "manuel" %}<form method="post"><input type="hidden" name="action" value="retirer"><input type="hidden" name="nom" value="{{ m.nom }}">
 <button class="sec retirer" type="submit" title="Retirer {{ m.nom }}" aria-label="Retirer {{ m.nom }}">×</button></form>
 {% else %}<span class="puce{{ ' admin' if m.source == 'admin' else '' }}" title="{{ sources[m.source] }}">{{ {"admin": "officier", "addon": "addon", "nom": "pseudo", "blizzard": "Battle.net"}[m.source] }}</span>{% endif %}
 </div>{% endfor %}</div>
 {% else %}<div class="vide-etat">Aucun personnage pour l'instant. Envoie ton fichier GuildExport.lua ou ajoute-les ci-dessous.</div>{% endif %}
 <small>Les personnages de ton compte WoW sont ajoutés tout seuls à chaque envoi (addon GuildExport 1.2.0 ou plus).
 Dans le classement, ils affichent ton pseudo avec un lien vers ton profil Discord.</small>
 {% if libres %}
 <div class="bloc-tete"><h2><span class="ic">＋</span>Ajouter un personnage <small>clique sur le tien</small></h2>
 <input class="recherche" type="search" placeholder="Rechercher…" aria-label="Rechercher un personnage" oninput="filtrerPersos(this.value)"></div>
 <form method="post" class="persos" id="libres"><input type="hidden" name="action" value="reclamer">
 {% for n in libres %}{% set info = infos.get(n) %}
 <button class="perso" type="submit" name="nom" value="{{ n }}" data-nom="{{ n|lower }}" style="--c:{{ couleur(info.classe if info else '') }}">{{ carte_perso(n, info) }}<span class="plus">+</span></button>
 {% endfor %}</form>
 {% endif %}
</section>
<script>
function filtrerPersos(q){q=q.toLowerCase();document.querySelectorAll("#libres button[data-nom]").forEach(function(b){
 b.style.display=b.dataset.nom.indexOf(q)>=0?"":"none";});}
</script>
{% endif %}
""" + PIED + """</div></body></html>"""

ADMIN = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Administration</title>""" + STYLE + """</head><body><div class="page">
""" + ENTETE + """
{% if message %}<div class="msg {{ classe }}">{{ message }}</div>{% endif %}
<div class="onglets" role="tablist" id="onglets-admin" aria-label="Rubriques de l'administration" hidden>
{% for cle, nom in [("persos", "Personnages ↔ joueurs"), ("rangs", "Rangs"), ("comptes", "Comptes et clés"), ("contributeurs", "Contributeurs"), ("maintenance", "Maintenance")] %}
<button type="button" role="tab" data-cible="{{ cle }}" aria-selected="false">{{ nom }}</button>{% endfor %}</div>
<section class="carte bloc" data-onglet="persos"><div class="bloc-tete"><h2><span class="ic">⚔️</span>Personnages ↔ joueurs
 <small>{{ lignes|selectattr("pseudo")|list|length }} associés sur {{ lignes|length }}</small></h2>
 <div class="filtres"><select aria-label="Filtrer" onchange="filtrerAdmin()" id="f-etat"><option value="">Tous</option>
 <option value="libre">Sans joueur</option><option value="lie">Associés</option><option value="exclu">Exclus de la progression</option></select>
 <input class="recherche" type="search" id="f-texte" placeholder="Personnage ou joueur…" aria-label="Rechercher" oninput="filtrerAdmin()"></div></div>
 <div class="table-wrap"><table><thead><tr><th>Personnage</th><th>Niveau</th><th>Joueur</th><th>Source</th><th></th><th>Progression</th></tr></thead><tbody>
 {% for l in lignes %}{% set info = l.info %}
 <tr data-texte="{{ (l.nom ~ ' ' ~ (l.pseudo or ''))|lower }}" data-etat="{{ 'lie' if l.pseudo else 'libre' }}{{ ' exclu' if l.inactif }}"{{ ' class="exclu"'|safe if l.inactif }}>
 <td><span class="persoligne" style="--c:{{ couleur(info.classe if info else '') }}">{{ icone_perso(info.classe if info else '', info.specialisation if info else None, info.talents if info else '', "mini") }}
 <span><b>{{ l.nom }}</b><small>{% if info %}{{ info.race ~ ' · ' if info.race and info.race != '?' }}{{ info.classe }}{{ ' ' ~ info.specialisation if info.specialisation }}{% else %}hors de la guilde{% endif %}</small></span></span></td>
 <td>{% if info %}<span class="niv num{{ ' max' if info.niveau == 60 else '' }}">{{ info.niveau }}</span>{% endif %}</td>
 <td><select name="pseudo" form="a{{ loop.index }}" aria-label="Joueur de {{ l.nom }}"><option value="">— aucun —</option>
 {% for j in joueurs %}<option{{ ' selected' if l.pseudo == j }}>{{ j }}</option>{% endfor %}</select></td>
 <td>{% if l.source %}<span class="puce{{ ' admin' if l.source == 'admin' else '' }}">{{ sources[l.source] }}</span>{% endif %}</td>
 <td><form id="a{{ loop.index }}" method="post"><input type="hidden" name="action" value="associer"><input type="hidden" name="nom" value="{{ l.nom }}">
 <button class="sec" type="submit">Enregistrer</button></form></td>
 <td>{% if l.inactif %}<form method="post" class="ligne-form"><input type="hidden" name="action" value="reactiver"><input type="hidden" name="nom" value="{{ l.nom }}">
 <span class="puce exclu">{{ motifs.get(l.inactif, l.inactif) }}</span><button class="sec" type="submit">Réintégrer</button></form>
 {% elif l.info %}<form method="post" class="ligne-form"><input type="hidden" name="action" value="desactiver"><input type="hidden" name="nom" value="{{ l.nom }}">
 <select name="motif" aria-label="Motif d'exclusion de {{ l.nom }}">{% for k, v in motifs.items() %}<option value="{{ k }}">{{ v }}</option>{% endfor %}</select>
 <button class="sec" type="submit">Exclure</button></form>{% endif %}</td></tr>
 {% else %}<tr><td colspan="6">Aucun personnage pour l'instant.</td></tr>{% endfor %}
 </tbody></table></div>
 <small>Un choix d'officier l'emporte sur l'addon et les ajouts des joueurs, et n'est jamais remplacé automatiquement.
 « — aucun — » retire l'association enregistrée (un perso au nom d'un pseudo reste relié d'office).
 « Exclure » sort une mule ou une banque du classement, du tableau d'honneur, des annonces, du récap et de la courbe
 (ses niveaux restent enregistrés ; « Réintégrer » lui rend ses paliers sans nouvelle annonce).</small>
</section>
<section class="carte bloc" data-onglet="rangs"><div class="bloc-tete"><h2><span class="ic">🎖️</span>Rangs de la guilde <small>{{ rangs|length }}</small></h2></div>
 {% if not rangs|selectattr("membres")|list %}<div class="msg">Aucun membre n'a encore de rang connu : la colonne « Rang » du classement
 apparaîtra après une collecte par l'API Blizzard ou un envoi avec l'addon ≥ 1.3.0. Les noms saisis ici sont gardés en attendant.</div>{% endif %}
 <form method="post"><input type="hidden" name="action" value="rangs">
 <div class="table-wrap"><table><thead><tr><th>N°</th><th>Nom affiché</th><th>Membres</th></tr></thead><tbody>
 {% for r in rangs %}<tr><td class="num">{{ r.id }}{{ " (maître de guilde)" if r.id == 0 }}</td>
 <td><input name="rang_{{ r.id }}" value="{{ r.nom }}" maxlength="40" placeholder="Rang {{ r.id }}" aria-label="Nom du rang {{ r.id }}"></td>
 <td class="num">{{ r.membres }}</td></tr>
 {% endfor %}<tr><td><input name="nouveau_id" type="number" min="0" max="20" placeholder="N°" aria-label="Numéro du nouveau rang"></td>
 <td><input name="nouveau_nom" maxlength="40" placeholder="Ajouter un rang…" aria-label="Nom du nouveau rang"></td><td></td></tr>
 </tbody></table></div><div><button type="submit">Enregistrer les rangs</button></div></form>
 <small>Les numéros viennent du roster de l'API Blizzard (0 = maître de guilde, puis dans l'ordre des rangs en jeu).
 Un nom vide efface ce nom. Ces noms ne sont pas touchés par la remise à zéro de la progression.</small></section>
<section class="carte bloc" data-onglet="contributeurs"><div class="bloc-tete"><h2><span class="ic">📤</span>Contributeurs <small>{{ contribs|length }}</small></h2></div>
 <div class="table-wrap"><table><thead><tr><th>#</th><th>Joueur</th><th>Montées signalées</th><th>Envois</th><th>Persos lus</th><th>Dernier envoi</th></tr></thead><tbody>
 {% for c in contribs %}<tr><td class="rang num">{{ loop.index }}</td>
 <td class="nom">{% if c.discord %}<a href="https://discord.com/users/{{ c.discord }}" target="_blank" rel="noopener">{{ c.pseudo }}</a>{% else %}{{ c.pseudo }}{% endif %}</td>
 <td class="num">{{ c.montees }}</td><td class="num">{{ c.envois }}</td><td class="num">{{ c.lus }}</td>
 <td>{{ c.dernier[:16].replace("T", " ") }}</td></tr>
 {% else %}<tr><td colspan="6">Aucun envoi pour l'instant.</td></tr>{% endfor %}
 </tbody></table></div>
 <small>Une montée est comptée pour le membre dont l'envoi l'a apprise en premier au site. La remise à zéro de la progression remet ce compteur à zéro.</small>
</section>
<section class="carte bloc" data-onglet="comptes"><div class="bloc-tete"><h2><span class="ic">💬</span>Comptes Discord reliés <small>{{ comptes|length }}</small></h2></div>
 <div class="table-wrap"><table><thead><tr><th>Pseudo</th><th>Discord</th><th>BattleTag</th><th>Clé</th><th>Relié le</th><th></th></tr></thead><tbody>
 {% for c in comptes %}<tr><td class="nom">{{ c.pseudo }}</td><td>{{ c.discord_nom }}</td>
 <td>{% if c.battletag %}{{ c.battletag }}{% elif c.battletag_saisi %}{{ c.battletag_saisi }} <span class="puce">saisi</span>{% else %}—{% endif %}</td>
 <td>{{ "créée sur le site" if c.cle else "cles.txt" }}</td><td>{{ c.lie_le[:16].replace("T", " ") }}</td>
 <td><form method="post" onsubmit="return confirm('Délier ce compte ? La clé créée sur le site sera supprimée.')">
 <input type="hidden" name="action" value="delier"><input type="hidden" name="discord_id" value="{{ c.discord_id }}">
 <button class="sec" type="submit">Délier</button></form></td></tr>
 {% else %}<tr><td colspan="6">Aucun compte relié.</td></tr>{% endfor %}
 </tbody></table></div></section>
<section class="carte bloc" data-onglet="comptes"><div class="bloc-tete"><h2><span class="ic">🗝️</span>Clés de cles.txt sans compte Discord <small>{{ sans_compte|length }}</small></h2></div>
 {% if sans_compte %}<div class="puces">{% for p in sans_compte %}<span class="puce">{{ p }}</span>{% endfor %}</div>
 {% else %}<p>Tout le monde est relié.</p>{% endif %}</section>
<section class="carte bloc" data-onglet="maintenance"><div class="bloc-tete"><h2><span class="ic">⚒️</span>Métiers</h2></div>
 <form method="post"><input type="hidden" name="action" value="metiers"><div><button class="sec" type="submit">Relire les métiers maintenant</button></div></form>
 <small>Lus automatiquement une fois par jour (première collecte après 5 h), en tâche de fond. Voir le journal de l'app.</small></section>
<section class="carte bloc danger" data-onglet="maintenance"><div class="bloc-tete"><h2><span class="ic">⚠️</span>Zone dangereuse</h2></div>
 <form method="post" onsubmit="return confirm('Vider toute la progression ? Une copie est gardée.')">
 <input type="hidden" name="action" value="reinitialiser"><div><button class="danger-btn" type="submit">Vider la base de progression</button></div></form>
 <small>Personnages, historique, tableau d'honneur, envois (contributeurs) et associations personnage ↔ joueur.
 Les comptes Discord, les pseudos, les clés et les BattleTags sont conservés, et personne n'est déconnecté.</small></section>
""" + PIED + """</div>
<script>
function filtrerAdmin(){var e=document.getElementById("f-etat").value,q=document.getElementById("f-texte").value.toLowerCase();
 document.querySelectorAll("tr[data-etat]").forEach(function(tr){
  tr.style.display=(!e||tr.dataset.etat.split(" ").indexOf(e)>=0)&&tr.dataset.texte.indexOf(q)>=0?"":"none";});}
function ongletAdmin(c){document.querySelectorAll("#onglets-admin [role=tab]").forEach(function(b){b.setAttribute("aria-selected",b.dataset.cible===c);});
 document.querySelectorAll("section[data-onglet]").forEach(function(sec){sec.hidden=sec.dataset.onglet!==c;});
 try{sessionStorage.setItem("onglet-admin",c);}catch(e){}}
(function(){var t=document.getElementById("onglets-admin");t.hidden=false;
 t.addEventListener("click",function(e){var b=e.target.closest("[role=tab]");if(b)ongletAdmin(b.dataset.cible);});
 var c=null;try{c=sessionStorage.getItem("onglet-admin");}catch(e){}
 ongletAdmin(c&&document.querySelector("section[data-onglet='"+c+"']")?c:"persos");})();
</script></body></html>"""


@app.context_processor
def contexte():
    return {"discord_actif": bool(DISCORD_SECRET), "version": VERSION, "couleur": couleur, "embleme": embleme,
            "icone_perso": icone_perso,
            "url_connexion": url_discord, "navigation": NAVIGATION, "onglets_connectes": ONGLETS_CONNECTES, "est_admin": est_admin,
            "nav_actif": ONGLET_DE.get(request.endpoint, "compte"), "ariane": ARIANE.get(request.endpoint)}


# Navigation (v1.22.0) : (clé, lien, libellé) ; onglet actif et fil d'Ariane déduits de l'endpoint de la requête.
NAVIGATION = [("accueil", "./", "Accueil"), ("raids", "raids", "Raids"), ("loots", "loots", "Loots"), ("membres", "membres", "Membres"),
              ("progression", "progression", "Progression"), ("metiers", "metiers", "Métiers"),
              ("stats", "stats", "Statistiques")]
ONGLETS_CONNECTES = {"loots", "metiers"}  # réservés aux membres connectés : cadenas, absents sans connexion Discord
ONGLET_DE = {"index": "accueil", "route_membres": "membres", "route_perso": "membres", "route_progression": "progression",
             "route_stats": "stats", "route_record": "stats", "route_metiers": "metiers", "route_raids": "raids", "route_loots": "loots", "route_raid": "raids"}
ARIANE = {"route_perso": [("membres", "Membres")], "route_raid": [("raids", "Raids")], "route_record": [("stats", "Statistiques")]}


def est_admin():
    return bool(session.get("discord")) and session["discord"]["id"] in ADMINS


def compte_connecte(con):
    d = session.get("discord")
    return d and con.execute("SELECT * FROM comptes WHERE discord_id=?", (d["id"],)).fetchone()


def verifier_token():
    # Token vide dans les options = routes protégées fermées (sinon ?token= suffirait).
    if not TOKEN or not hmac.compare_digest(request.args.get("token", "").encode(), TOKEN.encode()):
        abort(403)


def donnees_membres(con):
    """Classement et chiffres communs à l'accueil, aux membres et à la progression (hors exclus)."""
    persos = con.execute(f"SELECT * FROM personnages WHERE nom NOT IN (SELECT nom FROM inactifs) "
                         f"ORDER BY {ORDRE_CLASSEMENT}").fetchall()
    g24 = gains(con, 24)
    return {"persos": persos, "g24": g24,
            "total24": sum(v for v in g24.values() if v > 0),
            "actifs": sum(1 for v in g24.values() if v > 0),
            "nb60": sum(1 for p in persos if p["niveau"] == 60),
            "moyenne": f"{sum(p['niveau'] for p in persos) / len(persos):.1f}" if persos else "—",
            "maj": max((p["maj"] for p in persos), default="")[:16].replace("T", " "),
            "classes": {p["nom"]: p["classe"] for p in persos},
            "couleur": lambda c: couleur(c, "#e6eefb")}  # texte clair par défaut


TYPES_ACTIVITE = {"niveau": "Niveau", "boss": "Boss", "raid": "Raid", "loot": "Loot"}


def date_fil(iso):
    """« 13/12 21:04 », ou « 13/12 » pour une date sans heure (raid saisi à la main)."""
    if not iso:
        return ""
    d = datetime.datetime.fromisoformat(iso)
    return d.strftime("%d/%m %H:%M") if len(iso) > 10 else d.strftime("%d/%m")


def premieres_victoires(con):
    """Première victoire sur chaque boss (par encounterID ramené à l'id de base, sinon instance + nom), récente d'abord."""
    premiers = {}
    for b in con.execute("""SELECT b.nom, b.encounter, COALESCE(b.heure, r.date) AS quand, r.id AS raid, r.instance
                            FROM raid_boss b JOIN raids r ON r.id = b.raid WHERE b.tue AND COALESCE(b.heure, r.date) IS NOT NULL"""):
        e = b["encounter"]
        cle = (e % 10000 if e >= 100000 else e) if e else (b["instance"], b["nom"].casefold())
        if cle not in premiers or b["quand"] < premiers[cle]["date"]:
            premiers[cle] = {"type": "boss", "date": b["quand"], "boss": b["nom"], "raid": b["raid"], "instance": b["instance"]}
    return sorted(premiers.values(), key=lambda a: a["date"], reverse=True)


def activite(con, avec_loots, limite=12):
    """Fil de l'accueil (v1.22.0) : montées de niveau, premières victoires sur un boss, raids et, pour les
    membres connectés, loots ; les plus récents d'abord. Un loot est daté par son raid (fin, sinon début).
    Les montées de niveau prennent au plus la moitié du fil, pour que les raids restent visibles."""
    classes = {r[0]: r[1] for r in con.execute("SELECT nom, classe FROM personnages")}
    exclus = inactifs(con)
    fil = [{"type": "niveau", "date": h["date"], "nom": h["nom"], "niveau": h["niveau"], "classe": classes.get(h["nom"], "")}
           for h in con.execute("SELECT * FROM historique WHERE nom NOT IN (SELECT nom FROM inactifs) "
                                "ORDER BY date DESC LIMIT ?", (limite,))]
    fil += premieres_victoires(con)
    for (rid,) in con.execute("SELECT id FROM raids WHERE date IS NOT NULL ORDER BY COALESCE(fin, date) DESC, id DESC LIMIT ?",
                              (limite,)):
        r = resume_raid(con, rid)
        fil.append({**r, "type": "raid", "date": r["fin"] or r["date"]})  # bilan du raid : à sa fin, au-dessus des boss
    if avec_loots:
        icones = icones_presentes()
        for l in con.execute("""SELECT l.*, o.nom, o.qualite, o.icone, COALESCE(r.fin, r.date) AS quand FROM loots l
                                JOIN raids r ON r.id = l.raid LEFT JOIN objets o ON o.id = l.objet
                                WHERE COALESCE(r.fin, r.date) IS NOT NULL ORDER BY quand DESC, l.id DESC LIMIT ?""", (limite,)):
            fil.append({"type": "loot", "date": l["quand"], "receveur": l["receveur"], "classe": classes.get(l["receveur"], ""),
                        "fiche": l["receveur"] in classes and l["receveur"] not in exclus,
                        "reponse": REPONSES.get(l["reponse"], ""), "objet": objet_affiche(
                            {"id": l["objet"], "nom": l["nom"], "qualite": l["qualite"], "icone": l["icone"]}, icones)})
    fil.sort(key=lambda a: a["date"], reverse=True)
    autres = [a for a in fil if a["type"] != "niveau"][:limite]
    niveaux = [a for a in fil if a["type"] == "niveau"][:max(limite // 2, limite - len(autres))]
    return sorted(niveaux + autres[:limite - len(niveaux)], key=lambda a: a["date"], reverse=True)


def connecte_discord():
    return bool(DISCORD_SECRET and session.get("discord"))


@app.route("/")
def index():
    connecte = connecte_discord()
    with db() as con:
        m = donnees_membres(con)
        progression = progression_raids(con)
        fil = activite(con, connecte)
        _, morts = classement_morts(con)
        raids = liste_raids(con)
        premiers = premieres_victoires(con)
        nb_recettes = con.execute("SELECT COUNT(DISTINCT recette) FROM recettes_connues").fetchone()[0]
    mois = aujourdhui().isoformat()[:7]
    return render_template_string(
        ACCUEIL, guilde=NOM_GUILDE, progression=progression, date_courte=date_courte, date_fil=date_fil,
        activite=fil, types_activite=TYPES_ACTIVITE, connecte=connecte, mort_un=morts[0] if morts else None,
        boss_tues=sum(i["tues"] for i in progression), boss_total=sum(i["total"] for i in progression),
        dernier_boss=premiers[0] if premiers else None, dernier_raid=raids[0] if raids else None,
        raids_mois=sum(1 for r in raids if (r["date"] or "")[:7] == mois), nb_recettes=nb_recettes, **m)


@app.route("/membres")
def route_membres():
    with db() as con:
        m = donnees_membres(con)
        proprios = proprietaires(con, [p["nom"] for p in m["persos"]])
        rangs = noms_rangs(con)
    return render_template_string(
        MEMBRES, guilde=NOM_GUILDE, titre="Membres", proprios=proprios, rangs=rangs,
        avec_rangs=any(p["rang"] is not None for p in m["persos"]), cle_classe=cle_classe,
        liste_classes=sorted({(cle_classe(p["classe"]), NOMS_CLASSES.get(cle_classe(p["classe"]), p["classe"]))
                              for p in m["persos"]}, key=lambda c: c[1]),  # « Guerrier » et « Guerrière » regroupés
        **m)


@app.route("/progression")
def route_progression():
    with db() as con:
        m = donnees_membres(con)
        rows = con.execute("SELECT * FROM exploits ORDER BY palier, rang").fetchall()
        recents = con.execute("SELECT * FROM historique WHERE nom NOT IN (SELECT nom FROM inactifs) "
                              "ORDER BY date DESC LIMIT 15").fetchall()
        compte = compte_connecte(con)
        proprios = proprietaires(con, [p["nom"] for p in m["persos"]])
        mes_noms = [n for n, a in proprios.items()
                    if compte and a["pseudo"].casefold() == compte["pseudo"].casefold()]
        donnees_courbe = courbe(con, mes_noms)
    exploits = {}
    for e in rows:
        exploits.setdefault(e["palier"], []).append(e)
    return render_template_string(
        PROGRESSION, guilde=NOM_GUILDE, titre="Progression", paliers=PALIERS, exploits=exploits, medailles=MEDAILLES,
        recents=recents, donnees_courbe=donnees_courbe, connecte=bool(compte), **m)


@app.route("/stats")
def route_stats():
    with db() as con:
        categories_morts, morts = classement_morts(con)
        donjons, boss = classement_donjons(con)
        records = records_guilde(con)
        top = contributeurs(con, 3)
    return render_template_string(STATS, guilde=NOM_GUILDE, titre="Statistiques", morts=morts, donjons=donjons, boss=boss, records=records,
                                  categories_morts=categories_morts, top=top, couleur=lambda c: couleur(c, "#e6eefb"))


@app.route("/stats/<int:stat>")
def route_record(stat):
    with db() as con:
        r = classement_record(con, stat)
    if r is None:
        abort(404)
    autres = next(stats for g, stats in RECORDS if g == r["groupe"])
    return render_template_string(RECORD_PAGE, guilde=NOM_GUILDE, titre=r["libelle"], r=r, autres=autres,
                                  nombre=lambda n: f"{n:,}".replace(",", "\u202f"), couleur=lambda c: couleur(c, "#e6eefb"))


@app.route("/perso/<path:nom>")
def route_perso(nom):
    with db() as con:
        f = fiche(con, nom)
        # Métiers (v1.16.0) : membres connectés seulement
        metiers = metiers_perso(con, nom) if f and DISCORD_SECRET and session.get("discord") else None
        lu = reglage(con, "metiers_lus")
        raids = raids_perso(con, nom, bool(DISCORD_SECRET and session.get("discord"))) if f else None
    if f is None:
        abort(404)
    return render_template_string(FICHE, guilde=NOM_GUILDE, titre=nom, titre_cache=True, ordinal=ordinal, medailles=MEDAILLES,
                                  date_lisible=date_lisible, metiers=metiers, metiers_lus=date_lisible(lu) if lu else None,
                                  raids=raids, date_courte=date_courte, **f)


def formulaire(**kw):
    return render_template_string(FORMULAIRE, guilde=NOM_GUILDE, titre="Envoyer mes données", **kw)


def page_compte(**kw):
    return render_template_string(COMPTE, guilde=NOM_GUILDE, titre="Mon compte", admin=est_admin(), **kw)


@app.route("/<any('logo.png', 'banniere.jpg'):fichier>")
def route_image(fichier):
    return send_file(Path(__file__).with_name(fichier), max_age=86400)


@app.route("/collecter", methods=["GET", "POST"])
def route_collecter():
    verifier_token()
    mises_a_jour, source = collecter()
    metiers = lancer_metiers() if metiers_a_lire() else False  # une fois par jour, en tâche de fond
    return jsonify(ok=True, mises_a_jour=mises_a_jour, source=source, metiers=metiers)


@app.route("/icone/boss/<int:eid>.jpg")
def route_icone_boss(eid):
    if eid not in BOSS:
        abort(404)
    f = icone_boss(eid)
    if f is None:
        abort(404)
    return send_file(f, mimetype="image/jpeg", max_age=30 * 86400)


@app.route("/icone/<int:icone>.jpg")
def route_icone(icone):
    f = dossier_icones() / f"{icone}.jpg"
    if not f.exists():
        abort(404)
    return send_file(f, mimetype="image/jpeg", max_age=30 * 86400)


@app.route("/metiers")
def route_metiers():
    """Recettes connues dans la guilde, par métier (membres connectés seulement)."""
    if not DISCORD_SECRET:
        abort(404)
    if not session.get("discord"):
        return redirect(url_discord())
    with db() as con:
        onglets = metiers_guilde(con)
        lu = reglage(con, "metiers_lus")
    return render_template_string(METIERS_PAGE, guilde=NOM_GUILDE, titre="Métiers de la guilde", onglets=onglets,
                                  lu=date_lisible(lu) if lu else None, normaliser=normaliser)


@app.route("/recap", methods=["GET", "POST"])
def route_recap():
    verifier_token()
    return jsonify(ok=True, envoye=bool(recap()))


@app.route("/reinitialiser", methods=["POST"])
def route_reinitialiser():
    """Vide toutes les tables (tests). Copie de sauvegarde dans <DB>.avant-reset."""
    verifier_token()
    return jsonify(ok=True, supprimes=reinitialiser())


def reinitialiser():
    """Vide la progression et les associations de personnages, pas les comptes (pseudos, clés,
    BattleTags) ni les sessions. Copie de sauvegarde dans <DB>.avant-reset."""
    with db() as con, sqlite3.connect(DB + ".avant-reset") as copie:
        con.backup(copie)
        return {t: con.execute(f"DELETE FROM {t}").rowcount
                for t in ("personnages", "historique", "exploits", "envois", "proprietaires", "inactifs", "morts",
                          "statistiques", "metiers", "recettes_connues", "reglages")}


@app.route("/envoyer", methods=["POST"])
def route_envoyer():
    pseudo = contributeur(request.headers.get("X-Cle"))
    if not pseudo:
        abort(403)
    texte = request.get_data(as_text=True)
    persos = analyser_export(texte)
    if not persos:
        return jsonify(ok=False, erreur="Fichier vide ou invalide"), 400
    n = integrer(persos, pseudo, analyser_dates(texte), analyser_rangs(texte))
    with db() as con:
        associer(con, pseudo, analyser_mes_persos(texte), "addon")
    return jsonify(ok=True, personnages=len(persos), nouveautes=n)


@app.route("/contribuer", methods=["GET", "POST"])
def route_contribuer():
    with db() as con:
        compte = compte_connecte(con)
    connecte = compte["pseudo"] if compte else None
    if request.method == "GET":
        return formulaire(pseudo=connecte)
    pseudo = connecte or contributeur(request.form.get("cle"))
    if not pseudo:
        return formulaire(message="Clé inconnue.", classe="err"), 403
    f = request.files.get("fichier")
    texte = f.read().decode("utf-8", errors="ignore") if f else ""
    persos = analyser_export(texte)
    if not persos:
        return formulaire(message="Fichier vide ou invalide.", classe="err", pseudo=connecte), 400
    n = integrer(persos, pseudo, analyser_dates(texte), analyser_rangs(texte))
    with db() as con:
        associer(con, pseudo, analyser_mes_persos(texte), "addon")
    return formulaire(classe="ok", pseudo=connecte,
                      message=f"Merci {pseudo} ! {len(persos)} personnages lus, {n} mises à jour.")


# ---------- Connexion Discord ----------
# v1.10.1 : le state OAuth est un jeton signé et horodaté, pas une valeur rangée dans la session.
# Le retour de Discord aboutit ainsi même dans un autre navigateur que celui de départ (l'app
# Discord mobile rouvre l'URL de retour dans le navigateur par défaut). Les liens « Connexion
# Discord » pointent directement sur discord.com : un lien touché, et non une redirection, est
# ce qui permet à iOS / Android d'ouvrir l'app Discord si elle est installée.
ETAT_VALIDITE = 600  # secondes


def signeur_etat():
    return URLSafeTimedSerializer(app.secret_key, salt="discord-etat")


def url_discord():
    """URL d'autorisation Discord avec un state frais."""
    return "https://discord.com/oauth2/authorize?" + urlencode({
        "response_type": "code", "client_id": DISCORD_ID, "scope": "identify guilds.members.read connections",
        "redirect_uri": URL_SITE + "/auth/discord/callback", "prompt": "none",
        "state": signeur_etat().dumps(secrets.token_urlsafe(8))})


def etat_valide(etat):
    try:
        signeur_etat().loads(etat or "", max_age=ETAT_VALIDITE)
        return True
    except BadSignature:  # y compris SignatureExpired
        return False


@app.route("/connexion")
def route_connexion():
    if not DISCORD_SECRET:
        abort(404)
    return redirect(url_discord())


@app.route("/auth/discord/callback")
def route_retour_discord():
    if not DISCORD_SECRET or "code" not in request.args or not etat_valide(request.args.get("state")):
        return page_compte(message="Connexion annulée ou expirée, réessaie.", classe="err"), 400
    try:
        r = requests.post(API_DISCORD + "/oauth2/token", auth=(DISCORD_ID, DISCORD_SECRET), timeout=10, data={
            "grant_type": "authorization_code", "code": request.args["code"],
            "redirect_uri": URL_SITE + "/auth/discord/callback"})
        r.raise_for_status()
        entete = {"Authorization": "Bearer " + r.json()["access_token"]}
        r = requests.get(API_DISCORD + "/users/@me", headers=entete, timeout=10)
        r.raise_for_status()
        utilisateur = r.json()
        membre = requests.get(f"{API_DISCORD}/users/@me/guilds/{DISCORD_SERVEUR}/member", headers=entete, timeout=10)
        connexions = requests.get(API_DISCORD + "/users/@me/connections", headers=entete, timeout=10)
    except (requests.RequestException, KeyError, ValueError) as e:
        print("Erreur de connexion Discord :", e, flush=True)
        return page_compte(message="Discord ne répond pas, réessaie dans un instant.", classe="err"), 502
    membre = membre.json() if membre.status_code == 200 else None
    if utilisateur["id"] not in ADMINS:  # les admins passent toujours
        if not membre:
            return page_compte(message="Tu n'es pas sur le serveur Discord de la guilde.", classe="err"), 403
        if DISCORD_ROLE and DISCORD_ROLE not in membre.get("roles", []):
            return page_compte(message="Il te faut le rôle de la guilde sur Discord.", classe="err"), 403
    noms = [n for n in ((membre or {}).get("nick"), utilisateur.get("global_name"), utilisateur["username"]) if n]
    session.clear()
    session.permanent = True
    session["discord"] = d = {"id": utilisateur["id"], "nom": noms[0], "noms": noms,
                              "battletag": battletag(connexions),
                              # v1.19.0 : rôle qui peut créer et modifier les raids (lu à la connexion)
                              "raid": bool(DISCORD_ROLE_RAID and DISCORD_ROLE_RAID in (membre or {}).get("roles", []))}
    with db() as con:
        con.execute("UPDATE comptes SET discord_nom=?, battletag=? WHERE discord_id=?",
                    (d["nom"], d["battletag"], d["id"]))
        if not compte_connecte(con):
            liaison_auto(con, d)
    return redirect(URL_SITE + "/moi")


def battletag(reponse):
    """BattleTag du compte Battle.net lié au compte Discord (scope connections), ou None.
    Un échec de cette lecture ne bloque pas la connexion."""
    try:
        liste = reponse.json() if reponse.status_code == 200 else []
        return next((c["name"] for c in liste if c.get("type") == "battlenet" and c.get("name")), None)
    except (ValueError, TypeError, AttributeError, KeyError):
        return None


@app.route("/deconnexion")
def route_deconnexion():
    session.clear()
    return redirect("./")


@app.route("/moi", methods=["GET", "POST"])
def route_moi():
    if not DISCORD_SECRET:
        abort(404)
    d = session.get("discord")
    if not d:
        return page_compte()
    message, classe = None, "ok"
    with db() as con:
        compte = compte_connecte(con)
        action = request.form.get("action") if request.method == "POST" else None
        if action == "lier" and not compte:
            pseudo = contributeur(request.form.get("cle"))
            if not pseudo:
                message, classe = "Clé inconnue.", "err"
            elif con.execute("SELECT 1 FROM comptes WHERE pseudo=?", (pseudo,)).fetchone():
                message, classe = "Ce pseudo est déjà relié à un autre compte Discord : contacte un officier.", "err"
            else:
                lier(con, d, pseudo)
                message = f"Compte relié à {pseudo}."
        elif action == "creer" and not compte:
            pseudo = request.form.get("pseudo", "").strip()
            if not PSEUDO_VALIDE.match(pseudo):
                message, classe = "Pseudo invalide : 2 à 24 caractères, sans espace ni « : ».", "err"
            elif con.execute("SELECT 1 FROM comptes WHERE pseudo=?", (pseudo,)).fetchone():
                message, classe = "Ce pseudo est déjà relié à un autre compte Discord : contacte un officier.", "err"
            elif pseudo_du_fichier(pseudo):
                # Pseudo déjà dans cles.txt : relié seulement s'il correspond à un nom Discord du membre.
                if pseudo.casefold() in {n.casefold() for n in d.get("noms", [d["nom"]])}:
                    lier(con, d, pseudo_du_fichier(pseudo))
                    message = f"Compte relié à {pseudo_du_fichier(pseudo)} (même nom que sur Discord)."
                else:
                    message, classe = ("Ce pseudo a déjà une clé : utilise « J'ai déjà reçu une clé », "
                                       "ou prends ce pseudo comme surnom sur le serveur Discord."), "err"
            else:
                lier(con, d, pseudo, nouvelle_cle(con))
                message = f"Bienvenue {pseudo} ! Ta clé est prête."
        elif action == "battletag" and compte:
            saisi = request.form.get("battletag", "").strip()
            if saisi and not BATTLETAG_VALIDE.match(saisi):
                message, classe = "BattleTag invalide : il doit ressembler à Nom#1234.", "err"
            else:
                con.execute("UPDATE comptes SET battletag_saisi=? WHERE discord_id=?", (saisi or None, d["id"]))
                message = f"BattleTag enregistré : {saisi}." if saisi else "BattleTag effacé."
        elif action == "reclamer" and compte:
            nom = request.form.get("nom", "")
            deja = proprietaires(con, [nom]).get(nom)
            if not con.execute("SELECT 1 FROM personnages WHERE nom=?", (nom,)).fetchone():
                message, classe = "Personnage inconnu.", "err"
            elif deja and deja["pseudo"].casefold() != compte["pseudo"].casefold():
                message, classe = f"{nom} est déjà associé à {deja['pseudo']} : contacte un officier.", "err"
            else:
                associer(con, compte["pseudo"], [nom], "manuel")
                message = f"{nom} est associé à ton compte."
        elif action == "retirer" and compte:
            con.execute("DELETE FROM proprietaires WHERE nom=? AND pseudo=? AND source='manuel'",
                        (request.form.get("nom", ""), compte["pseudo"]))
            message = "Personnage retiré."
        elif action == "regenerer" and compte:
            con.execute("UPDATE comptes SET cle=? WHERE discord_id=?", (nouvelle_cle(con), d["id"]))
            message = "Nouvelle clé créée. L'ancienne ne fonctionne plus."
        compte = compte_connecte(con)
        mes_persos, libres, infos, exclus = [], [], {}, {}
        if compte:
            noms = [r["nom"] for r in con.execute("SELECT nom FROM personnages ORDER BY nom")]
            proprios = proprietaires(con, set(noms) | {r["nom"] for r in con.execute("SELECT nom FROM proprietaires")})
            mes_persos = [{"nom": n, **p} for n, p in sorted(proprios.items())
                          if p["pseudo"].casefold() == compte["pseudo"].casefold()]
            libres = [n for n in noms if n not in proprios]
        infos = {r["nom"]: r for r in con.execute("SELECT * FROM personnages")}
        exclus = inactifs(con)
    return page_compte(compte=compte, cle=cle_du_compte(compte) if compte else None, sources=SOURCES,
                       mes_persos=mes_persos, libres=libres, infos=infos, exclus=exclus, motifs=MOTIFS,
                       message=message, classe=classe), 400 if classe == "err" else 200


@app.route("/admin", methods=["GET", "POST"])
def route_admin():
    if not est_admin():
        abort(403)
    message, classe = None, "ok"
    action = request.form.get("action") if request.method == "POST" else None
    if action == "delier":
        with db() as con:
            con.execute("DELETE FROM comptes WHERE discord_id=?", (request.form.get("discord_id"),))
        message = "Compte délié."
    elif action == "associer":
        nom, pseudo = request.form.get("nom", ""), request.form.get("pseudo", "")
        with db() as con:
            connus = {r[0] for r in con.execute("SELECT nom FROM personnages UNION SELECT nom FROM proprietaires")}
            if nom in connus and not pseudo:
                con.execute("DELETE FROM proprietaires WHERE nom=?", (nom,))
                message = f"{nom} n'est plus associé."
            elif nom in connus and pseudo in joueurs(con):
                associer(con, pseudo, [nom], "admin")
                message = f"{nom} est associé à {pseudo}."
            else:
                message, classe = "Personnage ou joueur inconnu.", "err"
    elif action == "desactiver" and request.form.get("motif") in MOTIFS:
        nom = request.form.get("nom", "")
        with db() as con:
            if con.execute("SELECT 1 FROM personnages WHERE nom=?", (nom,)).fetchone():
                desactiver(con, nom, request.form["motif"])
                message = f"{nom} est exclu de la progression ({MOTIFS[request.form['motif']].lower()})."
            else:
                message, classe = "Personnage inconnu.", "err"
    elif action == "reactiver":
        nom = request.form.get("nom", "")
        with db() as con:
            reactiver(con, nom)
        message = f"{nom} est réintégré dans la progression."
    elif action == "dissocier":
        with db() as con:
            con.execute("DELETE FROM proprietaires WHERE nom=?", (request.form.get("nom"),))
        message = "Personnage dissocié."
    elif action == "rangs":
        with db() as con:
            for cle, valeur in request.form.items():
                if not (cle.startswith("rang_") and cle[5:].isdigit()):
                    continue
                nom = valeur.strip()[:40]
                if nom:
                    con.execute("INSERT INTO rangs VALUES(?,?) ON CONFLICT(id) DO UPDATE SET nom=excluded.nom",
                                (int(cle[5:]), nom))
                else:
                    con.execute("DELETE FROM rangs WHERE id=?", (int(cle[5:]),))
            nouveau = request.form.get("nouveau_id", "").strip()
            if nouveau.isdigit() and request.form.get("nouveau_nom", "").strip():
                con.execute("INSERT INTO rangs VALUES(?,?) ON CONFLICT(id) DO UPDATE SET nom=excluded.nom",
                            (int(nouveau), request.form["nouveau_nom"].strip()[:40]))
        message = "Noms des rangs enregistrés."
    elif action == "metiers":
        if lancer_metiers():
            message = "Lecture des métiers lancée (une à deux minutes la première fois)."
        else:
            message, classe = "API Blizzard inactive ou lecture déjà en cours.", "err"
    elif action == "reinitialiser":
        vides = reinitialiser()
        message = (f"Base vidée ({vides['personnages']} personnages, {vides['proprietaires']} associations). "
                   "Copie dans guilde.db.avant-reset.")
    with db() as con:
        comptes = con.execute("SELECT * FROM comptes ORDER BY pseudo").fetchall()
        tous_persos = sorted({r[0] for r in con.execute(
            "SELECT nom FROM personnages UNION SELECT nom FROM proprietaires")}, key=str.casefold)
        proprios = proprietaires(con, tous_persos)
        infos = {r["nom"]: r for r in con.execute("SELECT * FROM personnages")}
        exclus = inactifs(con)
        lignes = [{"nom": n, "info": infos.get(n), "pseudo": proprios.get(n, {}).get("pseudo"),
                   "source": proprios.get(n, {}).get("source"), "inactif": exclus.get(n)} for n in tous_persos]
        lignes.sort(key=lambda l: (l["pseudo"] is not None, -(l["info"]["niveau"] if l["info"] else 0), l["nom"].casefold()))
        liste_joueurs = joueurs(con)
        contribs = contributeurs(con)
        noms = noms_rangs(con)
        effectifs = dict(con.execute("SELECT rang, COUNT(*) FROM personnages WHERE rang IS NOT NULL GROUP BY rang").fetchall())
        liste_rangs = [{"id": i, "nom": noms.get(i, ""), "membres": effectifs.get(i, 0)}
                       for i in sorted(set(noms) | set(effectifs))]
    lies = {c["pseudo"].casefold() for c in comptes}
    return render_template_string(
        ADMIN, guilde=NOM_GUILDE, titre="Administration", comptes=comptes, message=message, classe=classe,
        lignes=lignes, sources=SOURCES, joueurs=liste_joueurs, contribs=contribs, motifs=MOTIFS, rangs=liste_rangs,
        sans_compte=sorted((p for p in cles_fichier() if p.casefold() not in lies), key=str.casefold))


RAIDS_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Raids — {{ guilde }}</title>""" + STYLE + """</head><body><div class="page">
""" + ENTETE + """
{% if message %}<div class="msg {{ classe }}">{{ message }}</div>{% endif %}
{% if editeur %}<section class="grille2">
<div class="carte bloc"><div class="bloc-tete"><h2><span class="ic">📜</span> Importer un rapport Warcraft Logs</h2></div>
{% if wcl %}<form method="post"><input type="hidden" name="action" value="importer">
<label>Lien du rapport<input name="lien" required placeholder="https://forever.warcraftlogs.com/reports/…"></label>
<small>Un raid est créé par instance du rapport (combats de 10 joueurs ou plus) : boss tués, wipes, participants.</small>
<div><button type="submit">Importer</button></div></form>
{% else %}<p class="vide">Import désactivé : renseigner les options <code>wcl_client_id</code> et <code>wcl_client_secret</code> de l'app.</p>{% endif %}</div>
<div class="carte bloc"><div class="bloc-tete"><h2><span class="ic">✍️</span> Créer un raid à la main</h2></div>
<form method="post"><input type="hidden" name="action" value="creer">
<label>Date<input type="date" name="date" required></label>
<label>Instance<input name="instance" list="instances" required></label>
<label>Note<input name="note" maxlength="200"></label>
<div><button type="submit">Créer</button></div></form></div>
<datalist id="instances">{% for i in instances %}<option value="{{ i }}">{% endfor %}</datalist>
</section>{% endif %}
<section class="carte bloc">
<div class="bloc-tete"><h2>Raids de la guilde <small>{{ raids|length }} raid{{ "s" if raids|length > 1 }}</small></h2></div>
{% if raids %}<div class="table-wrap"><table><thead><tr><th>Date</th><th>Instance</th><th>Boss tués</th><th>Participants</th><th>Log</th></tr></thead><tbody>
{% for r in raids %}<tr><td class="num">{{ date_courte(r.date) }}</td>
<td class="nom"><a class="lien-perso" href="raids/{{ r.id }}">{{ r.instance }}</a></td>
<td class="num">{{ r.boss_tues }}/{{ r.boss_total }}</td><td class="num">{{ r.participants }}</td>
<td>{% if r.lien_wcl %}<a href="{{ r.lien_wcl }}" target="_blank" rel="noopener">Warcraft Logs</a>{% else %}—{% endif %}</td></tr>
{% endfor %}</tbody></table></div>
{% else %}<div class="vide-etat">Aucun raid enregistré pour l'instant.</div>{% endif %}
{% if not connecte and discord_actif %}<small>Les loots sont visibles des membres connectés : <a href="{{ url_connexion() }}">connexion Discord</a>.</small>{% endif %}
</section>
""" + PIED + """</div></body></html>"""

RAID_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<base href="../"><title>{{ raid.instance }} du {{ date_courte(raid.date) }} — {{ guilde }}</title>""" + STYLE + WOWHEAD_JS + """</head><body>""" + RECETTE + """<div class="page">
""" + ENTETE + """
{% if message %}<div class="msg {{ classe }}">{{ message }}</div>{% endif %}
<section class="stats">
 <div class="carte stat"><span>Date</span><b class="num">{{ date_courte(raid.date) }}</b><em>{% if raid.fin and raid.date %}{{ raid.date[11:16] }} → {{ raid.fin[11:16] }}{% else %}&nbsp;{% endif %}</em></div>
 <div class="carte stat"><span>Boss tués</span><b class="num">{{ raid.boss_tues }}/{{ raid.boss_total }}</b><em>&nbsp;</em></div>
 <div class="carte stat"><span>Participants</span><b class="num">{{ raid.participants }}</b><em>&nbsp;</em></div>
 <div class="carte stat"><span>Loots</span><b class="num">{{ nb_loots if connecte else "—" }}</b><em>{% if raid.lien_wcl %}<a href="{{ raid.lien_wcl }}" target="_blank" rel="noopener">Warcraft Logs</a>{% else %}&nbsp;{% endif %}</em></div>
</section>
{% if raid.note %}<p class="carte bloc">{{ raid.note }}</p>{% endif %}

<section class="carte bloc" id="boss">
<div class="bloc-tete"><h2>Boss <small>{{ raid.instance }}</small></h2>
<a class="cta sec fiche" href="raids">Tous les raids</a></div>
<div class="table-wrap"><table><thead><tr><th>Boss</th><th>Résultat</th><th>Wipes</th><th>Heure</th><th>Durée</th>{% if editeur %}<th></th>{% endif %}</tr></thead><tbody>
{% for b in boss %}<tr><td class="nom">{% if b.lien %}<a class="lien-perso" href="{{ b.lien }}" target="_blank" rel="noopener">{{ b.nom }}</a>{% else %}{{ b.nom }}{% endif %}</td>
<td>{% if b.tue %}<span class="puce verifie">Tué</span>{% else %}<span class="puce exclu">Pas tué</span>{% endif %}</td>
<td class="num">{{ b.wipes or 0 }}</td><td class="num">{{ b.heure[11:16] if b.heure else "—" }}</td><td class="num">{{ b.duree_txt or "—" }}</td>
{% if editeur %}<td><form method="post" class="ligne-form"><input type="hidden" name="action" value="supprimer_boss"><input type="hidden" name="nom" value="{{ b.nom }}">
<button class="sec retirer" title="Retirer ce boss" aria-label="Retirer {{ b.nom }}">×</button></form></td>{% endif %}</tr>
{% else %}<tr><td colspan="6">Aucun boss enregistré.</td></tr>{% endfor %}
</tbody></table></div>
{% if editeur %}<form method="post" class="ligne-form ajout-boss"><input type="hidden" name="action" value="ajouter_boss">
<input name="nom" required placeholder="Ajouter un boss" maxlength="60" list="liste-boss" aria-label="Nom du boss">
<span class="case"><input type="checkbox" name="tue" value="1" checked id="boss-tue"><label for="boss-tue">tué</label></span><button type="submit">Ajouter</button></form>
<datalist id="liste-boss">{% for n in boss_instance %}<option value="{{ n }}">{% endfor %}</datalist>{% endif %}
</section>

<section class="carte bloc" id="participants">
<div class="bloc-tete"><h2>Participants <small>{{ raid.participants }} · nombre de boss affrontés</small></h2></div>
{% for classe, membres in classes %}<div class="sec"><h3 class="r-sous">{{ classe }} · {{ membres|length }}</h3><div class="artisans">
{% for p in membres %}<span class="artisan" style="--c:{{ couleur(p.classe) }}">
{% if p.fiche %}<a class="lien-perso" href="perso/{{ p.nom|urlencode }}">{{ p.nom }}</a>{% else %}{{ p.nom }}{% endif %}
{% if p.boss is not none %} <span class="num">{{ p.boss }}/{{ raid.boss_total }}</span>{% else %} <span class="puce">ajouté</span>{% endif %}
{% if p.joueur %} <span class="num">@{{ p.joueur.pseudo }}</span>{% endif %}
{% if editeur %}<form method="post" class="ligne-form"><input type="hidden" name="action" value="retirer_participant"><input type="hidden" name="nom" value="{{ p.nom }}">
<button class="sec retirer" title="Retirer" aria-label="Retirer {{ p.nom }}">×</button></form>{% endif %}</span>{% endfor %}
</div></div>{% else %}<div class="vide-etat">Aucun participant enregistré.</div>{% endfor %}
{% if editeur %}<form method="post"><input type="hidden" name="action" value="ajouter_participants">
<label>Ajouter des participants<input name="noms" list="liste-persos" placeholder="Noms séparés par des virgules"></label>
<div><button type="submit">Ajouter</button></div></form>{% endif %}
</section>

<section class="carte bloc" id="loots">
<div class="bloc-tete"><h2>Loots <small>{{ "visible des membres connectés" if connecte else "réservé aux membres connectés" }}</small></h2></div>
{% if connecte %}
{% for nom, liste in loots %}<div class="sec"><h3 class="r-sous">{{ nom }}</h3><div class="recettes">
{% for l in liste %}<div class="recette">{{ icone_recette(l.objet) }}<div class="r-corps"><span>{{ lien_recette(l.objet) }}</span>
<span class="r-sous">→ <b>{{ l.receveur }}</b>{% if l.reponse %} · {{ l.reponse }}{% endif %}{% if l.note %} · {{ l.note }}{% endif %}</span>
{% if editeur %}<form method="post" class="ligne-form boss-loot"><input type="hidden" name="action" value="boss_loot"><input type="hidden" name="loot" value="{{ l.id }}">
<select name="boss" aria-label="Boss de ce loot" onchange="this.form.requestSubmit()">{% for n in noms_boss + ["Trash"] + ([nom] if nom not in noms_boss and nom != "Trash" else []) %}<option{% if n == nom %} selected{% endif %}>{{ n }}</option>{% endfor %}</select>
<noscript><button class="sec" type="submit">Changer</button></noscript></form>{% endif %}
{% if editeur %}<form method="post" class="ligne-form suppr"><input type="hidden" name="action" value="supprimer_loot"><input type="hidden" name="loot" value="{{ l.id }}">
<button class="sec retirer" title="Supprimer ce loot" aria-label="Supprimer ce loot">×</button></form>{% endif %}</div></div>
{% endfor %}</div></div>{% else %}<div class="vide-etat">Aucun loot enregistré.</div>{% endfor %}
{% if editeur %}<form method="post"><input type="hidden" name="action" value="ajouter_loots">
<p class="aide">Objet : lien Wowhead ou numéro de l'objet. Les lignes sans objet sont ignorées.</p>
<div class="table-wrap"><table><thead><tr><th>Objet</th><th>Boss</th><th>Receveur</th><th>Réponse</th><th>Note</th></tr></thead><tbody>
{% for i in range(5) %}<tr><td><input name="objet" placeholder="wowhead.com/…/item=…" aria-label="Objet"></td>
<td><select name="boss" aria-label="Boss">{% for n in noms_boss %}<option>{{ n }}</option>{% endfor %}<option>Trash</option></select></td>
<td><input name="receveur" list="liste-persos" aria-label="Receveur"></td>
<td><select name="reponse" aria-label="Réponse">{% for k, v in reponses.items() %}<option value="{{ k }}">{{ v }}</option>{% endfor %}</select></td>
<td><input name="note" maxlength="100" aria-label="Note"></td></tr>{% endfor %}
</tbody></table></div><div><button type="submit">Enregistrer les loots</button></div></form>
{% if boss_a_corriger %}<form method="post"><input type="hidden" name="action" value="reattribuer_boss">
<p class="aide">{{ boss_a_corriger }} loot{{ "s" if boss_a_corriger > 1 }} de RCLootCouncil ne {{ "sont" if boss_a_corriger > 1 else "est" }} pas sous le boss indiqué par les tables de loot.</p>
<div><button type="submit">Corriger les boss</button></div></form>{% endif %}
<details class="rclc"{% if rclc_ouvert %} open{% endif %}><summary>Importer depuis RCLootCouncil</summary>
<form method="post"><input type="hidden" name="action" value="importer_rclc">
<p class="aide">Dans le jeu : <code>/rc history</code> → filtrer sur le raid → Exporter au format <b>JSON</b>, puis coller ici.
Seuls les loots <b>épiques</b> de cette instance, du jour du raid, sont repris. Le boss vient des
tables de loot du raid ; pour un objet qui n'y est pas, c'est celui de RCLootCouncil (le dernier tué) : corrige-le avec sa liste, le choix sera retenu. Un loot déjà présent n'est pas ajouté deux fois.</p>
<textarea name="rclc" rows="6" required placeholder='[{"player":"…","itemID":…,"boss":"…","response":"…"}]' aria-label="Export RCLootCouncil (JSON)"></textarea>
<div><button type="submit">Importer les loots</button></div></form></details>{% endif %}
{% elif discord_actif %}<p class="vide"><a href="{{ url_connexion() }}">Connecte-toi avec Discord</a> pour voir les loots.</p>{% endif %}
</section>

{% if editeur %}<datalist id="liste-persos">{% for n in noms_persos %}<option value="{{ n }}">{% endfor %}</datalist>
<datalist id="instances">{% for i in instances %}<option value="{{ i }}">{% endfor %}</datalist>
<section class="grille2">
<div class="carte bloc"><div class="bloc-tete"><h2>Modifier le raid</h2></div>
<form method="post"><input type="hidden" name="action" value="modifier">
<label>Date<input type="datetime-local" name="date" value="{{ (raid.date or '')[:16] }}" required></label>
<label>Instance<input name="instance" list="instances" value="{{ raid.instance }}" required></label>
{% if inconnus %}<small>Boss inconnus du site ({{ inconnus|map(attribute='nom')|join(', ') }}) : l'instance choisie sera retenue pour les prochains imports.</small>{% endif %}
<label>Note<input name="note" maxlength="200" value="{{ raid.note or '' }}"></label>
<div><button type="submit">Enregistrer</button></div></form></div>
<div class="carte bloc danger"><div class="bloc-tete"><h2>Supprimer le raid</h2></div>
<p>Supprime le raid, ses boss, ses participants et ses loots.</p>
<form method="post" onsubmit="return confirm('Supprimer ce raid ?')"><input type="hidden" name="action" value="supprimer_raid">
<div><button class="danger-btn" type="submit">Supprimer</button></div></form></div>
</section>{% endif %}
""" + PIED + """</div></body></html>"""


def page_raids(**kw):
    with db() as con:
        raids = liste_raids(con)
    return render_template_string(RAIDS_PAGE, guilde=NOM_GUILDE, titre="Raids", raids=raids, date_courte=date_courte,
                                  editeur=peut_editer_raids(), wcl=wcl_actif(), instances=INSTANCES,
                                  connecte=bool(DISCORD_SECRET and session.get("discord")), **kw)


LOOTS_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Loots — {{ guilde }}</title>""" + STYLE + WOWHEAD_JS + """</head><body>""" + RECETTE + """
{% macro perso(l) %}{% if l.fiche %}<a class="lien-perso" href="perso/{{ l.nom|urlencode }}#raids">{{ l.nom }}</a>{% else %}{{ l.nom }}{% endif %}{% endmacro %}
{% macro carte(titre, lignes, valeur, detail) %}{% set p1 = lignes[0] %}
<div class="carte record"><span class="rec-titre">{{ titre }}</span><b class="r-valeur num">{{ valeur(p1) }}</b>
<span class="r-nom" style="color:{{ couleur(p1.classe) }}">{{ perso(p1) }}</span><small class="r-total">{{ detail(p1) }}</small>
{% if lignes|length > 1 %}<ol class="r-suite" start="2">{% for l in lignes[1:] %}<li>{{ perso(l) }} <span class="num">{{ valeur(l) }}</span> <small>{{ detail(l) }}</small></li>{% endfor %}</ol>{% endif %}</div>
{% endmacro %}
<div class="page">
""" + ENTETE + """
<section class="sec" id="stats-loots">
<h2>Statistiques <small>persos avec au moins {{ min_raids }} raids à 20</small></h2>
{% if stats %}<div class="records trois">
{% if plus %}{{ carte("A le plus looté", plus, nb_loots, nb_raids) }}{% endif %}
{{ carte("A le moins looté", moins, nb_loots, nb_raids) }}
{{ carte("N'a plus looté depuis le", attente, dernier_loot, depuis) }}</div>
<div class="carte table-wrap"><table><thead><tr><th>Personnage</th><th>Loots</th><th>Raids</th><th>dont à 20</th><th>Loots par raid</th><th>Dernier loot</th><th>Raids depuis</th></tr></thead><tbody>
{% for l in stats %}<tr><td class="nom" style="color:{{ couleur(l.classe) }}"><span class="dot" style="background:{{ couleur(l.classe) }}"></span>{{ perso(l) }}</td>
<td><b class="num">{{ l.loots }}</b></td><td class="num">{{ l.raids }}</td><td class="num">{{ l.raids20 }}</td>
<td class="num">{{ ("%.1f"|format(l.ratio))|replace(".", ",") }}</td><td class="num">{{ dernier_loot(l) }}</td><td class="num">{{ l.depuis }}</td></tr>
{% endfor %}</tbody></table></div>
{% else %}<p class="vide-etat">Personne n'a encore fait {{ min_raids }} raids à 20.</p>{% endif %}
<small>Loots de tous les raids enregistrés, à 10 comme à 20. Les objets désenchantés ou mis en banque ne comptent pas.</small>
</section>
<section class="carte bloc" id="loots">
<div class="bloc-tete"><h2>Loots attribués <small id="nombre">{{ loots|length }} loot{{ "s" if loots|length > 1 }}</small></h2></div>
{% if loots %}<div class="filtres-loots" id="filtres" hidden>
<input type="search" id="f-texte" placeholder="Objet, perso ou boss…" aria-label="Rechercher un objet, un perso ou un boss">
<select id="f-instance" aria-label="Instance"><option value="">Toutes les instances</option>{% for i in loots|map(attribute="instance")|unique|sort %}<option>{{ i }}</option>{% endfor %}</select>
<select id="f-reponse" aria-label="Réponse"><option value="">Toutes les réponses</option>{% for k in loots|map(attribute="cle_reponse")|unique if k in reponses %}<option value="{{ k }}">{{ reponses[k] }}</option>{% endfor %}</select></div>
<div class="table-wrap"><table id="table-loots"><thead><tr><th>Date</th><th>Objet</th><th>Receveur</th><th>Réponse</th><th>Boss</th><th>Raid</th></tr></thead><tbody>
{% for l in loots %}<tr data-q="{{ normaliser(l.objet.titre ~ ' ' ~ l.receveur ~ ' ' ~ l.boss) }}" data-instance="{{ l.instance }}" data-reponse="{{ l.cle_reponse }}">
<td class="num">{{ date_courte(l.date) }}</td><td><span class="objet-ligne">{{ icone_recette(l.objet, True) }}{{ lien_recette(l.objet) }}</span></td>
<td class="nom" style="color:{{ couleur(l.classe) }}">{{ perso({"nom": l.receveur, "fiche": l.fiche}) }}</td>
<td>{{ l.reponse }}</td><td>{{ l.boss }}</td><td><a href="raids/{{ l.raid }}#loots">{{ l.instance }}</a></td></tr>
{% endfor %}</tbody></table></div>
<p class="vide" id="aucun" hidden>Aucun loot ne correspond.</p>
{% else %}<div class="vide-etat">Aucun loot enregistré pour l'instant.</div>{% endif %}
</section>
""" + PIED + """</div>
<script>
(function(){
 var bloc=document.getElementById("filtres");if(!bloc)return;
 var texte=document.getElementById("f-texte"),inst=document.getElementById("f-instance"),rep=document.getElementById("f-reponse"),
  lignes=document.querySelectorAll("#table-loots tbody tr");
 function norm(t){return t.normalize("NFD").replace(/[\\u0300-\\u036f]/g,"").toLowerCase().trim();}
 function filtrer(){var q=norm(texte.value),n=0;
  lignes.forEach(function(l){var ok=(!q||l.dataset.q.indexOf(q)>=0)&&(!inst.value||l.dataset.instance===inst.value)
   &&(!rep.value||l.dataset.reponse===rep.value);l.hidden=!ok;if(ok)n++;});
  document.getElementById("nombre").textContent=n+" loot"+(n>1?"s":"");
  document.getElementById("aucun").hidden=n>0;}
 [texte,inst,rep].forEach(function(e){e.addEventListener("input",filtrer);});bloc.hidden=false;filtrer();
})();
</script></body></html>"""


@app.route("/loots")
def route_loots():
    """Loots attribués dans tous les raids et statistiques (membres connectés seulement, comme sur la page d'un raid)."""
    if not DISCORD_SECRET:
        abort(404)
    if not session.get("discord"):
        return redirect(url_discord())
    with db() as con:
        loots, stats = loots_guilde(con), stats_loots(con)
    return render_template_string(
        LOOTS_PAGE, guilde=NOM_GUILDE, titre="Loots", loots=loots, stats=stats, min_raids=MIN_RAIDS_20,
        plus=[l for l in stats if l["loots"]][:5],
        moins=sorted(stats, key=lambda l: (l["loots"], -l["raids"], normaliser(l["nom"])))[:5],
        attente=sorted(stats, key=lambda l: (l["dernier"] or "", -l["depuis"], normaliser(l["nom"])))[:5],
        nb_loots=lambda l: l["loots"], nb_raids=lambda l: f"en {l['raids']} raids",
        dernier_loot=lambda l: date_courte(l["dernier"]) if l["dernier"] else "Jamais",
        depuis=lambda l: f"{l['depuis']} raid{'s' if l['depuis'] > 1 else ''} depuis" if l["dernier"] else f"en {l['raids']} raids",
        reponses=REPONSES, normaliser=normaliser, date_courte=date_courte, couleur=lambda c: couleur(c, "#e6eefb"))


@app.route("/raids", methods=["GET", "POST"])
def route_raids():
    if request.method == "GET":
        return page_raids()
    if not peut_editer_raids():
        abort(403)
    action, auteur = request.form.get("action"), session["discord"]["nom"]
    if action == "importer":
        code = code_rapport(request.form.get("lien"))
        if not wcl_actif():
            return page_raids(message="Import Warcraft Logs désactivé (options wcl_client_*).", classe="err"), 400
        if not code:
            return page_raids(message="Lien de rapport Warcraft Logs invalide.", classe="err"), 400
        crees, erreur = importer_rapport(code, auteur)
        if not crees:
            return page_raids(message=erreur, classe="err"), 400
        return page_raids(message=f"{len(crees)} raid{'s' if len(crees) > 1 else ''} importé{'s' if len(crees) > 1 else ''}.", classe="ok")
    if action == "creer":
        date, instance = date_saisie(request.form.get("date")), nom_libre(request.form.get("instance"), 60)
        if not date or not instance:
            return page_raids(message="Date et instance obligatoires.", classe="err"), 400
        with db() as con:
            rid = con.execute("INSERT INTO raids(date, instance, rapport, fin, note, cree_par, cree_le) VALUES(?,?,?,?,?,?,?)",
                              (date, instance, None, None, nom_libre(request.form.get("note"), 200), auteur, maintenant())).lastrowid
        return redirect(f"raids/{rid}")
    abort(400)


def modifier_raid(con, rid, action, form, auteur):
    """Actions de la page d'un raid → (message, classe) ; ("supprime", …) après suppression."""
    if action == "modifier":
        date, instance = date_saisie(form.get("date")), nom_libre(form.get("instance"), 60)
        if not date or not instance:
            return "Date et instance obligatoires.", "err"
        con.execute("UPDATE raids SET date=?, instance=?, note=? WHERE id=?", (date, instance, nom_libre(form.get("note"), 200), rid))
        if instance != INSTANCE_INCONNUE:  # boss inconnus du site : instance retenue pour les prochains imports
            for b in con.execute("SELECT encounter, nom FROM raid_boss WHERE raid=? AND encounter IS NOT NULL", (rid,)).fetchall():
                if boss_de(b["encounter"], {})[0] is None:
                    con.execute("INSERT OR REPLACE INTO boss_connus VALUES(?,?,?)", (b["encounter"], instance, b["nom"]))
        return "Raid modifié.", "ok"
    if action == "ajouter_boss":
        nom = nom_libre(form.get("nom"), 60)
        if not nom:
            return "Nom du boss obligatoire.", "err"
        con.execute("""INSERT INTO raid_boss(raid, nom, tue, wipes) VALUES(?,?,?,0)
                       ON CONFLICT(raid, nom) DO UPDATE SET tue=excluded.tue""", (rid, nom, int(form.get("tue") == "1")))
        return f"{nom} ajouté.", "ok"
    if action == "supprimer_boss":
        con.execute("DELETE FROM raid_boss WHERE raid=? AND nom=?", (rid, form.get("nom", "")))
        return "Boss retiré.", "ok"
    if action == "ajouter_participants":
        noms = [n for n in (nom_libre(x) for x in re.split(r"[,\n;]", form.get("noms", ""))) if n]
        con.executemany("INSERT OR IGNORE INTO raid_participants VALUES(?,?,?,?,?)", [(rid, n, "", None, "manuel") for n in noms])
        return (f"{len(noms)} participant{'s' if len(noms) > 1 else ''} ajouté{'s' if len(noms) > 1 else ''}.", "ok") if noms \
            else ("Aucun nom saisi.", "err")
    if action == "retirer_participant":
        con.execute("DELETE FROM raid_participants WHERE raid=? AND nom=?", (rid, form.get("nom", "")))
        return "Participant retiré.", "ok"
    if action == "ajouter_loots":
        lignes = zip(form.getlist("objet"), form.getlist("boss"), form.getlist("receveur"), form.getlist("reponse"), form.getlist("note"))
        a_ajouter, erreurs = [], []
        for objet, boss, receveur, reponse, note in lignes:
            if not objet.strip():
                continue
            id_ = id_objet(objet)
            receveur = nom_libre(receveur)
            if not id_ or not receveur:
                erreurs.append(objet.strip()[:40])
                continue
            a_ajouter.append((rid, id_, nom_libre(boss, 60) or TRASH, receveur, reponse if reponse in REPONSES else "autre",
                              nom_libre(note, 100), auteur, maintenant()))
        if erreurs:
            return f"Ligne invalide (objet ou receveur manquant) : {', '.join(erreurs)}. Rien n'a été enregistré.", "err"
        if not a_ajouter:
            return "Aucun loot saisi.", "err"
        con.commit()  # lire_objet() ouvre sa propre connexion
        for l in a_ajouter:
            lire_objet(l[1])
        con.executemany("INSERT INTO loots(raid, objet, boss, receveur, reponse, note, saisi_par, date) VALUES(?,?,?,?,?,?,?,?)", a_ajouter)
        return f"{len(a_ajouter)} loot{'s' if len(a_ajouter) > 1 else ''} enregistré{'s' if len(a_ajouter) > 1 else ''}.", "ok"
    if action == "importer_rclc":
        return importer_rclc(con, rid, form.get("rclc", ""), auteur)
    if action == "boss_loot":
        loot = con.execute("SELECT l.objet, r.instance FROM loots l JOIN raids r ON r.id = l.raid WHERE l.raid=? AND l.id=?",
                           (rid, form.get("loot", ""))).fetchone()
        boss = nom_libre(form.get("boss"), 60)
        if not loot or not boss:
            return "Loot ou boss inconnu.", "err"
        con.execute("UPDATE loots SET boss=? WHERE raid=? AND id=?", (boss, rid, form.get("loot")))
        if boss == TRASH and loot["objet"] not in TABLES_LOOT:  # trash : rien à retenir, sauf pour contredire la table
            con.execute("DELETE FROM loot_boss WHERE objet=?", (loot["objet"],))
        else:  # retenu pour les prochains imports RCLootCouncil
            con.execute("INSERT OR REPLACE INTO loot_boss VALUES(?,?,?,?)", (loot["objet"], loot["instance"], boss, maintenant()))
        return f"Boss du loot : {boss}.", "ok"
    if action == "reattribuer_boss":
        n = reattribuer_boss(con, rid)
        return (f"{n} loot{'s' if n > 1 else ''} rangé{'s' if n > 1 else ''} sous le bon boss." if n
                else "Rien à corriger d'après les tables de loot."), "ok"
    if action == "supprimer_loot":
        con.execute("DELETE FROM loots WHERE raid=? AND id=?", (rid, form.get("loot", "")))
        return "Loot supprimé.", "ok"
    if action == "supprimer_raid":
        for table in ("raid_boss", "raid_participants", "loots"):
            con.execute(f"DELETE FROM {table} WHERE raid=?", (rid,))
        con.execute("DELETE FROM raids WHERE id=?", (rid,))
        return "supprime", "ok"
    return "Action inconnue.", "err"


@app.route("/raids/<int:rid>", methods=["GET", "POST"])
def route_raid(rid):
    message, classe, rclc_ouvert = None, "ok", False
    with db() as con:
        ids = [r[0] for r in con.execute("SELECT DISTINCT objet FROM loots WHERE raid=?", (rid,))]
    completer_objets(ids)
    with db() as con:
        if not con.execute("SELECT 1 FROM raids WHERE id=?", (rid,)).fetchone():
            abort(404)
        if request.method == "POST":
            if not peut_editer_raids():
                abort(403)
            message, classe = modifier_raid(con, rid, request.form.get("action"), request.form, session["discord"]["nom"])
            rclc_ouvert = request.form.get("action") == "importer_rclc" and classe == "err"
            if message == "supprime":
                con.commit()
                return redirect("../raids")
        connecte = bool(DISCORD_SECRET and session.get("discord"))
        d = detail_raid(con, rid, connecte)
        noms_persos = [r[0] for r in con.execute("SELECT nom FROM personnages ORDER BY nom")]
        connus = boss_des_objets(con, rid)
        boss_a_corriger = sum(connus.get(l["objet"], l["boss"]) != l["boss"] for l in con.execute(
            "SELECT objet, boss FROM loots WHERE raid=? AND rclc IS NOT NULL", (rid,)))
    editeur = peut_editer_raids()
    boss_instance = [n for e, (i, n) in BOSS.items() if i == d["raid"]["instance"]]
    return render_template_string(RAID_PAGE, guilde=NOM_GUILDE, titre=f"{d['raid']['instance']} — {date_courte(d['raid']['date'])}",
                                  date_courte=date_courte, editeur=editeur, connecte=connecte, message=message, classe=classe,
                                  reponses=REPONSES, instances=INSTANCES, noms_persos=noms_persos,
                                  boss_instance=boss_instance, boss_a_corriger=boss_a_corriger, rclc_ouvert=rclc_ouvert, **d), 400 if classe == "err" else 200


@app.route("/export.json")
def route_export():
    verifier_token()
    with db() as con:
        donnees = {
            "guilde": NOM_GUILDE,
            "genere_le": maintenant(),
            "personnages": [dict(r) for r in con.execute("SELECT * FROM personnages ORDER BY niveau DESC, nom")],
            "historique": [dict(r) for r in con.execute("SELECT * FROM historique ORDER BY date")],
            "exploits": [dict(r) for r in con.execute("SELECT * FROM exploits ORDER BY palier, rang")],
            "envois": [dict(r) for r in con.execute("SELECT * FROM envois ORDER BY date")],
            "proprietaires": [dict(r) for r in con.execute("SELECT * FROM proprietaires ORDER BY nom")],
            "inactifs": [dict(r) for r in con.execute("SELECT * FROM inactifs ORDER BY nom")],
            "rangs": [dict(r) for r in con.execute("SELECT * FROM rangs ORDER BY id")],
            "morts": [dict(r) for r in con.execute("SELECT * FROM morts ORDER BY nom, stat")],
            "statistiques": [dict(r) for r in con.execute("SELECT * FROM statistiques ORDER BY nom, stat")],
            "metiers": [dict(r) for r in con.execute("SELECT * FROM metiers ORDER BY nom, metier")],
            "recettes_connues": [dict(r) for r in con.execute("SELECT * FROM recettes_connues ORDER BY nom, recette")],
            # v1.19.0 : raids (pas vidés par la remise à zéro)
            "raids": [dict(r) for r in con.execute("SELECT * FROM raids ORDER BY date, id")],
            "raid_boss": [dict(r) for r in con.execute("SELECT * FROM raid_boss ORDER BY raid, heure")],
            "raid_participants": [dict(r) for r in con.execute("SELECT * FROM raid_participants ORDER BY raid, nom")],
            "loots": [dict(r) for r in con.execute("SELECT * FROM loots ORDER BY raid, id")],
            "boss_connus": [dict(r) for r in con.execute("SELECT * FROM boss_connus ORDER BY encounter")],
            "loot_boss": [dict(r) for r in con.execute("SELECT * FROM loot_boss ORDER BY objet")],  # v1.24.0
        }
    return app.response_class(
        json.dumps(donnees, ensure_ascii=False, indent=2), mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=guilde-export.json"})


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
