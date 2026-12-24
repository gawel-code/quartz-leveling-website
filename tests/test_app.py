"""Tests du serveur. Lancer : pip install flask requests pytest && pytest -q"""
import datetime
import json
import html
import re
from urllib.parse import parse_qs, urlsplit
import importlib.util
import io
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent / "ha-app" / "quartz_forever" / "app.py"

LUA1 = 'GuildExportDB = {\n["Grommash"] = "Grommash;Orc;Guerrier;12",\n["Zuljin"] = "Zuljin;?;Chaman;9",\n}'
LUA2 = ('GuildExportDB = {\n["Grommash"] = "Grommash;Orc;Guerrier;60",\n'
        '["Zuljin"] = "Zuljin;Troll;Chaman;21",\n["Mok"] = "Mok;Tauren;Paladin;5",\n}')


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "cles.txt").write_text("# test\nGael:abc123\n", encoding="utf-8")
    monkeypatch.setenv("GUILDE_DB", str(tmp_path / "g.db"))
    monkeypatch.setenv("GUILDE_CLES", str(tmp_path / "cles.txt"))
    monkeypatch.setenv("GUILDE_TOKEN", "tok")
    monkeypatch.setenv("DISCORD_WEBHOOK", "")
    monkeypatch.setenv("GUILDE_URL", "http://localhost")
    monkeypatch.delenv("DISCORD_CLIENT_SECRET", raising=False)
    spec = importlib.util.spec_from_file_location("app", APP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.app.test_client()


def capturer(monkeypatch, client):
    """Remplace discord() : renvoie (lignes d'annonce, messages bruts). La ligne « — via » est
    exclue des lignes."""
    lignes, bruts = [], []

    def discord(message):
        bruts.append(message)
        lignes.extend(l for l in message.split("\n") if not l.startswith("_— via"))
    monkeypatch.setitem(client.application.view_functions["index"].__globals__, "discord", discord)
    return lignes, bruts


def envoyer(c, lua, cle="abc123"):
    return c.post("/envoyer", data=lua, headers={"X-Cle": cle})


def test_cle_invalide_refusee(client):
    assert envoyer(client, LUA1, "mauvaise").status_code == 403


def test_garde_le_niveau_le_plus_haut_et_complete_les_races(client):
    envoyer(client, LUA1)
    envoyer(client, LUA2)
    envoyer(client, LUA1)  # ancien fichier renvoyé : ne doit rien faire baisser
    d = client.get("/export.json?token=tok").json
    persos = {p["nom"]: p for p in d["personnages"]}
    assert persos["Grommash"]["niveau"] == 60
    assert persos["Zuljin"]["race"] == "Troll"


def test_exploits_annonces_une_seule_fois(client):
    envoyer(client, LUA1)
    envoyer(client, LUA2)
    envoyer(client, LUA2)
    ex = client.get("/export.json?token=tok").json["exploits"]
    paires = [(e["palier"], e["nom"]) for e in ex]
    assert len(paires) == len(set(paires))
    assert (60, "Grommash") in paires


def test_formulaire_contribuer(client):
    r = client.post("/contribuer",
                    data={"cle": "abc123", "fichier": (io.BytesIO(LUA1.encode()), "GuildExport.lua")},
                    content_type="multipart/form-data")
    assert r.status_code == 200 and "Merci" in r.text


def test_pages_et_jeton(client):
    assert client.get("/").status_code == 200
    assert client.get("/contribuer").status_code == 200
    assert client.get("/export.json").status_code == 403
    assert client.get("/recap?token=tok").json["ok"]
    assert client.get("/export.json?token=é").status_code == 403


def test_page_remplie_et_logo(client):
    envoyer(client, LUA1)
    envoyer(client, LUA2)
    r = client.get("/progression")
    assert "Grommash" in r.text and "Panthéon du niveau 60" in r.text
    logo = client.get("/logo.png")
    assert logo.status_code == 200 and logo.mimetype == "image/png"
    banniere = client.get("/banniere.jpg")
    assert banniere.status_code == 200 and banniere.mimetype == "image/jpeg"
    assert client.get("/app.py").status_code == 404


def test_generer_cles(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "generer_cles", APP.parent.parent.parent / "tools" / "generer_cles.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    f = tmp_path / "cles.txt"
    n1 = gen.generer(f, ["Gael", "Zuljin", "gael"])
    assert set(n1) == {"Gael", "Zuljin"}
    assert gen.generer(f, ["Gael", "Mok"]).keys() == {"Mok"}  # pseudo existant ignoré
    n3 = gen.generer(f, ["Zuljin"], renouveler=True)
    assert n3["Zuljin"] != n1["Zuljin"]
    lignes = [l for l in f.read_text(encoding="utf-8").splitlines() if not l.startswith("#")]
    assert lignes == [f"Gael:{n1['Gael']}", f"Zuljin:{n3['Zuljin']}", f"Mok:{lignes[2].split(':')[1]}"]


def test_token_vide_ferme_les_routes_protegees(tmp_path, monkeypatch):
    monkeypatch.setenv("GUILDE_DB", str(tmp_path / "g.db"))
    monkeypatch.setenv("GUILDE_TOKEN", "")  # option « token » laissée vide dans HA
    spec = importlib.util.spec_from_file_location("app", APP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    c = mod.app.test_client()
    for route in ("/export.json", "/collecter", "/recap"):
        assert c.get(route + "?token=").status_code == 403
        assert c.get(route).status_code == 403


def test_reinitialiser(client):
    envoyer(client, LUA2)
    assert client.get("/reinitialiser?token=tok").status_code == 405
    assert client.post("/reinitialiser?token=faux").status_code == 403
    r = client.post("/reinitialiser?token=tok")
    assert r.status_code == 200 and r.json["supprimes"]["personnages"] == 3
    d = client.get("/export.json?token=tok").json
    assert d["personnages"] == d["exploits"] == d["historique"] == d["envois"] == d["proprietaires"] == []


def test_annonces_paliers_et_niveaux(client, monkeypatch):
    messages, _ = capturer(monkeypatch, client)

    def lua(*persos):
        return "GuildExportDB = {\n" + "".join(f'["{n}"] = "{n};Orc;Guerrier;{l}",\n' for n, l in persos) + "}"

    # 4 joueurs au palier 10 : tous annoncés, le 4ᵉ sans médaille
    envoyer(client, lua(("A", 10), ("B", 10), ("C", 10), ("D", 10)))
    assert len(messages) == 4 and "4ᵉ" in messages[3] and "⭐" in messages[3]
    messages.clear()
    # 10 → 24 : palier 20 seulement (21-24 ne s'annoncent pas)
    envoyer(client, lua(("A", 24)))
    assert len(messages) == 1 and "niveau 20" in messages[0]
    messages.clear()
    # 24 → 25 : annonce sans classement
    envoyer(client, lua(("A", 25)))
    assert len(messages) == 1 and messages[0].startswith("⬆️ **A** (Guerrier) passe **niveau 25** (le ")
    messages.clear()
    # 25 → 27 : rien
    envoyer(client, lua(("A", 27)))
    assert messages == []
    # 27 → 53 : paliers 30, 40, 50 + niveau 53 (pas de rafale 35, 45, 51, 52)
    envoyer(client, lua(("A", 53)))
    assert len(messages) == 4 and "niveau 53" in messages[-1]
    messages.clear()
    # 53 → 54 puis 59 → 60
    envoyer(client, lua(("A", 54)))
    assert len(messages) == 1 and "passe **niveau 54**" in messages[0]
    messages.clear()
    envoyer(client, lua(("A", 59)))
    envoyer(client, lua(("A", 60)))
    assert "niveau 59" in messages[0] and "niveau 60" in messages[1] and len(messages) == 2
    # le tableau d'honneur n'affiche que le top 3 du palier 10
    page = client.get("/progression").text
    assert 'class="m m3"' in page and 'class="m m4"' not in page


def lua_dates(persos, niveaux):
    """Fichier tel que l'écrit l'addon, avec la table GuildExportNiveaux (niveau@horodatage)."""
    db = "".join(f'["{n}"] = "{n};Orc;Guerrier;{l}",\n' for n, l in persos)
    nv = "".join(f'["{n}"] = "{v}",\n' for n, v in niveaux.items())
    return f"GuildExportDB = {{\n{db}}}\nGuildExportNiveaux = {{\n{nv}}}\n"


def test_dates_de_l_addon(client, monkeypatch):
    import datetime
    messages, _ = capturer(monkeypatch, client)
    g = client.application.view_functions["index"].__globals__
    base = datetime.datetime.now().replace(minute=0, second=0, microsecond=0) - datetime.timedelta(days=3)
    ts = lambda h: int((base + datetime.timedelta(hours=h)).timestamp())
    iso = lambda h: (base + datetime.timedelta(hours=h)).isoformat(timespec="seconds")

    # B envoie en premier, sans dates : il prend la date de réception (aujourd'hui) → 1ᵉʳ annoncé
    envoyer(client, lua_dates([("B", 10)], {}))
    assert "1ᵉʳ" in messages[-1]
    # A envoie ensuite, mais a atteint 10 avant (date de l'addon) : annoncé 1ᵉʳ, B recule au 2ᵉ rang
    envoyer(client, lua_dates([("A", 12)], {"A": f"10@{ts(8)},12@{ts(9)}"}))
    assert "1ᵉʳ" in messages[-1] and (base + datetime.timedelta(hours=8)).strftime("le %d/%m à %H h %M") in messages[-1]
    d = client.get("/export.json?token=tok").json
    rangs = {e["nom"]: e["rang"] for e in d["exploits"] if e["palier"] == 10}
    assert rangs == {"A": 1, "B": 2}
    hist = {(h["nom"], h["niveau"]): h["date"] for h in d["historique"]}
    assert hist[("A", 10)] == iso(8) and hist[("A", 12)] == iso(9)

    # Un autre membre envoie une date plus ancienne pour B : la plus ancienne gagne, B repasse 1ᵉʳ
    n = len(messages)
    envoyer(client, lua_dates([("B", 10)], {"B": f"10@{ts(7)}"}))
    assert len(messages) == n  # pas de nouvelle annonce
    d = client.get("/export.json?token=tok").json
    assert {e["nom"]: e["rang"] for e in d["exploits"] if e["palier"] == 10} == {"B": 1, "A": 2}

    # Une date future est ramenée à maintenant ; un niveau inférieur ne peut pas être plus récent
    envoyer(client, lua_dates([("C", 11)], {"C": f"10@{ts(24 * 365)},11@{ts(6)}"}))
    d = client.get("/export.json?token=tok").json
    hist = {(h["nom"], h["niveau"]): h["date"] for h in d["historique"]}
    assert hist[("C", 10)] <= hist[("C", 11)] == iso(6)


def test_dates_ignorees_par_analyser_export(client):
    """La table GuildExportNiveaux ne doit pas être prise pour des personnages."""
    texte = lua_dates([("A", 12)], {"A": "10@1793500000"})
    g = client.application.view_functions["index"].__globals__
    assert g["analyser_export"](texte) == [("A", "Orc", "Guerrier", 12)]
    assert list(g["analyser_dates"](texte)) == ["A"]


def test_rangs_annonces_dans_un_meme_envoi(client, monkeypatch):
    """Deux joueurs franchissent le même palier dans un même envoi : le rang annoncé suit la
    date réelle, pas l'ordre du fichier (bug : deux « 1ᵉʳ » au niveau 10)."""
    import datetime
    messages, _ = capturer(monkeypatch, client)
    g = client.application.view_functions["index"].__globals__
    now = datetime.datetime.now().replace(microsecond=0)
    ts = lambda h: int((now - datetime.timedelta(hours=h)).timestamp())
    envoyer(client, lua_dates([("Grommash", 23), ("Zuljin", 12)],
                              {"Grommash": f"20@{ts(5)},23@{ts(1)}", "Zuljin": f"10@{ts(6)},12@{ts(2)}"}))
    paliers10 = [m for m in messages if "niveau 10**" in m]
    assert len(paliers10) == 2
    assert "**Zuljin**" in paliers10[0] and "1ᵉʳ" in paliers10[0]
    assert "**Grommash**" in paliers10[1] and "2ᵉ" in paliers10[1] and "🥈" in paliers10[1]
    assert sum("1ᵉʳ" in m for m in paliers10) == 1


def test_un_message_par_envoi_avec_auteur_a_la_fin(client, monkeypatch):
    lignes, bruts = capturer(monkeypatch, client)
    envoyer(client, LUA1)  # clé de « Gael » ; Grommash passe le palier 10
    assert len(bruts) == 1
    assert bruts[0].endswith("\n_— via Gael_") and bruts[0].count("via") == 1
    assert len(lignes) == bruts[0].count("\n")
    # Pseudo avec caractères Markdown échappés ; collecte serveur sans mention
    g = client.application.view_functions["index"].__globals__
    g["integrer"]([("Thrall", "Orc", "Chaman", 10)], "Ma_x*")
    assert bruts[-1].endswith("\n_— via Ma\\_x\\*_")
    g["integrer"]([("Rexxar", "Orc", "Chasseur", 10)], "serveur")
    assert "via" not in bruts[-1]
    # Envoi sans annonce : aucun message
    n = len(bruts)
    envoyer(client, LUA1)
    assert len(bruts) == n


def test_message_decoupe_au_dela_de_2000_caracteres(client, monkeypatch):
    lignes, bruts = capturer(monkeypatch, client)
    persos = "".join(f'["Perso{i:02d}"] = "Perso{i:02d};Orc;Guerrier;10",\n' for i in range(40))
    envoyer(client, "GuildExportDB = {\n" + persos + "}")
    assert len(lignes) == 40 and len(bruts) > 1
    assert all(len(b) <= 2000 for b in bruts)
    assert bruts[-1].endswith("_— via Gael_") and sum("via" in b for b in bruts) == 1


# ---------- Connexion Discord ----------
ADMIN_ID = "161139977328132107"
ROLE = "1549720665844613130"


class Reponse:
    def __init__(self, donnees, code=200):
        self.donnees, self.status_code = donnees, code

    def json(self):
        return self.donnees

    def raise_for_status(self):
        assert self.status_code < 400


@pytest.fixture
def discord_client(client, monkeypatch):
    """Client avec la connexion Discord active. Renvoie (client, connecter(id, roles, sur_serveur))."""
    g = client.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "DISCORD_SECRET", "secret")
    profil = {}

    def post(url, **kw):
        assert url.endswith("/oauth2/token") and kw["data"]["code"] == "code-ok"
        return Reponse({"access_token": "t"})

    def get(url, **kw):
        if url.endswith("/users/@me/connections"):
            return Reponse(profil["connexions"])
        if url.endswith("/users/@me"):
            return Reponse({"id": profil["id"], "username": "user" + profil["id"], "global_name": None})
        if not profil["serveur"]:
            return Reponse({"message": "Unknown Guild"}, 404)
        return Reponse({"nick": profil["nick"] or "Surnom" + profil["id"], "roles": profil["roles"], "user": {}})
    monkeypatch.setattr(g["requests"], "post", post)
    monkeypatch.setattr(g["requests"], "get", get)

    def connecter(id_discord="42", roles=(ROLE,), sur_serveur=True, nick=None, connexions=()):
        profil.update(id=id_discord, roles=list(roles), serveur=sur_serveur, nick=nick, connexions=list(connexions))
        r = client.get("/connexion")
        assert r.status_code == 302 and "discord.com/oauth2/authorize" in r.location
        etat = parse_qs(urlsplit(r.location).query)["state"][0]
        return client.get(f"/auth/discord/callback?code=code-ok&state={etat}")
    return client, connecter


def test_discord_inactif_sans_secret(client):
    assert client.get("/connexion").status_code == 404
    assert client.get("/moi").status_code == 404
    assert "Connexion Discord" not in client.get("/").text


def test_connexion_refusee_sans_role_ou_hors_serveur(discord_client):
    c, connecter = discord_client
    assert connecter(roles=["autre"]).status_code == 403
    assert connecter(sur_serveur=False).status_code == 403
    assert 'class="cta sec connexion"' in c.get("/").text  # toujours déconnecté


def test_etat_oauth_verifie(discord_client):
    c, _ = discord_client
    c.get("/connexion")
    assert c.get("/auth/discord/callback?code=code-ok&state=falsifie").status_code == 400
    assert c.get("/moi").text.count("Connecté avec Discord") == 0


def test_lier_avec_sa_cle_puis_envoyer_sans_cle(discord_client):
    c, connecter = discord_client
    r = connecter()
    assert r.status_code == 302 and r.location.endswith("/moi")
    assert "Première connexion" in c.get("/moi").text
    assert c.post("/moi", data={"action": "lier", "cle": "mauvaise"}).status_code == 400
    r = c.post("/moi", data={"action": "lier", "cle": "abc123"})
    assert r.status_code == 200 and "Gael" in r.text and 'value="abc123"' in r.text
    assert "Mon compte" in c.get("/").text
    r = c.post("/contribuer", data={"fichier": (io.BytesIO(LUA1.encode()), "GuildExport.lua")},
               content_type="multipart/form-data")
    assert r.status_code == 200 and "Merci Gael" in r.text
    # Un autre compte Discord ne peut pas reprendre le même pseudo
    c.get("/deconnexion")
    connecter("43")
    assert c.post("/moi", data={"action": "lier", "cle": "abc123"}).status_code == 400


def test_regenerer_la_cle_remplace_celle_de_cles_txt(discord_client):
    c, connecter = discord_client
    connecter()
    c.post("/moi", data={"action": "lier", "cle": "abc123"})
    c.post("/moi", data={"action": "regenerer"})
    with c.application.app_context():
        g = c.application.view_functions["index"].__globals__
        with g["db"]() as con:
            nouvelle = con.execute("SELECT cle FROM comptes").fetchone()[0]
    assert nouvelle and nouvelle != "abc123"
    assert envoyer(c, LUA1).status_code == 403
    assert envoyer(c, LUA1, nouvelle).status_code == 200
    assert f'value="{nouvelle}"' in c.get("/moi").text


def test_creer_un_pseudo_sans_cle(discord_client):
    c, connecter = discord_client
    connecter()
    assert c.post("/moi", data={"action": "creer", "pseudo": "gael"}).status_code == 400  # déjà dans cles.txt
    assert c.post("/moi", data={"action": "creer", "pseudo": "a b"}).status_code == 400
    r = c.post("/moi", data={"action": "creer", "pseudo": "Thrall"})
    assert r.status_code == 200 and "Bienvenue Thrall" in r.text
    cle = r.text.split('id="cle" type="text" value="')[1].split('"')[0]
    assert len(cle) >= 20 and envoyer(c, LUA1, cle).status_code == 200


def test_admin(discord_client):
    c, connecter = discord_client
    connecter()
    assert c.get("/admin").status_code == 403
    c.post("/moi", data={"action": "lier", "cle": "abc123"})
    envoyer(c, LUA2)
    c.get("/deconnexion")
    # L'admin passe même sans le rôle ni le serveur
    assert connecter(ADMIN_ID, roles=[], sur_serveur=False).status_code == 302
    r = c.get("/admin")
    assert r.status_code == 200 and "Gael" in r.text
    r = c.post("/admin", data={"action": "reinitialiser"})
    assert "3 personnages" in r.text
    assert c.get("/export.json?token=tok").json["personnages"] == []
    assert "Surnom42" in r.text  # le compte relié est conservé
    c.post("/admin", data={"action": "delier", "discord_id": "42"})
    assert "Aucun compte relié" in c.get("/admin").text


def test_liaison_auto_si_le_nom_discord_correspond(discord_client, tmp_path):
    c, connecter = discord_client
    connecter(nick="gael")  # surnom sur le serveur = pseudo de cles.txt (casse ignorée)
    r = c.get("/moi")
    assert "<dt>Pseudo</dt><dd>Gael</dd>" in r.text and 'value="abc123"' in r.text
    # Un autre compte avec le même surnom ne prend pas le pseudo déjà relié
    c.get("/deconnexion")
    connecter("43", nick="Gael")
    assert "Première connexion" in c.get("/moi").text
    assert c.post("/moi", data={"action": "creer", "pseudo": "Gael"}).status_code == 400
    # Pseudo ajouté à cles.txt après la connexion : « choisir son pseudo » relie s'il correspond
    with open(tmp_path / "cles.txt", "a", encoding="utf-8") as f:
        f.write("Thrall:cle-thrall\n")
    c.get("/deconnexion")
    connecter("44", nick="Surnom44")
    assert c.post("/moi", data={"action": "creer", "pseudo": "Thrall"}).status_code == 400  # nom différent
    c.get("/deconnexion")
    connecter("45", nick="thrall")  # liaison automatique dès la connexion
    assert 'value="cle-thrall"' in c.get("/moi").text


def test_choisir_son_pseudo_relie_si_nom_discord_identique(discord_client, tmp_path):
    c, connecter = discord_client
    connecter(nick="Rexxar")
    with open(tmp_path / "cles.txt", "a", encoding="utf-8") as f:
        f.write("Rexxar:cle-rexxar\n")
    r = c.post("/moi", data={"action": "creer", "pseudo": "rexxar"})
    assert r.status_code == 200 and "même nom que sur Discord" in r.text and 'value="cle-rexxar"' in r.text


def test_version_en_pied_de_page_et_dans_les_url_des_images(client):
    import re
    version = re.search(r'^version: "([^"]+)"', (APP.parent / "config.yaml").read_text(), re.M).group(1)
    for page in ("/", "/contribuer"):
        html = client.get(page).text
        assert f"v{version}</footer>" in html and f"logo.png?v={version}" in html
    assert f"banniere.jpg?v={version}" in client.get("/").text
    assert client.get(f"/logo.png?v={version}").status_code == 200


def test_battletag_recupere_via_les_connexions_discord(discord_client):
    c, connecter = discord_client
    bnet = [{"type": "steam", "name": "gawel_steam"}, {"type": "battlenet", "name": "Gawel#2345"}]
    assert "scope=identify+guilds.members.read+connections" in c.get("/connexion").location
    connecter(ADMIN_ID, nick="Gael", connexions=bnet)  # liaison auto : BattleTag enregistré avec le compte
    r = c.get("/moi")
    assert 'Gawel#2345 <span class="puce verifie">lié à Discord</span>' in r.text and 'id="battletag"' not in r.text
    assert "Gawel#2345" in c.get("/admin").text
    # Compte Battle.net délié côté Discord : effacé à la connexion suivante
    c.get("/deconnexion")
    connecter(ADMIN_ID, nick="Gael")
    assert 'id="battletag"' in c.get("/moi").text  # plus de BattleTag Discord : formulaire de saisie


def test_echec_lecture_des_connexions_ne_bloque_pas(discord_client, monkeypatch):
    c, connecter = discord_client
    connecter(connexions=[{"type": "battlenet"}])  # sans nom
    r = c.post("/moi", data={"action": "lier", "cle": "abc123"})
    assert r.status_code == 200 and 'id="battletag"' in r.text


def test_migration_colonne_battletag(tmp_path, monkeypatch):
    import sqlite3
    with sqlite3.connect(tmp_path / "ancienne.db") as con:  # schéma v1.4.x
        con.execute("CREATE TABLE comptes(discord_id TEXT PRIMARY KEY, pseudo TEXT UNIQUE COLLATE NOCASE,"
                    " cle TEXT UNIQUE, discord_nom TEXT, lie_le TEXT)")
        con.execute("INSERT INTO comptes VALUES('42','Gael',NULL,'Gawel','2026-10-30T09:00:00')")
    monkeypatch.setenv("GUILDE_DB", str(tmp_path / "ancienne.db"))
    spec = importlib.util.spec_from_file_location("app", APP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with mod.db() as con:
        assert dict(con.execute("SELECT * FROM comptes").fetchone())["battletag"] is None


def test_battletag_saisi_a_la_main(discord_client):
    c, connecter = discord_client
    connecter(nick="Gael")
    assert c.post("/moi", data={"action": "battletag", "battletag": "pas un tag"}).status_code == 400
    r = c.post("/moi", data={"action": "battletag", "battletag": " Gaël#21456 "})
    assert r.status_code == 200 and 'value="Gaël#21456"' in r.text
    c.get("/deconnexion")
    connecter(ADMIN_ID, nick="Admin")
    assert 'Gaël#21456 <span class="puce">saisi</span>' in c.get("/admin").text
    c.get("/deconnexion")
    # Le BattleTag lu sur Discord prime ; la saisie est conservée en réserve
    connecter(nick="Gael", connexions=[{"type": "battlenet", "name": "Gael#1111"}])
    assert 'Gael#1111 <span class="puce verifie">lié à Discord</span>' in c.get("/moi").text
    c.get("/deconnexion")
    connecter(nick="Gael")
    r = c.post("/moi", data={"action": "battletag", "battletag": ""})
    assert "BattleTag effacé" in r.text and 'value=""' in r.text


def test_mon_compte_et_deconnexion_dans_l_en_tete_de_toutes_les_pages(discord_client):
    c, connecter = discord_client
    for page in ("/", "/contribuer", "/moi"):
        html = c.get(page).text
        assert 'discord.com/oauth2/authorize' in html and 'Connexion<span class="long"> Discord</span></a>' in html and 'href="deconnexion"' not in html
    connecter(ADMIN_ID)
    for page in ("/", "/contribuer", "/moi", "/admin"):
        entete = c.get(page).text.split("</header>")[0]
        assert 'href="moi">Mon compte</a>' in entete and 'href="deconnexion">Déconnexion</a>' in entete


# ---------- Personnages ↔ joueurs ----------
LUA_MES_PERSOS = LUA2 + '\nGuildExportMesPersos = {\n["Grommash"] = "1793300000",\n["Reroll"] = "1793300100",\n}\n'


def test_persos_du_compte_wow_associes_a_l_envoi(discord_client):
    c, connecter = discord_client
    assert envoyer(c, LUA_MES_PERSOS).status_code == 200
    d = c.get("/export.json?token=tok").json
    assert {(p["nom"], p["pseudo"], p["source"]) for p in d["proprietaires"]} == {
        ("Grommash", "Gael", "addon"), ("Reroll", "Gael", "addon")}
    # Les entrées GuildExportMesPersos ne sont pas prises pour des personnages
    assert "Reroll" not in {p["nom"] for p in d["personnages"]}
    # Classement : Grommash affiche son joueur ; le lien Discord apparaît une fois le compte relié
    assert '<span class="joueur">@Gael</span>' in c.get("/membres").text
    connecter(nick="Gael")
    assert 'href="https://discord.com/users/42"' in c.get("/membres").text
    r = c.get("/moi")
    assert "<b>Grommash</b>" in r.text and 'title="détecté par l&#39;addon">addon</span>' in r.text


def test_reclamer_et_retirer_un_personnage(discord_client):
    c, connecter = discord_client
    envoyer(c, LUA2)
    connecter(nick="Gael")
    r = c.get("/moi")
    assert 'name="nom" value="Zuljin"' in r.text and 'name="nom" value="Mok"' in r.text
    r = c.post("/moi", data={"action": "reclamer", "nom": "Zuljin"})
    assert "Zuljin est associé" in r.text and 'type="submit" name="nom" value="Zuljin"' not in r.text
    assert 'aria-label="Retirer Zuljin"' in r.text
    assert '@Gael</a>' in c.get("/membres").text
    # Un autre joueur ne peut pas le prendre
    c.get("/deconnexion")
    connecter("43", nick="Thrall")
    c.post("/moi", data={"action": "creer", "pseudo": "Thrall"})
    assert c.post("/moi", data={"action": "reclamer", "nom": "Zuljin"}).status_code == 400
    assert c.post("/moi", data={"action": "reclamer", "nom": "Inconnu"}).status_code == 400
    c.get("/deconnexion")
    connecter(nick="Gael")
    r = c.post("/moi", data={"action": "retirer", "nom": "Zuljin"})
    assert "Personnage retiré" in r.text and 'type="submit" name="nom" value="Zuljin"' in r.text


def test_l_addon_l_emporte_sur_une_saisie_manuelle(discord_client):
    c, connecter = discord_client
    envoyer(c, LUA2)
    connecter("43", nick="Thrall")
    c.post("/moi", data={"action": "creer", "pseudo": "Thrall"})
    c.post("/moi", data={"action": "reclamer", "nom": "Grommash"})
    envoyer(c, LUA_MES_PERSOS)  # le fichier du compte WoW de Gael fait foi
    d = {p["nom"]: p for p in c.get("/export.json?token=tok").json["proprietaires"]}
    assert d["Grommash"]["pseudo"] == "Gael" and d["Grommash"]["source"] == "addon"


def test_perso_au_nom_du_pseudo_et_admin(discord_client, tmp_path):
    c, connecter = discord_client
    (tmp_path / "cles.txt").write_text("Gael:abc123\nMok:cle-mok\n", encoding="utf-8")
    envoyer(c, LUA_MES_PERSOS)
    assert '<span class="joueur">@Mok</span>' in c.get("/membres").text  # même nom que le pseudo
    connecter(ADMIN_ID, nick="Admin")
    r = c.get("/admin")
    assert "Reroll" in r.text and "détecté par l&#39;addon" in r.text
    c.post("/admin", data={"action": "dissocier", "nom": "Grommash"})
    tableau = c.get("/admin").text.split('data-onglet="persos"')[1].split("</table>")[0]
    assert '<td class="nom">Grommash</td>' not in tableau and "même nom que le pseudo" in tableau  # Mok
    # La remise à zéro vide aussi les associations, mais garde les comptes et la session
    r = c.post("/admin", data={"action": "reinitialiser"})
    assert "1 associations" in r.text
    d = c.get("/export.json?token=tok").json
    assert d["proprietaires"] == d["personnages"] == []
    assert "Mon compte</a>" in c.get("/").text and "Gael" in c.get("/admin").text


def test_admin_associe_et_l_emporte_sur_l_addon(discord_client):
    c, connecter = discord_client
    envoyer(c, LUA_MES_PERSOS)  # Grommash → Gael (addon)
    connecter(ADMIN_ID, nick="Admin")
    r = c.get("/admin")
    assert 'value="Grommash"' in r.text and '<option selected>Gael</option>' in r.text
    assert c.post("/admin", data={"action": "associer", "nom": "Inconnu", "pseudo": "Gael"}).status_code == 200
    assert "Personnage ou joueur inconnu" in c.post(
        "/admin", data={"action": "associer", "nom": "Grommash", "pseudo": "Personne"}).text
    c.post("/moi", data={"action": "creer", "pseudo": "Thrall"})  # l'admin se crée un joueur
    r = c.post("/admin", data={"action": "associer", "nom": "Grommash", "pseudo": "Thrall"})
    assert "Grommash est associé à Thrall" in r.text and "attribué par un officier" in r.text
    envoyer(c, LUA_MES_PERSOS)  # l'addon ne remplace pas un choix d'officier
    d = {p["nom"]: p for p in c.get("/export.json?token=tok").json["proprietaires"]}
    assert (d["Grommash"]["pseudo"], d["Grommash"]["source"]) == ("Thrall", "admin")
    assert d["Reroll"]["pseudo"] == "Gael"
    r = c.get("/moi")  # côté joueur : pas de bouton Retirer sur un choix d'officier
    assert 'title="attribué par un officier">officier</span>' in r.text and 'aria-label="Retirer Grommash"' not in r.text


def test_admin_retire_une_association_avec_aucun(discord_client):
    c, connecter = discord_client
    envoyer(c, LUA_MES_PERSOS)
    connecter(ADMIN_ID, nick="Admin")
    r = c.post("/admin", data={"action": "associer", "nom": "Grommash", "pseudo": ""})
    assert "Grommash n&#39;est plus associé" in r.text
    assert "Grommash" not in {p["nom"] for p in c.get("/export.json?token=tok").json["proprietaires"]}


def test_emblemes_de_classe(client):
    g = client.application.view_functions["index"].__globals__
    assert 'stroke' not in g["embleme"]("Guerrier") and "<svg" in g["embleme"]("Chamane")
    assert g["embleme"]("Guerrier") != g["embleme"]("Mage") and "<svg" in g["embleme"]("Inconnue")


def test_meilleurs_contributeurs(discord_client, tmp_path):
    c, connecter = discord_client
    (tmp_path / "cles.txt").write_text("Gael:abc123\nThrall:t\nMok:m\nJaina:j\n", encoding="utf-8")
    assert "Meilleurs contributeurs" not in c.get("/stats").text
    envoyer(c, LUA1)                     # Gael : 2 montées
    envoyer(c, LUA2, "t")                # Thrall : 3 montées
    envoyer(c, LUA2, "m")                # Mok : 0 (déjà connu)
    envoyer(c, LUA2.replace("60", "60").replace("Mok;Tauren;Paladin;5", "Mok;Tauren;Paladin;6"), "j")  # Jaina : 1
    c.get("/collecter?token=tok")        # la collecte serveur ne compte pas
    html = c.get("/stats").text.split("Meilleurs contributeurs")[1].split("</section>")[0]
    assert html.index("Thrall") < html.index("Gael") < html.index("Jaina") and "Mok" not in html
    assert "<b class=\"num\">3</b> montées de niveau signalées · 1 envoi" in html
    connecter(ADMIN_ID, nick="Admin")
    admin = c.get("/admin").text.split("Contributeurs")[1].split("</table>")[0]
    assert all(n in admin for n in ("Thrall", "Gael", "Jaina", "Mok")) and "serveur" not in admin


# ---------- Courbe de progression ----------
def test_courbe_avant_le_lancement(client):
    envoyer(client, LUA2)
    html = client.get("/progression").text
    assert 'id="donnees-courbe"' in html and "La courbe démarre le 4 novembre" in html


def test_courbe_series_quotidiennes(discord_client, monkeypatch):
    import datetime as dt, json
    c, connecter = discord_client
    g = c.application.view_functions["index"].__globals__
    with g["db"]() as con:  # historique fabriqué : Grommash monte, Zuljin arrive le 6/11
        con.executemany("INSERT INTO historique VALUES(?,?,?)", [
            ("Grommash", 5, "2026-11-04T10:00:00"), ("Grommash", 12, "2026-11-05T22:00:00"),
            ("Grommash", 20, "2026-11-07T08:00:00"), ("Zuljin", 8, "2026-11-06T12:00:00")])
        con.executemany("INSERT INTO personnages(nom, race, classe, niveau, maj) VALUES(?,?,?,?,?)", [
            ("Grommash", "Orc", "Guerrier", 20, "2026-11-07T08:00:00"), ("Zuljin", "Troll", "Chaman", 8, "2026-11-06T12:00:00")])
        monkeypatch.setitem(g, "aujourdhui", lambda: dt.date(2026, 11, 7))
        d = g["courbe"](con, ["Grommash"])
    assert d["jours"] == ["2026-11-04", "2026-11-05", "2026-11-06", "2026-11-07"] and d["fin"] == "2027-01-01"
    assert d["n"] == [1, 1, 2, 2] and d["moyenne"] == [5, 12, 10, 14] and d["max"][3] == 20
    assert d["mediane"][2] == 10 and d["q1"][3] == 11 and d["q3"][3] == 17
    assert d["persos"][0]["nom"] == "Grommash" and d["persos"][0]["niveaux"] == [5, 12, 12, 20]
    # Sur la page : les persos du joueur connecté sont dans les données de la courbe
    connecter(nick="Gael")
    c.post("/moi", data={"action": "reclamer", "nom": "Zuljin"})
    brut = c.get("/progression").text.split('id="donnees-courbe">')[1].split("</script>")[0]
    assert [p["nom"] for p in json.loads(brut)["persos"]] == ["Zuljin"]


def test_courbe_s_allonge_apres_le_1er_janvier(client, monkeypatch):
    import datetime as dt
    g = client.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "aujourdhui", lambda: dt.date(2027, 1, 15))
    with g["db"]() as con:
        d = g["courbe"](con)
    assert d["fin"] == "2027-01-15" and len(d["jours"]) == 73


# ---------- Personnages exclus (mules, banques) ----------
def test_exclure_et_reintegrer_un_personnage(discord_client, monkeypatch):
    c, connecter = discord_client
    messages, _ = capturer(monkeypatch, c)
    envoyer(c, LUA2)  # Grommash 60, Zuljin 21, Mok 5
    connecter(ADMIN_ID, nick="Admin")
    r = c.post("/admin", data={"action": "desactiver", "nom": "Grommash", "motif": "banque"})
    assert "Grommash est exclu de la progression (banque)" in r.text and '<span class="puce exclu">Banque</span>' in r.text
    assert c.post("/admin", data={"action": "desactiver", "nom": "Inconnu", "motif": "mule"}).status_code == 200
    accueil = c.get("/membres").text
    classement = accueil.split("<tbody>")[1]
    assert "Grommash" not in classement and "Zuljin" in classement
    d = c.get("/export.json?token=tok").json
    assert {e["nom"] for e in d["exploits"]} == {"Zuljin"} and [e["rang"] for e in d["exploits"] if e["palier"] == 10] == [1]
    assert d["inactifs"][0]["nom"] == "Grommash" and d["personnages"][0]["niveau"] == 60  # niveaux toujours suivis
    # Un exclu ne déclenche plus d'annonce
    messages.clear()
    envoyer(c, LUA2.replace("Mok;Tauren;Paladin;5", "Mok;Tauren;Paladin;6").replace("Grommash;Orc;Guerrier;60", "Grommash;Orc;Guerrier;60"))
    assert not any("Grommash" in m for m in messages)
    # Réintégration : paliers rendus selon la date réelle, sans annonce
    messages.clear()
    r = c.post("/admin", data={"action": "reactiver", "nom": "Grommash"})
    assert "Grommash est réintégré" in r.text and not messages
    d = c.get("/export.json?token=tok").json
    assert {e["palier"] for e in d["exploits"] if e["nom"] == "Grommash"} == {10, 20, 30, 40, 50, 60}
    assert d["inactifs"] == []


def test_exclus_hors_recap_et_vides_par_la_remise_a_zero(discord_client, monkeypatch):
    c, connecter = discord_client
    _, bruts = capturer(monkeypatch, c)
    envoyer(c, LUA1)
    envoyer(c, LUA2)  # Grommash et Zuljin progressent : le récap part
    connecter(ADMIN_ID, nick="Admin")
    c.post("/admin", data={"action": "desactiver", "nom": "Mok", "motif": "mule"})
    bruts.clear()
    c.get("/recap?token=tok")
    assert "Mok" not in bruts[0] and "2 membres" in bruts[0]
    c.post("/admin", data={"action": "reinitialiser"})
    assert c.get("/export.json?token=tok").json["inactifs"] == []


# ---------- API Blizzard (v1.9.0) ----------
RACES_API = {"races": [{"id": 2, "name": "Orc"}, {"id": 8, "name": "Troll"}, {"id": 6, "name": "Tauren"},
                       {"id": 96, "name": "Éolide sculpte-vents"}]}
CLASSES_API = {"classes": [{"id": 1, "name": "Guerrier"}, {"id": 7, "name": "Chaman"}, {"id": 11, "name": "Druide"}]}


def media(icone):
    return {"assets": [{"key": "icon", "file_data_id": icone,
                        "value": f"https://render.worldofwarcraft.com/forever-eu/icons/56/{icone}.jpg"}]}


# Icônes officielles (v1.17.0) : index des spés (ids Forever), classe de chaque spé, médias
MEDIAS_API = {
    "/data/wow/playable-specialization/index": {"character_specializations": [
        {"id": 257, "name": "Protection"}, {"id": 258, "name": "Armes"}, {"id": 374, "name": "Restauration"}]},
    "/data/wow/playable-specialization/257": {"id": 257, "name": "Protection", "playable_class": {"id": 1}},
    "/data/wow/playable-specialization/258": {"id": 258, "name": "Armes", "playable_class": {"id": 1}},
    "/data/wow/playable-specialization/374": {"id": 374, "name": "Restauration", "playable_class": {"id": 7}},
    "/data/wow/media/playable-specialization/257": media(132341),
    "/data/wow/media/playable-specialization/258": media(132355),
    "/data/wow/media/playable-specialization/374": media(136052),
    "/data/wow/media/playable-class/1": media(626008),
    "/data/wow/media/playable-class/7": media(626006),
    "/data/wow/media/playable-class/11": media(625999),
}


def membre(nom, niveau, race=2, classe=1, royaume="firemaw", rang=1):
    return {"character": {"name": nom, "level": niveau, "realm": {"slug": royaume},
                          "playable_race": {"id": race}, "playable_class": {"id": classe}}, "rank": rang}


@pytest.fixture
def blizzard(client, monkeypatch):
    """API Blizzard active et simulée. Renvoie (client, état) : état["roster"] = membres,
    état["profils"] = {nom: (niveau, last_login ms)}, état["appels"] = chemins demandés."""
    g = client.application.view_functions["index"].__globals__
    for cle, val in {"BNET_ID": "id", "BNET_SECRET": "s", "BNET_ROYAUME": "Firemaw",
                     "BNET_GUILDE": "Quartz Forever"}.items():
        monkeypatch.setitem(g, cle, val)
    monkeypatch.setitem(g, "METIERS_EN_FOND", False)  # v1.16.0 : lecture des métiers en direct
    etat = {"roster": [], "profils": {}, "morts": {}, "spes": {}, "appels": [], "espaces": [], "jetons": 0, "panne": False,
            "jeu": "-classic1x-eu", "metiers": {}, "recettes": {}, "icones": [], "medias": dict(MEDIAS_API)}

    def post(url, **kw):
        assert url == "https://oauth.battle.net/token" and kw["auth"] == ("id", "s")
        etat["jetons"] += 1
        return Reponse({"access_token": "t", "expires_in": 86399})

    def get(url, **kw):
        if url.startswith("https://render.worldofwarcraft.com/"):  # v1.16.0 : icônes des recettes
            etat["icones"].append(url)
            r = Reponse({})
            r.content = b"\xff\xd8JPG"
            return r
        chemin = url.split("api.blizzard.com")[1]
        etat["appels"].append(chemin)
        etat["espaces"].append(kw["params"]["namespace"])
        assert kw["params"]["namespace"].endswith(etat["jeu"])
        if etat["panne"]:
            return Reponse({}, 503)
        if chemin.endswith("/playable-race/index"):
            return Reponse(RACES_API)
        if chemin.endswith("/playable-class/index"):
            return Reponse(CLASSES_API)
        if chemin in ("/data/wow/guild/firemaw/quartz-forever/roster", "/data/wow/guild/quartz-forever/roster"):
            return Reponse({"members": etat["roster"]})
        if chemin.endswith("/professions"):  # v1.16.0 : métiers
            perso = chemin.split("/")[-2]
            return Reponse(etat["metiers"][perso]) if perso in etat["metiers"] else Reponse({}, 404)
        if chemin in etat["medias"]:  # v1.17.0 : spés et icônes officielles
            return Reponse(etat["medias"][chemin])
        for prefixe in ("/data/wow/recipe/", "/data/wow/media/recipe/", "/data/wow/item/"):
            if chemin.startswith(prefixe):
                cle = (prefixe, int(chemin.rsplit("/", 1)[1]))
                return Reponse(etat["recettes"][cle]) if cle in etat["recettes"] else Reponse({}, 404)
        if chemin.endswith("/specializations"):  # v1.15.0 : spécialisation
            perso = chemin.split("/")[-2]
            return Reponse(etat["spes"][perso]) if perso in etat["spes"] else Reponse({}, 404)
        if chemin.endswith("/achievements/statistics"):  # v1.14.0 : morts
            perso = chemin.split("/")[-3]
            return Reponse(etat["morts"][perso]) if perso in etat["morts"] else Reponse({}, 404)
        nom = chemin.rsplit("/", 1)[1]
        for n, (niveau, ts) in etat["profils"].items():
            if n.lower() == nom:
                return Reponse({"name": n, "level": niveau, "last_login_timestamp": ts})
        return Reponse({}, 404)
    monkeypatch.setattr(g["requests"], "post", post)
    monkeypatch.setattr(g["requests"], "get", get)
    return client, etat


def test_api_inactive_par_defaut(client, monkeypatch):
    g = client.application.view_functions["index"].__globals__
    monkeypatch.setattr(g["requests"], "get", lambda *a, **k: pytest.fail("aucun appel attendu"))
    assert client.get("/collecter?token=tok").json == {"ok": True, "mises_a_jour": 0, "source": None, "metiers": False}


def test_collecte_par_l_api(blizzard, monkeypatch):
    c, etat = blizzard
    messages, _ = capturer(monkeypatch, c)
    etat["roster"] = [membre("Grommash", 12), membre("Zuljin", 9, 8, 7)]
    r = c.get("/collecter?token=tok").json
    assert r == {"ok": True, "mises_a_jour": 2, "source": "blizzard", "metiers": True}
    persos = {p["nom"]: p for p in c.get("/export.json?token=tok").json["personnages"]}
    assert (persos["Grommash"]["race"], persos["Grommash"]["classe"], persos["Grommash"]["niveau"]) == ("Orc", "Guerrier", 12)
    assert persos["Zuljin"]["race"] == "Troll" and any("Grommash" in m and "10" in m for m in messages)
    # Rien n'a bougé : roster + profil de chaque membre (v1.13.0), jeton et index réutilisés
    etat["appels"].clear()
    assert c.get("/collecter?token=tok").json["mises_a_jour"] == 0
    assert etat["appels"][0] == "/data/wow/guild/firemaw/quartz-forever/roster"  # profils ensuite, en parallèle
    assert sorted(etat["appels"][1:]) == ["/profile/wow/character/firemaw/grommash",
                                          "/profile/wow/character/firemaw/zuljin"] and etat["jetons"] == 1


def test_profils_lus_en_parallele(blizzard, monkeypatch):
    """v1.15.1 : 3 requêtes par membre à la suite dépassaient les 10 s du rest_command de HA."""
    import threading
    import time
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    etat["roster"] = [membre_sans_royaume(f"Membre{i}", "Forever", 10) for i in range(16)]
    etat["profils"] = {f"Membre{i}-Forever": (10, 0) for i in range(16)}
    get, en_cours, pic = g["requests"].get, [0], [0]
    verrou = threading.Lock()

    def lent(url, **kw):
        with verrou:
            en_cours[0] += 1
            pic[0] = max(pic[0], en_cours[0])
        time.sleep(0.02)
        try:
            return get(url, **kw)
        finally:
            with verrou:
                en_cours[0] -= 1
    monkeypatch.setattr(g["requests"], "get", lent)
    assert c.get("/collecter?token=tok").json["mises_a_jour"] == 16
    assert 1 < pic[0] <= g["BNET_PARALLELE"]
    assert len([a for a in etat["appels"] if a.endswith("/specializations")]) == 16


def test_montee_datee_par_la_derniere_connexion(blizzard):
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    etat["roster"] = [membre("Grommash", 12)]
    c.get("/collecter?token=tok")
    vu = (datetime.datetime.now() - datetime.timedelta(hours=1)).isoformat(timespec="seconds")
    with g["db"]() as con:  # dernière collecte il y a une heure, Grommash encore 12
        con.execute("UPDATE personnages SET maj=?", (vu,))
    connexion = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(minutes=20)
    etat["roster"] = [membre("Grommash", 14)]
    etat["profils"] = {"Grommash": (14, int(connexion.timestamp()) * 1000)}
    c.get("/collecter?token=tok")
    assert "/profile/wow/character/firemaw/grommash" in etat["appels"]
    with g["db"]() as con:
        dates = dict(con.execute("SELECT niveau, date FROM historique WHERE nom='Grommash'").fetchall())
    assert dates[14] == connexion.isoformat() and dates[12] <= dates[14]
    # Connexion antérieure à la dernière collecte (session en cours) : ignorée (date de réception)
    etat["roster"] = [membre("Grommash", 15)]
    etat["profils"] = {"Grommash": (15, int((connexion - datetime.timedelta(days=1)).timestamp()) * 1000)}
    c.get("/collecter?token=tok")
    with g["db"]() as con:
        d15 = con.execute("SELECT date FROM historique WHERE nom='Grommash' AND niveau=15").fetchone()[0]
    assert d15 > connexion.isoformat()


def membre_forever(nom, niveau, version):
    m = membre(nom, niveau, race=6)
    for cle, id_ in (("playable_race", 6), ("playable_class", 1)):
        m["character"][cle]["key"] = {"href": f"https://eu.api.blizzard.com/data/wow/playable-{cle[9:]}/{id_}"
                                              f"?namespace=static-{version}-forever-eu"}
    return m


def test_espaces_de_noms_forever(blizzard, monkeypatch):
    """Forever (v1.13.0) : static versionné (static-forever-eu → 403), profile/dynamic sans version.
    Option bnet_version_static d'abord, puis repli sur la version citée par le roster."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ESPACE", "forever")
    monkeypatch.setitem(g, "BNET_VERSION_STATIC", "1.60.0_1")  # périmée : 404
    etat["jeu"] = "-forever-eu"
    assert g["espace_bnet"]("static", "1.60.1_70399") == "static-1.60.1_70399-forever-eu"
    assert g["espace_bnet"]("static") == "static-forever-eu"
    assert g["espace_bnet"]("profile", "1.60.1_70399") == "profile-forever-eu"
    get = g["requests"].get

    def seulement_la_bonne_version(url, **kw):
        ns = kw["params"]["namespace"]
        if ns.startswith("static-") and ns != "static-1.60.1_70399-forever-eu":
            etat["espaces"].append(ns)
            return Reponse({}, 404)
        return get(url, **kw)
    monkeypatch.setattr(g["requests"], "get", seulement_la_bonne_version)
    monkeypatch.setitem(g, "metiers_a_lire", lambda: False)  # lecture quotidienne (métiers, icônes) à part
    etat["roster"] = [membre_forever("Grommash", 12, "1.60.1_70399")]
    assert c.get("/collecter?token=tok").json["source"] == "blizzard"
    assert etat["espaces"].count("static-1.60.0_1-forever-eu") == 2  # races puis classes : repli
    assert dict(zip(etat["appels"], [e for e in etat["espaces"] if "1.60.0_1" not in e])) == {
        "/data/wow/guild/firemaw/quartz-forever/roster": "profile-forever-eu",
        "/data/wow/playable-race/index": "static-1.60.1_70399-forever-eu",
        "/data/wow/playable-class/index": "static-1.60.1_70399-forever-eu",
        "/profile/wow/character/firemaw/grommash": "profile-forever-eu"}
    persos = {p["nom"]: p for p in c.get("/export.json?token=tok").json["personnages"]}
    assert (persos["Grommash"]["race"], persos["Grommash"]["classe"]) == ("Tauren", "Guerrier")


def membre_sans_royaume(nom, surname, niveau, race=96, classe=1, rang=3):
    """Membre du roster Forever (vu le 05/11) : surname + slug, pas de realm."""
    return {"character": {"name": nom, "surname": surname, "slug": f"{nom}-{surname}".lower(), "level": niveau,
                          "playable_race": {"id": race}, "playable_class": {"id": classe}}, "rank": rang}


def test_roster_forever_sans_royaume(blizzard, monkeypatch):
    """Forever (v1.13.0) : guilde sans royaume, perso identifié par « Prénom Nom » comme l'addon (le
    prénom seul est partagé : plusieurs « … Forever ») ; profil /profile/wow/character/<slug>."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    assert g["bnet_actif"]() and g["chemin_guilde"]() == "/data/wow/guild/quartz-forever"
    etat["roster"] = [membre_sans_royaume("Gawel", "Zugzug", 7, race=2),
                      membre_sans_royaume("Anar", "Forever", 14, rang=0),
                      membre_sans_royaume("Anar", "Lumière", 9)]
    assert c.get("/collecter?token=tok").json == {"ok": True, "mises_a_jour": 3, "source": "blizzard", "metiers": True}
    persos = {p["nom"]: p for p in c.get("/export.json?token=tok").json["personnages"]}
    assert set(persos) == {"Gawel Zugzug", "Anar Forever", "Anar Lumière"}
    assert (persos["Gawel Zugzug"]["race"], persos["Gawel Zugzug"]["niveau"]) == ("Orc", 7)
    assert persos["Anar Forever"]["rang"] == 0 and persos["Anar Lumière"]["niveau"] == 9
    assert "/data/wow/guild/quartz-forever/roster" in etat["appels"]
    assert "/profile/wow/character/gawel-zugzug" in etat["appels"]
    assert not any("/firemaw/" in a for a in etat["appels"])


def test_api_complete_la_base_de_l_addon(blizzard, monkeypatch):
    """La base remplie par l'addon (noms « Prénom Nom », races « ? », classes au féminin) est mise à
    jour, pas dupliquée : race complétée, classe gardée, rang, niveau du profil s'il est plus haut
    que le roster (en retard), daté par la dernière connexion ; perso inconnu créé."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    lua = ('GuildExportDB = {\n["Cheetah Steak"] = "Cheetah Steak;?;Druidesse;12",\n'
           '["Jazeel Sorrowbane"] = "Jazeel Sorrowbane;?;Guerrière;21",\n}')
    assert c.post("/envoyer", data=lua.encode(), headers={"X-Cle": "abc123"}).status_code == 200
    connexion = datetime.datetime.now().replace(microsecond=0) + datetime.timedelta(minutes=1)
    etat["roster"] = [membre_sans_royaume("Cheetah", "Steak", 15, race=6, classe=11),
                      membre_sans_royaume("Jazeel", "Sorrowbane", 18, rang=1),
                      membre_sans_royaume("Garmain", "Jhin", 2, race=8, classe=1)]
    etat["profils"] = {"Cheetah-Steak": (17, int(connexion.timestamp()) * 1000)}
    c.get("/collecter?token=tok")
    persos = {p["nom"]: p for p in c.get("/export.json?token=tok").json["personnages"]}
    assert set(persos) == {"Cheetah Steak", "Jazeel Sorrowbane", "Garmain Jhin"}
    ch, ja = persos["Cheetah Steak"], persos["Jazeel Sorrowbane"]
    assert (ch["race"], ch["classe"], ch["niveau"]) == ("Tauren", "Druidesse", 17)
    assert (ja["race"], ja["classe"], ja["niveau"], ja["rang"]) == ("Éolide sculpte-vents", "Guerrière", 21, 1)
    with g["db"]() as con:
        d17 = con.execute("SELECT date FROM historique WHERE nom='Cheetah Steak' AND niveau=17").fetchone()[0]
    assert d17 <= connexion.isoformat()


def test_version_static_absente_du_roster(client):
    g = client.application.view_functions["index"].__globals__
    assert g["version_static"]({"members": [membre("Grommash", 12)]}) == ""
    lien = {"key": {"href": "https://eu.api.blizzard.com/data/wow/playable-race/2?namespace=static-classic1x-eu"}}
    assert g["version_static"]({"members": [{"character": {"playable_race": lien}}]}) == ""
    assert g["espace_bnet"]("static") == "static-classic1x-eu"


def test_homonymes_sur_royaumes_connectes(blizzard):
    c, etat = blizzard
    etat["roster"] = [membre("Mok", 30, royaume="gandling"), membre("Mok", 12)]
    c.get("/collecter?token=tok")
    assert c.get("/export.json?token=tok").json["personnages"][0]["niveau"] == 30
    assert "/profile/wow/character/gandling/mok" in etat["appels"]


def test_api_en_panne_repli_sur_le_fichier(blizzard, tmp_path, monkeypatch):
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    fichier = tmp_path / "GuildExport.lua"
    fichier.write_text(LUA1, encoding="utf-8")
    monkeypatch.setitem(g, "EXPORT", fichier)
    etat["panne"] = True
    assert c.get("/collecter?token=tok").json == {"ok": True, "mises_a_jour": 2, "source": "fichier", "metiers": True}


# ---------- Morts (v1.14.0) ----------
def stats_morts(total, *sous):
    """Réponse /achievements/statistics (forme vue le 06/11) : catégorie 122 « Morts »."""
    autres = {"id": 130, "name": "Personnage", "statistics": [{"id": 1, "name": "Nombre de campements", "quantity": 3.0}]}
    morts = {"id": 122, "name": "Morts", "statistics": [{"id": 60, "name": "Nombre total de morts", "quantity": float(total)}],
             "sub_categories": [{"id": i, "name": n, "statistics": [{"id": sid, "name": sn, "quantity": float(q)}
                                                                  for sid, sn, q in st]} for i, n, st in sous]}
    return {"categories": [autres, morts]}


DONJONS = (125, "Donjons et raids", [(321, "Nombre total de morts en donjons et raids", 8), (918, "Morts dans des donjons à 5", 3)])
EXTERIEUR = (126, "En extérieur", [(112, "Morts par noyade", 1), (114, "Morts des suites d’une chute", 2)])
RESURRECTION = (127, "Résurrection", [(1229, "Ressuscité par des druides", 1)])


def test_morts_lues_par_l_api_et_classees(blizzard, monkeypatch):
    """v1.14.0 : statistiques de morts du profil (catégorie 122) → table morts, classement sur l'accueil
    (total + une colonne par catégorie), détail sur la fiche. Résurrection ignorée ; jamais mort = 0 ;
    profil non publié = absent (statistiques pas demandées) ; un compteur ne baisse jamais."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    etat["roster"] = [membre_sans_royaume("Olich", "Ier", 21, classe=7), membre_sans_royaume("Cart", "Forsaken", 12),
                      membre_sans_royaume("Gawel", "Zugzug", 7, race=2)]
    etat["profils"] = {"Olich-Ier": (21, 0), "Cart-Forsaken": (12, 0)}
    etat["morts"] = {"olich-ier": stats_morts(15, DONJONS, EXTERIEUR, RESURRECTION),
                     "cart-forsaken": {"categories": [{"id": 130, "name": "Personnage", "statistics": []}]}}
    c.get("/collecter?token=tok")
    assert "/profile/wow/character/gawel-zugzug/achievements/statistics" not in etat["appels"]
    lignes = {(m["nom"], m["stat"]): m for m in c.get("/export.json?token=tok").json["morts"]}
    assert lignes[("Olich Ier", 60)]["quantite"] == 15 and lignes[("Olich Ier", 112)]["categorie"] == "En extérieur"
    assert lignes[("Cart Forsaken", 60)]["quantite"] == 0
    assert ("Olich Ier", 1229) not in lignes and not any(n == "Gawel Zugzug" for n, _ in lignes)
    with g["db"]() as con:
        categories, cl = g["classement_morts"](con)
    assert categories == ["Donjons et raids", "En extérieur", "Autres"]
    assert [(l["nom"], l["total"]) for l in cl] == [("Olich Ier", 15), ("Cart Forsaken", 0)]
    # Catégorie : sa stat « Nombre total… » sinon la somme ; Autres = le reste (créatures…)
    assert cl[0]["par_categorie"] == {"Donjons et raids": 8, "En extérieur": 3, "Autres": 4}
    assert cl[0]["detail"][-1] == (g["AUTRES_MORTS"], 4)
    page = c.get("/stats").text
    assert "Classement des morts" in page and "15 morts dans la guilde" in page
    assert page.index("Olich Ier", page.index("Classement des morts")) < page.index("Cart Forsaken", page.index("Classement des morts"))
    fiche = c.get("/perso/Olich%20Ier").text
    assert "15 au total" in fiche and "Morts par noyade" in fiche and "Ressuscité" not in fiche
    assert 'id="morts"' not in c.get("/perso/Gawel%20Zugzug").text  # pas de données : pas de bloc
    # Profil publié en retard : le compteur ne baisse pas
    etat["morts"]["olich-ier"] = stats_morts(12, DONJONS)
    c.get("/collecter?token=tok")
    with g["db"]() as con:
        assert g["classement_morts"](con)[1][0]["total"] == 15
    # Perso exclu : hors classement ; remise à zéro : vidé
    admin(c)
    c.post("/admin", data={"action": "desactiver", "nom": "Olich Ier", "motif": "mule"})
    with g["db"]() as con:
        assert [l["nom"] for l in g["classement_morts"](con)[1]] == ["Cart Forsaken"]
    c.post("/admin", data={"action": "reinitialiser"})
    assert c.get("/export.json?token=tok").json["morts"] == []


BG = (124, "Champs de bataille", [(56, "Morts dans le goulet des Chanteguerres", 2), (57, "Morts dans la Vallée d'Alterac", 10),
                                   (593, "Morts causées par Vanndar Foudrepique", 4)])


def test_morts_en_champs_de_bataille_hors_classement(blizzard, monkeypatch):
    """v1.18.0 : les morts en champs de bataille (sous-catégorie 124, vue le 26/11) restent affichées
    entre parenthèses mais ne comptent pas pour le classement ; Vanndar (⊂ Alterac) pas compté deux fois."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    etat["roster"] = [membre_sans_royaume("Olich", "Ier", 21, classe=7), membre_sans_royaume("Cart", "Forsaken", 12)]
    etat["profils"] = {"Olich-Ier": (21, 0), "Cart-Forsaken": (12, 0)}
    etat["morts"] = {"olich-ier": stats_morts(20, DONJONS, BG), "cart-forsaken": stats_morts(15, DONJONS)}
    c.get("/collecter?token=tok")
    with g["db"]() as con:
        categories, cl = g["classement_morts"](con)
    assert categories == ["Donjons et raids", "Champs de bataille", "Autres"]
    assert [(l["nom"], l["hors_bg"], l["bg"], l["total"]) for l in cl] == [("Cart Forsaken", 15, 0, 15), ("Olich Ier", 8, 12, 20)]
    assert cl[1]["par_categorie"] == {"Donjons et raids": 8, "Champs de bataille": 12, "Autres": 0}
    page = c.get("/stats").text
    assert "23 morts dans la guilde (+12 en champs de bataille" in page and "(+12 BG)" in page
    fiche = c.get("/perso/Olich%20Ier").text
    assert "8 au total (+12 en champs de bataille)" in fiche and "2ᵉ sur 2" in fiche and "Vanndar" in fiche


# ---------- Donjons et raids (v1.25.0) ----------
def stats_donjons(donjons, raids10, *boss, morts=0):
    """Réponse /achievements/statistics (forme vue le 21/12) : catégorie 14807 « Donjons et raids » + morts."""
    d = stats_morts(morts)
    d["categories"].append({"id": 14807, "name": "Donjons et raids", "statistics": [
        {"id": 932, "name": "Nombre d’entrées dans des donjons à 5", "quantity": float(donjons)},
        {"id": 933, "name": "Nombre d’entrées dans des raids à 10", "quantity": float(raids10)}],
        "sub_categories": [{"id": 14821, "name": "Boss", "statistics": [
            {"id": i, "name": n, "quantity": float(q)} for i, n, q in boss]}]})
    return d


ARUGAL = (1092, "Morts de l’archimage Arugal (donjon d’Ombrecroc)")
VANCLEEF = (63570, "Morts d’Edwin VanCleef (Mortemines)")
THERADRAS = (6143, "Morts de la princesse Theradras (Maraudon)")


def test_donjons_et_raids_lus_par_l_api(blizzard, monkeypatch):
    """v1.25.0 : statistiques du profil hors morts → table statistiques ; classement des instances sur /stats
    (entrées donjons + raids, boss de fin vaincus), boss de la guilde, bloc sur la fiche ; exclus ignorés,
    compteurs qui ne baissent pas, vidé par la remise à zéro."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    etat["roster"] = [membre_sans_royaume("Olich", "Ier", 21, classe=7), membre_sans_royaume("Cart", "Forsaken", 12),
                      membre_sans_royaume("Gawel", "Zugzug", 7, race=2)]
    etat["profils"] = {"Olich-Ier": (21, 0), "Cart-Forsaken": (12, 0), "Gawel-Zugzug": (7, 0)}
    etat["morts"] = {"olich-ier": stats_donjons(54, 15, (*ARUGAL, 2), (*VANCLEEF, 1), (*THERADRAS, 0), morts=4),
                     "cart-forsaken": stats_donjons(80, 0, (*ARUGAL, 3)),
                     "gawel-zugzug": stats_morts(1)}
    c.get("/collecter?token=tok")
    lignes = {(m["nom"], m["stat"]): m for m in c.get("/export.json?token=tok").json["statistiques"]}
    assert lignes[("Olich Ier", 932)]["categorie"] == "Donjons et raids"
    assert lignes[("Olich Ier", 1092)]["categorie"] == "Donjons et raids/Boss"
    assert lignes[("Olich Ier", 1)]["libelle"] == "Nombre de campements"  # toutes les stats, pour la suite
    assert ("Olich Ier", 60) not in lignes  # les morts restent dans leur table
    with g["db"]() as con:
        cl, boss = g["classement_donjons"](con)
    assert [(l["nom"], l["instances"], l["donjons"], l["raids10"], l["boss"]) for l in cl] == [
        ("Cart Forsaken", 80, 80, 0, 3), ("Olich Ier", 69, 54, 15, 3)]  # Gawel : aucune donnée, absent
    assert cl[1]["detail"] == [("Donjon d’Ombrecroc", "Archimage Arugal", 2), ("Mortemines", "Edwin VanCleef", 1)]
    assert [(b["boss"], b["total"], b["persos"], b["record"]) for b in boss] == [
        ("Archimage Arugal", 5, 2, ("Cart Forsaken", 3)), ("Edwin VanCleef", 1, 1, ("Olich Ier", 1))]
    page = c.get("/stats").text
    assert "149 instances lancées" in page and "Boss de fin d'instance" in page and "Princesse Theradras" not in page
    assert "Raids à 40" not in page
    fiche = c.get("/perso/Olich%20Ier").text
    assert 'id="donjons"' in fiche and "2ᵉ sur 2" in fiche and "Edwin VanCleef" in fiche
    assert 'id="donjons"' not in c.get("/perso/Gawel%20Zugzug").text
    # Compteur qui ne baisse pas ; exclu hors classement ; remise à zéro
    etat["morts"]["olich-ier"] = stats_donjons(10, 0)
    c.get("/collecter?token=tok")
    admin(c)
    c.post("/admin", data={"action": "desactiver", "nom": "Cart Forsaken", "motif": "mule"})
    with g["db"]() as con:
        cl, boss = g["classement_donjons"](con)
    assert [(l["nom"], l["donjons"]) for l in cl] == [("Olich Ier", 54)] and boss[0]["total"] == 2
    c.post("/admin", data={"action": "reinitialiser"})
    assert c.get("/export.json?token=tok").json["statistiques"] == []


# ---------- Records de la guilde (v1.26.0) ----------
def stats_records(**valeurs):
    """Réponse /achievements/statistics avec des compteurs (forme vue le 21/12) : quêtes (98), câlins (1042)."""
    d = stats_morts(0)
    ids = {"quetes": (98, "Quêtes achevées", "Quêtes"), "calins": (1042, "Nombre de câlins", "Social"),
           "continent": (1489, "Continent où vous avez infligé le plus de coups fatals", "Victimes")}
    for cle, n in valeurs.items():
        sid, nom, cat = ids[cle]
        d["categories"].append({"id": sid, "name": cat, "statistics": [{"id": sid, "name": nom, "quantity": float(n)}]})
    return d


def test_records_de_la_guilde(blizzard, monkeypatch):
    """v1.26.0 : records par statistique (podium de 3, total de la guilde) sur /stats, records détenus sur la fiche ;
    stats non listées (ids) ignorées, valeur nulle omise, égalité par ordre alphabétique, exclus ignorés."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    etat["roster"] = [membre_sans_royaume("Olich", "Ier", 21, classe=7), membre_sans_royaume("Cart", "Forsaken", 12),
                      membre_sans_royaume("Gawel", "Zugzug", 7, race=2), membre_sans_royaume("Wagyu", "Steak", 30)]
    etat["profils"] = {"Olich-Ier": (21, 0), "Cart-Forsaken": (12, 0), "Gawel-Zugzug": (7, 0), "Wagyu-Steak": (30, 0)}
    etat["morts"] = {"olich-ier": stats_records(quetes=966, calins=2, continent=3499),
                     "cart-forsaken": stats_records(quetes=1200, calins=2),
                     "gawel-zugzug": stats_records(quetes=40, calins=0),
                     "wagyu-steak": stats_records(quetes=500)}
    c.get("/collecter?token=tok")
    with g["db"]() as con:
        rec = g["records_guilde"](con)
    par_stat = {r["stat"]: r for gr in rec for r in gr["records"]}
    assert set(par_stat) == {98, 1042}  # 1489 = un id de continent, pas un compteur
    assert [(p["nom"], p["n"]) for p in par_stat[98]["podium"]] == [("Cart Forsaken", 1200), ("Olich Ier", 966), ("Wagyu Steak", 500)]
    assert par_stat[98]["total"] == 2706
    assert [p["nom"] for p in par_stat[1042]["podium"]] == ["Cart Forsaken", "Olich Ier"]  # Gawel à 0 : absent
    assert [gr["groupe"] for gr in rec] == ["Aventure", "Pour rire"]
    page = c.get("/stats").text
    assert 'id="records"' in page and "Quêtes achevées" in page and "1\u202f200" in page and "Guilde" in page
    olich = c.get("/perso/Olich%20Ier").text
    assert 'id="records"' in olich and "Câlins" in olich and "Quêtes achevées" not in olich  # égalité aux câlins
    assert 'id="records"' not in c.get("/perso/Wagyu%20Steak").text
    # v1.27.0 : classement complet d'un record, place partagée en cas d'égalité, liens depuis /stats et la fiche
    assert 'href="stats/98"' in page and 'href="stats/1042"' in olich
    complet = c.get("/stats/98").text
    assert "Quêtes achevées" in complet and "Wagyu Steak" in complet and "Gawel Zugzug" in complet
    assert complet.index("Cart Forsaken") < complet.index("Olich Ier") < complet.index("Wagyu Steak") < complet.index("Gawel Zugzug")
    with g["db"]() as con:
        assert [(l["place"], l["nom"]) for l in g["classement_record"](con, 1042)["lignes"]] == [(1, "Cart Forsaken"), (1, "Olich Ier")]
        assert g["classement_record"](con, 1489) is None  # pas un record
    assert c.get("/stats/1489").status_code == 404 and c.get("/stats/9999").status_code == 404
    admin(c)
    c.post("/admin", data={"action": "desactiver", "nom": "Cart Forsaken", "motif": "mule"})
    with g["db"]() as con:
        rec = g["records_guilde"](con)
    assert rec[0]["records"][0]["podium"][0]["nom"] == "Olich Ier"
    assert "Cart Forsaken" not in c.get("/stats/98").text


def test_pas_de_classement_des_morts_sans_donnees(client):
    envoyer(client, LUA1)
    assert "Classement des morts" not in client.get("/stats").text


def test_couleur_des_classes_au_feminin(client):
    """Vu le 06/11 : « Guerrière » (addon) en blanc dans le classement au lieu du brun du guerrier."""
    g = client.application.view_functions["index"].__globals__
    for masculin, feminin in (("Guerrier", "Guerrière"), ("Prêtre", "Prêtresse"), ("Voleur", "Voleuse"),
                              ("Druide", "Druidesse"), ("Chasseur", "Chasseresse"), ("Chaman", "Chamane")):
        assert g["couleur"](feminin) == g["couleur"](masculin) != g["couleur"]("?")
    lua = 'GuildExportDB = {\n["Jazeel Sorrowbane"] = "Jazeel Sorrowbane;?;Guerrière;29",\n}'
    envoyer(client, lua.encode())
    assert 'style="color:#C69B6D"><span class="dot" style="background:#C69B6D">' in client.get("/membres").text


def test_filtre_regroupe_les_classes_au_feminin(client):
    lua = ('GuildExportDB = {\n["Jazeel Sorrowbane"] = "Jazeel Sorrowbane;?;Guerrière;29",\n'
           '["Gawel Zugzug"] = "Gawel Zugzug;Orc;Guerrier;16",\n["Tars Tiflette"] = "Tars Tiflette;?;Prêtresse;22",\n}')
    envoyer(client, lua.encode())
    page = client.get("/membres").text
    options = re.findall(r'<option value="([^"]*)">([^<]*)</option>', page)
    assert options == [("", "Toutes les classes"), ("guerrier", "Guerrier"), ("pretre", "Prêtre")]
    assert page.count('data-classe="guerrier"') == 2 and 'data-classe="pretre"' in page


# ---------- Spécialisations (v1.15.0) ----------
def arbres(*points, actif=True):
    """Réponse /specializations (forme vue le 06/11) : arbres du groupe actif, talents avec rangs."""
    return {"specialization_groups": [{"is_active": actif, "specializations": [
        {"specialization": {"name": nom, "id": i}, "talents": [{"talent": {"name": "t"}, "talent_rank": r} for r in rangs]}
        for i, (nom, rangs) in enumerate(points)]}]}


def test_analyser_spe(client):
    g = client.application.view_functions["index"].__globals__
    assert g["analyser_spe"](arbres(("Protection", [5, 2]))) == ("Protection", "Protection 7")
    assert g["analyser_spe"](arbres(("Equilibre", [5, 4]), ("Restauration", [3, 5]))) == (
        "Equilibre", "Equilibre 9 · Restauration 8")
    assert g["analyser_spe"](arbres(("Discipline", [6]), ("Magie de l'ombre", [6]))) == (
        "Discipline", "Discipline 6 · Magie de l'ombre 6")  # égalité : premier arbre
    assert g["analyser_spe"](arbres(("Armes", [0]))) is None
    assert g["analyser_spe"](arbres(("Armes", [3]), actif=False)) is None
    assert g["analyser_spe"]({}) is None


def test_icones_officielles_de_spe_et_de_classe(blizzard, monkeypatch):
    """v1.17.0 : icône officielle de la spé (sinon de la classe), téléchargée une fois et servie par le
    site ; emblème maison en secours tant que l'image n'est pas là."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    etat["roster"] = [membre_sans_royaume("Gawel", "Zugzug", 16), membre_sans_royaume("Olich", "Ier", 21, classe=7)]
    etat["profils"] = {"Gawel-Zugzug": (16, 0)}
    etat["spes"] = {"gawel-zugzug": arbres(("Protection", [5, 2]))}
    etat["panne"] = True  # API muette : rien de téléchargé
    envoyer(c, lua_dates([("Gawel Zugzug", 16)], {}))
    assert not re.search(r"icone/\d", c.get("/membres").text)  # icônes de boss (icone/boss/…) à part
    assert "<svg" in c.get("/perso/Gawel%20Zugzug").text.split('class="carte perso identite"')[1][:600]  # emblème maison
    etat["panne"] = False
    c.get("/collecter?token=tok")
    assert sorted(u.rsplit("/", 1)[1] for u in etat["icones"]) == [
        "132341.jpg", "132355.jpg", "136052.jpg", "625999.jpg", "626006.jpg", "626008.jpg"]
    page = c.get("/membres").text
    assert 'src="icone/132341.jpg"' in page and 'title="Protection — 7 points"' in page  # spé de Gawel
    assert 'src="icone/626006.jpg"' in page and 'title="Chaman"' in page               # Olich : pas de spé → classe
    assert c.get("/icone/132341.jpg").status_code == 200
    fiche = c.get("/perso/Gawel%20Zugzug").text
    assert 'class="ic-off embleme" src="icone/132341.jpg"' in fiche and "Guerrier Protection" in fiche
    # Déjà connues : ni relues ni retéléchargées
    appels = len(etat["appels"])
    with g["db"]() as con:
        con.execute("DELETE FROM reglages")
    c.get("/collecter?token=tok")
    assert not [a for a in etat["appels"][appels:] if "playable-specialization" in a or "media/playable" in a]
    assert len(etat["icones"]) == 6


def test_spe_lue_par_l_api_et_affichee(blizzard, monkeypatch):
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    etat["roster"] = [membre_sans_royaume("Gawel", "Zugzug", 16, race=2), membre_sans_royaume("Olich", "Ier", 21, classe=7)]
    etat["profils"] = {"Gawel-Zugzug": (16, 0)}
    etat["spes"] = {"gawel-zugzug": arbres(("Protection", [5, 2]))}
    c.get("/collecter?token=tok")
    assert "/profile/wow/character/olich-ier/specializations" not in etat["appels"]  # profil 404
    persos = {p["nom"]: p for p in c.get("/export.json?token=tok").json["personnages"]}
    assert (persos["Gawel Zugzug"]["specialisation"], persos["Gawel Zugzug"]["talents"]) == ("Protection", "Protection 7")
    assert persos["Olich Ier"]["specialisation"] is None
    page = c.get("/membres").text
    assert page.count('src="icone/132341.jpg"') == 1 and 'title="Protection — 7 points"' in page
    fiche = c.get("/perso/Gawel%20Zugzug").text
    assert 'src="icone/132341.jpg"' in fiche and "Guerrier Protection" in fiche
    # Changement de spé : la dernière lecture l'emporte
    etat["spes"]["gawel-zugzug"] = arbres(("Armes", [5, 5]), ("Protection", [7]))
    c.get("/collecter?token=tok")
    assert 'title="Armes — Armes 10 · Protection 7"' in c.get("/membres").text and 'src="icone/132355.jpg"' in c.get("/membres").text


# ---------- Rangs de la guilde (v1.10.0) ----------
def admin(c):
    with c.session_transaction() as s:
        s["discord"] = {"id": ADMIN_ID, "nom": "Admin"}


def test_rangs_lus_dans_le_roster_et_nommes_dans_l_admin(blizzard):
    c, etat = blizzard
    assert "<th>Rang</th>" not in c.get("/membres").text          # aucun rang connu : pas de colonne
    admin(c)
    assert "Aucun membre n'a encore de rang connu" in c.get("/admin").text
    etat["roster"] = [membre("Grommash", 12, rang=0), membre("Zuljin", 9, 8, 7, rang=3)]
    c.get("/collecter?token=tok")
    accueil = c.get("/membres").text
    assert "<th>Rang</th>" in accueil and "Rang 0" in accueil and "Rang 3" in accueil
    admin(c)
    page = c.get("/admin").text
    assert 'name="rang_0"' in page and 'name="rang_3"' in page and "Aucun membre n'a encore de rang" not in page
    r = c.post("/admin", data={"action": "rangs", "rang_0": "Chef de guerre", "rang_3": " ",
                               "nouveau_id": "5", "nouveau_nom": "Recrue"})
    assert "Noms des rangs enregistrés" in r.text
    accueil = c.get("/membres").text
    assert "Chef de guerre" in accueil and "Rang 3" in accueil
    assert c.get("/export.json?token=tok").json["rangs"] == [{"id": 0, "nom": "Chef de guerre"}, {"id": 5, "nom": "Recrue"}]
    # Un envoi d'addon (sans rang) ne l'efface pas ; la remise à zéro garde le référentiel
    envoyer(c, LUA2)
    assert {p["nom"]: p["rang"] for p in c.get("/export.json?token=tok").json["personnages"]}["Grommash"] == 0
    c.post("/admin", data={"action": "reinitialiser"})
    d = c.get("/export.json?token=tok").json
    assert d["personnages"] == [] and [r["nom"] for r in d["rangs"]] == ["Chef de guerre", "Recrue"]


def test_migration_colonne_rang(tmp_path, monkeypatch):
    import sqlite3
    base = tmp_path / "v19.db"
    with sqlite3.connect(base) as con:
        con.execute("CREATE TABLE personnages(nom TEXT PRIMARY KEY, race TEXT, classe TEXT, niveau INTEGER, maj TEXT)")
        con.execute("INSERT INTO personnages VALUES('Mok','Tauren','Paladin',5,'2026-10-30T10:00:00')")
    monkeypatch.setenv("GUILDE_DB", str(base))
    spec = importlib.util.spec_from_file_location("app", APP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    c = mod.app.test_client()
    assert "Mok" in c.get("/membres").text and "<th>Rang</th>" not in c.get("/membres").text


def test_rangs_lus_dans_le_fichier_de_l_addon(client):
    lua = LUA2 + ('\nGuildExportMesPersos = {\n["Grommash"] = "1793450000",\n}'
                  '\nGuildExportRangs = {\n["Grommash"] = "0",\n["Zuljin"] = "4",\n["Inconnu"] = "2",\n}')
    assert envoyer(client, lua).status_code == 200
    rangs = {p["nom"]: p["rang"] for p in client.get("/export.json?token=tok").json["personnages"]}
    assert rangs == {"Grommash": 0, "Zuljin": 4, "Mok": None}
    assert "Rang 4" in client.get("/membres").text



# ---------- Connexion Discord sans cookie de départ (v1.10.1) ----------
def test_lien_direct_vers_discord_et_state_sans_session(discord_client):
    c, connecter = discord_client
    accueil = c.get("/").text
    lien = html.unescape(re.search(r'href="(https://discord\.com/oauth2/authorize\?[^"]+)"', accueil).group(1))
    etat = parse_qs(urlsplit(lien).query)["state"][0]
    connecter("42")                                   # prépare le profil simulé
    autre = c.application.test_client()               # retour dans un autre navigateur
    r = autre.get(f"/auth/discord/callback?code=code-ok&state={etat}")
    assert r.status_code == 302 and r.location.endswith("/moi")
    assert "Progression</th>" in c.get("/membres").text and "Vers 60" not in accueil


def test_state_expire_ou_signe_ailleurs(discord_client, monkeypatch):
    c, _ = discord_client
    g = c.application.view_functions["index"].__globals__
    etranger = g["URLSafeTimedSerializer"]("autre-cle", salt="discord-etat").dumps("x")
    assert c.get(f"/auth/discord/callback?code=code-ok&state={etranger}").status_code == 400
    monkeypatch.setitem(g, "ETAT_VALIDITE", -1)       # tout state est alors périmé
    etat = parse_qs(urlsplit(c.get("/connexion").location).query)["state"][0]
    assert c.get(f"/auth/discord/callback?code=code-ok&state={etat}").status_code == 400


# ---------- Fiche d'un personnage ----------
def test_fiche_personnage_existe_et_404_sinon(client):
    envoyer(client, LUA2.replace('["Mok"] = "Mok;Tauren;Paladin;5"', '["Mok Tilleul"] = "Mok Tilleul;Tauren;Paladin;5"'))
    r = client.get("/perso/Zuljin")
    assert r.status_code == 200
    assert "Zuljin" in r.text and "Troll" in r.text and "Chaman" in r.text
    assert client.get("/perso/Mok%20Tilleul").status_code == 200  # noms de famille de Forever
    assert client.get("/perso/Inconnu").status_code == 404


def remplir(g, historique, persos, exploits=()):
    with g["db"]() as con:
        con.executemany("INSERT INTO historique VALUES(?,?,?)", historique)
        con.executemany("INSERT INTO personnages(nom, race, classe, niveau, maj) VALUES(?,?,?,?,?)", persos)
        con.executemany("INSERT INTO exploits VALUES(?,?,?,?)", exploits)


def test_fiche_paliers_dates_rangs_et_durees(client):
    g = client.application.view_functions["index"].__globals__
    remplir(g, [("Grommash", 1, "2026-11-05T00:30:00"), ("Grommash", 10, "2026-11-05T06:30:00"),
                ("Grommash", 20, "2026-11-06T18:30:00"), ("Grommash", 21, "2026-11-06T20:00:00")],
            [("Grommash", "Orc", "Guerrier", 21, "2026-11-06T20:00:00")],
            [(10, "Grommash", 2, "2026-11-05T06:30:00"), (20, "Grommash", 1, "2026-11-06T18:30:00")])
    with g["db"]() as con:
        f = g["fiche"](con, "Grommash")
    assert [(p["palier"], p["date"], p["rang"]) for p in f["paliers"]] == [
        (10, "2026-11-05T06:30:00", 2), (20, "2026-11-06T18:30:00", 1),
        (30, None, None), (40, None, None), (50, None, None), (60, None, None)]
    # Durée depuis le palier précédent (le 1ᵉʳ : depuis le premier niveau vu)
    assert [p["duree"] for p in f["paliers"][:3]] == ["6 h", "1 j 12 h", None]


def test_fiche_stats_joueur_rang_et_exclus(client):
    g = client.application.view_functions["index"].__globals__
    remplir(g, [("Grommash", 1, "2026-11-05T00:00:00"), ("Grommash", 21, "2026-11-07T00:00:00")],
            [("Grommash", "Orc", "Guerrier", 21, "2026-11-07T00:00:00"), ("Zuljin", "Troll", "Chaman", 30, "x"),
             ("Mok", "Tauren", "Paladin", 40, "x")])
    with g["db"]() as con:
        con.execute("UPDATE personnages SET rang=2 WHERE nom='Grommash'")
        con.execute("INSERT INTO rangs VALUES(2, 'Petit Chef')")
        con.execute("INSERT INTO proprietaires VALUES('Grommash', 'Gael', 'addon', 'x')")
        g["desactiver"](con, "Mok", "mule")
        f = g["fiche"](con, "Grommash")
        assert g["fiche"](con, "Mok") is None  # exclu : pas de fiche publique
    assert f["place"] == 2 and f["membres"] == 2  # Mok (exclu) ne compte pas
    assert f["rythme"] == 10.0  # 20 niveaux en 2 jours
    assert f["joueur"]["pseudo"] == "Gael" and f["nom_rang"] == "Petit Chef"
    assert client.get("/perso/Mok").status_code == 404


def test_fiche_historique_et_courbe(client, monkeypatch):
    g = client.application.view_functions["index"].__globals__
    remplir(g, [("Grommash", 5, "2026-11-04T10:00:00"), ("Grommash", 6, "2026-11-04T10:45:00"),
                ("Grommash", 12, "2026-11-05T22:00:00"), ("Zuljin", 8, "2026-11-05T12:00:00")],
            [("Grommash", "Orc", "Guerrier", 12, "x"), ("Zuljin", "Troll", "Chaman", 8, "x")])
    monkeypatch.setitem(g, "aujourdhui", lambda: datetime.date(2026, 11, 5))
    with g["db"]() as con:
        f = g["fiche"](con, "Grommash")
    assert [(h["niveau"], h["duree"]) for h in f["historique"]] == [(12, "1 j 11 h"), (6, "45 min"), (5, None)]
    assert [p["nom"] for p in f["courbe"]["persos"]] == ["Grommash"]
    assert f["courbe"]["persos"][0]["niveaux"] == [6, 12] and f["courbe"]["moyenne"] == [6, 10]


def test_fiche_rendue_et_liens_vers_les_fiches(discord_client):
    c, connecter = discord_client
    envoyer(c, LUA2.replace('["Mok"] = "Mok;Tauren;Paladin;5"', '["Mok Tilleul"] = "Mok Tilleul;Tauren;Paladin;5"'))
    page = c.get("/perso/Grommash").text
    assert "Niveau 60" in page and "1ᵉʳ" in page  # palier 60 avec son rang
    assert 'id="donnees-courbe"' in page and "Historique des niveaux" in page
    membres, prog = c.get("/membres").text, c.get("/progression").text
    classement = membres.split('id="compte"')[1]
    honneur = prog.split("Panthéon")[1].split("Dernières montées")[0]
    fil = prog.split("Dernières montées")[1]
    for bloc in (classement, honneur, fil):
        assert 'href="perso/Grommash"' in bloc
    assert 'href="perso/Mok%20Tilleul"' in classement
    connecter(nick="Gael")
    c.post("/moi", data={"action": "reclamer", "nom": "Zuljin"})
    assert 'href="perso/Zuljin"' in c.get("/moi").text


def test_fiche_rythme_seulement_apres_24_h_de_donnees(client):
    g = client.application.view_functions["index"].__globals__
    remplir(g, [("Gawel", 2, "2026-11-05T00:10:00"), ("Gawel", 7, "2026-11-05T01:40:00"),  # 5 niveaux en 1 h 30
                ("Mok", 1, "2026-11-05T00:00:00"), ("Mok", 13, "2026-11-06T00:00:00")],     # 12 niveaux en 24 h
            [("Gawel", "Orc", "Guerrier", 7, "x"), ("Mok", "Tauren", "Paladin", 13, "x")])
    with g["db"]() as con:
        assert g["fiche"](con, "Gawel")["rythme"] is None  # pas d'extrapolation à 80 niveaux par jour
        assert g["fiche"](con, "Mok")["rythme"] == 12.0
    assert "niveaux par jour" in client.get("/perso/Gawel").text  # carte affichée avec « — »


# ---------- Métiers (v1.16.0) ----------
def metier(id_, nom, competence, maximum, recettes=()):
    return {"profession": {"id": id_, "name": nom}, "tiers": [{"skill_points": competence, "max_skill_points": maximum,
            "tier": {"id": 1, "name": nom}, "known_recipes": [{"id": i, "name": n} for i, n in recettes]}]}


def recette_statique(etat, id_, nom, objet=None, nom_objet="", qualite="COMMON", icone=None, composants=()):
    """Fiches statiques d'une recette (fr_FR), de son icône et de l'objet fabriqué."""
    r = {"id": id_, "name": nom, "reagents": [{"reagent": {"id": i, "name": n}, "quantity": q} for i, n, q in composants]}
    if objet:
        r["crafted_item"] = {"id": objet, "name": nom_objet}
        etat["recettes"][("/data/wow/item/", objet)] = {"id": objet, "name": nom_objet, "quality": {"type": qualite}}
    etat["recettes"][("/data/wow/recipe/", id_)] = r
    if icone:
        etat["recettes"][("/data/wow/media/recipe/", id_)] = {"assets": [{"key": "icon", "file_data_id": icone,
            "value": f"https://render.worldofwarcraft.com/forever-eu/icons/56/{icone}.jpg"}]}


@pytest.fixture
def metiers(blizzard, monkeypatch):
    """Guilde Forever : Gawel Zugzug (couture 212/300, minage, cuisine) et Olich Ier (couture), lecture des
    métiers synchrone (pas de tâche de fond) et connexion Discord active."""
    c, etat = blizzard
    g = c.application.view_functions["index"].__globals__
    monkeypatch.setitem(g, "BNET_ROYAUME", "")
    monkeypatch.setitem(g, "DISCORD_SECRET", "secret")
    etat["roster"] = [membre_sans_royaume("Gawel", "Zugzug", 30), membre_sans_royaume("Olich", "Ier", 21, classe=8)]
    etat["metiers"] = {
        "gawel-zugzug": {"primaries": [metier(197, "Tailoring", 212, 300, [(10, "Silk Robe"), (11, "Spinning Wheel")]),
                                       metier(186, "Mining", 218, 300, [(20, "Smelt Gold")])],
                         "secondaries": [metier(185, "Cooking", 130, 150, [(30, "Spiced Wolf Meat")]),
                                         metier(356, "Fishing", 22, 75, [(40, "Fishing")])]},
        "olich-ier": {"primaries": [metier(197, "Tailoring", 40, 75, [(10, "Silk Robe")])]},
    }
    recette_statique(etat, 10, "Robe en soie", 1001, "Robe en soie", "RARE", 501,
                     [(4305, "Rouleau d'étoffe de soie", 5), (2321, "Fil fin", 2)])
    recette_statique(etat, 11, "Rouet", 1002, "Rouet", "COMMON", 502)
    recette_statique(etat, 20, "Fonte de l'or", 3577, "Barre d'or", "UNCOMMON", 503)
    recette_statique(etat, 30, "Loup épicé", 1003, "Viande de loup épicée", "COMMON", 504)
    return c, etat


def connecter_membre(c, id_="7"):
    with c.session_transaction() as s:
        s["discord"] = {"id": id_, "nom": "Membre"}


def test_metiers_reserves_aux_membres_connectes(metiers):
    c, etat = metiers
    c.get("/collecter?token=tok")
    r = c.get("/metiers")
    assert r.status_code == 302 and "discord.com/oauth2/authorize" in r.headers["Location"]
    assert 'href="metiers"' in c.get("/").text and 'aria-label="connexion requise"' in c.get("/").text  # cadenas
    fiche = c.get("/perso/Gawel%20Zugzug").text
    assert 'id="metiers"' not in fiche and "Robe en soie" not in fiche
    connecter_membre(c)
    assert 'aria-label="connexion requise"' not in c.get("/").text
    assert c.get("/metiers").status_code == 200


def test_metiers_lus_par_l_api_et_affiches(metiers):
    c, etat = metiers
    assert c.get("/collecter?token=tok").json["metiers"] is True
    assert "/profile/wow/character/gawel-zugzug/professions" in etat["appels"]
    connecter_membre(c)
    page = c.get("/metiers").text
    # Onglets : métiers de fabrication (couture) et secondaires (cuisine), pas de récolte (minage, pêche)
    assert "Couture" in page and "Cuisine" in page
    assert "Minage" not in page and "Barre d'or" not in page and "Pêche" not in page
    # Recette en français, couleur de qualité, lien et infobulle Wowhead, icône servie par le site
    assert "Robe en soie" in page and "https://www.wowhead.com/forever/fr/item=1001" in page
    assert "wow.zamimg.com/js/tooltips.js" in page and 'src="icone/501.jpg"' in page
    assert "#0070dd" in page.lower()
    assert "Rouleau d&#39;étoffe de soie" in page and "Fil fin" in page  # composants
    # Artisans : les deux couturiers sur la robe, le plus compétent d'abord
    robe = page[page.index("Robe en soie"):page.index("Rouet")]
    assert robe.index("Gawel Zugzug") < robe.index("Olich Ier") and "212" in robe
    # Icônes téléchargées une fois et servies par le site
    assert len([u for u in etat["icones"] if "/icons/56/50" in u]) == 3  # pas d'icône pour les fontes du minage
    r = c.get("/icone/501.jpg")
    assert r.status_code == 200 and r.data == b"\xff\xd8JPG"
    assert c.get("/icone/999.jpg").status_code == 404


def test_metiers_sur_la_fiche(metiers):
    c, etat = metiers
    c.get("/collecter?token=tok")
    connecter_membre(c)
    fiche = c.get("/perso/Gawel%20Zugzug").text
    bloc = fiche[fiche.index('id="metiers"'):]
    assert "Couture" in bloc and "212/300" in bloc and "Robe en soie" in bloc and "Rouet" in bloc
    assert "Minage" in bloc and "218/300" in bloc and "Barre d'or" not in bloc  # récolte : compétence seule
    assert "Cuisine" in bloc and "130/150" in bloc and "Pêche" in bloc and "22/75" in bloc
    assert "Viande de loup épicée" in bloc


def test_metiers_lus_une_fois_par_jour(metiers):
    c, etat = metiers
    c.get("/collecter?token=tok")
    lus = [a for a in etat["appels"] if a.startswith("/data/wow/recipe/")]
    assert c.get("/collecter?token=tok").json["metiers"] is False  # déjà lus depuis 5 h
    assert sum(a.endswith("/professions") for a in etat["appels"]) == 2
    medias = [a for a in etat["appels"] if a.startswith(("/data/wow/media/recipe/", "/data/wow/item/"))]
    # Lecture forcée par l'admin : fiches de recettes relues (v1.19.3), mais pas leurs icônes ni leurs objets
    etat["metiers"]["olich-ier"]["primaries"][0]["tiers"][0]["skill_points"] = 60
    admin(c)
    assert "Lecture des métiers lancée" in c.post("/admin", data={"action": "metiers"}).text
    assert sum(a.endswith("/professions") for a in etat["appels"]) == 4
    assert sorted(a for a in etat["appels"] if a.startswith("/data/wow/recipe/")) == sorted(lus * 2)
    assert [a for a in etat["appels"] if a.startswith(("/data/wow/media/recipe/", "/data/wow/item/"))] == medias
    assert len([u for u in etat["icones"] if "/icons/56/50" in u]) == 3  # pas d'icône pour les fontes du minage
    connecter_membre(c)
    assert "60/75" in c.get("/perso/Olich%20Ier").text


def test_metiers_composants_modifies_relus(metiers):
    """v1.19.3 : Blizzard change des composants sans changer de version statique (Flacon des Titans 30/10 →
    20/6) : la relecture quotidienne met la fiche à jour ; une fiche devenue illisible garde son cache."""
    c, etat = metiers
    c.get("/collecter?token=tok")
    recette_statique(etat, 10, "Robe en soie", 1001, "Robe en soie", "RARE", 501,
                     [(4305, "Rouleau d'étoffe de soie", 3), (2321, "Fil fin", 1)])
    del etat["recettes"][("/data/wow/recipe/", 11)]  # Rouet : fiche en panne
    admin(c)
    c.post("/admin", data={"action": "metiers"})
    connecter_membre(c)
    page = c.get("/metiers").text
    robe = page[page.index("Robe en soie"):page.index("Rouet")]
    assert "3 × Rouleau" in robe and "1 × Fil fin" in robe and "5 ×" not in robe
    assert "Rouet" in page and 'src="icone/501.jpg"' in page


def test_metiers_photo_du_jour(metiers):
    """Un membre absent du roster disparaît des métiers ; un profil non publié (404) garde ses données."""
    c, etat = metiers
    c.get("/collecter?token=tok")
    g = c.application.view_functions["index"].__globals__
    with g["db"]() as con:
        con.execute("DELETE FROM reglages")
    etat["roster"] = [membre_sans_royaume("Gawel", "Zugzug", 30)]
    del etat["metiers"]["gawel-zugzug"]
    c.get("/collecter?token=tok")
    connecter_membre(c)
    page = c.get("/metiers").text
    assert "Gawel Zugzug" in page and "Olich Ier" not in page


def test_metiers_sans_api(client):
    assert client.get("/collecter?token=tok").json["metiers"] is False


# ---------- Ordre d'arrivée à niveau égal (v1.17.0) ----------
def test_ordre_d_arrivee_a_niveau_egal(client, monkeypatch):
    """À niveau égal, le premier arrivé à ce niveau passe devant : accueil, place sur la fiche."""
    import datetime
    base = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(days=2)
    ts = lambda h: int((base + datetime.timedelta(hours=h)).timestamp())
    # Ordre alphabétique : Aragh, Bolga, Zuljin ; ordre d'arrivée au 60 : Zuljin, Aragh ; Bolga 59
    envoyer(client, lua_dates([("Aragh", 60), ("Bolga", 59), ("Zuljin", 60), ("Mok", 12), ("Kro", 12)],
                              {"Aragh": f"60@{ts(5)}", "Zuljin": f"60@{ts(2)}", "Bolga": f"59@{ts(1)}",
                               "Mok": f"12@{ts(3)}", "Kro": f"12@{ts(4)}"}))
    page = client.get("/membres").text
    ordre = [page.index(f'href="perso/{n}"') for n in ("Zuljin", "Aragh", "Bolga", "Mok", "Kro")]
    assert ordre == sorted(ordre)
    assert "1ᵉʳ" in client.get("/perso/Zuljin").text.split("Place au classement")[1][:80]
    assert "2ᵉ" in client.get("/perso/Aragh").text.split("Place au classement")[1][:80]


# ---------- Récap sans top 15 (v1.18.0) ----------
def test_recap_seulement_les_progressions_sur_12_h(client, monkeypatch):
    """Le top 15 est figé (tous au 60) : le récap ne liste plus que les membres qui ont progressé sur
    12 h (plus gros gain d'abord), et ne part pas si personne n'a progressé."""
    import datetime
    _, bruts = capturer(monkeypatch, client)
    vieux = int((datetime.datetime.now() - datetime.timedelta(days=2)).timestamp())
    envoyer(client, lua_dates([("Aragh", 60), ("Mok", 30), ("Kro", 40)],
                              {"Aragh": f"60@{vieux}", "Mok": f"30@{vieux}", "Kro": f"40@{vieux}"}))
    bruts.clear()  # annonces des paliers
    assert client.get("/recap?token=tok").json == {"ok": True, "envoye": False} and bruts == []
    envoyer(client, lua_dates([("Aragh", 60), ("Mok", 33), ("Kro", 41)], {}))
    bruts.clear()
    assert client.get("/recap?token=tok").json["envoye"] is True
    lignes = bruts[0].split("\n")
    assert "3 membres" in lignes[0] and "1 au niveau 60" in lignes[0]
    assert [l.split("**")[1] for l in lignes if l.startswith("`")] == ["Mok", "Kro"]  # Aragh, figé, absent
    assert "30 → 33" in bruts[0] and "Aragh" not in bruts[0]


# ---------- Raids (v1.19.0) ----------
ROLE_RAID = "777"
CODE = "AbCdEfGh12345678"
DEBUT = int(datetime.datetime(2026, 12, 10, 20, 0).timestamp() * 1000)


def combat(id_, eid, nom, kill, debut_min, duree_min, joueurs, taille=None):
    return {"id": id_, "encounterID": eid, "name": nom, "kill": kill, "size": taille or len(joueurs),
            "startTime": debut_min * 60000, "endTime": (debut_min + duree_min) * 60000, "friendlyPlayers": joueurs}


RAID40 = list(range(1, 13))  # 12 joueurs : au-dessus du seuil de 10
RAPPORT = {
    "title": "MC + Ony", "startTime": DEBUT, "endTime": DEBUT + 4 * 3600000,
    "masterData": {"actors": [{"id": 1, "name": "Gawel Zugzug", "subType": "Warrior"},
                              {"id": 2, "name": "Wagyu Steak", "subType": "Priest"}]
                   + [{"id": i, "name": f"Membre {i}", "subType": "Mage"} for i in range(3, 13)]},
    "fights": [
        combat(1, 663, "Lucifron", False, 10, 2, RAID40),
        combat(2, 663, "Lucifron", True, 15, 3, RAID40),
        combat(3, 664, "Magmadar", True, 30, 4, RAID40[1:]),          # Gawel absent
        combat(4, 150672, "Ragnaros", False, 90, 5, RAID40),           # id préfixé (Fresh) → 672
        combat(5, 1084, "Onyxia", True, 150, 6, RAID40[:11]),
        combat(6, 2775, "Death Speaker Jargba", True, 200, 2, [1, 2, 3, 4, 5]),  # donjon à 5 : ignoré
        combat(7, 3400, "Nouveau Boss", True, 220, 3, RAID40, taille=20),        # boss propre à Forever
    ]}


def test_code_rapport_et_id_objet(client):
    g = client.application.view_functions["index"].__globals__
    assert g["code_rapport"](f"https://forever.warcraftlogs.com/reports/{CODE}#fight=3") == CODE
    assert g["code_rapport"](CODE) == CODE
    assert g["code_rapport"]("https://forever.warcraftlogs.com/reports/court") is None
    assert g["id_objet"]("https://www.wowhead.com/forever/fr/item=19019/thunderfury") == 19019
    assert g["id_objet"](" 18814 ") == 18814
    assert g["id_objet"]("Thunderfury") is None


def test_analyser_rapport(client):
    g = client.application.view_functions["index"].__globals__
    raids = g["analyser_rapport"](RAPPORT, {})
    assert [r["instance"] for r in raids] == ["Cœur du Magma", "Repaire d'Onyxia", "Instance inconnue"]
    mc = raids[0]
    assert [(b["nom"], b["tue"], b["wipes"]) for b in mc["boss"]] == [
        ("Lucifron", True, 1), ("Magmadar", True, 0), ("Ragnaros", False, 1)]
    assert mc["boss"][0]["heure"] == "2026-12-10T20:15:00" and mc["boss"][0]["duree"] == 180 and mc["boss"][0]["combat"] == 2
    assert mc["date"] == "2026-12-10T20:10:00" and mc["fin"] == "2026-12-10T21:35:00"
    assert mc["participants"]["Gawel Zugzug"] == {"classe": "Guerrier", "boss": 2}
    assert mc["participants"]["Wagyu Steak"]["boss"] == 3
    assert len(raids[1]["participants"]) == 11
    assert raids[2]["boss"][0]["nom"] == "Nouveau Boss"
    # Boss appris : l'instance choisie par un officier est réutilisée
    assert g["analyser_rapport"](RAPPORT, {3400: ("Crypte oubliée", "Nouveau Boss")})[2]["instance"] == "Crypte oubliée"



def test_raids_de_forever_et_zone_du_rapport(client):
    """Barrow Deeps et Hyjal Summit (rapports réels du 12/12) ; boss inconnu → zone du rapport."""
    g = client.application.view_functions["index"].__globals__
    raid10 = list(range(1, 11))
    rapport = {"startTime": DEBUT, "zone": {"id": 3003, "name": "Barrow Deeps"},
               "masterData": {"actors": [{"id": i, "name": f"Membre {i}", "subType": "Rogue"} for i in raid10]},
               "fights": [combat(18, 3491, "Chillhowl", True, 10, 3, raid10),
                          combat(39, 3489, "Khalith the Dreadspinner", False, 20, 2, raid10),
                          combat(42, 3489, "Khalith the Dreadspinner", True, 25, 3, raid10),
                          combat(50, 3337, "Bandalar, Summit Guardian", True, 40, 4, raid10),
                          combat(60, 3999, "Boss futur", True, 60, 4, raid10)]}
    raids = g["analyser_rapport"](rapport, {})
    assert [r["instance"] for r in raids] == ["Barrow Deeps", "Hyjal Summit"]
    assert [(b["nom"], b["tue"], b["wipes"]) for b in raids[0]["boss"]] == [
        ("Chillhowl", True, 0), ("Khalith the Dreadspinner", True, 1), ("Boss futur", True, 0)]
    assert {"Barrow Deeps", "Hyjal Summit"} <= set(g["INSTANCES"])
    sans_zone = dict(rapport, zone=None, fights=rapport["fights"][-1:])
    assert g["analyser_rapport"](sans_zone, {})[0]["instance"] == "Instance inconnue"

@pytest.fixture
def raids_client(discord_client, monkeypatch):
    """Discord + Warcraft Logs simulés. Renvoie (client, connecter, état) ; état["rapports"] = {code: rapport}."""
    c, connecter = discord_client
    g = c.application.view_functions["index"].__globals__
    for cle, val in {"WCL_ID": "wid", "WCL_SECRET": "wsecret", "DISCORD_ROLE_RAID": ROLE_RAID}.items():
        monkeypatch.setitem(g, cle, val)
    etat = {"rapports": {CODE: RAPPORT}, "requetes": 0, "objets": {19019: ("Lame-tonnerre", "LEGENDARY", 135349)},
            "wowhead": {}}
    post_discord, get_discord = g["requests"].post, g["requests"].get

    def get(url, **kw):  # infobulles Wowhead (repli quand la fiche Blizzard manque)
        if url.startswith("https://nether.wowhead.com/forever/fr/tooltip/item/"):
            id_ = int(url.rsplit("/", 1)[1])
            if id_ in etat["wowhead"]:
                nom, q = etat["wowhead"][id_]
                return Reponse({"name": nom, "quality": q})
            return Reponse({"error": "ID is out of range"}, 404)
        return get_discord(url, **kw)
    monkeypatch.setattr(g["requests"], "get", get)

    def post(url, **kw):
        if url == "https://www.warcraftlogs.com/oauth/token":
            assert kw["auth"] == ("wid", "wsecret")
            return Reponse({"access_token": "wt", "expires_in": 3600})
        if url == "https://classic.warcraftlogs.com/api/v2/client":
            assert kw["headers"]["Authorization"] == "Bearer wt"
            etat["requetes"] += 1
            rapport = etat["rapports"].get(kw["json"]["variables"]["code"])
            return Reponse({"data": {"reportData": {"report": rapport}}})
        return post_discord(url, **kw)
    monkeypatch.setattr(g["requests"], "post", post)

    def bnet_static(chemin, versions):
        id_ = int(chemin.rsplit("/", 1)[1])
        if id_ not in etat["objets"]:
            return None
        nom, qualite, icone = etat["objets"][id_]
        return media(icone) if "/media/" in chemin else {"name": nom, "quality": {"type": qualite}}
    monkeypatch.setitem(g, "bnet_static", bnet_static)
    monkeypatch.setitem(g, "BNET_ID", "id")
    monkeypatch.setitem(g, "BNET_SECRET", "s")
    monkeypatch.setitem(g, "telecharger_icones", lambda icones: None)
    return c, connecter, etat


def test_raids_droits_d_edition(raids_client):
    c, connecter, _ = raids_client
    assert c.post("/raids", data={"action": "creer", "date": "2026-12-10", "instance": "Zul'Gurub"}).status_code == 403
    connecter()  # membre sans le rôle raid
    assert c.post("/raids", data={"action": "creer", "date": "2026-12-10", "instance": "Zul'Gurub"}).status_code == 403
    assert "Importer un rapport" not in c.get("/raids").text
    connecter("43", roles=(ROLE, ROLE_RAID))
    r = c.post("/raids", data={"action": "creer", "date": "2026-12-10", "instance": "Zul'Gurub", "note": "Soirée ZG"})
    assert r.status_code == 302 and r.location.endswith("raids/1")
    page = c.get("/raids/1").text
    assert "Zul&#39;Gurub" in page and "Soirée ZG" in page and "Modifier le raid" in page
    c.get("/deconnexion")
    assert "Modifier le raid" not in c.get("/raids/1").text
    assert c.post("/raids/1", data={"action": "supprimer_raid"}).status_code == 403
    assert c.get("/raids/2").status_code == 404


def test_import_warcraft_logs(raids_client, monkeypatch):
    c, connecter, etat = raids_client
    lignes, bruts = capturer(monkeypatch, c)
    connecter(ADMIN_ID)
    r = c.post("/raids", data={"action": "importer", "lien": f"https://forever.warcraftlogs.com/reports/{CODE}"})
    assert r.status_code == 200 and "3 raids importés" in r.text
    assert len(bruts) == 3 and bruts[0].startswith("⚔️ **Cœur du Magma** du 10/12/2026 : 2/3 boss tués, 12 participants")
    assert "http://localhost/raids/1" in bruts[0]
    # Réimport : rien de nouveau, aucune annonce
    r = c.post("/raids", data={"action": "importer", "lien": CODE})
    assert r.status_code == 400 and "déjà été importé" in r.text and len(bruts) == 3
    assert c.post("/raids", data={"action": "importer", "lien": "pas un lien"}).status_code == 400
    # Liste et détail publics
    c.get("/deconnexion")
    liste = c.get("/raids").text
    assert "Cœur du Magma" in liste and "2/3" in liste and f"https://forever.warcraftlogs.com/reports/{CODE}" in liste
    page = c.get("/raids/1").text
    assert "Lucifron" in page and "Ragnaros" in page and "Pas tué" in page
    assert f"reports/{CODE}#fight=2" in page and "3 min 00 s" in page
    assert "Gawel Zugzug" in page and "2/3" in page
    assert "réservé aux membres connectés" in page
    export = c.get("/export.json?token=tok").json
    assert len(export["raids"]) == 3 and len(export["raid_participants"]) == 12 + 11 + 12


def test_participants_et_lien_vers_la_fiche(raids_client):
    c, connecter, _ = raids_client
    envoyer(c, 'GuildExportDB = {\n["Gawel Zugzug"] = "Gawel Zugzug;Orc;Guerrier;60",\n}')
    with c.application.view_functions["index"].__globals__["db"]() as con:
        con.execute("INSERT INTO proprietaires VALUES('Gawel Zugzug', 'Gael', 'admin', 'x')")
    connecter(ADMIN_ID)
    c.post("/raids", data={"action": "importer", "lien": CODE})
    page = c.get("/raids/1").text
    assert 'href="perso/Gawel%20Zugzug"' in page and "@Gael" in page
    assert 'href="perso/Wagyu%20Steak"' not in page  # pas dans la base : simple nom
    c.post("/raids/1", data={"action": "retirer_participant", "nom": "Membre 3"})
    r = c.post("/raids/1", data={"action": "ajouter_participants", "noms": "Banc Un, Banc Deux"})
    assert "2 participants ajoutés" in r.text
    noms = {p["nom"]: p for p in c.get("/export.json?token=tok").json["raid_participants"] if p["raid"] == 1}
    assert "Membre 3" not in noms and noms["Banc Un"]["source"] == "manuel" and noms["Banc Un"]["boss"] is None
    fiche = c.get("/perso/Gawel%20Zugzug").text
    assert 'id="raids"' in fiche and "Cœur du Magma" in fiche


def test_loots_saisis_et_reserves_aux_membres(raids_client):
    c, connecter, _ = raids_client
    envoyer(c, 'GuildExportDB = {\n["Gawel Zugzug"] = "Gawel Zugzug;Orc;Guerrier;60",\n}')
    connecter(ADMIN_ID)
    c.post("/raids", data={"action": "importer", "lien": CODE})
    r = c.post("/raids/1", data={"action": "ajouter_loots",
                                 "objet": ["https://www.wowhead.com/forever/fr/item=19019/x", "18814", "", "", ""],
                                 "boss": ["Ragnaros", "Trash", "Lucifron", "Lucifron", "Lucifron"],
                                 "receveur": ["Gawel Zugzug", "Wagyu Steak", "", "", ""],
                                 "reponse": ["bis", "offspec", "bis", "bis", "bis"],
                                 "note": ["Enfin !", "", "", "", ""]})
    assert r.status_code == 200 and "2 loots enregistrés" in r.text
    page = c.get("/raids/1").text
    assert "[Lame-tonnerre]" in page and "#ff8000" in page and "wowhead.com/forever/fr/item=19019" in page
    assert "[Objet n° 18814]" in page  # objet inconnu de l'API et de Wowhead : numéro affiché
    assert "Enfin !" in page and "BiS" in page
    # Ligne incomplète : rien n'est enregistré
    r = c.post("/raids/1", data={"action": "ajouter_loots", "objet": ["19019"], "boss": ["Lucifron"], "receveur": [""],
                                 "reponse": ["bis"], "note": [""]})
    assert r.status_code == 400 and len(c.get("/export.json?token=tok").json["loots"]) == 2
    fiche = c.get("/perso/Gawel%20Zugzug").text
    assert "Loots reçus" in fiche and "Lame-tonnerre" in fiche
    c.get("/deconnexion")
    assert "Lame-tonnerre" not in c.get("/raids/1").text
    assert "Lame-tonnerre" not in c.get("/perso/Gawel%20Zugzug").text
    connecter(ADMIN_ID)
    loot = c.get("/export.json?token=tok").json["loots"][0]["id"]
    c.post("/raids/1", data={"action": "supprimer_loot", "loot": str(loot)})
    assert len(c.get("/export.json?token=tok").json["loots"]) == 1


def test_instance_apprise_pour_un_boss_inconnu(raids_client):
    c, connecter, etat = raids_client
    connecter(ADMIN_ID)
    c.post("/raids", data={"action": "importer", "lien": CODE})
    page = c.get("/raids/3").text
    assert "Instance inconnue" in page and "Boss inconnus du site (Nouveau Boss)" in page
    c.post("/raids/3", data={"action": "modifier", "date": "2026-12-10T23:40", "instance": "Crypte oubliée", "note": ""})
    autre = "ZyXwVuTs98765432"
    etat["rapports"][autre] = {**RAPPORT, "fights": [combat(1, 3400, "Nouveau Boss", True, 10, 3, RAID40)]}
    c.post("/raids", data={"action": "importer", "lien": autre})
    raids = c.get("/export.json?token=tok").json["raids"]
    assert [r["instance"] for r in raids if r["rapport"] == autre] == ["Crypte oubliée"]


def test_raids_gardes_par_la_remise_a_zero_et_supprimables(raids_client):
    c, connecter, _ = raids_client
    connecter(ADMIN_ID)
    c.post("/raids", data={"action": "importer", "lien": CODE})
    c.post("/admin", data={"action": "reinitialiser"})
    assert len(c.get("/export.json?token=tok").json["raids"]) == 3
    r = c.post("/raids/1", data={"action": "supprimer_raid"})
    assert r.status_code == 302
    export = c.get("/export.json?token=tok").json
    assert [x["id"] for x in export["raids"]] == [2, 3] and all(p["raid"] != 1 for p in export["raid_participants"])


def test_import_sans_options_wcl(discord_client):
    c, connecter = discord_client
    connecter(ADMIN_ID)
    assert "Import désactivé" in c.get("/raids").text
    assert c.post("/raids", data={"action": "importer", "lien": CODE}).status_code == 400


def test_lien_raids_dans_l_en_tete(client):
    assert 'href="raids"' in client.get("/").text
    assert client.get("/raids").status_code == 200 and "Aucun raid enregistré" in client.get("/raids").text


def test_nom_d_objet_lu_sur_wowhead_si_la_fiche_blizzard_manque(raids_client):
    """Vu le 12/12 : objet 278992 (Forever) sans fiche Blizzard (404) mais avec icône ; Wowhead donne le nom,
    entre crochets tant qu'il n'est pas traduit, et la qualité (4 = épique)."""
    c, connecter, etat = raids_client
    connecter(ADMIN_ID)
    c.post("/raids", data={"action": "importer", "lien": CODE})
    etat["wowhead"][278992] = ("[Barrow Bastion]", 4)
    c.post("/raids/1", data={"action": "ajouter_loots", "objet": ["278992", "18814"], "boss": ["Trash", "Trash"],
                             "receveur": ["Gawel Zugzug", "Wagyu Steak"], "reponse": ["autre", "autre"], "note": ["", ""]})
    page = c.get("/raids/1").text
    assert "[Barrow Bastion]" in page and "[[" not in page and "color:#a335ee" in page
    assert "[Objet n° 18814]" in page
    # Objet resté sans nom : relu à l'affichage du raid dès que Wowhead le connaît
    etat["wowhead"][18814] = ("Bottes de puissance arcanique", 4)
    assert "[Bottes de puissance arcanique]" in c.get("/raids/1").text


def test_progression_des_raids_de_forever_sur_l_accueil(raids_client, monkeypatch):
    """Bloc en tête de l'accueil : Hyjal Summit puis Barrow Deeps, un boss par carte (kills, 1ᵉʳ et dernier kill)."""
    c, connecter, etat = raids_client
    g = c.application.view_functions["index"].__globals__
    raid10 = list(range(3, 13))
    rapport = lambda debut, fights: {"startTime": debut, "zone": {"id": 3003, "name": "Barrow Deeps"},
                                     "masterData": RAPPORT["masterData"], "fights": fights}
    j2 = DEBUT + 2 * 86400000
    etat["rapports"] = {
        "A" * 16: rapport(DEBUT, [combat(1, 3491, "Chillhowl", False, 5, 3, raid10),
                                  combat(2, 3491, "Chillhowl", True, 10, 3, raid10)]),
        "B" * 16: rapport(j2, [combat(1, 253491, "Chillhowl", True, 10, 3, raid10),  # id WCL préfixé
                               combat(2, 3484, "Amethrax", False, 20, 3, raid10)])}
    connecter(ADMIN_ID)
    for code in etat["rapports"]:
        assert c.post("/raids", data={"action": "importer", "lien": code}).status_code == 200
    # Boss saisi à la main dans un raid Hyjal (sans encounterID) : reconnu par son nom
    c.post("/raids", data={"action": "creer", "date": "2026-12-12", "instance": "Hyjal Summit"})
    rid = max(r["id"] for r in c.get("/export.json?token=tok").json["raids"])
    c.post(f"/raids/{rid}", data={"action": "ajouter_boss", "nom": "the wild king", "tue": "1"})
    with g["db"]() as con:
        prog = g["progression_raids"](con)
    assert [i["instance"] for i in prog] == ["Hyjal Summit", "Barrow Deeps"]
    hyjal, barrow = prog
    assert (hyjal["tues"], hyjal["total"], barrow["tues"], barrow["total"]) == (1, 13, 1, 8)
    chill = barrow["boss"][0]
    assert (chill["nom"], chill["kills"], chill["wipes"]) == ("Chillhowl", 2, 1)
    assert chill["premier"][:10] == "2026-12-10" and chill["dernier"][:10] == "2026-12-12"
    assert (barrow["boss"][1]["kills"], barrow["boss"][1]["wipes"]) == (0, 1)
    page = c.get("/").text
    assert page.index('id="progression-raids"') < page.index('class="stats"')
    assert page.index("Hyjal Summit") < page.index("Barrow Deeps")
    assert '<li class="boss tue" title="Chillhowl — 1 wipe">' in page and "1ᵉʳ : 10/12/2026" in page
    assert "Dernier : 12/12/2026" in page and 'icone/boss/3491.jpg' in page and "Pas encore tué · 1 wipe" in page


def test_icone_de_boss_telechargee_une_fois(client, monkeypatch, tmp_path):
    g = client.application.view_functions["index"].__globals__
    appels = []

    def get(url, **kw):
        appels.append(url)
        return Reponse(None, 200 if "3491" in url else 403)
    monkeypatch.setattr(g["requests"], "get", get)
    Reponse.content = b"\xff\xd8jpeg"
    Reponse.headers = {"content-type": "image/jpeg"}
    try:
        assert client.get("/icone/boss/3491.jpg").data == b"\xff\xd8jpeg"
        assert client.get("/icone/boss/3491.jpg").status_code == 200
        assert client.get("/icone/boss/3337.jpg").status_code == 404
        assert client.get("/icone/boss/3337.jpg").status_code == 404  # échec mémorisé : pas de nouvel appel
        assert client.get("/icone/boss/12345.jpg").status_code == 404  # boss inconnu : jamais demandé
    finally:
        del Reponse.content, Reponse.headers
    assert appels == ["https://assets.rpglogs.com/img/warcraft/bosses/3491-icon.jpg",
                      "https://assets.rpglogs.com/img/warcraft/bosses/3337-icon.jpg"]


def test_raids_editables_par_les_rangs_1_a_3(raids_client, monkeypatch):
    """v1.21.0 : un compte relié dont un perso a un rang de RANGS_RAID (1, 2, 3 par défaut) édite les raids."""
    c, connecter, _ = raids_client
    creer = {"action": "creer", "date": "2026-12-10", "instance": "Zul'Gurub"}
    rangs = lambda r: (LUA2 + '\nGuildExportMesPersos = {\n["Grommash"] = "1793450000",\n}'
                       f'\nGuildExportRangs = {{\n["Grommash"] = "{r}",\n}}')
    connecter(nick="Gael")  # liaison automatique au pseudo Gael de cles.txt
    envoyer(c, rangs(4))
    assert c.post("/raids", data=creer).status_code == 403
    envoyer(c, rangs(2))  # promu : effet immédiat, sans reconnexion
    assert "Importer un rapport" in c.get("/raids").text
    assert c.post("/raids", data=creer).status_code == 302
    envoyer(c, rangs(0))  # hors liste (maître de guilde : admin ou rôle raid)
    assert c.post("/raids", data=creer).status_code == 403
    monkeypatch.setitem(c.application.view_functions["index"].__globals__, "RANGS_RAID", {0})
    assert c.post("/raids", data=creer).status_code == 302


# ---------- Navigation et pages publiques (v1.22.0) ----------
def test_navigation_commune_et_pages_publiques(discord_client):
    c, connecter = discord_client
    envoyer(c, LUA2)
    for url, onglet in (("/", "Accueil"), ("/membres", "Membres"), ("/progression", "Progression"),
                        ("/stats", "Statistiques"), ("/raids", "Raids"), ("/perso/Grommash", "Membres")):
        page = c.get(url)
        assert page.status_code == 200 and f'aria-current="page">{onglet}</a>' in page.text, url
        assert page.text.count('aria-current="page">') == (1 if url != "/perso/Grommash" else 2)  # + fil d'Ariane
    accueil, membres = c.get("/").text, c.get("/membres").text
    assert '<header class="accueil">' in accueil and "Explorer" in accueil and 'class="titre-page' not in accueil
    assert '<header class="compact">' in membres and '<h1 class="titre-page">Membres</h1>' in membres
    assert "Classement" in membres and "Panthéon" in c.get("/progression").text
    fiche = c.get("/perso/Grommash").text
    assert '<a href="membres">Membres</a>' in fiche and '<span aria-current="page">Grommash</span>' in fiche
    assert '<h1 class="titre-page cache">Grommash</h1>' in fiche
    # Déconnecté : bouton de connexion, Métiers avec cadenas ; « Envoyer mes données » toujours dans le pied
    assert 'class="cta sec connexion"' in accueil and 'class="menu-compte"' not in accueil and 'aria-label="connexion requise"' in accueil
    assert '<a href="contribuer">Envoyer mes données</a> · v' in accueil
    connecter(nick="Gael")
    accueil = c.get("/").text
    assert 'class="menu-compte"' in accueil and '<a href="moi">Mon compte</a>' in accueil and 'href="admin"' not in accueil
    assert 'aria-label="connexion requise"' not in accueil and 'details class="compte actif"' in c.get("/moi").text
    connecter(ADMIN_ID, nick="Admin")
    assert '<a class="admin" href="admin">Administration</a>' in c.get("/").text
    admin_ = c.get("/admin").text
    assert 'id="onglets-admin"' in admin_ and admin_.count('data-onglet="maintenance"') == 2


def test_navigation_sans_connexion_discord(client):
    accueil = client.get("/").text
    assert 'href="metiers"' not in accueil and "Connexion Discord" not in accueil
    assert '<a class="cta sec connexion" href="contribuer">Envoyer mes données</a>' in accueil
    assert "Pas encore de statistiques" in client.get("/stats").text


def test_fil_d_activite_de_l_accueil(discord_client):
    c, connecter = discord_client
    g = c.application.view_functions["index"].__globals__
    envoyer(c, LUA2)
    with g["db"]() as con:
        con.execute("INSERT INTO raids(id, date, instance) VALUES(1, '2099-12-10T21:00:00', 'Barrow Deeps')")
        con.execute("INSERT INTO raid_boss(raid, nom, encounter, tue, wipes, heure) VALUES(1, 'Chillhowl', 3491, 1, 2, '2099-12-10T21:30:00')")
        con.execute("INSERT INTO raids(id, date, instance) VALUES(2, '2099-12-11T21:00:00', 'Barrow Deeps')")
        # 2ᵉ victoire (id WCL préfixé) : pas une première victoire
        con.execute("INSERT INTO raid_boss(raid, nom, encounter, tue, wipes, heure) VALUES(2, 'Chillhowl', 253491, 1, 0, '2099-12-11T21:30:00')")
        con.execute("INSERT INTO raid_participants VALUES(2, 'Grommash', 'Guerrier', 1, 'manuel')")
        con.execute("INSERT INTO objets VALUES(19019, 'Lame-tonnerre', 'LEGENDARY', NULL, NULL)")
        con.execute("INSERT INTO loots(raid, objet, boss, receveur, reponse) VALUES(2, 19019, 'Chillhowl', 'Grommash', 'bis')")
    page = c.get("/").text
    fil = page.split('class="fil activite"')[1].split("</ul>")[0]
    assert fil.count("vaincu pour la première fois") == 1 and '· <a href="raids/1">Barrow Deeps</a>' in fil
    assert 'Raid <a href="raids/2">Barrow Deeps</a> : 1/1 boss, 1 participant' in fil
    assert fil.index('href="raids/2"') < fil.index('href="raids/1"') < fil.index('href="perso/Grommash"')  # récent d'abord
    assert "Lame-tonnerre" not in fil  # loots : membres connectés seulement
    assert "<b class=\"num\">1<small>/21</small></b><em>dernier : Chillhowl, 10/12</em>" in page
    connecter(nick="Gael")
    fil = c.get("/").text.split('class="fil activite"')[1].split("</ul>")[0]
    assert "[Lame-tonnerre]</a> — BiS" in fil and fil.index("Lame-tonnerre") < fil.index('href="raids/1"')


def test_fil_d_activite_garde_les_raids_visibles(client):
    g = client.application.view_functions["index"].__globals__
    remplir(g, [("Mok", n, f"2026-12-13T{n:02d}:00:00") for n in range(1, 21)], [("Mok", "Tauren", "Paladin", 20, "x")])
    with g["db"]() as con:
        con.execute("INSERT INTO raids(id, date, instance) VALUES(1, '2026-12-01', 'Barrow Deeps')")
        fil = g["activite"](con, False)
    assert len(fil) == 12 and fil[-1]["type"] == "raid" and sum(a["type"] == "niveau" for a in fil) == 11


RCLC = [  # extrait de l'export de RCLootCouncil du 13/12 (Hyjal Summit)
    {"player": "Jazeel Sorrowbane", "date": "2026/12/13", "time": "23:26:00", "id": "1797200851-6", "itemID": 278271,
     "response": "Mainspec/Need", "instance": "Hyjal Summit-20 Player", "boss": "Time-Lost Battalion",
     "note": "Je pense que c'est BIS Phase", "isAwardReason": "false"},
    {"player": "Jazeel Sorrowbane", "date": "2026/12/13", "time": "23:47:00", "id": "1797202233-10", "itemID": 278537,
     "response": "Minor Upgrade", "instance": "Hyjal Summit-20 Player", "boss": "Sylvestris and Stormwraith", "note": ""},
    {"player": "Anar Forever", "date": "2026/12/13", "time": "21:20:00", "id": "1797193340-0", "itemID": 15220,
     "response": "Banking", "instance": "Hyjal Summit-20 Player", "boss": "Unknown", "note": "", "isAwardReason": "true"},
    {"player": "Anar Forever", "date": "2026/12/13", "time": "21:30:00", "id": "1797193900-1", "itemID": 278206,
     "response": "Banking", "instance": "Hyjal Summit-20 Player", "boss": "Unknown", "note": "", "isAwardReason": "true"},
    {"player": "Ynelah Rose", "date": "2026/12/13", "time": "23:25:00", "id": "1797200749-2", "itemID": 278999,
     "response": "Minor Upgrade", "instance": "Hyjal Summit-20 Player", "boss": "Time-Lost Battalion"},  # qualité inconnue
    {"player": "Souledge Forever", "date": "2026/12/13", "time": "23:46:00", "id": "1797202145-9", "itemID": 278273,
     "response": "Offspec/Greed", "instance": "Hyjal Summit-20 Player", "boss": "Sylvestris and Stormwraith", "note": "off spé"},
    {"player": "Wagyu Steak", "date": "2026/12/06", "time": "22:00:00", "id": "1796600000-1", "itemID": 278239,
     "response": "Mainspec/Need", "instance": "Hyjal Summit-20 Player", "boss": "Time-Lost Battalion"},  # autre soir
    {"player": "Wagyu Steak", "date": "2026/12/13", "time": "22:00:00", "id": "1797190000-1", "itemID": 278240,
     "response": "Mainspec/Need", "instance": "Barrow Deeps-10 Player", "boss": "Chillhowl"},  # autre instance
]


def test_import_rclootcouncil(raids_client):
    c, connecter, etat = raids_client
    for id_ in (278271, 278537, 278273, 278239, 278240, 278206):
        etat["objets"][id_] = (f"Objet {id_}", "EPIC", 135349)
    etat["objets"][15220] = ("Sabre de Battlefell du sanglier", "UNCOMMON", 135349)  # vert : ignoré
    connecter(ADMIN_ID)
    c.post("/raids", data={"action": "creer", "date": "2026-12-13T21:00", "instance": "Hyjal Summit"})
    c.post("/raids/1", data={"action": "ajouter_boss", "nom": "Time-Lost Battalion", "tue": "1"})
    assert "Importer depuis RCLootCouncil" in c.get("/raids/1").text
    r = c.post("/raids/1", data={"action": "importer_rclc", "rclc": "pas du json"})
    assert r.status_code == 400 and "illisible" in r.text
    r = c.post("/raids/1", data={"action": "importer_rclc", "rclc": json.dumps(RCLC)})
    assert r.status_code == 200 and ("4 loots importés depuis RCLootCouncil (1 pas épique, 1 de qualité inconnue, "
                                     "2 d&#39;un autre raid ou d&#39;un autre jour ignorés)") in r.text
    loots = {l["objet"]: l for l in c.get("/export.json?token=tok").json["loots"]}
    assert set(loots) == {278271, 278537, 278273, 278206}
    assert (loots[278271]["boss"], loots[278271]["reponse"], loots[278271]["note"]) == (
        "Ancient of Decay", "mainspec", "Je pense que c'est BIS Phase")  # table de loot, pas le boss de RCLC
    assert (loots[278537]["boss"], loots[278537]["reponse"]) == ("Sylvestris Dusksong", "mineur")
    assert (loots[278206]["boss"], loots[278206]["reponse"], loots[278206]["receveur"]) == ("Bandalar, Summit Guardian", "banque", "Anar Forever")
    assert loots[278273]["reponse"] == "offspec" and loots[278271]["rclc"] == "1797200851-6"
    # Recoller le même export n'ajoute rien
    r = c.post("/raids/1", data={"action": "importer_rclc", "rclc": json.dumps(RCLC)})
    assert r.status_code == 400 and "4 déjà présents" in r.text and "1 pas épique" in r.text
    assert len(c.get("/export.json?token=tok").json["loots"]) == 4
    page = c.get("/raids/1").text
    assert "Petite amélioration" in page and "Banque" in page and "Sabre de Battlefell" not in page


def test_boss_d_un_loot_corrige_et_appris(raids_client):
    c, connecter, etat = raids_client
    for id_ in (278271, 278537, 278273, 278206):
        etat["objets"][id_] = (f"Objet {id_}", "EPIC", 135349)
    connecter(ADMIN_ID)
    c.post("/raids", data={"action": "creer", "date": "2026-12-13T21:00", "instance": "Hyjal Summit"})
    for b in ("Time-Lost Battalion", "Sylvestris Dusksong"):
        c.post("/raids/1", data={"action": "ajouter_boss", "nom": b, "tue": "1"})
    c.post("/raids/1", data={"action": "importer_rclc", "rclc": json.dumps(RCLC)})
    loots = {l["objet"]: l for l in c.get("/export.json?token=tok").json["loots"]}
    assert 'name="action" value="boss_loot"' in c.get("/raids/1").text
    # 278271 attribué après Sylvestris mais lâché par Time-Lost Battalion… et l'inverse pour 278537
    r = c.post("/raids/1", data={"action": "boss_loot", "loot": str(loots[278537]["id"]), "boss": "Time-Lost Battalion"})
    assert r.status_code == 200 and "Boss du loot : Time-Lost Battalion" in r.text
    c.post("/raids/1", data={"action": "boss_loot", "loot": str(loots[278206]["id"]), "boss": "Trash"})
    export = c.get("/export.json?token=tok").json
    assert {l["objet"]: l["boss"] for l in export["loots"]}[278537] == "Time-Lost Battalion"
    # La correction l'emporte sur la table de loot, même vers « Trash »
    assert [(l["objet"], l["instance"], l["boss"]) for l in export["loot_boss"]] == [
        (278206, "Hyjal Summit", "Trash"), (278537, "Hyjal Summit", "Time-Lost Battalion")]
    # Raid suivant : l'objet appris est rangé sous le bon boss malgré RCLC
    c.post("/raids", data={"action": "creer", "date": "2026-12-20T21:00", "instance": "Hyjal Summit"})
    suivant = [dict(e, date="2026/12/20", id=e["id"] + "b") for e in RCLC]
    c.post("/raids/2", data={"action": "importer_rclc", "rclc": json.dumps(suivant)})
    boss = {l["objet"]: l["boss"] for l in c.get("/export.json?token=tok").json["loots"] if l["raid"] == 2}
    assert boss[278537] == "Time-Lost Battalion" and boss[278273] == "Sylvestris Dusksong" and boss[278206] == "Trash"
    # Loot inconnu
    assert c.post("/raids/1", data={"action": "boss_loot", "loot": "999", "boss": "X"}).status_code == 400


def test_page_loots_et_statistiques(raids_client):
    c, connecter, _ = raids_client
    g = c.application.view_functions["index"].__globals__
    assert c.get("/loots").status_code == 302  # réservé aux membres connectés
    with g["db"]() as con:
        for rid, date, instance in ((1, "2026-12-06T21:00:00", "Hyjal Summit"), (2, "2026-12-13T21:00:00", "Hyjal Summit"),
                                    (3, "2026-12-20", "Barrow Deeps")):
            con.execute("INSERT INTO raids(id, date, instance) VALUES(?,?,?)", (rid, date, instance))
        for nom, raids in (("Anar", (1, 2, 3)), ("Mok", (1, 2, 3)), ("Zul", (1, 2)), ("Rare", (1, 3)), ("Mule", (1, 2))):
            con.executemany("INSERT INTO raid_participants VALUES(?,?,?,?,?)", [(i, nom, "Mage", 1, "wcl") for i in raids])
        con.execute("INSERT INTO inactifs VALUES('Mule', 'mule', 'x')")
        for raid, objet, nom, reponse in ((1, 1, "Anar", "bis"), (3, 2, "anar", "upgrade"), (1, 3, "Mok", "offspec"),
                                          (2, 4, "Mok", "desenchant"), (3, 5, "Mok", "banque"), (2, 6, "Zul", "desenchant"),
                                          (3, 7, "Rare", "bis")):
            con.execute("INSERT INTO loots(raid, objet, boss, receveur, reponse) VALUES(?,?,'Trash',?,?)", (raid, objet, nom, reponse))
        stats = g["stats_loots"](con)
        assert [l["objet"]["id"] for l in g["loots_guilde"](con)] == [7, 5, 2, 3, 1]  # désenchantés absents
    # « Rare » (un seul raid à 20) et la mule exclus ; banque et désenchantement non comptés
    assert [(l["nom"], l["loots"], l["raids"], l["dernier"], l["depuis"]) for l in stats] == [  # Barrow Deeps (raid 3, à 10) ignoré
        ("Anar", 1, 2, "2026-12-06T21:00:00", 1), ("Mok", 1, 2, "2026-12-06T21:00:00", 1), ("Zul", 0, 2, None, 2)]
    connecter()
    page = c.get("/loots").text
    assert 'aria-current="page">Loots</a>' in page and "A le plus looté" in page and "Jamais" in page and "1 raid depuis" in page and "raids à 10" not in page and "à 10 comme" not in page
    assert "[Objet n° 5]" in page and "[Objet n° 4]" not in page and "Désenchant<" not in page


def test_tables_de_loot_et_reattribution(raids_client):
    c, connecter, etat = raids_client
    g = c.application.view_functions["index"].__globals__
    # Chaque boss des tables est un boss du site (Umbrinoth, caché, n'a pas encore d'id Warcraft Logs)
    connus = {(i, n) for i, n in g["BOSS"].values()}
    assert {t for t in g["TABLES_LOOT"].values() if t[1] != "Trash"} - connus == {("Barrow Deeps", "Umbrinoth")}
    assert connus & set(g["TABLES_LOOT"].values()) == {(i, n) for i, n in connus if i in ("Hyjal Summit", "Barrow Deeps")}
    assert "tables_loot.json" in (APP.parent / "Dockerfile").read_text()
    connecter(ADMIN_ID)
    c.post("/raids", data={"action": "creer", "date": "2026-12-13T21:00", "instance": "Hyjal Summit"})
    with g["db"]() as con:  # anciens imports au mauvais boss, objet hors table, saisie à la main
        con.executemany("INSERT INTO loots(raid, objet, boss, receveur, reponse, rclc) VALUES(1,?,'The Wild King','Mok','bis',?)",
                        [(278271, "a"), (279026, "b"), (19019, "c"), (278202, None)])
    assert "1 loot de RCLootCouncil" in c.get("/raids/1").text
    r = c.post("/raids/1", data={"action": "reattribuer_boss"})
    assert "1 loot rangé sous le bon boss" in r.text and "Corriger les boss" not in r.text
    boss = {l["objet"]: l["boss"] for l in c.get("/export.json?token=tok").json["loots"]}
    assert boss == {278271: "Ancient of Decay", 279026: "The Wild King", 19019: "The Wild King", 278202: "The Wild King"}
