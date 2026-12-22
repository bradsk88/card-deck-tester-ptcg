"""Corpus check: run the group parser over a folder of TCGdex card JSON and report what it can't
place. Run it when a new set comes out:

    python -m card_deck_tester_ptcg.corpus path/to/cards/
    python -m card_deck_tester_ptcg.corpus --groups      # rewrite groups.json from every card in TCGdex

It reports Pokémon whose name prefix isn't in `rules.GROUPS` (a new group to add), and "X's Pokémon"
phrases in card text where X isn't a known group (new wording, or a group with no Pokémon yet).
Exits 1 if it found any."""

import glob
import json
import os
import re
import sys
from collections import defaultdict

from .rules import GROUPS, card_text, name_prefix

OWNER_REF = re.compile(r"([\w.\-é]+'s) Pok[ée]mon")
# Owner words that aren't groups ("your opponent's Pokémon"); "oppponent's" is a typo in TCGdex
NOT_GROUPS = {"opponent's", "oppponent's"}


def check(cards):
    """cards: TCGdex card JSON. Returns problem lines, each naming up to 3 example cards."""
    known_words = {g.split()[-1] for g in GROUPS}
    new_groups, odd_refs = defaultdict(set), defaultdict(set)
    for raw in cards:
        name = raw.get("name", "")
        prefix = name_prefix(name)
        if raw.get("category") == "Pokemon" and prefix and prefix not in GROUPS:
            new_groups[prefix].add(name)
        for word in OWNER_REF.findall(card_text(raw)):
            if word not in known_words and word.lower() not in NOT_GROUPS:
                odd_refs[word].add(name)
    eg = lambda names: ", ".join(sorted(names)[:3])
    return ([f"Pokémon name prefix {g!r} isn't in GROUPS: {eg(n)}" for g, n in sorted(new_groups.items())]
            + [f"\"{w} Pokémon\" in text isn't a known group: {eg(n)}" for w, n in sorted(odd_refs.items())])


GROUPS_FILE = os.path.join(os.path.dirname(__file__), "groups.json")
GRAPHQL = "https://api.tcgdex.net/v2/graphql"


def derive_groups(cards, least=3):
    """The owner groups in `cards` (TCGdex card JSON, a name and category each): every "X's" prefix on `least` or more
    Pokémon names ("Team Aqua's", "Lt. Surge's"), not one-offs ("Ash's Pikachu"), longest first."""
    names = defaultdict(set)
    for raw in cards:
        if raw and raw.get("category") == "Pokemon" and (prefix := name_prefix(raw.get("name", "").replace("’", "'"))):
            names[prefix].add(raw["name"])
    return sorted((g for g, n in names.items() if len(n) >= least), key=lambda g: (-len(names[g]), g))


def write_groups():
    """Fetch every card's name and category from TCGdex (one query) and rewrite groups.json."""
    import httpx
    res = httpx.post(GRAPHQL, json={"query": "{ cards { name category } }"}, timeout=120)
    res.raise_for_status()
    groups = derive_groups(res.json()["data"]["cards"])
    with open(GROUPS_FILE, "w", encoding="utf-8") as f:
        json.dump(groups, f, ensure_ascii=False, indent=0)
        f.write("\n")
    return groups


def load(folder):
    cards = []
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        with open(path, encoding="utf-8") as f:
            cards.append(json.load(f))
    return cards


if __name__ == "__main__":
    if sys.argv[1:] == ["--groups"]:
        groups = write_groups()
        print(f"{len(groups)} groups: {', '.join(groups)}")
        sys.exit(0)
    cards = load(sys.argv[1])
    problems = check(cards)
    print(f"{len(cards)} cards, {len(problems)} problems")
    print("\n".join(problems))
    sys.exit(1 if problems else 0)
