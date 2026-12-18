#!/usr/bin/env python3
"""Les espèces Pokémon et leurs silhouettes, pour l'écran Collection.

    pip install pillow
    python3 Scripts/generate_silhouettes.py

À lancer à la main, quand une génération sort : contrairement aux autres
scripts, il ne tourne pas dans la mise à jour quotidienne du catalogue. Il
écrit :
- `Scripts/PokemonSpecies.json` : une ligne par case — les espèces, puis leurs
  formes régionales, chacune avec sa génération. C'est ce que lit
  `generate_collection.py` ;
- `Ripped/Resources/Silhouettes/dex-<case>.png` : l'ombre de chaque case, en
  gris + transparence. L'app ne s'en sert que comme d'un pochoir.

Source : PokeAPI (noms français, générations, visuels). Les visuels
appartiennent à The Pokémon Company ; seule leur silhouette est gardée.
"""

import csv
import io
import json
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CACHE = os.path.join(HERE, ".cache", "pokeapi")
SPECIES = os.path.join(HERE, "PokemonSpecies.json")
OUTPUT = os.path.join(ROOT, "Ripped", "Resources", "Silhouettes")

CSV = "https://raw.githubusercontent.com/PokeAPI/pokeapi/master/data/v2/csv/"
SPRITES = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/"
FRENCH = "5"
SIZE = 160

# Suffixe PokeAPI → génération où la forme est apparue, et son nom imprimé.
REGIONS = {"alola": (7, "d'Alola"), "galar": (8, "de Galar"),
           "hisui": (8, "de Hisui"), "paldea": (9, "de Paldea")}
# Ces variantes ne sont pas des formes régionales à part entière.
NOT_A_FORM = ("-totem", "-cap", "-zen")


def get(url, name):
    path = os.path.join(CACHE, name)
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        with open(path, "wb") as f:
            f.write(data)
    with open(path, "rb") as f:
        return f.read()


def rows(name):
    return csv.DictReader(io.StringIO(get(CSV + name, name).decode("utf-8")))


def all_cases():
    names = {int(r["pokemon_species_id"]): r["name"]
             for r in rows("pokemon_species_names.csv") if r["local_language_id"] == FRENCH}
    cases = [{"id": r["id"], "no": int(r["id"]), "g": int(r["generation_id"]),
              "n": names[int(r["id"])], "sprite": int(r["id"])}
             for r in rows("pokemon_species.csv")]
    seen = set()
    for r in rows("pokemon.csv"):
        if any(part in r["identifier"] for part in NOT_A_FORM):
            continue
        region = next((k for k in REGIONS if f"-{k}" in r["identifier"]), None)
        key = f"{r['species_id']}-{region}"
        # Tauros de Paldea a trois races : une seule case, la première.
        if not region or key in seen:
            continue
        seen.add(key)
        generation, suffix = REGIONS[region]
        species = int(r["species_id"])
        cases.append({"id": key, "no": species, "g": generation,
                      "n": f"{names[species]} {suffix}", "sprite": int(r["id"])})
    # Dans chaque génération : ses espèces par numéro, puis les formes.
    return sorted(cases, key=lambda c: (c["g"], "-" in c["id"], c["no"]))


def silhouette(case):
    image = None
    for folder in ("home", "official-artwork"):
        try:
            data = get(f"{SPRITES}{folder}/{case['sprite']}.png", f"{folder}/{case['sprite']}.png")
            image = Image.open(io.BytesIO(data)).convert("RGBA")
            break
        except Exception:                               # noqa: BLE001
            continue
    if image is None:
        return case["id"]
    alpha = image.getchannel("A")
    alpha = alpha.crop(alpha.getbbox())
    alpha.thumbnail((SIZE, SIZE), Image.LANCZOS)
    # Seize niveaux suffisent à un contour lissé, et divisent le poids.
    alpha = alpha.point(lambda a: round(a / 17) * 17)
    square = Image.new("L", (SIZE, SIZE), 0)
    square.paste(alpha, ((SIZE - alpha.width) // 2, (SIZE - alpha.height) // 2))
    Image.merge("LA", (Image.new("L", (SIZE, SIZE), 0), square)) \
        .save(os.path.join(OUTPUT, f"dex-{case['id']}.png"), optimize=True)
    return None


def main():
    os.makedirs(OUTPUT, exist_ok=True)
    cases = all_cases()
    with ThreadPoolExecutor(16) as pool:
        missing = [m for m in pool.map(silhouette, cases) if m]
    with open(SPECIES, "w", encoding="utf-8") as f:
        lines = [json.dumps({k: c[k] for k in ("id", "no", "g", "n")}, ensure_ascii=False) for c in cases]
        f.write("[\n" + ",\n".join(lines) + "\n]\n")
    print(f"{len(cases)} cases, dont {sum('-' in c['id'] for c in cases)} formes régionales")
    if missing:
        sys.exit(f"  ! sans silhouette : {missing}")


if __name__ == "__main__":
    main()
