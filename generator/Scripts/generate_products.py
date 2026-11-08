#!/usr/bin/env python3
"""
Régénère Ripped/Resources/Products.json — les produits scellés de chaque
extension, avec leur photo :

    python3 Scripts/generate_products.py

Source : TCGCSV (tcgcsv.com), miroir libre et quotidien du catalogue
TCGplayer, sans clé. C'est la seule source trouvée qui couvre les trois
licences avec, pour chaque extension, la liste de ses produits — sachet,
display, ETB, bundle, blisters, Vault, Double Pack, sachet promo — et une photo
de chacun.
Son auteur demande de ne pas le solliciter à l'excès : tout est mis en cache.

Ce que l'app en fait :

- **le sachet** devient le visuel de l'extension sur l'écran d'ouverture :
  Pokémon a enfin son vrai sachet, comme Riftbound et One Piece ;
- **les items proposés** sont ceux qui existent vraiment dans l'extension —
  inutile de proposer un ETB à une extension qui n'en a pas ;
- **les photos** illustrent la feuille « Tu ouvres quoi ? ».

Les photos sont détourées par l'app : TCGplayer les publie sur fond blanc.

Le même fichier de produits contient les **cartes** de l'extension : toute
entrée qui porte un « Number » en est une. On s'en sert pour les extensions
Pokémon que TCGdex ne connaît pas encore, et Riftbound que Riftcodex ne
connaît pas encore (`PendingCards.json`) : c'est ce qui
rend une nouveauté scannable dès sa sortie, sans attendre que le catalogue de
cartes la saisisse. Voir `provisional()` et `Scripts/publish_catalog.py`.
"""

import json
import os
import re
import sys
import time
import urllib.request

from generate_riftbound import link_pending_cards

TCGCSV ="https://tcgcsv.com/tcgplayer"
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "tcgcsv")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT = os.path.join(ROOT, "Ripped", "Resources", "Products.json")
# Les extensions vendues mais dont les cartes ne sont pas encore cataloguées.
PENDING = os.path.join(ROOT, "Ripped", "Resources", "PendingExtensions.json")
# Et leurs cartes, quand TCGplayer les publie avant le catalogue de cartes.
PENDING_CARDS = os.path.join(ROOT, "Ripped", "Resources", "PendingCards.json")
CLASSIC_CARDS = os.path.join(ROOT, "Ripped", "Resources", "ClassicCards.json")
# L'empreinte de chaque carte : ce que le scan peut recouper avec le numéro.
CARD_FACTS = os.path.join(ROOT, "Ripped", "Resources", "CardFacts.json")

# Les catégories TCGplayer des trois licences.
CATEGORIES = {"pokemon": 3, "onePiece": 68, "riftbound": 89}

# Les extensions Pokémon sans numéro dans leur nom TCGplayer : leur code de
# l'app ne se devine pas, il se lit ici. (Les « .5 » du catalogue TCGdex.)
POKEMON_NAMES = {
    "SV: Black Bolt": "SV10.5B",
    "SV: White Flare": "SV10.5W",
    "SV: Prismatic Evolutions": "SV08.5",
    "SV: Shrouded Fable": "SV06.5",
    "SV: Paldean Fates": "SV04.5",
    "SV: Scarlet & Violet 151": "SV03.5",
    "SWSH: Crown Zenith": "SWSH12.5",
    "Pokemon GO": "SWSH10.5",
    "Shining Fates": "SWSH4.5",
    "Champion's Path": "SWSH3.5",
    "ME: Ascended Heroes": "ME02.5",

    # Avant Épée et Bouclier, TCGplayer nomme les groupes sans numéro
    # (« SM - Unified Minds ») : tout le bloc se lit donc ici. Les
    # correspondances sont établies par date de sortie, identique de part et
    # d'autre — sauf Duo de Choc, daté du 31/01 chez TCGdex et du 01/02 ici.
    "SM Base Set": "SM1",
    "SM - Guardians Rising": "SM2",
    "SM - Burning Shadows": "SM3",
    "Shining Legends": "SM3.5",
    "SM - Crimson Invasion": "SM4",
    "SM - Ultra Prism": "SM5",
    "SM - Forbidden Light": "SM6",
    "SM - Celestial Storm": "SM7",
    "Dragon Majesty": "SM7.5",
    "SM - Lost Thunder": "SM8",
    "SM - Team Up": "SM9",
    "SM - Unbroken Bonds": "SM10",
    "SM - Unified Minds": "SM11",
    "Hidden Fates": "SM115",        # l'identifiant TCGdex de SM11.5
    "SM - Cosmic Eclipse": "SM12",

    "Kalos Starter Set": "XY0",
    "XY Base Set": "XY1",
    "XY - Flashfire": "XY2",
    "XY - Furious Fists": "XY3",
    "XY - Phantom Forces": "XY4",
    "XY - Primal Clash": "XY5",
    "XY - Roaring Skies": "XY6",
    "XY - Ancient Origins": "XY7",
    "XY - BREAKthrough": "XY8",
    "XY - BREAKpoint": "XY9",
    "XY - Fates Collide": "XY10",
    "XY - Steam Siege": "XY11",
    "XY - Evolutions": "XY12",
}

# Nom du produit → item de l'app, dans l'ordre d'examen : la première règle qui
# s'applique gagne. Les mots écartés (`SKIP`) passent avant tout.
#
# La comparaison porte sur des mots entiers : « tin » se cache dans
# « Des-tin-ed Rivals », et écartait toute l'extension.
SKIP = ("case", "sleeved", "art bundle", "pokemon center", "exclusive",
        "deck", "decks", "kit", "tin", "tins", "promo", "pre-release", "checklane")
SKIP_PHRASES = ("[set of",)
# Le sachet Nexus Night : trois cartes promo, gagnées en soirée de jeu en
# boutique. Il se teste avant `SKIP`, qui écarte le mot « promo » — et qui a
# raison de le faire pour tout le reste, prix de tournoi et cartes d'événement.
PROMO_PACK = "nexus night promo pack"

# Groupes TCGplayer à ne jamais prendre pour une extension provisoire.
PROVISIONAL_SKIP = ("release event", "promo", "exclusives", "miscellaneous",
                    "tournament", "championship", "pre-release", "prerelease")
RULES = [
    ("buildBattle", ("build & battle box", "build and battle box")),
    ("bundle",      ("booster bundle",)),
    ("etb",         ("elite trainer box",)),
    ("display",     ("booster box", "booster display")),
    ("triPack",     ("3 pack blister", "three pack blister")),
    ("blister",     ("blister",)),
    ("vault",       ("vault",)),
    ("doublePack",  ("double pack set",)),
    ("boosterSeul", ("booster pack",)),
]

# La photo de 1000 px : assez fine pour le sachet plein écran, ~100 Ko.
IMAGE = "https://tcgplayer-cdn.tcgplayer.com/product/{id}_in_1000x1000.jpg"


# TCGCSV est repris du catalogue TCGplayer chaque nuit. Une extension ancienne
# n'y bouge plus : son fichier reste en cache indéfiniment. Ce qui bouge — la
# liste des groupes, et les cartes d'une extension qui vient d'être annoncée,
# saisies au fil des jours — est repris au plus une fois par jour.
DAY = 86400


# Une source qui ne répond pas fait échouer tout le passage : rien n'est
# publié sans elle. Ses pannes durent souvent quelques minutes, alors on
# réessaie en espaçant de plus en plus, plutôt que d'abandonner au bout de
# quatre secondes. Une fois qu'une requête a épuisé ses essais, les suivantes
# n'en font plus qu'un : le passage échouera de toute façon, et attendre encore
# ne ferait que buter sur la limite de 30 minutes du travail.
RETRY_DELAYS = (10, 30, 60, 120)
_gave_up = False


def with_retries(call):
    """Le résultat de `call()`, réessayé après chaque délai de `RETRY_DELAYS`.
    Si le dernier essai échoue aussi, son erreur remonte."""
    global _gave_up
    for delay in () if _gave_up else RETRY_DELAYS:
        try:
            return call()
        except Exception:                               # noqa: BLE001
            time.sleep(delay)
    try:
        return call()
    except Exception:
        _gave_up = True
        raise


def get(path, cache_name, max_age=None):
    os.makedirs(CACHE, exist_ok=True)
    cached = os.path.join(CACHE, cache_name)
    if os.path.exists(cached) and (max_age is None
                                   or time.time() - os.path.getmtime(cached) < max_age):
        return json.load(open(cached))
    def load():
        request = urllib.request.Request(f"{TCGCSV}/{path}",
                                         headers={"User-Agent": "Ripped/1.0 (generate_products.py)"})
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    try:
        data = with_retries(load)
    except Exception as error:                          # noqa: BLE001
        print(f"  ! échec {path} : {error}", file=sys.stderr)
        return {"results": []}
    json.dump(data, open(cached, "w"))
    return data


def app_code(license, group):
    """Le code d'extension de l'app pour un groupe TCGplayer, ou None."""
    name, abbreviation = group["name"], (group["abbreviation"] or "")

    if license == "pokemon":
        if name in POKEMON_NAMES:
            return POKEMON_NAMES[name]
        # « SV08: Surging Sparks » → SV08, « SWSH09: … » → SWSH9 : l'app
        # rembourre les numéros SV et ME sur deux chiffres, pas ceux de SWSH.
        match = re.match(r"([A-Z]+)(\d+):", name)
        if not match:
            return None
        series, number = match.group(1), int(match.group(2))
        return series + (f"{number:02d}" if series in ("SV", "ME") else str(number))

    if license == "onePiece":
        # Les cartes d'avant-première et de tournoi ont un suffixe : « OP02 PRE ».
        if " " in abbreviation.strip():
            return None
        match = re.match(r"(OP|EB|PRB)-?(\d+)", abbreviation)
        return match.group(1) + match.group(2) if match else None

    return abbreviation or None     # Riftbound : OGN, SFD, UNL, VEN


def item_of(name, license):
    """L'item de l'app que désigne un nom de produit, ou None."""
    lowered = name.lower()
    words = set(re.findall(r"[a-z&']+", lowered))
    if PROMO_PACK in lowered:
        # Le carton de sachets, lui, reste écarté comme tous les « case ».
        return None if words & {"case", "box", "display"} else "promoPack"
    if words & set(SKIP) or any(phrase in lowered for phrase in SKIP_PHRASES):
        return None
    for item, keywords in RULES:
        if any(keyword in lowered for keyword in keywords):
            return item
    # Les Extra et Premium Boosters One Piece se passent du mot « booster » :
    # « Extra Booster: Anime 25th Collection Pack » / « … Box ».
    if license == "onePiece":
        if lowered.endswith(" pack"):
            return "boosterSeul"
        if lowered.endswith(" box"):
            return "display"
    return None


# Raretés TCGplayer → paliers de l'app, jumelle de `RARITY_TIERS` dans
# generate_catalog.py. Les deux sources emploient le même vocabulaire, à la
# casse près : TCGplayer écrit « Double Rare », TCGdex « Double rare ».
#
# Contrôlé sur quatre extensions cataloguées des deux côtés — ME01, ME02, SV10
# et SV151, 769 cartes — sans une divergence, ni de numéro ni de palier.
#
# Trois libellés propres à 30th Celebration sont rattachés au palier le plus
# proche, faute d'équivalent dans l'app : « Pikachu Rare » (les trente Pikachu
# d'artistes, numérotés dans l'extension) à l'illustration, « Futuristic Rare »
# aux dorées, « RBG Rare » (les trois Mew B/G/R) aux secrètes.
#
# Le palier `v` n'y figure pas : TCGplayer range les V, VMAX et VSTAR en
# « Ultra Rare », sans les distinguer. Sans conséquence ici — ce bloc est clos
# depuis 2022, et seules les extensions à venir passent par cette table.
POKEMON_TIERS = {
    "doubleRare":          ("Double Rare",),
    "illustration":        ("Illustration Rare",),
    "specialIllustration": ("Special Illustration Rare",),
    "ultra":               ("Ultra Rare",),
    "secret":              ("Secret Rare", "Rainbow Rare", "RBG Rare"),
    "hyper":               ("Hyper Rare", "Futuristic Rare"),
    "megaHyper":           ("Mega Hyper Rare",),
    "megaAttack":          ("Mega Attack Rare",),
    "ace":                 ("ACE SPEC Rare",),
    "shiny":               ("Shiny Rare", "Shiny Ultra Rare", "Shiny Holo Rare",
                            "Radiant Rare", "Amazing Rare"),
    "classic":             ("Classic Collection",),
}

# Raretés de base : présentes dans chaque booster, ce ne sont pas des « hits ».
# « Pikachu Rare » : un par booster dans le 30ᵉ Anniversaire. Voir la note
# jumelle sur BASE_RARITIES dans generate_catalog.py.
POKEMON_BASE = {"Common", "Uncommon", "Rare", "Holo Rare", "Promo", "None", None,
                "Pikachu Rare"}

# Libellés connus mais que l'app ne suit pas : pas de signalement. Les deux
# premiers sont ceux de generate_catalog.py ; les suivants ne concernent que
# des blocs anciens, déjà catalogués par TCGdex.
POKEMON_UNTRACKED = {"Black White Rare", "Prism Rare", "Rare BREAK"}

# L'ordre d'affichage des paliers, comme dans generate_catalog.py : les trois
# premiers présents sont mis en avant, le reste passe derrière « voir plus ».
TIER_ORDER = ["doubleRare", "illustration", "specialIllustration", "v",
              "ultra", "secret", "hyper", "megaHyper", "megaAttack", "ace", "shiny",
              "classic"]

# Riftbound : TCGplayer dit la variante entre parenthèses, dans le nom
# (« (Alternate Art) », « (Heartsteel Overnumbered) », « (Signature) »), et
# range tout le reste des variantes — runes alternatives, cartes d'art spécial
# — en « Showcase ». Mêmes règles que `promo_tier` dans generate_riftbound.py.
#
# Contrôlé sur Vendetta contre la liste officielle : TCGplayer y donne les
# 31 overnumbered et les 9 signatures que Riftcodex ne signale pas.
RIFTBOUND_MARKERS = (("Signature", "signature"),
                     ("Overnumbered", "overnumbered"),
                     ("Alternate Art", "altArt"))
RIFTBOUND_TIER_ORDER = ["epic", "altArt", "overnumbered", "signature"]

UNKNOWN_SEEN = set()


def tier_of(rarity_name):
    """Le palier de l'app pour un libellé TCGplayer, ou None si c'est une base."""
    if rarity_name in POKEMON_BASE:
        return None
    for tier, labels in POKEMON_TIERS.items():
        if rarity_name in labels:
            return tier
    if rarity_name not in UNKNOWN_SEEN | POKEMON_UNTRACKED:
        # Non bloquant : la carte est simplement rangée en « autre ».
        UNKNOWN_SEEN.add(rarity_name)
        print(f"  ! rareté inconnue « {rarity_name} » — à ajouter dans POKEMON_TIERS")
    return "other"


def printed_total(products):
    """Le dénominateur imprimé sur les cartes d'un groupe, 0 à défaut.

    Les secrètes le dépassent sans le changer (« 157/128 »), d'où le max.
    """
    total = 0
    for product in products:
        for entry in product.get("extendedData", []):
            if entry["name"] != "Number":
                continue
            _, _, printed = (entry["value"] or "").partition("/")
            if printed.strip().isdigit():
                total = max(total, int(printed.strip()))
    return total


def card_key(printed, host=None):
    """La clé d'une carte dans `CardIndex.json`, et son dénominateur imprimé.

    Les clés suivent `CardIndex.normalize` côté app : le numérateur seul, sans
    zéros de tête — « 021/128 » → « 21 ».

    `host` est le dénominateur de l'extension d'accueil, quand les cartes lues
    viennent d'ailleurs : une réimpression d'époque garde alors son numéro
    entier, parce que son dénominateur — celui de son set d'origine — est le
    seul discriminant imprimé entre « 4/102 » et la carte 4 de l'extension qui
    l'accueille.

    Extraite pour que `generate_quotes.py` range ses cotes sous exactement les
    mêmes clés : une cote classée autrement que sa carte ne se retrouve pas.
    """
    number, _, total = (printed or "").partition("/")
    denominator = int(total.strip()) if total.strip().isdigit() else None
    key = number.strip().upper()
    if key[:1].isdigit():
        bare = key.lstrip("0") or "0"
        foreign = host and denominator is not None and denominator != host
        key = f"{bare}/{total.strip()}" if foreign else bare
    elif total:
        key = f"{key}/{total.strip().upper()}"
    return key, denominator


def cards_of(products, official=None):
    """Les cartes d'une extension, lues dans son fichier de produits.

    Seules les entrées qui portent un « Number » sont des cartes : tout le
    reste, ce sont les produits scellés et les cartes-code.

    Rend l'index numéro → palier au format de `CardIndex.json`, le nombre de
    cartes officielles et les paliers réellement présents.

    Les clés sont posées par `card_key`.

    Un numérateur qui n'est pas un nombre garde le numéro imprimé en entier :
    les trois Mew de 30th Celebration sont « B/RGB », « G/RGB » et « R/RGB ».
    Leur dénominateur commun en fait une souche pour `CardIndex.stem`, donc
    des variantes les unes des autres : le scan n'a plus qu'à reconnaître
    « /RGB » pour que l'app propose les trois d'un tap — la lettre, seule
    chose qui les distingue, se lit mal.
    """
    index, present = {}, set()
    # `official` donné : les cartes lues viennent d'ailleurs — une
    # Collection Classique versée dans son extension d'accueil. On garde
    # alors le dénominateur d'accueil, au lieu de le déduire des cartes.
    host, official = official, official or 0
    for product in products:
        fields = {e["name"]: e["value"] for e in product.get("extendedData", [])}
        printed = fields.get("Number")
        if not printed:
            continue
        key, total = card_key(printed, host)
        if total:
            # Le dénominateur imprimé : le nombre de cartes de l'extension,
            # que TCGCSV ne donne nulle part ailleurs. Les secrètes le
            # dépassent (« 157/128 ») sans le changer.
            official = max(official, total)
        tier = tier_of(fields.get("Rarity"))
        # Le premier trouvé gagne, comme pour les produits scellés.
        index.setdefault(key, tier or "base")
        if tier and tier != "other":
            present.add(tier)
    ordered = [t for t in TIER_ORDER if t in present]
    return {"index": index, "cardCount": official,
            "main": ordered[:3], "more": ordered[3:]}


def riftbound_tier(name, rarity):
    """Le palier de l'app pour une carte Riftbound TCGplayer, ou None pour une
    carte de base."""
    variants = " ".join(re.findall(r"\(([^)]*)\)", name))
    for marker, tier in RIFTBOUND_MARKERS:
        if marker in variants:
            return tier
    return {"Showcase": "altArt", "Epic": "epic"}.get(rarity)


def riftbound_cards_of(products):
    """`cards_of` pour Riftbound, en attendant que Riftcodex saisisse
    l'extension — avec, en plus, la fiche de chaque carte au format de
    `RiftboundCards.json` (nom, rareté imprimée, visuel) : ce que
    generate_riftbound.py tire de Riftcodex, et que rien d'autre ne donne.

    Les clés suivent `card_key` de generate_riftbound.py : « 063/167 » → « 63 »,
    « 061a/167 » → « 61A », « SP4/005 » → « SP4 », « R02a » → « R02A ». Le
    dénominateur n'est jamais gardé : une carte d'art spécial a le sien
    (« /005 »), que l'app ne lit pas. Les jetons (« T05 // T06 ») ne sont pas
    tirés en booster et restent dehors, comme chez Riftcodex.
    """
    index, details, present, official = {}, {}, set(), 0
    for product in products:
        fields = {e["name"]: e["value"] for e in product.get("extendedData", [])}
        printed = (fields.get("Number") or "").strip()
        if not printed or "//" in printed:
            continue
        number, _, total = printed.partition("/")
        number = number.strip().upper()
        match = re.fullmatch(r"(\d+)(.*)", number)
        key = (match.group(1).lstrip("0") or "0") + match.group(2) if match else number
        if match and total.strip().isdigit():
            official = max(official, int(total.strip()))
        if key in index:
            continue        # le premier trouvé gagne, comme dans cards_of
        rarity = fields.get("Rarity")
        tier = riftbound_tier(product["name"], rarity)
        index[key] = tier or "base"
        if tier:
            present.add(tier)
        details[key] = {"n": re.sub(r"\s*\([^)]*\)", "", product["name"]).strip(),
                        "r": rarity or "Common",
                        "i": IMAGE.format(id=product["productId"])}
    ordered = [t for t in RIFTBOUND_TIER_ORDER if t in present]
    return {"index": index, "details": details, "cardCount": official,
            "main": ordered[:3], "more": ordered[3:]}


# Les dégâts d'une attaque, dans « [1] Tail Snap (20) » ou « [G] Stampede (10×) ».
DAMAGE = re.compile(r"\((\d+)[+×x-]?\)")


def facts_of(products, host=None):
    """L'empreinte de chaque carte : points de vie, dégâts, coût de retraite.

    **Pourquoi.** Le scan ne lit qu'une chose, le numéro de collection — la
    plus petite chose imprimée sur la carte, dans un coin, parfois à droite,
    parfois couchée, souvent sur l'illustration. Un seul chiffre mal lu désigne
    alors une autre carte de l'extension, tout aussi valide, et l'app
    l'enregistre sans broncher.

    Ces deux nombres-là, eux, sont écrits en grand et toujours à la même
    place : les PV en haut à droite, les dégâts au bout de chaque ligne
    d'attaque. Ils ne désignent pas une carte à eux seuls, mais ils
    **démasquent les erreurs d'un chiffre**, mesuré sur les 8 970 cartes du
    cache et les 131 278 confusions qu'elles permettent :

        PV seuls                 92,1 %
        PV + dégâts              98,7 %
        PV + dégâts + retraite   99,0 %

    Le coût de retraite n'est pas retenu : il s'imprime en **symboles
    d'énergie**, que l'app ne peut pas lire à la caméra, et il n'ajoute que
    trois dixièmes. On ne publie que ce qui se lit.

    Ces nombres ne dépendent pas non plus de la langue, contrairement au nom :
    120 PV s'impriment 120 en français comme en anglais.

    Rendue au format publié : `{"4": [120, [10, 20, 70]]}` — PV et dégâts
    triés. Des PV que TCGplayer ne donne pas sont `null`.
    """
    facts = {}
    for product in products:
        fields = {e["name"]: e["value"] for e in product.get("extendedData", [])}
        printed = fields.get("Number")
        if not printed:
            continue
        key, _ = card_key(printed, host)
        hp = (fields.get("HP") or "").strip()
        damage = sorted(int(m) for attack in ("Attack 1", "Attack 2", "Attack 3", "Attack 4")
                        for m in DAMAGE.findall(fields.get(attack) or ""))
        entry = [int(hp) if hp.isdigit() else None, damage]
        # Une carte sans PV ni dégâts — un Dresseur, une Énergie — n'a pas
        # d'empreinte : rien à recouper, et une entrée vide ne dirait rien.
        if entry[0] is None and not damage:
            continue
        facts.setdefault(key, entry)
    return facts


def provisional(license, group, code=None):
    """L'extension que TCGplayer vend déjà, mais que le catalogue de cartes ne
    connaît pas encore.

    TCGplayer référence une extension dès son annonce ; TCGdex, Riftcodex et
    l'OPTCG API attendent que les cartes soient saisies, souvent quelques jours
    après la sortie. Entre les deux, on sait qu'un produit existe, on connaît
    son nom, sa date et sa photo — assez pour l'ouvrir dans l'app.

    Son code est celui de TCGplayer (« 30C »), faute de mieux : le vrai arrive
    avec les cartes, et `publish_catalog.py` s'occupe alors du renommage.

    Ne sont retenues que les extensions récentes ou à venir : les vieux groupes
    sans code (promos, produits divers) n'ont pas à ressortir.
    """
    # Une vraie date de sortie est donnée à minuit pile. Les groupes permanents
    # — « Blister Exclusives », « Miscellaneous Cards & Products » — portent
    # l'horodatage du miroir TCGCSV, remis à jour chaque nuit : sans ce test,
    # ils passeraient pour des nouveautés tous les jours.
    stamp = group.get("publishedOn") or ""
    if not stamp.endswith("T00:00:00"):
        return None
    published = stamp[:10]
    if published < time.strftime("%Y-%m-%d", time.gmtime(time.time() - 120 * 86400)):
        return None
    # Les cartes de tournoi et d'avant-première ne s'ouvrent pas en booster.
    if any(phrase in group["name"].lower() for phrase in PROVISIONAL_SKIP):
        return None
    code = code or re.sub(r"[^A-Z0-9.]", "", (group.get("abbreviation") or "").upper())
    if not code:
        return None
    # Le nom tel qu'il se lira dans l'app : « ME: 30th Celebration » → « 30th
    # Celebration », la série étant déjà dite à côté.
    name = re.sub(r"^[A-Z]+\d*:\s*", "", group["name"]).strip()
    series = {"pokemon": "HS", "onePiece": "OP", "riftbound": "RB"}[license]
    match = re.match(r"(ME|SV|SWSH)\d*\s*:", group["name"])
    if license == "pokemon" and match:
        series = match.group(1)
    if license == "onePiece":
        series = (re.match(r"(PRB|EB|OP)", code) or re.match(r"(OP)", "OP")).group(1)
    return {"code": code, "name": name or group["name"], "series": series,
            "license": license, "releaseDate": published}


def main():
    print("Produits scellés TCGCSV → Products.json")
    catalog = {}
    pending = {}
    pending_cards = {}
    # Les Collections Classiques, mises de côté : leurs cartes ne peuvent
    # être classées qu'une fois connu le dénominateur de leur extension
    # d'accueil, qui peut se lire après elles.
    classic_groups, officials, classic_cards = [], {}, {}
    # Empreintes, par extension de l'app : voir facts_of().
    facts = {}

    for license, category in CATEGORIES.items():
        groups = get(f"{category}/groups", f"groups_{category}.json", max_age=DAY)["results"]
        found = 0
        for group in groups:
            code = app_code(license, group)
            candidate = provisional(license, group, code)
            if not code:
                if not candidate:
                    continue
                code = candidate["code"]
            # Candidates d'extension récente : `publish_catalog.py` écartera
            # celles que le catalogue de cartes connaît déjà. Deux groupes
            # peuvent partager un code — la boîte et sa collection : on garde
            # le nom le plus court, celui de l'extension elle-même.
            if candidate:
                known = pending.get(candidate["code"])
                if not known or len(candidate["name"]) < len(known["name"]):
                    pending[candidate["code"]] = candidate
            # Une extension provisoire se complète jour après jour chez
            # TCGplayer, qui saisit ses cartes au fil de l'eau : son fichier
            # n'est gardé qu'une journée.
            products = get(f"{category}/{group['groupId']}/products",
                           f"products_{category}_{group['groupId']}.json",
                           max_age=DAY if candidate else None)["results"]

            # Une Collection Classique : des réimpressions vendues dans la
            # même extension, mais numérotées d'après leur set d'origine.
            # Elles rejoindront l'extension d'accueil, pas une extension à
            # part : c'est bien du même booster qu'elles sortent.
            if license == "pokemon":
                if group.get("isSupplemental"):
                    classic_groups.append((code, products))
                else:
                    officials[code] = max(officials.get(code, 0), printed_total(products))
                    # L'empreinte de toutes les extensions, pas seulement des
                    # provisoires : c'est le recoupement du scan, et il sert
                    # surtout sur les extensions déjà cataloguées.
                    read = facts_of(products)
                    if read:
                        facts.setdefault(code, {}).update(read)

            # Les cartes d'une extension que le catalogue ne connaît pas
            # encore. Les groupes supplémentaires sont écartés : la collection
            # Classic de 30th Celebration porte le code de l'extension, mais
            # ses cartes gardent le numéro de leur set d'origine (« 4/102 »),
            # qui se confondrait avec celui de l'extension elle-même.
            #
            # Riftbound aussi : Riftcodex a saisi Vendetta trois semaines
            # avant sa sortie, mais n'avait rien de Radiance à une semaine de
            # la sienne, quand TCGplayer en avait déjà toutes les cartes.
            if (candidate and license in ("pokemon", "riftbound")
                    and not group.get("isSupplemental")
                    and pending.get(code) is candidate):
                read = cards_of(products) if license == "pokemon" else riftbound_cards_of(products)
                if read["index"]:
                    read["license"] = license
                    pending_cards[code] = read

            items = {}
            for product in products:
                item = item_of(product["name"], license)
                if not item or item in items:
                    continue        # le premier trouvé gagne : c'est le produit simple
                items[item] = IMAGE.format(id=product["productId"])
            if not items:
                # Une extension provisoire sans aucun produit scellé n'a rien à
                # ouvrir. Deux groupes peuvent porter le même code — la boîte et
                # sa collection : celui qui n'apporte rien ne doit pas effacer
                # l'autre.
                if code in pending and code not in catalog:
                    pending.pop(code, None)
                    pending_cards.pop(code, None)
                continue

            entry = catalog.setdefault(code, {"items": {}})
            entry["items"].update(items)
            if "boosterSeul" in items:
                entry["pack"] = items["boosterSeul"]
            entry["release"] = (group.get("publishedOn") or "")[:10]
            found += 1
        print(f"  {license:10} {found} extensions reliées")

    for code, products in classic_groups:
        host = officials.get(code)
        if not host:
            print(f"  ! collection classique {code} sans extension d'accueil connue — ignorée")
            continue
        read = cards_of(products, official=host)
        # Les réimpressions rejoignent l'empreinte de leur extension d'accueil,
        # sous leur numéro imprimé entier (« 4/102 »), comme leur index.
        classic_facts = facts_of(products, host=host)
        if classic_facts:
            facts.setdefault(code, {}).update(classic_facts)
        if read["index"]:
            classic_cards[code] = read["index"]
            print(f"  collection classique {code} : {len(read['index'])} cartes, "
                  f"dénominateur d'accueil {host}")

    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    json.dump(catalog, open(OUTPUT, "w"), separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    json.dump(pending, open(PENDING, "w"), separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    pending_cards = {c: v for c, v in pending_cards.items() if c in pending}
    # Le lien Cardmarket des cartes Riftbound : sans lui, pas de cote — voir
    # link_pending_cards() dans generate_riftbound.py.
    for read in pending_cards.values():
        if read.get("license") == "riftbound":
            link_pending_cards(read)
    json.dump(pending_cards, open(PENDING_CARDS, "w"), separators=(",", ":"),
              ensure_ascii=False, sort_keys=True)
    json.dump(classic_cards, open(CLASSIC_CARDS, "w"), separators=(",", ":"),
              ensure_ascii=False, sort_keys=True)
    json.dump(facts, open(CARD_FACTS, "w"), separators=(",", ":"),
              ensure_ascii=False, sort_keys=True)
    if pending:
        print("  en attente de cartes : "
              + ", ".join(f"{c} ({e['name']}, {e['releaseDate']})" for c, e in sorted(pending.items())))
    for code, read in sorted(pending_cards.items()):
        print(f"    {code} : {len(read['index'])} cartes lues chez TCGplayer "
              f"({read['cardCount']} officielles) · "
              + ", ".join(read["main"] + read["more"]))
        if read.get("license") == "riftbound":
            print(f"      dont {sum('cm' in d for d in read['details'].values())} reliées à Cardmarket")
    empreintes = sum(len(v) for v in facts.values())
    print(f"  {empreintes} empreintes sur {len(facts)} extensions "
          f"({os.path.getsize(CARD_FACTS) / 1024:.0f} Ko)")
    packs = sum(1 for e in catalog.values() if "pack" in e)
    items = sum(len(e["items"]) for e in catalog.values())
    print(f"  {len(catalog)} extensions · {packs} sachets · {items} produits "
          f"({os.path.getsize(OUTPUT) / 1024:.0f} Ko)")


if __name__ == "__main__":
    main()
