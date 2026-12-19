#!/usr/bin/env python3
"""
Régénère le catalogue Riftbound de Ripped, en pendant de generate_catalog.py
pour Pokémon :

    python3 Scripts/generate_riftbound.py

Trois sorties :

- Ripped/Models/Catalog+Riftbound.swift   les extensions, pour le sélecteur ;
- Ripped/Resources/CardIndexRiftbound.json numéro → palier, même format que
  CardIndex.json : c'est ce qui résout un scan hors ligne ;
- Ripped/Resources/RiftboundCards.json     numéro → nom, visuel, produit
  Cardmarket : ce que TCGdex renvoie à la demande pour Pokémon, et qu'aucune
  API Riftbound ne sert d'un seul tenant.

Trois sources, sans clé :

- Riftcodex (api.riftcodex.com), catalogue ouvert, en anglais. Ses visuels
  sont servis par le CDN de Riot (cmsassets.rgpub.io) ;
- les fichiers publics de Cardmarket (jeu 22 = Riftbound). Le catalogue
  produits sert ici à relier chaque carte à son identifiant Cardmarket ; la
  cote, elle, est lue par l'app dans le guide des prix du jour ;
- TCGCSV (tcgcsv.com), miroir du catalogue TCGplayer, pour les **promos
  numérotés d'après une extension** — les cartes des sachets Nexus Night, des
  kits d'avant-première et des tournois. Riftcodex ne les connaît pas, et
  elles portent le dénominateur de l'extension de la saison : sans elles,
  l'app enregistre la carte de booster de même numéro à leur place. Voir
  `promo_cards()`.

Le rapprochement carte → produit Cardmarket est la seule partie délicate :
Cardmarket ne publie pas de numéro de collection, et une carte et ses
variantes (art alternatif, overnumbered, signature) portent le même nom. Dans
une extension, Cardmarket crée toujours la carte de base avant ses variantes :
à nom égal, l'ordre des identifiants suit donc l'ordre des variantes. Vérifié
sur Origins et Spiritforged, où la cote croît avec l'identifiant dans 87
groupes sur 88.
"""

import collections
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request

RIFTCODEX = "https://api.riftcodex.com"
CARDMARKET = "https://downloads.s3.cardmarket.com/productCatalog/productList/products_singles_22.json"
PRICE_GUIDE = "https://downloads.s3.cardmarket.com/productCatalog/priceGuide/price_guide_22.json"
# Le taux du jour (BCE), pour comparer et publier les prix TCGplayer en euros.
EXCHANGE = "https://api.frankfurter.dev/v1/latest?base=USD&symbols=EUR"
# TCGCSV : le miroir libre du catalogue TCGplayer, déjà lu par
# generate_products.py. Seule source des promos numérotés — voir promo_cards().
TCGCSV = "https://tcgcsv.com/tcgplayer"
TCG_CATEGORY = 89
TCG_IMAGE = "https://tcgplayer-cdn.tcgplayer.com/product/{id}_in_1000x1000.jpg"
# Un groupe TCGplayer est repris chaque nuit, et une saison d'événements ajoute
# des promos à une extension déjà sortie : ces fichiers ne se gardent qu'un jour.
DAY = 86400
# Riftcodex refuse le User-Agent par défaut d'urllib (403).
HEADERS = {"User-Agent": "Ripped/1.0 (generate_riftbound.py)"}

CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "riftbound")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT = os.path.join(ROOT, "Ripped", "Models", "Catalog+Riftbound.swift")
CARD_INDEX = os.path.join(ROOT, "Ripped", "Resources", "CardIndexRiftbound.json")
CARD_DETAILS = os.path.join(ROOT, "Ripped", "Resources", "RiftboundCards.json")

# Extensions qui ne s'ouvrent pas en booster : promos (PR, OPP, JDG) et la
# boîte de démarrage Proving Grounds, dont le contenu est fixe. Elles n'ont pas
# d'entrée au catalogue ; leurs cartes numérotées d'après une extension du
# catalogue, elles, rejoignent cette extension — voir promo_cards().
SKIP = {"PR", "OPP", "JDG", "OGS"}

# Les séries de promos dont les cartes portent le numéro d'une extension : les
# sachets Nexus Night, les kits d'avant-première et les prix de tournoi.
# Proving Grounds n'y est pas : sa boîte a sa propre numérotation (« /024 »).
PROMO_SETS = {"PR", "OPP", "JDG"}

# Les paliers de l'app, dans l'ordre d'affichage. Les trois premiers présents
# sont mis en avant, le reste passe derrière « voir plus ».
TIER_ORDER = ["epic", "altArt", "overnumbered", "signature"]

# Raretés de base : un booster en contient toujours, ce ne sont pas des hits.
# La Rare en fait partie — chaque booster en a deux.
BASE_RARITIES = {"Common", "Uncommon", "Rare", "Promo"}

# Visuel de chaque extension : le sachet, tel que photographié pour la
# boutique officielle de Riot (merch.riotgames.com, CDN Sanity du projet
# Riot). Aucune API ne le donne, et la boutique ne le publie qu'en compagnie
# du display : le sachet en est découpé par le CDN lui-même (`rect=`, en
# pixels de l'image source 2560 × 2560). Choisi et cadré à la main — une
# nouvelle extension reste sans visuel (le halo de couleur prend le relais)
# tant qu'elle n'est pas ajoutée ici.
SHOP = "https://cdn.sanity.io/images/dsfx7636/consumer_products_live"
PACK_ART = {
    "OGN": f"{SHOP}/df0a06134808a2c0e5f595cf04eb1e98ef446a78-2560x2560.png?rect=1708,744,722,1204&w=400&fm=png",
    "SFD": f"{SHOP}/84d112ee2796307fd629bf7f603914e5e86ca337-2560x2560.png?rect=624,168,1316,2224&w=400&fm=png",
    "UNL": f"{SHOP}/aa46ce39877fd9798ad45022c5ebc753f9d4e374-2560x2560.png?rect=1710,780,720,1202&w=400&fm=png",
    "VEN": f"{SHOP}/e0a08c2f8d9e931a799617aaf74cb1f89a71e148-2560x2560.png?rect=1720,950,734,1210&w=400&fm=png",
    "RAD": f"{SHOP}/2cad464988d322563ae71a6b28c765e5c54d32ec-2560x2560.png?rect=1714,886,752,1222&w=400&fm=png",
}

# Le visuel du CDN de Riot fait 744 × 1039 en PNG, 1,4 Mo. Redimensionné et
# converti par le CDN lui-même, il tombe à 120 Ko — la définition du `high.png`
# de TCGdex, qui suffit à la carte révélée.
IMAGE_PARAMS = "&w=600&fm=jpg"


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


def get(url, cache_name, max_age=None):
    os.makedirs(CACHE, exist_ok=True)
    cached = os.path.join(CACHE, cache_name)
    if os.path.exists(cached) and (max_age is None
                                   or time.time() - os.path.getmtime(cached) < max_age):
        return json.load(open(cached))
    def load():
        request = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.load(response)
    try:
        data = with_retries(load)
    except Exception as error:                          # noqa: BLE001
        sys.exit(f"  ! échec {url} : {error}")
    json.dump(data, open(cached, "w"))
    return data


def all_cards():
    """Toutes les cartes Riftcodex, page par page, dédoublonnées."""
    cards, page = {}, 1
    while True:
        data = get(f"{RIFTCODEX}/cards?size=100&page={page}", f"cards_{page}.json")
        for card in data["items"]:
            # Vendetta liste des doublons, et l'un des deux est souvent
            # incomplet : 25 overnumbered n'ont l'indicateur que sur l'un, et
            # « Rogue Assassin » y perd son « Akali - ». On garde les
            # indicateurs des deux, et le nom le plus complet.
            known = cards.get(card["riftbound_id"])
            if known:
                for flag, value in known["metadata"].items():
                    if value is True:
                        card["metadata"][flag] = True
                if len(known["name"]) > len(card["name"]):
                    card["name"] = known["name"]
            cards[card["riftbound_id"]] = card
        if page >= data["pages"]:
            return list(cards.values())
        page += 1


def card_key(card):
    """La clé de la carte dans son extension, telle que l'app la normalise.

    `unl-116a-219` → `116A`, `ogn-007-298` → `7`, `unl-229*-219` → `229*`,
    `ven-sp4-006` → `SP4`. Mêmes règles que `CardIndex.normalize` côté Swift :
    zéros de tête retirés du nombre, suffixe en capitales.
    """
    middle = card["riftbound_id"].split("-")[1].upper()
    match = re.fullmatch(r"(\d+)(.*)", middle)
    if not match:
        return middle                     # SP4, R06, T03 : gardés tels quels
    digits, suffix = match.groups()
    return (digits.lstrip("0") or "0") + suffix


def tier_of(card):
    """Le palier de l'app, ou None pour une carte de base.

    Les indicateurs priment sur le libellé : Riftcodex classe les variantes en
    « Showcase » sur Origins et Spiritforged, mais en « Rare » ou « Epic » sur
    Unleashed et Vendetta. Le libellé seul rangerait un art alternatif
    d'Unleashed parmi les communes.
    """
    flags = card["metadata"]
    if flags["signature"]:
        return "signature"
    if flags["overnumbered"] or beyond_count(card):
        return "overnumbered"
    if flags["alternate_art"]:
        return "altArt"
    rarity = card["classification"]["rarity"]
    if rarity == "Showcase":
        return "altArt"
    if rarity == "Epic":
        return "epic"
    return None


def beyond_count(card):
    """Le numéro dépasse-t-il le total imprimé (`ven-187-166`) ?

    C'est la définition même d'une overnumbered, et Riftcodex n'en pose pas
    toujours l'indicateur : Ambessa 187/166 sortait en simple Épique, et
    Baron Nashor 238/219 aussi. Les signatures, au-delà du total elles
    aussi, sont reconnues avant.
    """
    match = re.fullmatch(r"[a-z]+-(\d+)[a-z]?-(\d+)", card["riftbound_id"])
    return bool(match) and int(match.group(1)) > int(match.group(2))


def creation_order(card):
    """L'ordre dans lequel Cardmarket crée une carte et ses variantes : la
    base d'abord, puis les variantes, et à palier égal les numéros chiffrés
    avant les spéciaux (`SP3`) — créés le lendemain sur Radiance. Triés au
    numéro, les spéciaux passaient devant (`SP3` → 0) et Evelynn 109A
    prenait la cote de la SP3, et inversement."""
    key = card.get("key") or card_key(card)
    return (variant_rank(card), not key[:1].isdigit(), card["collector_number"], card["riftbound_id"])


def variant_rank(card):
    """Ordre de création des variantes chez Cardmarket : la base d'abord."""
    return TIER_ORDER.index(tier_of(card)) if tier_of(card) in TIER_ORDER[1:] else 0


def normalized_name(name):
    """« Vi - Piltover Enforcer (Signature) » et « Vi, Piltover Enforcer »
    désignent la même carte : Cardmarket sépare au virgule, Riftcodex au tiret,
    et seul Riftcodex précise la variante."""
    name = re.sub(r"\s*\((Alternate Art|Overnumbered|Signature|Showcase|Starter)[^)]*\)", "", name)
    name = name.replace(" - ", ", ")
    name = unicodedata.normalize("NFKD", name).lower()
    return re.sub(r"[^a-z0-9]", "", name)


def display_name(name):
    """Le nom affiché dans l'app, sans la variante : le palier la dit déjà."""
    return re.sub(r"\s*\((Alternate Art|Overnumbered|Signature)\)", "", name)


def cardmarket_expansion(set_info, cards, products):
    """L'extension Cardmarket d'un set : celle que donne Riftcodex, ou à défaut
    celle qui partage le plus de noms de cartes avec lui."""
    declared = set_info.get("cardmarket_id")
    if isinstance(declared, str) and declared.isdigit():
        return int(declared)
    names = {normalized_name(c["name"]) for c in cards}
    by_expansion = collections.defaultdict(set)
    for product in products:
        by_expansion[product["idExpansion"]].add(normalized_name(product["name"]))
    best = max(by_expansion, key=lambda e: len(names & by_expansion[e]))
    return best


class Prices:
    """Les prix des deux marchés, pour vérifier et départager les liens.

    Cardmarket ne dit pas quel produit est quelle variante, et l'ordre de
    création ne suffit pas toujours : sur Spiritforged et Unleashed, il a créé
    les runes d'art alternatif **avant** les runes de base. Mais une rune de
    base vaut 0,10 € et sa variante 5 € : le prix, lui, ne trompe pas.
    TCGplayer donne le prix de chaque carte, numéro compris ; Cardmarket celui
    de chaque produit. Une carte se relie au produit dont le prix est le sien.
    """

    # Une carte et son produit valent le même prix à ce facteur près.
    CLOSE = 2.5
    # Le meilleur candidat doit l'emporter sur le suivant de ce facteur.
    CLEAR = 2.0
    # Un lien par ordre de création est démenti au-delà de ce facteur, sur une
    # carte d'au moins ce prix (en euros) : en dessous, l'écart entre une cote
    # normale et une cote foil suffit à le dépasser.
    WRONG, WORTH = 5.0, 3.0

    def __init__(self):
        guide = get(PRICE_GUIDE, "cardmarket_price_guide.json", max_age=DAY)["priceGuides"]
        self.guide = {line["idProduct"]: line for line in guide}
        self.tcg = {}
        self.rate = None
        try:
            request = urllib.request.Request(EXCHANGE, headers=HEADERS)
            with urllib.request.urlopen(request, timeout=30) as response:
                self.rate = (json.load(response).get("rates") or {}).get("EUR")
        except Exception as error:                      # noqa: BLE001
            print(f"  taux USD→EUR indisponible ({error}) : pas de prix TCGplayer publié aujourd'hui.")

    def add_group(self, group_id):
        """Charge les prix d'un groupe TCGplayer."""
        lines = get(f"{TCGCSV}/{TCG_CATEGORY}/{group_id}/prices",
                    f"tcg_prices_{group_id}.json", max_age=DAY)["results"]
        for line in lines:
            price = line.get("marketPrice") or line.get("midPrice")
            if price:
                self.tcg.setdefault(line["productId"], {})[line["subTypeName"]] = price

    @staticmethod
    def foil(tier):
        """Les variantes ne se vendent qu'en foil : c'est leur cote, comme dans l'app."""
        return tier not in (None, "base", "epic")

    def of_card(self, card, tier=None):
        """Le prix TCGplayer d'une carte, en euros, ou None."""
        lines = self.tcg.get(card.get("created"), {})
        tier = tier if tier is not None else tier_of(card)
        order = ("Foil", "Normal") if self.foil(tier) else ("Normal", "Foil")
        price = next((lines[k] for k in order if lines.get(k)), None)
        return price * (self.rate or 0.92) if price else None

    def of_product(self, product_id, tier):
        """La cote Cardmarket d'un produit, telle que l'app l'affichera
        (`CardmarketPriceGuide.Entry.price(foil:)`), ou None."""
        line = self.guide.get(product_id)
        if not line:
            return None
        def first(*fields):
            return next((line[f] for f in fields if line.get(f)), None)
        normal, foiled = first("trend", "avg"), first("trend-foil", "avg-foil")
        market = (foiled or normal) if self.foil(tier) else (normal or foiled)
        return market or first("low")

    @staticmethod
    def gap(a, b):
        return max(a, b) / min(a, b)

    def contradicts(self, pairs):
        """Un des liens est-il démenti par les prix ?"""
        for card, product in pairs:
            mine, theirs = self.of_card(card), self.of_product(product["idProduct"], tier_of(card))
            if mine and theirs and max(mine, theirs) >= self.WORTH and self.gap(mine, theirs) > self.WRONG:
                return True
        return False

    def match(self, group, candidates):
        """Chaque carte au produit de son prix, quand il se distingue
        clairement des autres. Rend {riftbound_id: idProduct}."""
        options = []
        for card in group:
            mine = self.of_card(card)
            if not mine:
                continue
            gaps = sorted((self.gap(mine, theirs), product["idProduct"])
                          for product in candidates
                          if (theirs := self.of_product(product["idProduct"], tier_of(card))))
            if not gaps or gaps[0][0] > self.CLOSE:
                continue
            if len(gaps) > 1 and gaps[1][0] < gaps[0][0] * self.CLEAR:
                continue                # deux produits au même prix : rien ne tranche
            options.append((gaps[0][0], card["riftbound_id"], gaps[0][1]))
        matched, taken = {}, set()
        for _, card_id, product_id in sorted(options):
            if product_id not in taken:
                matched[card_id] = product_id
                taken.add(product_id)
        return matched


def match_products(cards, products, prices=None):
    """carte → idProduct Cardmarket, à nom égal dans l'ordre des variantes.

    Un groupe dont les effectifs diffèrent des deux côtés est ambigu : seule sa
    carte de base est reliée, au plus petit identifiant. Mieux vaut une variante
    sans cote qu'une variante affichée au prix de sa version commune.

    Avec les prix (`Prices`), un groupe ambigu se relie au prix là où il
    tranche, et la règle de la carte de base ne sert plus qu'à défaut. Un
    groupe relié dans l'ordre n'est refait au prix que si les prix le
    démentent **et** proposent pour toutes ses cartes une autre répartition.

    Une exception, quand les cartes savent quand elles ont été saisies
    (`created`, l'identifiant TCGplayer) : si celles en trop sont les
    dernières venues, toutes après les autres, c'est que Cardmarket ne les a
    pas encore créées. Les autres se relient dans l'ordre. Ce sont les runes
    R01b à R06b de Radiance, ajoutées trois semaines après la sortie : sans
    cette règle, les R01a à R06a restaient sans cote.
    """
    groups = collections.defaultdict(list)
    for product in products:
        groups[normalized_name(product["name"])].append(product)

    matched, ambiguous = {}, 0
    by_name = collections.defaultdict(list)
    for card in cards:
        by_name[normalized_name(card["name"])].append(card)

    for name, group in by_name.items():
        group.sort(key=creation_order)
        candidates = sorted(groups.get(name, []), key=lambda p: p["idProduct"])
        if not candidates:
            continue
        in_order = None
        if len(candidates) == len(group) or added_later(group[len(candidates):], group[:len(candidates)]):
            in_order = list(zip(group, candidates))
        if in_order:
            # Le prix ne sert qu'à choisir entre deux répartitions : un lien
            # sans autre possible reste, même si les deux marchés divergent
            # (une Épique d'Origins : 18,54 € ici, 2,34 € chez TCGplayer).
            by_price = prices.match(group, candidates) if prices else {}
            order = {c["riftbound_id"]: p["idProduct"] for c, p in in_order}
            if (len(by_price) == len(group) and by_price != order
                    and prices.contradicts(in_order)):
                order = by_price
            matched.update(order)
            continue
        ambiguous += 1
        by_price = prices.match(group, candidates) if prices else {}
        matched.update(by_price)
        base = [c for c in group if variant_rank(c) == 0]
        if (len(base) == 1 and base[0]["riftbound_id"] not in by_price
                and not (prices and prices.of_card(base[0]))
                and candidates[0]["idProduct"] not in by_price.values()):
            matched[base[0]["riftbound_id"]] = candidates[0]["idProduct"]
    return matched, ambiguous


def added_later(surplus, kept):
    """Les cartes en trop sont-elles toutes arrivées après les autres ?"""
    if not surplus or not kept or any("created" not in c for c in surplus + kept):
        return False
    return min(c["created"] for c in surplus) > max(c["created"] for c in kept)


def link_pending_cards(read):
    """Relie à Cardmarket les cartes que TCGplayer a saisies avant Riftcodex
    (`riftbound_cards_of` de generate_products.py) : pose `cm` dans leurs
    fiches, et rend le nombre de cartes reliées.

    Sans ce lien, l'app n'a aucune cote à leur donner : Radiance, sortie le
    23 octobre 2026, n'en avait encore aucune le 8 novembre, Riftcodex ne
    l'ayant toujours pas saisie.

    Le rapprochement est celui de `match_products`, sur des cartes mises à la
    forme de Riftcodex : même nom, variantes dans l'ordre de création, et un
    groupe ambigu ne relie que sa carte de base. L'extension Cardmarket est
    celle qui partage le plus de noms avec les cartes — à condition d'en
    partager au moins la moitié : avant que Cardmarket crée l'extension, la
    plus proche n'est qu'une autre, avec quelques réimpressions, et ses prix
    seraient faux.
    """
    products = get(CARDMARKET, "cardmarket_products.json", max_age=DAY)["products"]
    cards = []
    for key, detail in read["details"].items():
        tier = read["index"].get(key, "base")
        digits = re.match(r"(\d*)(.*)", key)
        created = re.search(r"/product/(\d+)_", detail.get("i", ""))
        cards.append({
            "name": detail["n"],
            "riftbound_id": key,
            "key": key,
            "collector_number": (int(digits.group(1) or 0), digits.group(2)),
            "metadata": {"signature": tier == "signature",
                         "overnumbered": tier == "overnumbered",
                         "alternate_art": tier == "altArt"},
            "classification": {"rarity": "Epic" if tier == "epic" else detail.get("r", "Common")},
            **({"created": int(created.group(1))} if created else {}),
        })
    if not cards:
        return 0
    expansion = cardmarket_expansion({}, cards, products)
    names = {normalized_name(c["name"]) for c in cards}
    shared = names & {normalized_name(p["name"]) for p in products if p["idExpansion"] == expansion}
    if len(shared) * 2 < len(names):
        return 0
    matched, _ = match_products(cards, [p for p in products if p["idExpansion"] == expansion])
    for key, product in matched.items():
        read["details"][key]["cm"] = product
    return len(matched)


def promo_name(name):
    """Le nom d'un promo, réduit à ce qui l'identifie chez Cardmarket.

    Cardmarket range les promos dans des extensions à part et ne dit pas d'où
    ils viennent ; TCGplayer, lui, précise le tirage entre parenthèses
    (« (Vendetta) », « (Champion) », « (R01b) »). On enlève tout cela avant de
    comparer, puis on applique les mêmes règles que pour les cartes de booster.
    """
    name = re.sub(r"\s*\((Promo|Champion|Top 8|GG EZ|R0\d[a-c]|"
                  r"Origins|Spiritforged|Unleashed|Vendetta)\)", "", name)
    return normalized_name(name)


def promo_tier(name, rarity):
    """Le palier de l'app pour un promo, ou None pour une carte de base.

    Riftcodex ne connaît pas ces cartes : il n'y a donc ni indicateur
    `alternate_art` ni `signature` à lire, seulement la rareté TCGplayer et le
    tirage que son nom précise. « Promo » n'est pas un palier — c'est la rareté
    que TCGplayer donne à tout prix de tournoi, quelle que soit la carte.
    """
    for marker, tier in (("Signature", "signature"),
                         ("Overnumbered", "overnumbered"),
                         ("Alternate Art", "altArt")):
        if f"({marker}" in name:
            return tier
    if rarity == "Showcase":
        return "altArt"
    if rarity == "Epic":
        return "epic"
    return None


# Les variantes qu'un nom de produit TCGplayer annonce explicitement.
TCG_MARKERS = (("Signature", "signature"), ("Overnumbered", "overnumbered"),
               ("Alternate Art", "altArt"))
# Sous ce nombre de cartes au même total imprimé, un groupe TCGplayer n'est
# pas une extension de boosters : bundles, coffrets, Proving Grounds.
MIN_BOOSTER_CARDS = 100


def tcgplayer_groups():
    """Les groupes TCGplayer Riftbound, par abréviation (« VEN »)."""
    groups = get(f"{TCGCSV}/{TCG_CATEGORY}/groups", "tcg_groups.json", max_age=DAY)["results"]
    return {(g["abbreviation"] or "").upper(): g for g in groups if g.get("abbreviation")}


def tcgplayer_cards(group):
    """Les cartes d'un groupe TCGplayer, à la forme des cartes Riftcodex.

    TCGplayer saisit une extension en entier et dès sa sortie ; Riftcodex en
    oublie : les 9 signatures de Vendetta, Radiance tout entière. Ces cartes
    comblent ses trous (voir `complete_from_tcgplayer`). Le nom garde ses
    marques de variante, que `normalized_name` retire pour le rapprochement
    avec Cardmarket ; `created`, l'identifiant TCGplayer, dit dans quel ordre
    elles ont été saisies.
    """
    products = get(f"{TCGCSV}/{TCG_CATEGORY}/{group['groupId']}/products",
                   f"tcg_products_{group['groupId']}.json", max_age=DAY)["results"]
    cards, totals = {}, collections.Counter()
    for product in products:
        fields = {e["name"]: e["value"] for e in product.get("extendedData") or []}
        printed = (fields.get("Number") or "").strip()
        if not printed or "//" in printed or "//" in product["name"]:
            continue                    # un produit scellé, un jeton
        number, _, total = printed.partition("/")
        number = number.strip().lower()
        if total.strip().isdigit():
            totals[int(total)] += 1
        variants = " ".join(re.findall(r"\(([^)]*)\)", product["name"]))
        flags = {flag: False for flag in ("signature", "overnumbered", "alternate_art")}
        for marker, tier in TCG_MARKERS:
            if marker in variants:
                flags[{"altArt": "alternate_art"}.get(tier, tier)] = True
        rarity = fields.get("Rarity") or "Common"
        digits = re.match(r"(\d*)", number).group(1)
        card = {
            "riftbound_id": f"{(group['abbreviation'] or '').lower()}-{number}-{total.strip() or '0'}",
            # « Fury Rune (R01a) » : seules les marques de variante restent.
            "name": re.sub(r"\s*\((?!Alternate Art|Overnumbered|Signature)[^)]*\)", "", product["name"]).strip(),
            "collector_number": int(digits) if digits else 0,
            "metadata": flags,
            "classification": {"rarity": rarity},
            "media": {},
            "image": TCG_IMAGE.format(id=product["productId"]),
            "created": product["productId"],
        }
        cards.setdefault(card_key(card), card)     # le premier trouvé gagne
    return cards, totals


def complete_from_tcgplayer(set_cards, tcg):
    """Ajoute aux cartes Riftcodex d'une extension celles qu'il n'a pas, et
    reprend les variantes que TCGplayer nomme et que Riftcodex a manquées.

    Seuls les **hits** s'ajoutent. Le groupe TCGplayer d'une extension range
    aussi des promos — les runes R01b et R01c des soirées Nexus, la
    rune 007b/298 d'Origins — qui ne sortent pas du booster : ajoutées, elles
    rendaient ambigus les groupes de même nom, et les runes d'Origins y
    perdaient leur cote.

    Une carte connue des deux garde sa fiche Riftcodex, mais prend les
    indicateurs que le nom TCGplayer annonce (« (Overnumbered) ») et son
    identifiant TCGplayer, qui date sa saisie. Rend le nombre de cartes
    ajoutées et de paliers corrigés.
    """
    known = {card_key(c): c for c in set_cards}
    added = fixed = 0
    for key, extra in tcg.items():
        card = known.get(key)
        if card is None:
            if tier_of(extra) and extra["classification"]["rarity"] != "Promo":
                set_cards.append(extra)
                added += 1
            continue
        card["created"] = extra["created"]
        # TCGplayer nomme comme Cardmarket (« Kennen, Heart of the Tempest ») ;
        # Riftcodex perd parfois le champion (« Defender of Tomorrow ») ou en
        # ajoute (« Yordle, Kennen - … ») : la carte ne trouvait plus son
        # produit Cardmarket.
        if normalized_name(extra["name"]) != normalized_name(card["name"]):
            card["name"] = extra["name"]
        before = tier_of(card)
        for flag, value in extra["metadata"].items():
            if value:
                card["metadata"][flag] = True
        if tier_of(card) != before:
            fixed += 1
    return added, fixed


def promo_cards(denominators, index, details, cardmarket, tiers, prices=None):
    """Verse dans leur extension d'accueil les promos qui portent son numéro.

    Un promo Riftbound n'est pas tiré d'un booster — sachets Nexus Night, kits
    d'avant-première, prix de tournoi — mais il porte le **dénominateur de
    l'extension de la saison** (« 069b/166 »), et c'est tout ce que l'app lit
    au scan. Sans lui dans l'index, le repli de `CardIndex.resolveKey` sur la
    souche enregistre la carte de booster de même numéro à sa place, avec sa
    cote : une Mel promo passait pour la Mel du booster.

    Ne sont versées que les cartes dont la clé **manque** à l'extension. Les
    autres promos reprennent tel quel le numéro d'une carte de booster (le
    sachet Nexus Night est fait aux trois quarts de communes réimprimées) :
    rien ne les distingue à la lecture, et les confondre est sans conséquence.

    Riftcodex ignore ces cartes — aucun de ses promos ne porte un dénominateur
    Vendetta —, d'où le détour par TCGplayer, qui donne le numéro imprimé, la
    rareté et un visuel. Le lien vers Cardmarket, lui, n'aboutit que pour un nom
    unique dans ses extensions de promos : les six runes d'une saison y portent
    le même, et mieux vaut pas de cote qu'une cote prise à une autre carte.
    """
    groups = get(f"{TCGCSV}/{TCG_CATEGORY}/groups", "tcg_groups.json", max_age=DAY)["results"]
    by_name = collections.defaultdict(list)
    for product in cardmarket:
        by_name[promo_name(product["name"])].append(product)

    added = linked = 0
    # Les groupes de promos d'abord, puis tous les autres : TCGplayer range
    # aussi des promos ailleurs, et les déplace. La rune 007b/298 a rejoint le
    # groupe d'Origins, le Teemo 263a/298 celui des bundles — et l'index les
    # avait perdus. Seuls les numéros absents de l'extension sont versés.
    groups = sorted(groups, key=lambda g: (g["abbreviation"] or "").upper() not in PROMO_SETS)
    for group in groups:
        products = get(f"{TCGCSV}/{TCG_CATEGORY}/{group['groupId']}/products",
                       f"tcg_products_{group['groupId']}.json", max_age=DAY)["results"]
        for product in products:
            fields = {e["name"]: e["value"] for e in product.get("extendedData", [])}
            printed = re.fullmatch(r"\s*(\d+)([A-Za-z*]?)\s*/\s*(\d+)\s*", fields.get("Number") or "")
            if not printed:
                continue                # une rune (« R01b »), un jeton : pas de numéro d'extension
            digits, suffix, total = printed.groups()
            code = denominators.get(int(total))
            if not code:
                continue                # le dénominateur d'une extension hors catalogue
            key = (digits.lstrip("0") or "0") + suffix.upper()
            if key in index[code]:
                continue                # le numéro d'une carte de booster : déjà connu
            name, rarity = product["name"], fields.get("Rarity")
            tier = promo_tier(name, rarity)
            if tier and tier not in tiers[code]:
                # Le palier n'est annoncé par aucune carte du booster : l'app ne
                # l'afficherait pas pour cette extension.
                print(f"  ! {code} {key} : palier {tier} absent du booster — versé en base")
                tier = None
            index[code][key] = tier or "base"
            # Le tirage est la seule chose qui distingue ce promo de la carte de
            # booster du même nom : il se dit dans le nom, faute d'un palier.
            label = re.sub(r"\s*\((?!Promo)[A-Z]\)$", "", display_name(name))   # « Fury Rune (B) »
            promo = rarity == "Promo" or (group["abbreviation"] or "").upper() in PROMO_SETS
            entry = {"n": label if "Promo" in label or not promo else f"{label} (Promo)",
                     "r": rarity or "Promo",
                     "i": TCG_IMAGE.format(id=product["productId"])}
            candidates = by_name.get(promo_name(name), [])
            if len(candidates) == 1:
                entry["cm"] = candidates[0]["idProduct"]
                linked += 1
            elif prices and prices.rate:
                prices.add_group(group["groupId"])
                fallback = prices.of_card({"created": product["productId"]}, tier or "base")
                if fallback:
                    entry["p"] = round(fallback, 2)
            details[code][key] = entry
            added += 1
    return added, linked


def swift_string(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def main():
    print("Catalogue Riftbound → Swift")
    sets = get(f"{RIFTCODEX}/sets?size=100", "sets.json")["items"]
    cards = all_cards()
    products = get(CARDMARKET, "cardmarket_products.json")["products"]
    print(f"  {len(cards)} cartes Riftcodex, {len(products)} produits Cardmarket")

    tcg_groups = tcgplayer_groups()
    prices = Prices()
    # Une extension que Riftcodex ne liste pas encore — Radiance, deux mois
    # après sa sortie — se lit tout entière chez TCGplayer, dès qu'elle est
    # sortie et qu'elle a l'effectif d'une extension de boosters.
    listed = {s["set_id"] for s in sets}
    today = time.strftime("%Y-%m-%d")
    for code, group in sorted(tcg_groups.items()):
        if code in listed or code in SKIP or (group.get("publishedOn") or "9")[:10] > today:
            continue
        tcg, totals = tcgplayer_cards(group)
        if not totals or totals.most_common(1)[0][1] < MIN_BOOSTER_CARDS:
            continue
        sets.append({"set_id": code, "name": group["name"],
                     "published_on": group["publishedOn"], "tcgplayer_only": True})
        cards += [dict(c, set={"set_id": code}) for c in tcg.values()]

    entries, index, details = [], {}, {}
    # De quoi verser ensuite les promos : le dénominateur imprimé de chaque
    # extension, ses paliers, et les extensions Cardmarket déjà prises.
    denominators, set_tiers, booster_expansions = {}, {}, set()
    for set_info in sets:
        code = set_info["set_id"]
        if code in SKIP:
            continue
        set_cards = [c for c in cards if c["set"]["set_id"] == code]
        if not set_cards:
            continue
        added = fixed = 0
        if code in tcg_groups and not set_info.get("tcgplayer_only"):
            added, fixed = complete_from_tcgplayer(set_cards, tcgplayer_cards(tcg_groups[code])[0])
        if code in tcg_groups:
            prices.add_group(tcg_groups[code]["groupId"])

        expansion = cardmarket_expansion(set_info, set_cards, products)
        matched, ambiguous = match_products(
            set_cards, [p for p in products if p["idExpansion"] == expansion], prices)

        tiers, by_key, card_details = set(), {}, {}
        for card in set_cards:
            key = card_key(card)
            tier = tier_of(card)
            if tier:
                tiers.add(tier)
            by_key[key] = tier or "base"
            entry = {"n": display_name(card["name"]), "r": card["classification"]["rarity"]}
            image = (card.get("media") or {}).get("image_url")
            if image:
                entry["i"] = image + IMAGE_PARAMS
            elif card.get("image"):
                entry["i"] = card["image"]
            if card["riftbound_id"] in matched:
                entry["cm"] = matched[card["riftbound_id"]]
            # Sans cote Cardmarket, le prix TCGplayer du jour, en euros : les
            # runes R01b de Radiance n'existent pas encore chez Cardmarket.
            # L'app ne le lit qu'à défaut de la cote Cardmarket (1.0.2).
            if prices.rate and not (entry.get("cm") and prices.of_product(entry["cm"], tier)):
                fallback = prices.of_card(card, tier or "base")
                if fallback:
                    entry["p"] = round(fallback, 2)
            card_details[key] = entry
        index[code] = by_key
        details[code] = card_details

        # Le total imprimé (« /298 ») : le plus fréquent des suffixes d'identifiant.
        totals = collections.Counter(c["riftbound_id"].rsplit("-", 1)[-1] for c in set_cards
                                     if c["riftbound_id"].rsplit("-", 1)[-1] != "0")
        printed = int(next(t for t, _ in totals.most_common() if t.isdigit()))
        denominators[printed] = code
        set_tiers[code] = tiers
        booster_expansions.add(expansion)

        ordered = [t for t in TIER_ORDER if t in tiers]
        entries.append({
            "code": code,
            "name": set_info["name"],
            "release": (set_info.get("published_on") or "")[:10],
            "cards": printed,
            "main": ordered[:3],
            "more": ordered[3:],
        })
        priced = sum(1 for c in set_cards if c["riftbound_id"] in matched)
        fallbacks = sum(1 for e in card_details.values() if "p" in e)
        source = ("TCGplayer seul" if set_info.get("tcgplayer_only") else
                  f"{added} reprises de TCGplayer, {fixed} paliers corrigés")
        source += f" · {fallbacks} prix TCGplayer de repli"
        print(f"    {code:4} {set_info['name']:14} {len(set_cards):4} cartes · "
              f"Cardmarket {expansion} · {priced} reliées, {ambiguous} groupes ambigus · {source}")

    promos, linked = promo_cards(denominators, index, details,
                                 [p for p in products
                                  if p["idExpansion"] not in booster_expansions],
                                 set_tiers, prices)
    print(f"  {promos} promos numérotés versés dans leur extension d'accueil, "
          f"{linked} reliés à Cardmarket")

    entries.sort(key=lambda e: e["release"], reverse=True)
    years = [e["release"][:4] for e in entries if e["release"]]
    span = f"{min(years)} → {max(years)}" if years else ""

    lines = [
        "// Généré par Scripts/generate_riftbound.py — ne pas modifier à la main.",
        "// Source : Riftcodex (api.riftcodex.com) et catalogue Cardmarket, sans clé.",
        f"// Régénéré le {time.strftime('%Y-%m-%d')} · {len(entries)} extensions.",
        "",
        "import Foundation",
        "",
        "extension Catalog {",
        "",
        "    static let riftboundSeries: [PackSeries] = [",
        f"        PackSeries(id: \"RB\", label: \"Riftbound\", years: {swift_string(span)}, license: .riftbound),",
        "    ]",
        "",
        "    static let riftboundExtensions: [PackExtension] = [",
    ]
    for e in entries:
        lines.append(
            f"        PackExtension(code: {swift_string(e['code'])}, "
            f"name: {swift_string(e['name'])}, "
            f"series: \"RB\", "
            f"releaseDate: {swift_string(e['release'])}, "
            f"cardCount: {e['cards']}, "
            f"logoURL: {swift_string(PACK_ART.get(e['code'], ''))}, "
            f"mainRarities: [{', '.join('.' + t for t in e['main'])}], "
            f"moreRarities: [{', '.join('.' + t for t in e['more'])}], "
            f"license: .riftbound),"
        )
    lines += ["    ]", "}", ""]
    with open(OUTPUT, "w") as handle:
        handle.write("\n".join(lines))

    json.dump(index, open(CARD_INDEX, "w"), separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    json.dump(details, open(CARD_DETAILS, "w"), separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    for path in (CARD_INDEX, CARD_DETAILS):
        print(f"  {os.path.relpath(path, ROOT)} ({os.path.getsize(path) / 1024:.0f} Ko)")
    print(f"  {len(entries)} extensions écrites dans {os.path.relpath(OUTPUT, ROOT)}")
    missing = [e["code"] for e in entries if e["code"] not in PACK_ART]
    if missing:
        print(f"  ! sans visuel de sachet : {', '.join(missing)} — à ajouter dans PACK_ART")


if __name__ == "__main__":
    main()
