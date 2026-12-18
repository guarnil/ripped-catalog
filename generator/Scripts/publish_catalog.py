#!/usr/bin/env python3
"""Prépare le catalogue que l'app télécharge sans mise à jour App Store.

À lancer après les scripts de génération (generate_catalog.py,
generate_riftbound.py, generate_onepiece.py, generate_products.py) :

    python3 Scripts/publish_catalog.py            # prépare CatalogSite/
    python3 Scripts/publish_catalog.py --push     # et le publie

Le dossier `CatalogSite/` est un clone du dépôt GitHub `ripped-catalog`, servi
par GitHub Pages à https://guarnil.github.io/ripped-catalog/ — l'adresse lue
par `RemoteCatalog.baseURL` dans l'app.

On y écrit :
- `extensions.json` : les séries et extensions des trois jeux, relues dans les
  fichiers Swift générés — ce sont eux qui font foi, l'app compilée et la copie
  publiée ne peuvent donc pas diverger ;
- les index de rareté, les empreintes de cartes, les fiches et les produits,
  copiés tels quels
  depuis `Ripped/Resources/` — les index Pokémon et Riftbound reçoivent en
  plus les cartes des extensions que TCGdex ou Riftcodex ne connaissent pas
  encore, lues chez TCGplayer par `generate_products.py` (voir
  `pending_extra`) ;
- `manifest.json` : l'empreinte SHA-256 de chaque fichier. L'app ne retélécharge
  que ce qui a changé, et rejette un fichier dont l'empreinte ne correspond pas.

Garde-fou : une extension déjà publiée ne doit jamais disparaître. Le script
refuse de publier une liste qui en perdrait une.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS = os.path.join(ROOT, "Ripped", "Models")
RESOURCES = os.path.join(ROOT, "Ripped", "Resources")
SITE = os.path.join(ROOT, "CatalogSite")

# Doit suivre `RemoteCatalog.schema` dans l'app.
SCHEMA = 1

# Dans l'ordre de `Catalog.series` et `Catalog.extensions` côté app.
SWIFT_SOURCES = [
    ("Catalog+Generated.swift", "pokemon"),
    ("Catalog+Riftbound.swift", "riftbound"),
    ("Catalog+OnePiece.swift", "onePiece"),
]

PENDING = "PendingExtensions.json"
PENDING_CARDS = "PendingCards.json"
CLASSIC_CARDS = "ClassicCards.json"

# Le logo des extensions annoncées, à la main.
#
# Aucune source ne le donne avant que les cartes soient cataloguées : TCGCSV
# n'a pas d'image de série, et l'adresse TCGdex a besoin du vrai code, qui
# n'existe pas encore. En attendant, la vignette montre la photo du sachet ;
# une adresse posée ici la remplace par le logo.
#
# Deux façons de faire, au choix :
#
# 1. Déposer l'image dans `CatalogSite/logos/<CODE>.png` — elle est publiée
#    avec le catalogue, et reprise automatiquement, sans toucher à ce fichier.
# 2. Pointer une adresse existante dans la table ci-dessous.
#
# Clé : le code provisoire (l'abréviation TCGplayer). Dans les deux cas,
# vérifie les droits de l'image : l'app la télécharge telle quelle, et
# l'héberger toi-même, c'est la rediffuser.
PENDING_LOGOS = {
    # "30C": "https://exemple.invalid/30e-anniversaire.png",
    # Le sachet de la boutique Riot, cadré comme dans `PACK_ART` de
    # generate_riftbound.py, qui le reprendra une fois Radiance cataloguée.
    "RAD": "https://cdn.sanity.io/images/dsfx7636/consumer_products_live/2cad464988d322563ae71a6b28c765e5c54d32ec-2560x2560.png?rect=1714,886,752,1222&w=400&fm=png",
}

# La racine servie par GitHub Pages, pour les logos déposés dans le dépôt.
SITE_URL = "https://guarnil.github.io/ripped-catalog/"

COPIED = [
    "CardIndex.json",
    "CardIndexRiftbound.json",
    "CardIndexOnePiece.json",
    "RiftboundCards.json",
    "OnePieceCards.json",
    "Products.json",
    # L'empreinte de chaque carte — PV, dégâts, coût de retraite — que le scan
    # recoupe avec le numéro lu. Voir `facts_of` dans generate_products.py.
    "CardFacts.json",
    # Le nom français de chaque carte : le plus gros texte qu'elle porte, et
    # donc le plus sûr à lire quand le numéro se dérobe.
    "CardNames.json",
    # Qui est sur chaque hit — Pokémon, champion, personnage : les cases de
    # l'écran Collection. Voir generate_collection.py.
    "Collection.json",
]

# Publiés sans être embarqués. Une cote vieillit trop vite pour tenir dans un
# binaire qui ne bouge qu'à chaque version de l'app : elle ne fait que passer
# par la publication. Absent, le fichier ne bloque rien — l'app se contente
# alors de TCGdex, comme avant.
PUBLISHED_ONLY = ["Quotes.json"]

# L'historique des cotes, relevé jour par jour par `record_history.py` dans
# `Config/History/`, publié sous `history/<CODE>.json` en séries par carte.
HISTORY = os.path.join(ROOT, "Config", "History")
HISTORY_DIR = "history"

# Ce que l'app peut afficher d'un coup d'œil. Au-delà, on garde tout dans le
# dépôt — l'archive est là pour ça — mais on ne le sert pas : un fichier qui
# grossit sans fin finirait par coûter plus cher à télécharger qu'il n'apporte.
HISTORY_DAYS = 180
CONFIG = os.path.join(ROOT, "Config")


def string_field(line, name):
    match = re.search(name + r': "((?:[^"\\]|\\.)*)"', line)
    return match.group(1).replace('\\"', '"') if match else ""


def rarities_field(line, name):
    match = re.search(name + r": \[([^\]]*)\]", line)
    if not match:
        return []
    return [r.strip().lstrip(".") for r in match.group(1).split(",") if r.strip()]


def license_field(line, default):
    match = re.search(r"license: \.(\w+)", line)
    return match.group(1) if match else default


def read_swift_catalog():
    series, extensions = [], []
    for filename, default_license in SWIFT_SOURCES:
        with open(os.path.join(MODELS, filename), encoding="utf-8") as f:
            text = f.read()

        announced = re.search(r"· (\d+) extensions", text)
        found = 0
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("PackSeries("):
                series.append({
                    "id": string_field(line, "id"),
                    "label": string_field(line, "label"),
                    "years": string_field(line, "years"),
                    "license": license_field(line, default_license),
                })
            elif line.startswith("PackExtension("):
                found += 1
                card_count = re.search(r"cardCount: (\d+)", line)
                extensions.append({
                    "code": string_field(line, "code"),
                    "name": string_field(line, "name"),
                    "series": string_field(line, "series"),
                    "releaseDate": string_field(line, "releaseDate"),
                    "cardCount": int(card_count.group(1)) if card_count else 0,
                    "logoURL": string_field(line, "logoURL"),
                    "main": rarities_field(line, "mainRarities"),
                    "more": rarities_field(line, "moreRarities"),
                    "license": license_field(line, default_license),
                })

        # Le format des fichiers générés a changé : mieux vaut s'arrêter que
        # publier une liste incomplète.
        if announced and int(announced.group(1)) != found:
            sys.exit(f"{filename} annonce {announced.group(1)} extensions, {found} relues.")

    for ext in extensions:
        if not ext["code"] or not ext["name"] or not ext["series"]:
            sys.exit(f"Extension illisible : {ext}")
    return series, extensions


def days_between(a, b):
    from datetime import date
    try:
        x = date(*map(int, a.split("-")))
        y = date(*map(int, b.split("-")))
    except (TypeError, ValueError):
        return 10_000
    return abs((x - y).days)


def logo_for(code):
    """L'image déposée dans `logos/` du dépôt, sinon l'adresse de la table,
    sinon rien — et la vignette montre alors la photo du sachet.

    L'adresse porte l'empreinte du fichier. Sans elle, remplacer une image
    sans changer son nom ne changeait pas son adresse, et les apps qui
    l'avaient déjà en cache gardaient l'ancienne indéfiniment : le logo du
    ME06, détouré dans ce dépôt, restait blanc sur les téléphones. L'empreinte
    fait de chaque version une adresse distincte, donc une entrée de cache
    distincte, et la correction arrive toute seule.
    """
    for extension in ("png", "webp", "jpg"):
        path = os.path.join(SITE, "logos", f"{code}.{extension}")
        if os.path.exists(path):
            with open(path, "rb") as f:
                stamp = hashlib.sha256(f.read()).hexdigest()[:8]
            return f"{SITE_URL}logos/{code}.{extension}?v={stamp}"
    return PENDING_LOGOS.get(code, "")


def pending_cards():
    """Les cartes des extensions vendues avant d'être cataloguées, relevées
    chez TCGplayer par `generate_products.py` : code provisoire → index des
    numéros, nombre de cartes et paliers présents. Vide quand aucune extension
    n'est en avance sur son catalogue.
    """
    path = os.path.join(RESOURCES, PENDING_CARDS)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def classic_cards():
    """Les réimpressions d'époque vendues dans une extension — la
    Collection Classique du 30ᵉ Anniversaire — relevées chez TCGplayer par
    `generate_products.py`.

    Elles ne forment pas une extension à part : elles sortent du même
    booster, et rejoignent donc l'index de leur extension d'accueil. Leur
    clé porte le numéro imprimé en entier (« 4/102 »), dénominateur
    compris, parce que c'est lui — et lui seul — qui les distingue de la
    carte de même numérateur de l'extension.

    Le code est celui de TCGplayer ; `apply_renames` le fait suivre si
    l'extension a pris son vrai code entre-temps.
    """
    path = os.path.join(RESOURCES, CLASSIC_CARDS)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def resolve_pending(extensions, previous_renames):
    """Les extensions vendues avant que leurs cartes soient cataloguées.

    `generate_products.py` les repère chez TCGplayer. Trois cas :
    - son code est déjà celui du catalogue : les cartes sont arrivées, il n'y a
      plus rien à faire ;
    - une extension du catalogue, même licence, sortie à moins de dix jours et
      qui n'est réclamée par personne d'autre : c'est la même, sous son vrai
      code. On publie le renommage, et l'app renomme l'historique une fois ;
    - sinon, elle est publiée telle quelle, marquée provisoire : on peut
      l'ouvrir, et, si TCGplayer a déjà saisi ses cartes, la scanner —
      `PendingCards.json` donne alors son nombre de cartes et ses vrais
      paliers, là où on en était réduit à ceux de l'extension voisine.

    Rend (extensions provisoires, renommages, points à signaler).
    """
    path = os.path.join(RESOURCES, PENDING)
    if not os.path.exists(path):
        return [], previous_renames, []
    with open(path, encoding="utf-8") as f:
        pending = json.load(f)

    known = {e["code"]: e for e in extensions}
    renames = dict(previous_renames)
    cards = pending_cards()
    provisional, notes = [], []

    for code, candidate in sorted(pending.items()):
        if code in known or code in renames:
            continue

        claimed = set(renames.values()) | set(pending)
        matches = [e for e in extensions
                   if e["license"] == candidate["license"]
                   and e["code"] not in claimed
                   and days_between(e["releaseDate"], candidate["releaseDate"]) <= 10]
        if len(matches) == 1:
            renames[code] = matches[0]["code"]
            continue
        if len(matches) > 1:
            notes.append(f"  ! extension provisoire {code} ({candidate['name']}) : "
                         f"plusieurs correspondances possibles — "
                         + ", ".join(m["code"] for m in matches))
        if not logo_for(code):
            notes.append(f"  ! extension provisoire {code} ({candidate['name']}) sans logo — "
                         f"dépose `logos/{code}.png` dans ce dépôt, ou donne son adresse "
                         f"dans PENDING_LOGOS. Sans logo, la vignette garde la photo du sachet.")

        # Les paliers de la dernière extension de la même série : une
        # nouveauté propose presque toujours les mêmes que sa voisine.
        sibling = next((e for e in extensions
                        if e["series"] == candidate["series"] and e["license"] == candidate["license"]), None)
        # Les paliers lus dans les cartes valent mieux que ceux devinés ; une
        # extension dont TCGplayer n'a encore saisi aucune carte garde ceux de
        # sa voisine.
        read = cards.get(code)
        fallback_main = sibling["main"] if sibling else ["ultra"]
        provisional.append({
            "code": code,
            "name": candidate["name"],
            "series": candidate["series"] if sibling else "HS",
            "releaseDate": candidate["releaseDate"],
            "cardCount": read["cardCount"] if read else 0,
            "logoURL": logo_for(code),
            "main": (read["main"] if read and read["main"] else fallback_main),
            "more": (read["more"] if read and read["main"] else
                     (sibling["more"] if sibling else [])),
            "license": candidate["license"],
            "provisional": True,
        })
        if read:
            notes.append(f"  · extension provisoire {code} ({candidate['name']}) : "
                         f"{len(read['index'])} cartes lues chez TCGplayer, scannable.")
    return provisional, renames, notes


# Où vont les cartes lues chez TCGplayer : l'index de rareté de leur licence,
# et ses fiches quand elle en a — celles de Pokémon sont demandées à TCGdex.
INDEX_FILES = {"pokemon": "CardIndex.json", "riftbound": "CardIndexRiftbound.json"}
DETAILS_FILES = {"riftbound": "RiftboundCards.json"}
# L'ordre d'affichage des paliers Riftbound, comme dans generate_riftbound.py.
RIFTBOUND_TIER_ORDER = ["epic", "altArt", "overnumbered", "signature"]


def pending_extra(provisional, listed, renames):
    """Les cartes que TCGplayer a saisies avant le catalogue de cartes, à
    verser dans les fichiers publiés : fichier → code → numéro → valeur.

    Elles ne sont pas dans les fichiers embarqués — ceux-ci ne connaissent que
    le catalogue de cartes — mais la copie téléchargée les porte, et c'est
    elle que l'app lit d'abord.

    Une extension provisoire les reçoit toutes. Une extension Riftbound que
    Riftcodex connaît les reçoit encore, mais pour les seuls numéros qui lui
    manquent : il saisit une extension par vagues — Vendetta en six, sur onze
    jours —, et passer d'un coup des 219 cartes de TCGplayer aux 103 de sa
    première vague ferait refuser toute la publication par
    `check_not_shrinking`. Sans compter les cartes qu'il ne saisit jamais :
    les neuf signatures de Vendetta. Le relais cesse avec l'entrée de
    `PendingExtensions.json`, 120 jours après la sortie.

    Un palier que seules ces cartes apportent est ajouté à ceux de
    l'extension : sans lui, l'app ne le proposerait pas à la saisie.
    """
    cards = pending_cards()
    provisional_codes = {e["code"] for e in provisional}
    by_code = {e["code"]: e for e in listed}
    extra = {}
    for source, read in sorted(cards.items()):
        license = read.get("license", "pokemon")
        code = renames.get(source, source)
        entry = by_code.get(code)
        if not entry or (code not in provisional_codes and license != "riftbound"):
            continue
        index_file = INDEX_FILES[license]
        extra.setdefault(index_file, {})[code] = read["index"]
        if license in DETAILS_FILES:
            extra.setdefault(DETAILS_FILES[license], {})[code] = read.get("details", {})
        if code in provisional_codes:
            continue

        with open(os.path.join(RESOURCES, index_file), encoding="utf-8") as f:
            known = json.load(f).get(code, {})
        added = {key: tier for key, tier in read["index"].items() if key not in known}
        if not added:
            continue
        tiers = set(entry["main"] + entry["more"]) | (set(added.values()) - {"base"})
        ordered = [t for t in RIFTBOUND_TIER_ORDER if t in tiers]
        entry["main"], entry["more"] = ordered[:3], ordered[3:]
        print(f"  · {code} : {len(added)} cartes que Riftcodex n'a pas, reprises de TCGplayer")
    return extra


def order_by_release(extensions):
    """La plus récente d'abord, licence par licence.

    L'app lit ce tableau dans l'ordre : c'est lui qui range le sélecteur, et
    qui désigne l'extension proposée par défaut. Ajoutée en fin de liste, une
    extension provisoire se retrouverait sous les plus vieilles — invisible là
    où on l'attend.
    """
    licenses = list(dict.fromkeys(e["license"] for e in extensions))
    ordered = []
    for license in licenses:
        block = [e for e in extensions if e["license"] == license]
        # Sans date, on garde la place que le catalogue lui donne, en fin.
        block.sort(key=lambda e: e["releaseDate"] or "", reverse=True)
        ordered += block
    return ordered


def apply_renames(table, renames):
    """Range les produits d'une extension provisoire sous son vrai code."""
    for old, new in renames.items():
        if old in table:
            table.setdefault(new, {}).update(table.pop(old))
    return table


def aged_out_of_quotes(listed):
    """Les extensions que `generate_quotes.py` a cessé de coter parce qu'elles
    ont dépassé son horizon : passé ce délai, TCGdex prend le relais.

    Le script de cotes date une extension par la publication du groupe chez
    TCGplayer, et ce catalogue par sa sortie : les deux peuvent différer de
    quelques jours. La marge évite qu'un écart de ce genre bloque la
    publication autour de l'échéance ; une extension de moins de cinq mois et
    demi qui disparaît reste, elle, refusée.
    """
    from generate_quotes import RECENT_DAYS
    margin = 7
    horizon = (date.today() - timedelta(days=RECENT_DAYS - margin)).isoformat()
    return {e["code"] for e in listed
            if e.get("releaseDate") and e["releaseDate"] < horizon}


def check_not_shrinking(name, table, renames=None, may_leave=()):
    """Refuse une table qui perdrait une extension, ou une bonne part de ses
    cartes, par rapport à la version publiée.

    C'est le cas typique d'une API indisponible pendant la génération : le
    script écrit alors une extension vide, et la publier écraserait des
    données justes chez tous les utilisateurs.

    `may_leave` nomme les extensions dont le départ est attendu — dans
    Quotes.json, celles qui ont vieilli hors de l'horizon des cotes.
    """
    previous_path = os.path.join(SITE, name)
    if not os.path.exists(previous_path):
        return
    with open(previous_path, encoding="utf-8") as f:
        previous = json.load(f)
    if name == "Collection.json":
        # Rangée par jeu, pas par extension : on compare le nombre de hits
        # identifiés de chaque jeu.
        previous, table = ({license: {f"{code} {number}": True
                                      for code, numbers in book["cards"].items() for number in numbers}
                            for license, book in books.items()} for books in (previous, table))
    for code, entries in previous.items():
        code = (renames or {}).get(code, code)
        if code not in table and code in may_leave:
            print(f"  {name} : {code} n'est plus cotée ici, TCGdex prend le relais")
            continue
        if code not in table:
            sys.exit(f"{name} : l'extension {code} disparaîtrait.")
        before = len(entries) if isinstance(entries, dict) else 0
        after = len(table[code]) if isinstance(table[code], dict) else 0
        if before >= 10 and after < before * 0.9:
            sys.exit(f"{name} : {code} passerait de {before} à {after} entrées.")


def write(name, data):
    path = os.path.join(SITE, name)
    with open(path, "wb") as f:
        f.write(data)
    return hashlib.sha256(data).hexdigest()


def publish_history(renames):
    """Transpose les journées relevées en séries par carte.

    `record_history.py` écrit une journée par fichier : c'est le bon format
    pour accumuler — écrit une fois, jamais retouché, et un jour manquant se
    voit. C'est le mauvais format pour lire le cours d'une carte, qui
    demanderait d'ouvrir cent quatre-vingts fichiers. La transposition se fait
    donc ici, à la publication.

    Ces fichiers ne sont **pas** dans le manifeste, volontairement.
    `RemoteCatalog` retélécharge tout fichier dont l'empreinte a changé : un
    historique manifesté serait rapatrié en entier chaque jour, pour tous les
    jeux, sur tous les appareils. L'app va donc les chercher extension par
    extension, quand elle en a besoin, comme elle le fait déjà du guide
    Cardmarket.
    """
    if not os.path.isdir(HISTORY):
        return 0, 0

    days = sorted(f[:-5] for f in os.listdir(HISTORY)
                  if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", f))
    if not days:
        return 0, 0
    days = days[-HISTORY_DAYS:]

    series = {}
    for day in days:
        with open(os.path.join(HISTORY, f"{day}.json"), encoding="utf-8") as f:
            table = json.load(f)
        for code, points in table.items():
            # Une extension ouverte sous son code provisoire garde son cours.
            code = renames.get(code, code)
            for number, cents in points.items():
                series.setdefault(code, {}).setdefault(number, {})[day] = cents

    out = os.path.join(SITE, HISTORY_DIR)
    os.makedirs(out, exist_ok=True)
    for code, table in series.items():
        data = json.dumps(table, separators=(",", ":"), sort_keys=True).encode("utf-8")
        with open(os.path.join(out, f"{code}.json"), "wb") as f:
            f.write(data)

    cards = sum(len(t) for t in series.values())
    print(f"  historique : {len(series)} extensions, {cards} cartes suivies "
          f"sur {len(days)} journée(s)")
    return len(series), cards


def sync_generator():
    """Copie les scripts qui viennent de produire ce catalogue à côté de lui.

    Le dépôt publié porte sa propre copie de `Scripts/`, dont se sert la tâche
    planifiée. Rien ne la tenait à jour : un correctif apporté ici et non
    recopié là-bas, et la tâche régénérait chaque nuit un catalogue d'avant —
    assez pour que le garde-fou « une extension ne doit jamais disparaître »
    arrête tout, en boucle, jusqu'à ce qu'on remarque les échecs.

    Sans effet quand le script tourne déjà depuis cette copie : dans la tâche
    planifiée, source et destination sont le même dossier.
    """
    source = os.path.dirname(os.path.abspath(__file__))
    destination = os.path.join(SITE, "generator", "Scripts")
    if os.path.abspath(source) == os.path.abspath(destination):
        return 0

    os.makedirs(destination, exist_ok=True)
    copied = 0
    for name in sorted(os.listdir(source)):
        # PokemonSpecies.json suit les scripts : generate_collection.py le lit.
        if not name.endswith((".py", ".json")):
            continue
        with open(os.path.join(source, name), "rb") as f:
            data = f.read()
        target = os.path.join(destination, name)
        if os.path.exists(target):
            with open(target, "rb") as f:
                if f.read() == data:
                    continue
        with open(target, "wb") as f:
            f.write(data)
        copied += 1
    return copied


def git(*args):
    subprocess.run(["git", "-C", SITE, *args], check=True)


def published_renames():
    """Les renommages tels que le catalogue déjà publié les déclare.

    Lus là plutôt que recalculés : en mode historique seul, on ne relit pas
    les catalogues Swift, et c'est de toute façon la copie publiée qui fait
    foi pour les apps installées.
    """
    path = os.path.join(SITE, "extensions.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("renames", {})


def push(pathspec, message):
    """Commite et pousse une partie du dépôt publié.

    Un `add` ciblé et non `add -A` : une publication d'historique ne doit pas
    emporter au passage un catalogue à moitié régénéré qui traînerait dans le
    clone.
    """
    git("add", "--", pathspec)
    if subprocess.run(["git", "-C", SITE, "diff", "--cached", "--quiet"]).returncode == 0:
        print("Rien de nouveau à publier.")
        return False
    git("commit", "-m", message)
    git("push")
    print("Publié.")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--push", action="store_true", help="committer et pousser CatalogSite/")
    parser.add_argument("--site", help="dossier à remplir, à la place de CatalogSite/ (GitHub Actions)")
    parser.add_argument("--history-only", action="store_true",
                        help="ne publier que l'historique des cotes, sans toucher au catalogue")
    args = parser.parse_args()

    global SITE
    if args.site:
        SITE = os.path.abspath(args.site)

    if not os.path.isdir(SITE):
        sys.exit(f"{SITE} est absent : clone d'abord le dépôt ripped-catalog à cet endroit.")

    # Le relevé des cotes est quotidien et automatique ; le catalogue, lui, se
    # publie quand on l'a décidé, après avoir relu ce qu'il change. Les
    # mélanger, ce serait publier chaque matin un catalogue que personne n'a
    # regardé — et faire dépendre l'historique des garde-fous du catalogue,
    # qui refusent la publication pour de bonnes raisons qui ne le concernent
    # pas.
    if args.history_only:
        publish_history(published_renames())
        if args.push:
            push(HISTORY_DIR, f"Cotes : l'historique au {date.today().isoformat()}")
        return

    series, extensions = read_swift_catalog()

    previous_path = os.path.join(SITE, "extensions.json")
    previous, previous_renames, previous_logos = set(), {}, {}
    if os.path.exists(previous_path):
        with open(previous_path, encoding="utf-8") as f:
            published = json.load(f)
        previous = {e["code"] for e in published.get("extensions", [])}
        previous_renames = published.get("renames", {})
        previous_logos = {e["code"]: e.get("logoURL") or ""
                          for e in published.get("extensions", [])}

    provisional, renames, notes = resolve_pending(extensions, previous_renames)
    for note in notes:
        print(note)
    listed = order_by_release(extensions + provisional)

    # Jamais une extension de moins que la version déjà publiée — sauf celle
    # qui a simplement pris son vrai code, et dont l'app renomme l'historique.
    lost = sorted(previous - {e["code"] for e in listed} - set(renames))
    if lost:
        sys.exit("Ces extensions disparaîtraient du catalogue publié : " + ", ".join(lost))

    # L'image déposée dans `logos/` passe avant l'adresse de la source. Pour une
    # extension fraîchement cataloguée, celle de TCGdex est parfois déduite
    # (`conventional_logo`) et répond 404 : le ME06 a perdu ainsi son logo le
    # jour où ses cartes sont arrivées.
    for entry in listed:
        deposited = logo_for(entry["code"])
        if deposited:
            entry["logoURL"] = deposited

    # Jamais un logo de moins, non plus. Un visuel de sachet est lu sur le site
    # officiel du jeu, page par page : une page refusée ne se distingue pas
    # d'une page vide, et la régénération rend alors une extension sans logo
    # au lieu de s'arrêter. Le garde-fou est ici plutôt que dans chaque script
    # de génération : la version publiée fait foi, et un logo vide ne veut
    # jamais dire « celui-ci n'a plus de logo », seulement « pas trouvé cette
    # fois-ci ».
    for entry in listed:
        if entry.get("logoURL"):
            continue
        source = next((old for old, new in renames.items() if new == entry["code"]),
                      entry["code"])
        kept = previous_logos.get(entry["code"]) or previous_logos.get(source)
        if kept:
            entry["logoURL"] = kept
            print(f"  logo de {entry['code']} repris de la version publiée — "
                  f"la régénération ne l'a pas trouvé")

    extra = pending_extra(provisional, listed, renames)

    # Une extension qui reçoit une Collection Classique doit proposer le
    # palier à la saisie : le catalogue de cartes, lui, ne connaît pas ces
    # réimpressions — elles forment un set à part chez TCGdex, écarté exprès.
    classic = classic_cards()
    for entry in listed:
        source = next((old for old, new in renames.items() if new == entry["code"]),
                      entry["code"])
        if source in classic and "classic" not in entry["more"]:
            entry["more"] = entry["more"] + ["classic"]

    payload = json.dumps({"series": series, "extensions": listed, "renames": renames},
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    hashes = {"extensions.json": write("extensions.json", payload)}

    # Les Collections Classiques rejoignent l'index de leur extension
    # d'accueil, provisoire ou non.
    for code, index in classic_cards().items():
        extra.setdefault("CardIndex.json", {}).setdefault(code, {}).update(index)

    for name in COPIED + PUBLISHED_ONLY:
        source = os.path.join(CONFIG if name in PUBLISHED_ONLY else RESOURCES, name)
        if name in PUBLISHED_ONLY and not os.path.exists(source):
            print(f"  {name} absent : rien à publier (voir Scripts/generate_quotes.py)")
            continue
        with open(source, "rb") as f:
            data = f.read()
        table = json.loads(data)  # un fichier illisible ne part pas
        # Un numéro déjà connu du catalogue de cartes garde sa valeur : les
        # cartes TCGplayer ne font que combler ses trous.
        for code, entries in extra.get(name, {}).items():
            known = table.setdefault(code, {})
            for key, value in entries.items():
                known.setdefault(key, value)
        # Les produits d'une extension provisoire suivent son renommage.
        if renames:
            table = apply_renames(table, renames)
        if renames or name in extra:
            data = json.dumps(table, ensure_ascii=False, separators=(",", ":"),
                              sort_keys=True).encode("utf-8")
        check_not_shrinking(name, table, renames,
                            aged_out_of_quotes(listed) if name == "Quotes.json" else ())
        hashes[name] = write(name, data)

    publish_history(renames)

    manifest = json.dumps({"schema": SCHEMA, "files": hashes}, indent=2, sort_keys=True).encode("utf-8")
    write("manifest.json", manifest)
    # Sans ce fichier, GitHub Pages passe les fichiers dans Jekyll.
    write(".nojekyll", b"")

    synced = sync_generator()
    if synced:
        print(f"{synced} script(s) de génération recopiés dans le dépôt publié.")

    print(f"{len(series)} séries, {len(listed)} extensions "
          f"(dont {len(provisional)} en attente de cartes, "
          f"{sum(1 for e in provisional if e['code'] in pending_cards())} déjà scannables), "
          f"{len(renames)} renommages, {len(hashes)} fichiers prêts dans {os.path.basename(SITE) or SITE}.")

    if args.push:
        git("add", "-A")
        if subprocess.run(["git", "-C", SITE, "diff", "--cached", "--quiet"]).returncode == 0:
            print("Rien de nouveau à publier.")
            return
        git("commit", "-m", f"Catalogue : {len(extensions)} extensions")
        git("push")
        print("Publié. Les apps le récupèrent à leur prochaine ouverture (au plus une vérification toutes les 6 heures), puis l'affichent au lancement suivant.")


if __name__ == "__main__":
    main()
