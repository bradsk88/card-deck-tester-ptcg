"""Default-rule tests with hand-built TCGdex card JSON, run through the core check engine."""

from card_deck_tester.checks import check

import os

import pytest

from card_deck_tester_ptcg import corpus, overrides
from card_deck_tester_ptcg.rules import (GROUPS, LIMITS, SECTIONS, energy_provides, group_refs, group_tag, named_refs, play_condition_refs, play_requirement, resource_label,
                                         to_card, to_rules)


def pokemon(id, name, stage="Basic", evolve_from=None, cost=("Colorless",), text=""):
    c = {"id": id, "name": name, "category": "Pokemon", "stage": stage,
         "attacks": [{"name": "Hit", "cost": list(cost), "effect": text}]}
    if evolve_from:
        c["evolveFrom"] = evolve_from
    return c


def trainer(id, name, text="", rarity="Uncommon"):
    return {"id": id, "name": name, "category": "Trainer", "trainerType": "Item", "effect": text, "rarity": rarity}


def basic_energy(id, type_):
    return {"id": id, "name": f"{type_} Energy", "category": "Energy", "energyType": "Normal"}


def run(deck, owned=(), owned_qty=None, prior=None):
    """deck: [(raw, qty)]; prior: {evolveFrom name: what it evolves from}."""
    prior = prior or {}
    entry = lambda raw: (to_card(raw), to_rules(raw, prior.get(raw.get("evolveFrom"))))
    entries = [(*entry(raw), q) for raw, q in deck]
    entries = [(c, q, r) for c, r, q in entries]
    if owned_qty is None:
        owned_qty = {raw["id"]: q for raw, q in deck}
    return check(entries, LIMITS, owned_qty, [entry(raw) for raw in owned], resource_label, SECTIONS)


def msgs(result, level=None, rule=None):
    return [i["message"] for i in result["issues"]
            if (level is None or i["level"] == level) and (rule is None or i["rule"] == rule)]


def padded(deck):
    """Top a deck up to 60 with basic energy so the deck-size limit doesn't drown out other checks."""
    n = 60 - sum(q for _, q in deck)
    return deck + [(basic_energy("e-1", "Psychic"), n)]


def test_legal_simple_deck_has_no_errors():
    r = run(padded([(pokemon("p-1", "Abra"), 4)]))
    assert r["ok"], r["issues"]
    assert r["summary"] == {"total": 60, "pokemon": 4, "energy": 56}


def test_size_copies_and_basic():
    r = run([(trainer("t-1", "Potion"), 5)])
    errors = " ".join(msgs(r, "error"))
    assert "it must have exactly 60" in errors
    assert "5 copies of Potion; the limit is 4" in errors
    assert "No Basic Pokémon" in errors


def test_basic_energy_is_exempt_from_copy_limit():
    r = run(padded([(pokemon("p-1", "Abra"), 4)]))
    assert not any("copies" in m for m in msgs(r))


def test_ace_spec_and_radiant_limits():
    ace = lambda i: trainer(f"a-{i}", f"Ace {i}", rarity="ACE SPEC Rare")
    r = run(padded([(pokemon("p-1", "Abra"), 4), (ace(1), 1), (ace(2), 1),
                    (pokemon("r-1", "Radiant Greninja"), 1), (pokemon("r-2", "Radiant Charizard"), 1)]))
    errors = msgs(r, "error")
    assert "More than 1 ACE SPEC card." in errors
    assert "More than 1 Radiant Pokémon." in errors


def test_missing_stage1():
    r = run(padded([(pokemon("p-2", "Kadabra", "Stage1", "Abra"), 2), (pokemon("p-9", "Ralts"), 4)]))
    assert "Kadabra evolves from Abra, which isn't in the deck." in msgs(r, "error")


def test_evolution_ratio_is_info():
    r = run(padded([(pokemon("p-1", "Abra"), 1), (pokemon("p-2", "Kadabra", "Stage1", "Abra"), 2)]))
    assert r["ok"]
    assert "2× Kadabra but only 1× Abra." in msgs(r, "info")


def test_stage2_via_rare_candy_is_ok():
    deck = padded([(pokemon("p-1", "Abra"), 4), (pokemon("p-3", "Alakazam", "Stage2", "Kadabra"), 2),
                   (trainer("t-1", "Rare Candy"), 4)])
    r = run(deck, prior={"Kadabra": "Abra"})
    assert r["ok"], r["issues"]
    assert any("relies on Rare Candy from Abra" in m for m in msgs(r, "info"))


def test_stage2_without_candy_suggests_owned_candy():
    candy = trainer("t-1", "Rare Candy")
    r = run(padded([(pokemon("p-1", "Abra"), 4), (pokemon("p-3", "Alakazam", "Stage2", "Kadabra"), 2)]),
            owned=[candy], prior={"Kadabra": "Abra"})
    assert any(m.startswith("Alakazam evolves from Kadabra") and "Rare Candy" in m for m in msgs(r, "error"))
    assert any(s["card_id"] == "t-1" for s in r["suggestions"])


def test_group_references():
    ariana = trainer("tr-1", "Team Rocket's Ariana",
                     "If all of your Pokémon in play are Team Rocket's Pokémon, draw until you have 8.")
    assert group_refs(ariana) == {"Team Rocket's"}
    assert group_refs(trainer("t", "Boss's Orders", "Switch in 1 of your opponent's Benched Pokémon.")) == set()

    # an opportunity: owned Team Rocket's Pokémon are suggested, but no Team Rocket's Pokémon isn't flagged
    meowth = pokemon("tr-2", "Team Rocket's Meowth")
    r = run(padded([(pokemon("a-1", "Abra"), 4), (ariana, 4)]), owned=[meowth])
    assert not any("works with" in m for m in msgs(r))
    assert any(s["card_id"] == "tr-2" and s["reason"] == "Helps Team Rocket's Ariana" for s in r["suggestions"])

    r = run(padded([(pokemon("tr-2", "Team Rocket's Meowth"), 4), (pokemon("a-1", "Abra"), 2), (ariana, 4)]))
    assert any("needs every Pokémon in play to be Team Rocket's; the deck also has Abra" in m
               for m in msgs(r, "warning"))
    assert not any("but the deck has none" in m for m in msgs(r))


def test_group_wording_around_a_known_name():
    bag = trainer("t-7", "Hop's Bag", "Search your deck for up to 2 Basic Hop's Pokémon and put them onto your Bench.")
    assert group_refs(bag) == {"Hop's"}
    zoroark = pokemon("n-1", "N's Zoroark ex", text="Choose 1 of your Benched N's Pokémon's attacks and use it.")
    assert group_refs(zoroark) == {"N's"}
    assert group_refs(trainer("t", "Fake", "Search for a Basic Gary's Pokémon.")) == set()

    r = run(padded([(pokemon("h-1", "Hop's Wooloo"), 4), (bag, 2)]))
    assert not any("works with" in m for m in msgs(r))
    r = run(padded([(pokemon("p-1", "Abra"), 4), (bag, 2)]))
    assert not any("works with" in m for m in msgs(r))


def test_group_tag():
    assert group_tag("Team Rocket's") == "group:team-rocket"
    assert group_tag("N's") == "group:n"
    assert "group:hop" in to_card(pokemon("h-1", "Hop's Wooloo")).tags
    assert not any(t.startswith("group:") for t in to_card(pokemon("g-1", "Gary's Eevee")).tags)


def test_corpus_check():
    cards = [pokemon("h-1", "Hop's Wooloo"), pokemon("g-1", "Gary's Eevee"),
             trainer("t-1", "Gary's Order", "Search for a Gary's Pokémon."),
             trainer("t-2", "Boss's Orders", "Switch in 1 of your opponent's Benched Pokémon.")]
    assert corpus.check(cards) == ["Pokémon name prefix \"Gary's\" isn't in GROUPS: Gary's Eevee",
                                   "\"Gary's Pokémon\" in text isn't a known group: Gary's Order"]


def test_groups_come_from_the_card_data():
    """GROUPS is groups.json: every "X's" prefix on 3+ Pokémon names in TCGdex (corpus.derive_groups), old sets too."""
    cards = ([pokemon(f"a-{i}", f"Team Aqua's {n}") for i, n in enumerate(["Carvanha", "Sharpedo", "Kyogre ex"])]
             + [pokemon("l-1", "Lt. Surge's Raichu"), pokemon("l-2", "Lt. Surge’s Pikachu"), pokemon("l-3", "Lt. Surge's Magnemite"),
                pokemon("x-1", "Ash's Pikachu"), trainer("t-1", "Boss's Orders", ""), trainer("t-2", "Boss's Orders", ""),
                trainer("t-3", "Boss's Orders", "")])
    assert corpus.derive_groups(cards) == ["Lt. Surge's", "Team Aqua's"]
    assert {"Team Rocket's", "N's", "Iono's", "Team Aqua's", "Team Magma's", "Brock's"} <= set(GROUPS)
    assert "group:team-aqua" in to_card(pokemon("a-9", "Team Aqua's Mightyena")).tags


@pytest.mark.skipif(not os.environ.get("PTCG_CORPUS"), reason="set PTCG_CORPUS to a folder of TCGdex card JSON")
def test_full_corpus():
    assert corpus.check(corpus.load(os.environ["PTCG_CORPUS"])) == []


def test_group_count():
    mewtwo = pokemon("tr-3", "Team Rocket's Mewtwo ex",
                     text="This Pokémon can't attack unless you have 4 or more Team Rocket's Pokémon in play.")
    r = run(padded([(mewtwo, 2)]))
    assert any("needs 4+ Team Rocket's Pokémon in play; the deck has only 2" in m for m in msgs(r))
    r = run(padded([(mewtwo, 2), (pokemon("tr-2", "Team Rocket's Meowth"), 4)]))
    assert not any("needs 4+" in m for m in msgs(r))


def test_energy_coverage():
    special = {"id": "e-9", "name": "Team Rocket's Energy", "category": "Energy", "energyType": "Special",
               "effect": "It provides 2 in any combination of {P} Energy and {D} Energy."}
    assert energy_provides(special) == {"P", "D"}
    assert energy_provides(basic_energy("e-2", "Grass")) == {"G"}

    r = run(padded([(pokemon("y-1", "Yanma", cost=["Grass"]), 4)]))
    assert "Nothing in the deck provides {G} (Grass) for: Yanma (Hit)." in msgs(r, "warning")
    r = run(padded([(pokemon("y-1", "Yanma", cost=["Grass"]), 4), (basic_energy("e-2", "Grass"), 4)]))
    assert not msgs(r, rule="resource")


def test_basic_energy_search():
    search = trainer("t-5", "Earthen Vessel", "Search your deck for up to 2 Basic {F} Energy cards.")
    r = run(padded([(pokemon("p-1", "Abra"), 4), (search, 2)]))
    assert not msgs(r, rule="want")          # it still plays without one: an opportunity, not a warning
    r = run(padded([(pokemon("p-1", "Abra"), 4), (search, 2)]), owned=[basic_energy("e-6", "Fighting")], owned_qty={"e-6": 4})
    assert "e-6" in [s["card_id"] for s in r["suggestions"]]
    torch = trainer("t-6", "Blowtorch", "You can use this card only if you discard a Basic {R} Energy card from your hand.")
    r = run(padded([(pokemon("p-1", "Abra"), 4), (torch, 1)]))
    assert "Blowtorch can only be used by discarding a Basic {R} Energy, but the deck has none." in msgs(r, "warning")


def test_ownership():
    r = run(padded([(pokemon("p-1", "Abra"), 4)]), owned_qty={"p-1": 2})
    assert "Deck uses 4× Abra (p-1) but you own 2." in msgs(r, "warning", "ownership")


def test_to_card():
    c = to_card({**pokemon("sv1-1", "Team Rocket's Meowth", cost=["Darkness"]), "types": ["Darkness"], "hp": 70,
                 "image": "https://img/x", "localId": "1", "set": {"id": "sv1", "name": "Set One"}})
    assert c.section == "pokemon"
    assert c.tags == {"pokemon", "basic", "group:team-rocket"}
    assert c.attrs == {"types": {"D"}, "type_names": ["Darkness"], "stage": "Basic", "hp": 70, "attacks": ["Hit"]}
    assert c.image == "https://img/x/low.webp" and c.image_large == "https://img/x/high.webp"
    assert c.subtitle == "Set One · 1"
    assert to_card({"id": "x", "name": "Brief row"}).section == "other"


def test_overrides():
    raw = trainer("t-9", "Odd Card", "Search your deck for a Basic {W} Energy card.")
    card = overrides.fix_card(raw, to_card(raw), {"Odd Card": lambda raw, card: card.tags.add("special")})
    assert "special" in card.tags
    rules = overrides.fix_rules(raw, card, to_rules(raw), {"Odd Card": lambda raw, card, rules: rules.wants.clear()})
    assert rules.wants == []


def test_named_refs():
    crobat = {"name": "Crobat", "abilities": [{"effect": "Once during your turn, if you played Janine's Secret Art "
                                                        "from your hand this turn, you may draw cards until you have 8 cards in your hand."}],
              "attacks": [{"effect": "Your opponent's Active Pokémon is now Poisoned. During Pokémon Checkup, put 2 damage counters "
                                     "on that Pokémon instead of 1."}]}
    assert "Janine's Secret Art" in named_refs(crobat)
    assert not named_refs(crobat) & {"Once", "Your", "Active Pokémon", "Pokémon Checkup", "Poisoned. During Pokémon Checkup"}
    # a sentence-start verb, after a bracket or a bullet, isn't a name
    assert "Switch" not in named_refs({"name": "X", "attacks": [{"effect": "(Don't apply Weakness.) Switch this Pokémon with 1 of your Benched Pokémon."}]})
    assert "Switch" not in named_refs({"name": "X", "effect": "Choose 1: • Switch your Active Pokémon with 1 of your Benched Pokémon."})
    # a quoted name means any card with it in its name, not one card
    assert "Rotom" not in named_refs({"name": "Rotom ex", "abilities": [{"effect": 'Each of your Pokémon that has "Rotom" in its name may have 2 Tools.'}]})
    assert "Mr. Mime" in named_refs({"name": "X", "effect": "Search your deck for Mr. Mime and put it onto your Bench."})


def test_play_condition_refs():
    floette = {"name": "Ange Floette", "effect": "You can put this card into play only if you discard a Prism Tower in play, and you can "
                                                 "put this card into play during the same turn you play Prism Tower.\nEach Mega Floette ex "
                                                 "in play (both yours and your opponent's) gets +150 HP."}
    assert play_condition_refs(floette) == ["Prism Tower"]
    anthea = {"name": "Anthea & Concordia", "effect": "You can use this card only if you have N's Darmanitan, N's Zoroark ex, N's Vanilluxe, "
                                                      "N's Klinklang, N's Reshiram, and N's Zekrom in play.\nSearch your deck for up to 6 cards."}
    assert play_condition_refs(anthea) == ["N's Darmanitan", "N's Zoroark ex", "N's Vanilluxe", "N's Klinklang", "N's Reshiram", "N's Zekrom"]
    # a kind of card, not a name: the plugin's is_card_name drops it
    assert play_condition_refs({"name": "Glass Trumpet", "effect": "You can use this card only if you have any Tera Pokémon in play."}) == ["Tera Pokémon"]
    req = play_requirement(["Prism Tower"])
    assert (req.verb, [c.label for c in req.routes[0].conditions]) == ("needs", ["Prism Tower"])


def test_tallies_count_pokemon_by_stage():
    from card_deck_tester.checks import tallies
    from card_deck_tester_ptcg.rules import TALLIES
    cards = [to_card({"id": "a", "name": "Pawniard", "category": "Pokemon", "stage": "Basic"}),
             to_card({"id": "b", "name": "Bisharp", "category": "Pokemon", "stage": "Stage1"}),
             to_card({"id": "c", "name": "Kingambit", "category": "Pokemon", "stage": "Stage2"}),
             to_card({"id": "d", "name": "Basic Metal Energy", "category": "Energy", "energyType": "Normal"})]
    assert tallies(list(zip(cards, [4, 2, 2, 10])), TALLIES) == [
        {"label": "Basic", "count": 4}, {"label": "Stage 1", "count": 2}, {"label": "Stage 2", "count": 2}]


def test_to_card_gives_the_collection_hp_max_damage_stage_and_type_names():
    from card_deck_tester_ptcg import PokemonTCG, rules
    raw = {"id": "x-1", "name": "Snorlax", "category": "Pokemon", "stage": "Stage1", "hp": 150, "types": ["Colorless"],
           "attacks": [{"name": "Thump", "damage": "30+"}, {"name": "Body Slam", "damage": "120"}, {"name": "Yawn"}]}
    a = rules.to_card(raw).attrs
    assert (a["hp"], a["max_damage"], a["stage"], a["type_names"]) == (150, 120, "Stage1", ["Colorless"])
    assert "max_damage" not in rules.to_card({**raw, "attacks": [{"name": "Yawn"}]}).attrs
    fire = rules.to_card({"id": "e", "name": "Basic Fire Energy", "category": "Energy", "energyType": "Normal"}).attrs
    assert fire["type_names"] == ["Fire"] and "hp" not in fire
    assert [s.label for s in PokemonTCG.sorts] == ["HP", "Max damage"]
    assert [(g.label, g.attr) for g in PokemonTCG.groups] == [("Type", "type_names"), ("Stage", "stage")]


def test_an_attack_that_counts_named_cards_wants_more_than_its_own_line():
    """Doublade's Weaponized Swords counts Honedge, Doublade and Aegislash in the hand: 1 Honedge and 1 Doublade are its
    own line, so it does no damage (a warning) and owned copies are suggested; a count that only adds to printed damage
    is an opportunity, flagged nowhere."""
    swords = ("Reveal any number of Honedge, Doublade, and Aegislash from your hand, and this attack does 60 damage for each card you "
              "revealed in this way.")
    honedge = pokemon("me03-056", "Honedge")
    doublade = pokemon("me03-057", "Doublade", "Stage1", "Honedge", text=swords)
    doublade["attacks"][0]["name"] = "Weaponized Swords"
    other = pokemon("sv-9", "Honedge")
    r = run(padded([(honedge, 1), (doublade, 1)]), owned=[other])
    assert ("Doublade's Weaponized Swords counts Honedge, Doublade and Aegislash in your hand: the deck has 2, and getting Doublade "
            "into play takes 2 of them, so it does no damage." in msgs(r, "warning", "want"))
    assert any(s["card_id"] == "sv-9" and s["reason"] == "Helps Doublade" for s in r["suggestions"])   # another owned Honedge
    r = run(padded([(honedge, 2), (doublade, 1)]))
    assert not msgs(r, rule="want")                                           # one to reveal
    more = pokemon("x-1", "Leonard", text="This attack does 20 more damage for each Leon card in your discard pile.")
    assert not msgs(run(padded([(more, 1)])), rule="want")                    # it still does its printed damage


def test_an_attack_that_counts_pokemon_with_its_attack_in_the_discard_pile_wants_another():
    """Mad Party counts Pokémon with Mad Party in the discard pile; the one in play is the first of them. A count of
    'each Basic Pokémon and each Evolution card' is of kinds, not names: no want."""
    party = pokemon("sv-mp", "Dedenne", text="This attack does 20 damage for each Pokémon in your discard pile that has the Mad Party attack.")
    party["attacks"][0]["name"] = "Mad Party"
    other = pokemon("sv-mp2", "Pikachu", text="Nothing.")
    other["attacks"][0]["name"] = "Mad Party"
    r = run(padded([(party, 1)]), owned=[other])
    assert ("Dedenne's Mad Party counts Pokémon with Mad Party in your discard pile: the deck has 1, and getting Dedenne into play "
            "takes 1 of them, so it does no damage." in msgs(r, "warning", "want"))
    assert any(s["card_id"] == "sv-mp2" for s in r["suggestions"])
    assert not msgs(run(padded([(party, 2)])), rule="want")
    unown = pokemon("x-2", "Unown", text="This attack does 10 more damage for each Basic Pokémon and each Evolution card in your discard pile.")
    assert not to_rules(unown).wants


def test_rarity_rank_orders_tcgdex_rarities():
    from card_deck_tester_ptcg.rules import rarity_rank
    ranks = [rarity_rank(r) for r in ("Common", "Uncommon", "Rare", "Holo Rare", "Double rare", "Ultra Rare", "Illustration rare",
                                      "Shiny rare", "Special illustration rare", "Hyper rare", "Mega Hyper Rare", "One Diamond", "Four Diamond")]
    assert ranks == [1, 2, 3, 3, 4, 4, 5, 5, 6, 6, 6, 3, 6]
    assert rarity_rank("None") is None and rarity_rank(None) is None
    assert to_card({**pokemon("p-1", "Abra"), "rarity": "Double rare"}).attrs["rarity_rank"] == 4
