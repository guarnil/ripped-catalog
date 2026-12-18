#!/usr/bin/env python3
"""Qui est sur chaque hit : les cases de l'écran Collection.

    python3 Scripts/generate_collection.py

À lancer après generate_catalog.py, generate_riftbound.py, generate_onepiece.py
et generate_products.py, dont il lit les fichiers. Il écrit
`Ripped/Resources/Collection.json`, jeu par jeu :

- `groups`  : les chapitres — générations, régions de Runeterra, équipages ;
- `entries` : les cases — une espèce ou une forme régionale, un champion, un
  personnage ;
- `cards`   : extension → numéro → cases que cette carte remplit. **Tous les
  hits y sont**, même ceux qui n'en remplissent aucune (un Dresseur) : leur
  liste est vide, et l'app sait alors qu'il n'y a rien à deviner.

Une case qu'aucune carte ne cite n'a pas encore de hit : l'app la montre, mais
ne la compte pas dans le total.
"""

import glob
import json
import os
import re
import sys
import unicodedata
import urllib.request
from collections import Counter, defaultdict

from generate_catalog import with_retries

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESOURCES = os.path.join(ROOT, "Ripped", "Resources")
CACHE = os.path.join(HERE, ".cache")
OUTPUT = os.path.join(RESOURCES, "Collection.json")


def resource(name):
    path = os.path.join(RESOURCES, name)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def simplify(text):
    """Minuscules, sans accents ni ponctuation. Les signes ♀ et ♂ restent :
    ce sont eux qui distinguent les deux Nidoran."""
    folded = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in folded if c.isalnum() or c in "♀♂")


def words(text):
    return [w for w in (simplify(p) for p in re.split(r"[^\w♀♂.:]+", text)) if w]


def index_with_pending(name, license):
    """L'index de rareté, complété des cartes lues chez TCGplayer avant que le
    catalogue de cartes ne les connaisse."""
    index = {code: dict(cards) for code, cards in resource(name).items()}
    for code, read in resource("PendingCards.json").items():
        if read.get("license", "pokemon") == license:
            known = index.setdefault(code, {})
            for number, tier in read.get("index", {}).items():
                known.setdefault(number, tier)
    return index


def hits(index):
    for code, cards in index.items():
        for number, tier in cards.items():
            if tier != "base":
                yield code, number


# MARK: Pokémon

GENERATIONS = {1: "Kanto", 2: "Johto", 3: "Hoenn", 4: "Sinnoh", 5: "Unys",
               6: "Kalos", 7: "Alola", 8: "Galar et Hisui", 9: "Paldea"}


def dex_numbers(code):
    """Numéro de carte → numéros du Pokédex, d'après TCGdex. Un Dresseur ou une
    Énergie n'en a pas : c'est ce qui les écarte, leur nom citant parfois un
    Pokémon (« Fossile de Kabuto »)."""
    path = os.path.join(CACHE, "dex", f"{code}.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    set_id = code.lower()
    query = {"query": '{ cards(filters:{id:"%s-"}, pagination:{page:1, itemsPerPage:600}) '
                      '{ id localId category dexId } }' % set_id}
    request = urllib.request.Request("https://api.tcgdex.net/v2/graphql",
                                     data=json.dumps(query).encode(),
                                     headers={"Content-Type": "application/json"})

    def load():
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.load(response)
    try:
        cards = with_retries(load)["data"]["cards"] or []
    except Exception as error:                          # noqa: BLE001
        print(f"  ! cartes indisponibles pour {set_id} : {error}", file=sys.stderr)
        return {}
    numbers = {}
    for card in cards:
        if card["id"].rsplit("-", 1)[0].lower() != set_id:
            continue
        key = re.sub(r"^0+(?=\d)", "", card["localId"])
        numbers[key] = {"pokemon": card["category"] == "Pokemon", "dex": card["dexId"] or []}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(numbers, f)
    return numbers


def pokemon():
    with open(os.path.join(HERE, "PokemonSpecies.json"), encoding="utf-8") as f:
        species = json.load(f)
    known = {c["id"] for c in species}
    by_name = {simplify(c["n"]): c["id"] for c in species if "-" not in c["id"]}
    longest = max(len(words(c["n"])) for c in species)
    regions = {"alola": "alola", "galar": "galar", "hisui": "hisui", "paldea": "paldea"}

    def named(name):
        """Les espèces citées par un nom de carte : le plus long nom d'abord,
        pour que « Mewtwo » ne donne pas Mew, ni « M. Mime » rien."""
        found, parts, i = [], words(name), 0
        while i < len(parts):
            for size in range(longest, 0, -1):
                match = by_name.get("".join(parts[i:i + size]))
                if match and i + size <= len(parts):
                    found.append(match)
                    i += size
                    break
            else:
                i += 1
        return found

    def with_form(ids, name):
        region = next((r for w in words(name) for r in regions if w == r), None)
        return [f"{i}-{region}" if region and f"{i}-{region}" in known else i for i in ids]

    names = resource("CardNames.json")
    cards, guessed, lost = defaultdict(dict), 0, []
    index = index_with_pending("CardIndex.json", "pokemon")
    provisional = set(resource("PendingCards.json")) - set(resource("CardIndex.json"))
    for code, number in hits(index):
        # Une extension que TCGdex ignore encore : ses cartes restent hors de la
        # table, et l'app se rabat sur le nom quand elle en a un.
        if code in provisional:
            continue
        name = names.get(code, {}).get(number, "")
        # Une carte de galerie (« GG41 ») vit chez TCGdex dans le set de sa
        # galerie, « SWSH12.5GG » : voir GALLERY_SUFFIXES dans generate_catalog.py.
        gallery = number[:2] if number[:2] in ("TG", "GG") else ""
        card = dex_numbers(code + gallery).get(number)
        if card is None:
            found = named(name)
        elif not card["pokemon"]:
            found = []
        else:
            # Le nom d'abord : lui seul cite tous les Pokémon d'un duo. Le
            # numéro de Pokédex prend le relais quand il n'est pas reconnu.
            found = named(name)
            numbers = [str(d) for d in card["dex"] if str(d) in known]
            if not found:
                found, guessed = numbers, guessed + bool(numbers)
                if not found:
                    lost.append(f"{code} {number} {name}")
            elif numbers and not set(found) & set(numbers):
                print(f"  · {code} {number} « {name} » : nom → {found}, TCGdex → {numbers}")
        cards[code][number] = list(dict.fromkeys(with_form(found, name)))
    if lost:
        print(f"  · {len(lost)} Pokémon sans case : {lost[:12]}")
    if guessed:
        print(f"  · {guessed} cartes reconnues à leur seul numéro de Pokédex")

    ordinal = lambda n: "1re" if n == 1 else f"{n}e"     # noqa: E731
    return {"groups": [{"id": str(g), "short": f"Gen {g}", "label": f"{ordinal(g)} génération", "sub": s}
                       for g, s in GENERATIONS.items()],
            "entries": [{"id": c["id"], "n": c["n"], "no": c["no"], "g": str(c["g"])} for c in species],
            "cards": cards}


# MARK: Riftbound

REGIONS = {"Bandle City": "Bandle", "Bilgewater": "Bilgewater", "Demacia": "Demacia",
           "Freljord": "Freljord", "Ionia": "Ionia", "Ixtal": "Ixtal", "Mount Targon": "Mont Targon",
           "Noxus": "Noxus", "Piltover": "Piltover", "Shadow Isles": "Îles Obscures",
           "Shurima": "Shurima", "The Void": "Le Néant", "Zaun": "Zaun"}
ELSEWHERE = "Runeterra"


def riftbound():
    raw = {}
    for path in glob.glob(os.path.join(CACHE, "riftbound", "cards_*.json")):
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)
        for card in payload.get("items", payload) if isinstance(payload, dict) else payload:
            raw[card["id"]] = card
    if not raw:
        sys.exit("  ! échec riftbound : lance generate_riftbound.py d'abord")

    def champion_of(name):
        return re.split(r" - |, ", name)[0].strip()

    seen_regions, titles = defaultdict(Counter), {}
    for card in raw.values():
        kind = card["classification"]
        if kind["supertype"] == "Champion":
            champion = champion_of(card["name"])
            seen_regions[champion].update(t for t in card["tags"] if t in REGIONS)
    # Les légendes portent parfois leur seul titre (« Butcher of the Sands ») :
    # l'étiquette dit de qui il s'agit.
    for card in raw.values():
        if card["classification"]["type"] == "Legend":
            for tag in card["tags"]:
                if tag in seen_regions:
                    titles[re.sub(r" \(.*\)$", "", card["name"])] = tag

    ident = lambda name: "rb-" + simplify(name)          # noqa: E731
    details = resource("RiftboundCards.json")
    for code, read in resource("PendingCards.json").items():
        if read.get("license") == "riftbound":
            for number, card in read.get("details", {}).items():
                details.setdefault(code, {}).setdefault(number, card)
    cards = defaultdict(dict)
    for code, number in hits(index_with_pending("CardIndexRiftbound.json", "riftbound")):
        name = details.get(code, {}).get(number, {}).get("n", "")
        bare = re.sub(r" \(.*\)$", "", name)
        champion = champion_of(bare) if champion_of(bare) in seen_regions else titles.get(bare)
        cards[code][number] = [ident(champion)] if champion else []

    entries = []
    for champion in sorted(seen_regions, key=simplify):
        regions = seen_regions[champion].most_common(1)
        entries.append({"id": ident(champion), "n": champion,
                        "g": REGIONS[regions[0][0]] if regions else ELSEWHERE})
    used = [g for g in sorted(REGIONS.values(), key=simplify) + [ELSEWHERE]
            if any(e["g"] == g for e in entries)]
    return {"groups": [{"id": g, "short": g, "label": g, "sub": ""} for g in used],
            "entries": entries, "cards": cards}


# MARK: One Piece

# Du plus précis au plus large : un personnage va au premier qui lui convient.
# L'ordre d'affichage est celui de la liste.
CREWS = [
    ("Équipage au Chapeau de paille", "Chapeau de paille", ["Straw Hat Crew"]),
    ("Équipage du Roux", "Le Roux", ["Red-Haired Pirates"]),
    ("Équipage de Barbe Blanche", "Barbe Blanche", ["Whitebeard Pirates"]),
    ("Équipage de Barbe Noire", "Barbe Noire", ["Blackbeard Pirates"]),
    ("Équipage aux Cent Bêtes", "Cent Bêtes", ["Animal Kingdom Pirates"]),
    ("Équipage de Big Mom", "Big Mom", ["Big Mom Pirates"]),
    ("Roger et Rocks", "Roger et Rocks", ["Roger Pirates", "Rocks Pirates"]),
    ("Famille Donquixote", "Donquixote", ["Donquixote Pirates"]),
    ("Supernovas", "Supernovas", ["Supernovas", "Heart Pirates", "Kid Pirates", "Bonney Pirates"]),
    ("Armée révolutionnaire", "Révolution", ["Revolutionary Army"]),
    ("Marine", "Marine", ["Navy", "SWORD"]),
    ("Gouvernement mondial", "Gouvernement", ["CP9", "CP0", "Celestial Dragons", "Impel Down", "World Government"]),
    ("Germa 66", "Germa 66", ["GERMA", "Vinsmoke"]),
    ("Baroque Works", "Baroque Works", ["Baroque Works"]),
    ("Kuja", "Kuja", ["Kuja Pirates", "Amazon Lily"]),
    ("Thriller Bark", "Thriller Bark", ["Thriller Bark", "Muggy Kingdom"]),
    ("Pays des Wa", "Wa", ["Land of Wano"]),
    ("Minks", "Minks", ["Minks"]),
    ("Hommes-poissons", "Hommes-poissons", ["Merfolk", "Fish-Man"]),
    ("Îles célestes", "Îles célestes", ["Sky Island"]),
    ("Alabasta", "Alabasta", ["Alabasta"]),
    ("Dressrosa", "Dressrosa", ["Dressrosa"]),
    ("Egghead", "Egghead", ["Egghead"]),
    ("Water Seven", "Water Seven", ["Water Seven", "Galley-La", "Franky Family"]),
    ("East Blue", "East Blue", ["East Blue", "Goa Kingdom", "Buggy Pirates", "Cross Guild"]),
    ("Films et jeux", "Films", ["FILM", "ODYSSEY"]),
]
OTHERS = ("Autres", "Autres")

# Le même personnage sous un autre nom : ceux du Pays des Wa, et les agents de
# Baroque Works dont on connaît l'identité. Lucy n'y est pas : deux personnages
# l'ont porté.
OTHER_NAMES = {"Luffy-Tarou": "Monkey D. Luffy", "O-Nami": "Nami", "San-Gorou": "Sanji",
               "Zoro-Juurou": "Roronoa Zoro", "O-Robi": "Nico Robin", "Uso-Hachi": "Usopp", "Sakazuk": "Sakazuki",
               "Ms. All Sunday": "Nico Robin", "Ms. Wednesday": "Nefeltari Vivi",
               "Vinsmoke Sanji": "Sanji", "Okiku": "Kikunojo"}


def character_name(name):
    """« Trafalgar Law - OP10-119 (SP) » → « Trafalgar Law »."""
    name = re.sub(r" - [A-Z]+\d*-\d+.*$", "", name)
    name = re.sub(r"\s*\([^)]*\)", "", name)             # (SP), (036), Mr.3(Galdino)
    name = name.split(" - ")[0]                          # Jack - Two Legends
    name = re.sub(r"\b([A-Z])\.(?=[A-Z])", r"\1. ", re.sub(r"(?<=[a-z])\.(?=[A-Z])", " ", name))
    name = re.sub(r'(?<=\w)"', ' "', name, count=1) if re.search(r'\w"\w', name) else name
    name = re.sub(r'"(?=[A-Z][a-z]+$)', '" ', name)
    name = re.sub(r"^(Mr|Ms|Miss)\.?\s*", lambda m: m.group(1) + ". " if m.group(1) != "Miss" else "Miss ", name)
    return re.sub(r"\s+", " ", name).strip()


def one_piece():
    path = os.path.join(CACHE, "onepiece", "cards.json")
    if not os.path.exists(path):
        sys.exit("  ! échec onepiece : lance generate_onepiece.py d'abord")
    with open(path, encoding="utf-8") as f:
        raw = {c["card_set_id"]: c for c in json.load(f)}
    details = resource("OnePieceCards.json")
    ident = lambda name: "op-" + simplify(name)          # noqa: E731

    cards, labels, crews = defaultdict(dict), {}, defaultdict(Counter)
    for code, number in hits(index_with_pending("CardIndexOnePiece.json", "onePiece")):
        card = raw.get(number.split("_")[0])
        if not card or card["card_type"] not in ("Character", "Leader"):
            cards[code][number] = []
            continue
        full = character_name(details.get(code, {}).get(number, {}).get("n") or card["card_name"])
        found = []
        for name in full.split(" & "):
            name = OTHER_NAMES.get(name, name)
            key = ident(name)
            found.append(key)
            labels.setdefault(key, name)
            for label, _, tags in CREWS:
                if any(t in (card["sub_types"] or "") for t in tags):
                    crews[key][label] += 1
        cards[code][number] = list(dict.fromkeys(found))

    # Un duo abrège (« Ace & Sabo & Luffy ») : le nom court rejoint le nom
    # complet quand un seul personnage le porte.
    alias = {}
    for key, name in labels.items():
        if " " in name:
            continue
        full = [k for k, n in labels.items() if k != key and name in n.split(" ")]
        if len(full) == 1:
            alias[key] = full[0]
    for key, target in alias.items():
        crews[target].update(crews.pop(key, Counter()))
    for numbers in cards.values():
        for number, found in numbers.items():
            numbers[number] = list(dict.fromkeys(alias.get(k, k) for k in found))

    order = [label for label, _, _ in CREWS]

    def crew(key):
        if not crews[key]:
            return OTHERS[0]
        return min(crews[key], key=lambda label: (-crews[key][label], order.index(label)))

    entries = [{"id": k, "n": labels[k], "g": crew(k)} for k in labels if k not in alias]
    entries.sort(key=lambda e: simplify(e["n"]))
    groups = [{"id": label, "short": short, "label": label, "sub": ""}
              for label, short in [(c[0], c[1]) for c in CREWS] + [OTHERS]
              if any(e["g"] == label for e in entries)]
    if alias:
        print(f"  · noms abrégés rattachés : {', '.join(f'{labels[a]} → {labels[b]}' for a, b in alias.items())}")
    return {"groups": groups, "entries": entries, "cards": cards}


def main():
    books = {"pokemon": pokemon(), "riftbound": riftbound(), "onePiece": one_piece()}
    for license, book in books.items():
        ids = {e["id"] for e in book["entries"]}
        cited = {i for numbers in book["cards"].values() for found in numbers.values() for i in found}
        if cited - ids:
            sys.exit(f"  ! échec {license} : cases inconnues {sorted(cited - ids)[:10]}")
        print(f"{license} : {len(book['entries'])} cases, {len(cited)} avec un hit, "
              f"{len(book['groups'])} chapitres")
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(books, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


if __name__ == "__main__":
    main()
