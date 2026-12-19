"""Corpus check: run the group parser over a folder of TCGdex card JSON and report what it can't
place. Run it when a new set comes out:

    python -m card_deck_tester_ptcg.corpus path/to/cards/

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


def load(folder):
    cards = []
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        with open(path, encoding="utf-8") as f:
            cards.append(json.load(f))
    return cards


if __name__ == "__main__":
    cards = load(sys.argv[1])
    problems = check(cards)
    print(f"{len(cards)} cards, {len(problems)} problems")
    print("\n".join(problems))
    sys.exit(1 if problems else 0)
