"""Default rules: turn TCGdex card JSON into the core's `Card` and `CardRules`. Both functions
are pure (no I/O) so they can be tested with hand-built card JSON. Cards these defaults read
wrongly are fixed in `overrides.py`."""

import json
import re
from pathlib import Path
from types import MappingProxyType

from card_deck_tester.model import (AllMust, Card, CardGroup, CardSort, CardRules, Condition, Cost, Limit, OpeningHand, Provides, Requirement,
                                    Route, Section, Selector, Tally, Want)

TYPE_SYMBOL = {
    "Grass": "G", "Fire": "R", "Water": "W", "Lightning": "L", "Psychic": "P",
    "Fighting": "F", "Darkness": "D", "Metal": "M", "Fairy": "Y",
}
SYMBOL_TYPE = {v: k for k, v in TYPE_SYMBOL.items()}

# Owner groups: every "X's" prefix on 3 or more Pokémon names in all of TCGdex, in groups.json (made by
# `python -m card_deck_tester_ptcg.corpus --groups`; run it when a new set comes out). Text only matches these
# exact names, so wording around them ("Basic Hop's Pokémon", "Benched N's Pokémon") can't invent a group.
GROUPS = tuple(json.loads((Path(__file__).parent / "groups.json").read_text(encoding="utf-8")))
GROUP_REF = re.compile(r"(?<![\w'])(" + "|".join(re.escape(g) for g in sorted(GROUPS, key=len, reverse=True))
                       + r") Pok[ée]mon")
NAME_PREFIX = re.compile(r"^(.+?'s) ")
STAGES = {"Basic": "basic", "Stage1": "stage1", "Stage2": "stage2"}

SECTIONS = [Section("pokemon", "Pokémon"), Section("trainer", "Trainers"), Section("energy", "Energy")]
# The collection's Sort and Group choices (attrs set by to_card); Group by type puts an Energy under what it provides
COLLECTION_SORTS = [CardSort("hp", "HP"), CardSort("max_damage", "Max damage")]
COLLECTION_GROUPS = [CardGroup("type_names", "Type", order=list(TYPE_SYMBOL) + ["Dragon", "Colorless"]),
          CardGroup("stage", "Stage", order=["Basic", "Stage1", "Stage2"], names={"Stage1": "Stage 1", "Stage2": "Stage 2"})]
POKEMON = Selector.of(tags=["pokemon"])
LIMITS = [
    Limit("Deck has {have} cards; it must have exactly 60.", min=60, max=60),
    Limit("{have} copies of {name}; the limit is 4.", Selector.of(not_tags=["basic-energy"]), per="name", max=4),
    Limit("No Basic Pokémon - you can't start a game.", Selector.of(tags=["pokemon", "basic"]), min=1),
    Limit("More than 1 ACE SPEC card.", Selector.of(tags=["ace-spec"]), max=1),
    Limit("More than 1 Radiant Pokémon.", Selector.of(tags=["pokemon", "radiant"]), max=1),
]

# Pokémon by stage, above a deck's checks
TALLIES = [Tally("Basic", Selector.of(tags=["pokemon", "basic"])), Tally("Stage 1", Selector.of(tags=["pokemon", "stage1"])),
           Tally("Stage 2", Selector.of(tags=["pokemon", "stage2"]))]

# Draw 7; with no Basic Pokémon in hand, shuffle back and redraw (a mulligan); then 6 Prize cards, then
# 7 turn draws for `turns.simulate`
OPENING_HAND = OpeningHand(7, Selector.of(tags=["pokemon", "basic"]), "Basic Pokémon", [("Prize cards", 6)], turn_draws=7)


def card_text(raw):
    parts = [raw.get("effect") or ""]
    parts += [a.get("effect") or "" for a in raw.get("abilities") or []]
    parts += [a.get("effect") or "" for a in raw.get("attacks") or []]
    return "\n".join(p for p in parts if p)


def name_prefix(name):
    """Owner prefix of a card name ("Team Rocket's Mewtwo ex" -> "Team Rocket's"), known group or not."""
    m = NAME_PREFIX.match(name or "")
    return m.group(1) if m else None


def group_of(name):
    """The card name's group, if its prefix is one of `GROUPS`."""
    g = name_prefix(name)
    return g if g in GROUPS else None


def group_tag(group):
    """"Team Rocket's" -> "group:team-rocket"."""
    return "group:" + re.sub(r"[^a-z0-9]+", "-", group.removesuffix("'s").lower()).strip("-")


def group_refs(raw):
    return set(GROUP_REF.findall(card_text(raw)))


# A run of capitalised words, with "of"/"the"/"and" allowed inside: candidate card names in card text
# ("Janine's Secret Art", "Rare Candy"). The plugin keeps only the ones TCGdex knows as card names.
_WORD = r"(?:Mr\.|Mrs\.|Jr\.|Exp\.|[A-Z][\w'’\-é]*)"
NAME_RUN = re.compile(rf"{_WORD}(?:\s+(?:(?:of|the|and)\s+)?{_WORD})*")
# Game words that are capitalised in card text but are no card's name
NOT_NAMES = {"Pokémon", "Pokemon", "Active", "Bench", "Benched", "Basic", "Energy", "Prize", "Prizes", "Trainer",
             "Supporter", "Item", "Stadium", "Tool", "Ability", "Abilities", "Weakness", "Resistance", "Stage",
             "Special Condition", "Special Conditions", "Poisoned", "Burned", "Asleep", "Paralyzed", "Confused",
             "Pokémon Checkup", "Pokémon Tool", "Pokémon Tools", "Tera", "Mega Evolution", "Evolution", "Retreat",
             "VSTAR Power", "GX", "VMAX", "VSTAR", "Rule Box", "Colorless", "Ancient", "Future", "ACE SPEC"}


def named_refs(raw):
    """Capitalised phrases in the card's text that may be other cards' names. A phrase that starts a
    sentence drops its first word, which is capitalised anyway ("Switch in ...", "Once during ...").
    A quoted name is skipped: card text quotes a name to mean every card with it in its name."""
    text = card_text(raw)
    out = set()
    for m in NAME_RUN.finditer(text):
        cand = m.group(0)
        before = text[:m.start()].rstrip()
        if before.endswith('"'):
            continue                   # 'has "Rotom" in its name': any card with that word, not one card
        if not before or before[-1] in ".!?:)•":
            cand = cand.partition(" ")[2]
        words = cand.split()
        if len(cand) > 1 and cand not in NOT_NAMES and not all(w in NOT_NAMES for w in words) and words[-1] != "Energy":
            out.add(cand)
    out.discard(raw.get("name"))
    return out


# "You can use this card only if you have A, B, and C in play" / "put this card into play only if you discard a
# Prism Tower in play": the card can't be played without those cards (sv-me: Ange Floette, Anthea & Concordia)
PLAY_CONDITION = re.compile(r"this card(?: into play)? only if you (?:have|discard) (.+?) in play")


def play_condition_refs(raw):
    """Names a card's "only if you have/discard X in play" text needs, in order. The plugin keeps the ones
    that are card names; a kind of card ("any Tera Pokémon") isn't one."""
    out = []
    for m in PLAY_CONDITION.finditer(card_text(raw)):
        for part in re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1)):
            name = re.sub(r"^(?:an?|any|your)\s+", "", part.strip())
            if name and name not in out:
                out.append(name)
    return out


def play_requirement(names):
    """The card can only be played with every one of `names` in play: a requirement, like evolving."""
    return Requirement("needs", [Route([Condition(Selector.of(name=n), n) for n in names])])


def named_want(name):
    """The card's text names another card ("if you played Janine's Secret Art"): an opportunity, so
    owned copies are suggested, but a deck without it isn't flagged."""
    return Want(Selector.of(name=name), f"{{card}} works with {name}.", level=None)


def is_basic_energy(raw):
    return raw.get("category") == "Energy" and raw.get("energyType") == "Normal"


def energy_provides(raw):
    """Energy types (symbols) an Energy card can provide."""
    if is_basic_energy(raw):
        return {sym for t, sym in TYPE_SYMBOL.items() if t in raw.get("name", "")}
    text = card_text(raw)
    if re.search(r"\b(every|any) type\b", text):
        return set(SYMBOL_TYPE)
    return set(re.findall(r"\{([GRWLPFDMY])\}", text))


# Ancient and Future are printed on the card, not in TCGdex's data: known here by species, on the printings from Paradox Rift
# (sv04) on: the sets below and the SV promos from 050 (the earlier Koraidon, Miraidon and Great Tusk ex were printed without)
PARADOX_SPECIES = MappingProxyType({
    "Ancient": frozenset({"Great Tusk", "Scream Tail", "Brute Bonnet", "Flutter Mane", "Slither Wing", "Sandy Shocks", "Roaring Moon",
                          "Koraidon", "Walking Wake", "Gouging Fire", "Raging Bolt"}),
    "Future": frozenset({"Iron Treads", "Iron Bundle", "Iron Hands", "Iron Jugulis", "Iron Moth", "Iron Thorns", "Iron Valiant", "Miraidon",
                         "Iron Leaves", "Iron Boulder", "Iron Crown"}),
})
PARADOX_SETS = frozenset({"sv04", "sv04.5", "sv05", "sv06", "sv06.5", "sv07", "sv08", "sv08.5", "sv09", "sv10", "sv10.5b", "sv10.5w"})


def has_paradox_trait(raw, trait):
    """Whether the Pokémon `raw` is printed with the Ancient or Future trait (see PARADOX_SPECIES)."""
    set_id, _, number = (raw.get("id") or "").rpartition("-")
    printed_with_traits = set_id in PARADOX_SETS or (set_id == "svp" and number.isdigit() and int(number) >= 50)
    return printed_with_traits and re.sub(r" ex$", "", raw.get("name") or "") in PARADOX_SPECIES[trait]


def image(raw, quality):
    return f"{raw['image']}/{quality}.webp" if raw.get("image") else None


def rarity_rank(rarity):
    """How rare a TCGdex rarity is, 1 (Common) to 6 (Special illustration, Secret, Hyper); None for none or unknown.
    Pocket's diamonds and shinies rank with the printed rarities they stand for."""
    r = (rarity or "").lower()
    if not r or r == "none":
        return None
    for rank, words in ((6, ("special illustration", "secret", "hyper", "crown", "four diamond")),
                        (5, ("illustration", "shiny", "three diamond", "star")),
                        (4, ("double", "ultra", "radiant", "ace spec", "holo rare v", "amazing", "two diamond")),
                        (3, ("rare", "promo", "one diamond")),
                        (2, ("uncommon",)), (1, ("common",))):
        if any(w in r for w in words):
            return rank
    return None


def to_card(raw):
    category = raw.get("category")
    name = raw.get("name", "")
    tags, attrs = set(), {}
    if category == "Pokemon":
        tags.add("pokemon")
        if raw.get("stage") in STAGES:
            tags.add(STAGES[raw["stage"]])
        if name.startswith("Radiant "):
            tags.add("radiant")
        attrs["types"] = {TYPE_SYMBOL[t] for t in raw.get("types") or [] if t in TYPE_SYMBOL}
        attrs["type_names"] = list(raw.get("types") or [])   # Colorless and Dragon too, for Group by type
        if raw.get("stage"):
            attrs["stage"] = raw["stage"]
        if str(raw.get("hp") or "").isdigit():
            attrs["hp"] = int(raw["hp"])
        # The most printed damage of its attacks: "30+" and "20×" count as 30 and 20
        damage = [int(m.group()) for a in raw.get("attacks") or [] if (m := re.match(r"\d+", str(a.get("damage") or "")))]
        if damage:
            attrs["max_damage"] = max(damage)
        attrs["attacks"] = [a["name"] for a in raw.get("attacks") or [] if a and a.get("name")]   # for "has the X attack"
        if group_of(name):
            tags.add(group_tag(group_of(name)))
    elif category == "Trainer":
        tags.add("trainer")
        if raw.get("trainerType"):
            tags.add(raw["trainerType"].lower())
    elif category == "Energy":
        tags.add("energy")
        if is_basic_energy(raw):
            tags.add("basic-energy")
        attrs["types"] = energy_provides(raw)
        if len(attrs["types"]) < len(SYMBOL_TYPE):   # one that provides every type is in no type's group
            attrs["type_names"] = sorted(SYMBOL_TYPE[t] for t in attrs["types"] if t in SYMBOL_TYPE)
    if "ACE SPEC" in (raw.get("rarity") or ""):
        tags.add("ace-spec")
    if rarity_rank(raw.get("rarity")):
        attrs["rarity_rank"] = rarity_rank(raw["rarity"])   # the deck's box art shows its rarest card

    details = []
    if category == "Pokemon":
        line = f"{raw.get('stage', '')} · {raw.get('hp', '?')} HP · {'/'.join(raw.get('types') or [])}"
        if raw.get("evolveFrom"):
            line += f" · evolves from {raw['evolveFrom']}"
        details.append(("", line))
    for a in raw.get("abilities") or []:
        details.append((f"{a.get('type', 'Ability')}: {a.get('name', '')}", a.get("effect") or ""))
    for a in raw.get("attacks") or []:
        heading = f"{a.get('name', '')} [{', '.join(a.get('cost') or [])}] {a.get('damage') or ''}".strip()
        details.append((heading, a.get("effect") or ""))
    if raw.get("effect"):
        details.append(("", raw["effect"]))

    set_name = (raw.get("set") or {}).get("name") or ""
    return Card(
        id=raw["id"], name=name, section={"Pokemon": "pokemon", "Trainer": "trainer", "Energy": "energy"}.get(category, "other"),
        image=image(raw, "low"), image_large=image(raw, "high"),
        subtitle=" · ".join(p for p in (set_name, raw.get("localId") or "") if p),
        tags=tags, attrs=attrs, details=details,
    )


def to_rules(raw, prior_stage=None):
    """prior_stage: what this card's `evolveFrom` evolves from, if known (for Rare Candy)."""
    rules = CardRules()
    name = raw.get("name", "")
    text = card_text(raw)

    # --- Evolution -------------------------------------------------------------------
    prev = raw.get("evolveFrom")
    if raw.get("category") == "Pokemon" and prev:
        routes = [Route([Condition(Selector.of(name=prev), prev)])]
        if raw.get("stage") == "Stage2" and prior_stage:
            routes.append(Route(
                [Condition(Selector.of(name=prior_stage), prior_stage), Condition(Selector.of(name="Rare Candy"), "Rare Candy")],
                note=f"{name} has no {prev} in the deck; it relies on Rare Candy from {prior_stage}."))
        rules.requirements.append(Requirement("evolves from", routes, ratio=True, leads_to="Evolves into", comes_from="Evolves from"))

    # --- Group synergy ("Team Rocket's", "Ethan's", ...) ------------------------------
    for g in sorted(group_refs(raw)):
        members = Selector.of(tags=["pokemon", group_tag(g)])
        # An opportunity (suggested, not flagged); "N or more ... in play" below is a warning
        rules.wants.append(Want(members, f"{{card}} works with {g} Pokémon.", level=None))
        if re.search(rf"only be attached to (?:an? )?{re.escape(g)} Pok[ée]mon", text):
            rules.all_musts.append(AllMust(POKEMON, members, f"{{card}} only works on {g} Pokémon; these aren't: {{others}}.",
                                           level="info"))
        if re.search(rf"all of your Pok[ée]mon in play are {re.escape(g)} Pok[ée]mon", text):
            rules.all_musts.append(AllMust(POKEMON, members, f"{{card}}'s bonus needs every Pokémon in play to be {g}; "
                                                             f"the deck also has {{others}}."))
        m = re.search(rf"(\d+) or more {re.escape(g)} Pok[ée]mon in play", text)
        if m and int(m.group(1)) > 1:
            rules.wants.append(Want(members, f"{{card}} needs {m.group(1)}+ {g} Pokémon in play; the deck has only "
                                             f"{{have}} {g} Pokémon cards.", min=int(m.group(1))))

    # --- Cards an attack counts by name (Weaponized Swords: Honedge, Doublade and Aegislash in your hand) -------
    # The deck needs one more than the card's own line uses of them; with none, an attack that is all count does nothing
    if raw.get("category") == "Pokemon":
        from .battle import counted_names     # battle imports this module
        line = {name, prev, prior_stage} - {None}
        for a in raw.get("attacks") or []:
            for where, names, attack, whole in counted_names(a.get("effect") or ""):
                if attack:      # Mad Party: Pokémon with that attack, this card the first of them
                    k, listed, sel = 1, f"Pokémon with {attack}", Selector.of(tags=["pokemon"], attacks=attack)
                else:
                    k, sel = len(line & set(names)), Selector.of(names=names)
                    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
                took = f", and getting {name} into play takes {k} of them" if k else ""
                rules.wants.append(Want(sel, f"{{card}}'s {a.get('name')} counts {listed} in your {where}: the deck has "
                                        f"{{have}}{took}{', so it does no damage' if whole else ''}.", min=k + 1, level="warning" if whole else None))

    # --- Energy ----------------------------------------------------------------------
    if raw.get("category") == "Pokemon":
        for a in raw.get("attacks") or []:
            # A Colorless-only attack gets an empty cost: any Energy pays it
            needs = {TYPE_SYMBOL[t] for t in a.get("cost") or [] if t in TYPE_SYMBOL}
            from .turns import damage_of        # turns imports this module
            n = len(a.get("cost") or [])
            rules.costs.append(Cost(a.get("name", "Attack"), needs, n, damage_of(a, n)))
    if raw.get("category") == "Energy":
        rules.provides = Provides(energy_provides(raw))
    # A card that uses a Basic {X} Energy (search for it, attach it, count it) still plays without one, so it is an
    # opportunity: owned copies are suggested. Only a card usable solely by discarding one ("only if you discard",
    # "must discard") is flagged when the deck has none.
    must = set(re.findall(r"(?:only if you discard|must discard) an? Basic \{([GRWLPFDMY])\} Energy", text))
    for sym in sorted(set(re.findall(r"Basic \{([GRWLPFDMY])\} Energy", text))):
        rules.wants.append(Want(Selector.of(tags=["basic-energy"], types=sym),
                                f"{{card}} can only be used by discarding a Basic {{{{{sym}}}}} Energy, but the deck has none."
                                if sym in must else f"{{card}} works with Basic {{{{{sym}}}}} Energy.",
                                level="warning" if sym in must else None))
    return rules


def resource_label(sym):
    return f"{{{sym}}} ({SYMBOL_TYPE.get(sym, sym)})"
