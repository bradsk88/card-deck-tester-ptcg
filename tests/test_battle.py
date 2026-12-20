"""Test battles with hand-built TCGdex card JSON."""

import itertools

from card_deck_tester.battle import Table
from card_deck_tester.model import Card
from card_deck_tester_ptcg.battle import ZONES, Match, attack_damage, effect_played, prize_value


def mon(name, hp=60, stage="Basic", evolve_from=None, attacks=(), types=("Fire",), weak=None, retreat=1):
    c = {"id": name, "name": name, "category": "Pokemon", "stage": stage, "hp": hp, "types": list(types), "retreat": retreat,
         "attacks": [{"name": n, "cost": list(cost), "damage": d, **({"effect": e} if e else {})} for n, cost, d, e in attacks]}
    if evolve_from:
        c["evolveFrom"] = evolve_from
    if weak:
        c["weaknesses"] = [{"type": weak, "value": "×2"}]
    return c


def energy(type_):
    return {"id": f"{type_} Energy", "name": f"{type_} Energy", "category": "Energy", "energyType": "Normal"}


FIRE = energy("Fire")
EMBER = mon("Embling", attacks=[("Ember", ["Fire"], "30", None)])
BLAZE = mon("Blazeon", 90, "Stage1", "Embling", [("Blaze", ["Fire", "Fire"], "90", None)])
SPROUT = mon("Sprig", 60, types=("Grass",), weak="Fire", attacks=[("Tackle", ["Fire"], "10", None)])


def game(deck_a, deck_b, seed=1):
    raws = {r["id"]: r for r in deck_a + deck_b}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(r) for r in deck_a], [card(r) for r in deck_b]], ["A", "B"], seed)
    Match(t, raws).play()
    return t


def logs(t):
    return [s["log"] for s in t.steps if s["log"]]


def test_attack_damage_flips_coins():
    heads, tails = (lambda: True), (lambda: False)
    two = {"damage": "", "effect": "Flip 2 coins. This attack does 30 damage for each heads."}
    assert attack_damage(two, 0, heads) == 60 and attack_damage(two, 0, tails) == 0
    more = {"damage": "20+", "effect": "Flip a coin. If heads, this attack does 40 more damage."}
    assert attack_damage(more, 0, heads) == 60 and attack_damage(more, 0, tails) == 20
    flips = itertools.cycle([True, True, False])
    until = {"damage": "", "effect": "Flip a coin until you get tails. This attack does 20 damage for each heads."}
    assert attack_damage(until, 0, lambda: next(flips)) == 40
    assert attack_damage({"damage": "50", "effect": "Flip a coin. If tails, this attack does nothing."}, 0, tails) == 0


def test_effect_played_only_when_all_its_text_is():
    assert effect_played({"effect": ""}) and effect_played({"effect": "Flip 2 coins. This attack does 30 damage for each heads."})
    assert effect_played({"effect": "During your next turn, this Pokémon can't attack."})
    assert effect_played({"effect": "Discard 2 Energy from this Pokémon. During your next turn, this Pokémon can't use Bolt."})
    assert not effect_played({"effect": "Your opponent's Active Pokémon is now Paralyzed."})


def test_prize_values():
    assert [prize_value({"name": n}) for n in ("Pikachu", "Miraidon ex", "Mega Malamar EX", "Zacian V", "Eternatus VMAX")] == [1, 2, 3, 2, 3]


def test_a_game_runs_to_a_winner():
    deck = [EMBER] * 20 + [FIRE] * 20
    t = game(deck, deck)
    assert t.winner in (0, 1) and t.reason.endswith("wins.")
    assert "A draws 7 cards." in logs(t) and "A sets aside 6 Prize cards." in logs(t)
    assert game(deck, deck).steps == t.steps            # same seed, same game
    for p in (0, 1):                                    # every card is somewhere
        assert sum(len(z) for z in t.players[p].values()) + sum(len(x.attached) + len(x.under) for z in t.players[p].values() for x in z) == 40


def test_weakness_doubles_damage():
    t = game([EMBER] * 20 + [FIRE] * 20, [SPROUT] * 40)
    hits = [l for l in logs(t) if l.startswith("Embling uses Ember")]
    assert hits and all(l.endswith("for 60 damage.") for l in hits)


def test_evolving_keeps_energy_and_damage():
    t = game([EMBER] * 10 + [BLAZE] * 10 + [FIRE] * 20, [SPROUT] * 40, seed=3)
    assert any(l.startswith("A evolves Embling into Blazeon") for l in logs(t))
    assert any(l.startswith("Blazeon uses Blaze for 180 damage") for l in logs(t))


def test_cant_attack_next_turn():
    bolt = mon("Boltar", 200, attacks=[("Big Bolt", ["Fire"], "10", "During your next turn, this Pokémon can't attack.")])
    t = game([bolt] + [FIRE] * 39, [mon("Wall", 300, attacks=[])] * 40)     # one Boltar, so no other to switch to
    turns = [s["turn"] for s in t.steps if s["log"].startswith("Boltar uses Big Bolt")]
    assert turns and all(b - a >= 4 for a, b in zip(turns, turns[1:]))     # every other one of A's turns


def test_no_basic_pokemon_loses():
    t = game([FIRE] * 40, [EMBER] * 40)
    assert t.winner == 1 and t.reason == "A has no Basic Pokémon, so B wins."
