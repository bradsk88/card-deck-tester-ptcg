"""Turn-draw simulation with hand-built TCGdex card JSON."""

from card_deck_tester_ptcg.turns import can_pay, damage_of, simulate


def mon(name, stage="Basic", evolve_from=None, attacks=()):
    c = {"id": name, "name": name, "category": "Pokemon", "stage": stage,
         "attacks": [{"name": n, "cost": list(cost), "damage": d} for n, cost, d in attacks]}
    if evolve_from:
        c["evolveFrom"] = evolve_from
    return c


def energy(type_):
    return {"id": type_, "name": f"{type_} Energy", "category": "Energy", "energyType": "Normal"}


ITEM = {"id": "i", "name": "Potion", "category": "Trainer", "trainerType": "Item"}
CHARMANDER = mon("Charmander", attacks=[("Ember", ["Fire", "Colorless"], "30")])
CHARMELEON = mon("Charmeleon", "Stage1", "Charmander", [("Flare", ["Fire", "Fire", "Colorless"], "70+")])


def test_costs_and_damage():
    assert can_pay(["Fire", "Colorless"], [{"R"}, {"W"}])
    assert not can_pay(["Fire", "Fire"], [{"R"}, {"W"}])
    assert can_pay(["Fire", "Water"], [{"R", "W"}, {"R"}])     # the any-type card has to go on Water
    assert damage_of({"damage": "70+"}) == 70 and damage_of({"damage": "50×"}) == 50 and damage_of({}) == 0


def test_coin_flips_count_as_heads():
    assert damage_of({"damage": "20×", "effect": "Flip 3 coins. This attack does 20 damage for each heads."}) == 60
    assert damage_of({"damage": "30+", "effect": "Flip a coin. If heads, this attack does 30 more damage."}) == 60
    assert damage_of({"damage": "10+", "effect": "Flip 2 coins. This attack does 40 more damage for each heads."}) == 90
    assert damage_of({"damage": "50×", "effect": "Flip a coin until you get tails. This attack does 50 damage for each heads."}) == 50
    assert damage_of({"damage": "30×", "effect": "Flip a coin for each Energy attached to this Pokémon. "
                                                 "This attack does 30 damage for each heads."}, energy_count=3) == 90


def test_one_energy_a_turn_and_evolutions_when_in_hand():
    lines = simulate([CHARMANDER, ITEM], [energy("Fire"), energy("Fire"), CHARMELEON, energy("Fire")])
    assert lines == ["0 damage", "30 damage: Charmander's Ember", "30 damage: Charmander's Ember",
                     "70 damage: Charmeleon's Flare"]


def test_builds_toward_the_strongest_attacker():
    big = mon("Big", attacks=[("Smash", ["Fire", "Fire", "Fire"], "200")])
    small = mon("Small", attacks=[("Tap", ["Colorless"], "20")])
    hand = [big, small, energy("Fire"), energy("Fire"), ITEM, ITEM, ITEM]
    lines = simulate(hand, [ITEM, ITEM, energy("Fire")])
    assert lines == ["20 damage: Small's Tap", "20 damage: Small's Tap", "200 damage: Big's Smash"]


def test_no_evolving_on_turn_one_or_onto_a_new_basic():
    assert simulate([ITEM, CHARMELEON, energy("Fire"), energy("Fire"), energy("Fire")], [CHARMANDER, ITEM, ITEM]) == [
        "0 damage", "30 damage: Charmander's Ember", "70 damage: Charmeleon's Flare"]
    assert simulate([], [ITEM]) == ["No Pokémon in play"]
