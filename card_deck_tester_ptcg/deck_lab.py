"""Deck Lab preferences derived from the Trainer's effect and the cards in play for this build."""

import re

from .rules import SYMBOL_TYPE, TYPE_SYMBOL, group_refs, has_paradox_trait

BASIC_ENERGY = {symbol: f"sve-{number:03}" for number, symbol in enumerate("GRWLPFDM", 1)}
TYPED_TARGET = re.compile(
    r"(?:\{([GRWLPFDMY])\}|\b(" + "|".join(TYPE_SYMBOL) + r")) (Pokémon|Energy)\b"
)


def typed_targets(text, deck):
    """Match Pokémon by their printed types and Energy by what it supplies."""
    targets = []
    for match in TYPED_TARGET.finditer(text):
        prefix = text[:match.start()].lower()
        if re.search(r"opponent['’]s (?:active |benched )?(?:basic )?$", prefix):
            continue
        symbol = match[1] or TYPE_SYMBOL[match[2]]
        kind = match[3]
        tag = "pokemon" if kind == "Pokémon" else "energy"
        if prefix.endswith("basic "):
            tag = "basic" if kind == "Pokémon" else "basic-energy"
        label = f"{SYMBOL_TYPE[symbol]} {kind}"
        found = any(tag in c.tags and symbol in c.attrs.get("types", ()) for c in deck)
        targets.append((label, found))
    return targets


def trainer_fit(card, deck):
    """Return priority and a reason, or None when a named target is missing."""
    if "trainer" not in card.tags:
        return 0, ""
    text = " ".join(effect for _, effect in card.details if effect)
    pokemon = [c for c in deck if "pokemon" in c.tags]
    targets = typed_targets(text, deck)
    for group in sorted(group_refs({"effect": text})):
        targets.append((group + " Pokémon", any(c.name.startswith(group + " ") for c in pokemon)))
    for trait in ("Ancient", "Future"):
        if trait + " Pokémon" in text:
            matches = any(has_paradox_trait({"name": c.name, "id": c.id}, trait) for c in pokemon)
            targets.append((trait + " Pokémon", matches))
    if targets:
        found = list(dict.fromkeys(label for label, match in targets if match))
        if not found:
            return None
        return 3, target_reason(text, " and ".join(found))
    return general_fit(text, deck)


def target_reason(text, targets):
    if "from your discard pile into your hand" in text:
        return f"Recovers {targets} from your discard pile"
    if "Search your deck for" in text:
        return f"Searches for {targets}"
    if "attach" in text.lower() and "Energy" in targets and "attached" not in text:
        return f"Helps attach {targets}"
    return f"Works with this deck’s {targets}"


def general_fit(text, deck):
    if "Basic Energy" in text and ("Search your deck for" in text or "from your discard pile into your hand" in text):
        kinds = sorted({SYMBOL_TYPE[k] for c in deck if "basic-energy" in c.tags
                        for k in c.attrs.get("types", ()) if k in SYMBOL_TYPE})
        if not kinds:
            return None
        return 2, target_reason(text, "Basic " + " or ".join(kinds) + " Energy")
    if re.search(r"Search your deck for (?:up to |a |an |\d+ )?(?:\d+ )?Basic Pokémon", text):
        if not any("basic" in c.tags for c in deck):
            return None
        return 2, "Finds Basic Pokémon" + (" for your Bench" if "onto your Bench" in text else "")
    if re.search(r"\b[Dd]raw (?:a|\d+) cards?\b|each player draws", text):
        return 2, "Draws cards to refill your hand"
    if "Switch" in text and "your Active Pokémon" in text:
        return 1, "Switches your Active Pokémon"
    return 0, ""
