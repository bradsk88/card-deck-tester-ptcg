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


def trainer(name, kind, text):
    return {"id": name, "name": name, "category": "Trainer", "trainerType": kind, "effect": text}


NEST = trainer("Nest Ball", "Item", "Search your deck for a Basic Pokémon and put it onto your Bench. Then, shuffle your deck.")
RESEARCH = trainer("Professor's Research", "Supporter", "Discard your hand and draw 7 cards.")
BOSS = trainer("Boss's Orders", "Supporter", "Switch in 1 of your opponent's Benched Pokémon to the Active Spot.")
CHARM = trainer("Bravery Charm", "Tool", "The Basic Pokémon this card is attached to gets +50 HP.")


def test_trainer_plans_cover_all_their_text():
    from card_deck_tester_ptcg.trainers import plan
    assert plan(NEST) and plan(RESEARCH) and plan(BOSS) and plan(CHARM)
    assert plan(trainer("Ultra Ball", "Item", "You can use this card only if you discard 2 other cards from your hand.\n\n"
                        "Search your deck for a Pokémon, reveal it, and put it into your hand. Then, shuffle your deck."))
    assert plan(trainer("Lillie's Determination", "Supporter", "Shuffle your hand into your deck. Then, draw 6 cards. "
                        "If you have exactly 6 Prize cards remaining, draw 8 cards instead."))
    # a piece that isn't known leaves the whole card unplayed
    assert not plan(trainer("Half", "Item", "Draw 2 cards. Your opponent's Active Pokémon is now Asleep."))
    assert not plan(trainer("Stadium", "Stadium", "Once during each player's turn, that player may draw a card."))


def test_items_and_one_supporter_a_turn():
    t = game([EMBER] * 14 + [NEST] * 6 + [RESEARCH] * 6 + [FIRE] * 14, [EMBER] * 20 + [FIRE] * 20, seed=2)
    played = [(s["turn"], s["log"]) for s in t.steps if " plays " in s["log"]]
    assert any("Nest Ball" in l for _, l in played) and any("Professor's Research" in l for _, l in played)
    supporters = [n for n, l in played if "Research" in l]
    assert len(supporters) == len(set(supporters)) and 1 not in supporters
    for p in (0, 1):                                    # still every card somewhere
        assert sum(len(z) for z in t.players[p].values()) + sum(len(x.attached) + len(x.under) for z in t.players[p].values() for x in z) == 40


def test_boss_brings_up_a_pokemon_it_can_knock_out():
    big = mon("Bigwall", 300, attacks=[])
    t = game([EMBER] * 16 + [BOSS] * 8 + [FIRE] * 16, [big] * 10 + [SPROUT] * 30, seed=4)
    assert any(l.startswith("A brings Sprig into B's Active Spot") for l in logs(t))


def test_bravery_charm_adds_hp_to_a_basic():
    t = game([EMBER] * 16 + [CHARM] * 8 + [FIRE] * 16, [EMBER] * 20 + [FIRE] * 20, seed=1)
    assert any(l.startswith("A attaches Bravery Charm to Embling") for l in logs(t))
    m = Match(t, {r["id"]: r for r in (EMBER, CHARM, FIRE)})
    pk = next(x for x in t.pieces.values() if x.card.id == "Embling")
    pk.attached = [next(x for x in t.pieces.values() if x.card.id == "Bravery Charm")]
    assert m.hp(pk) == 110
