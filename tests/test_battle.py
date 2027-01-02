"""Test battles with hand-built TCGdex card JSON."""

import itertools
import re

import pytest

from card_deck_tester.battle import Pending, Table
from card_deck_tester.model import Card
from card_deck_tester_ptcg import trainers
from card_deck_tester_ptcg.battle import LOCK, ZONES, Match, attack_damage, effect_played, prize_value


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
    assert effect_played({"effect": "Your opponent's Active Pokémon is now Paralyzed."})
    assert not effect_played({"effect": "Your opponent's Active Pokémon is now Paralyzed. Your opponent can't play Items during their next turn."})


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
    assert hits and all(l.endswith("for 60 damage (Fire Weakness ×2).") for l in hits)


def test_spotlight_shows_weakness_and_resistance_as_a_sum():
    t = game([EMBER] * 20 + [FIRE] * 20, [SPROUT] * 40)
    spots = [o for s in t.steps for o in s["ops"] if o["op"] == "reveal" and o.get("label") == "Ember"]
    assert spots and all(o["n"] == 60 and o["calc"] == "30×2" for o in spots)
    tough = mon("Tough", 200, types=("Psychic",), attacks=[])
    tough["resistances"] = [{"type": "Fire", "value": "-30"}]
    t, mt, a, d = face_off(mon("Hot", attacks=[("Burn", ["Fire"], "40", None)]), tough)
    assert mt.adjusted(40, a, d) == 10 and mt.calc == "40−30"
    tough["weaknesses"] = [{"type": "Fire", "value": "×2"}]
    assert mt.adjusted(40, a, d) == 50 and mt.calc == "40×2−30"
    plain = mon("Plain", 200, types=("Psychic",), attacks=[])
    t, mt, a, d = face_off(mon("Hot", attacks=[("Burn", ["Fire"], "40", None)]), plain)
    assert mt.adjusted(40, a, d) == 40 and mt.calc is None


def test_resistance_takes_its_value_off_and_says_so():
    tough = mon("Tough", 200, types=("Psychic",), attacks=[])
    tough["resistances"] = [{"type": "Fire", "value": "-30"}]
    t = game([EMBER] * 20 + [FIRE] * 20, [tough] * 40)
    hits = [l for l in logs(t) if l.startswith("Embling uses Ember")]
    assert hits and all(l.endswith("for 0 damage (Fire Resistance −30).") for l in hits)


def test_evolving_keeps_energy_and_damage():
    t = game([EMBER] * 10 + [BLAZE] * 10 + [FIRE] * 20, [SPROUT] * 40, seed=3)
    assert any(l.startswith("A evolves Embling into Blazeon") for l in logs(t))
    assert any(l.startswith("Blazeon uses Blaze for 180 damage") for l in logs(t))


def test_cant_attack_next_turn():
    bolt = mon("Boltar", 200, attacks=[("Big Bolt", ["Fire"], "10", "During your next turn, this Pokémon can't attack.")])
    t = game([bolt] + [FIRE] * 39, [mon("Wall", 300, attacks=[])] * 40)     # one Boltar, so no other to switch to
    turns = [s["turn"] for s in t.steps if s["log"].startswith("Boltar uses Big Bolt")]
    assert turns and all(b - a >= 4 for a, b in zip(turns, turns[1:]))     # every other one of A's turns



def test_cant_use_attacks_next_turn_and_its_coin_versions():
    """Boundless Power (Stonjourner me01-081, after ptcg#25): 'can't use attacks' was read as an attack named 'attacks'."""
    for text in ("During your next turn, this Pokémon can't use attacks.",
                 "Flip a coin. If tails, this Pokémon can't attack during your next turn."):
        bolt = mon("Boltar", 200, attacks=[("Big Bolt", ["Fire"], "10", text)])
        t = game([bolt] + [FIRE] * 39, [mon("Wall", 300, attacks=[])] * 40)
        turns = [s["turn"] for s in t.steps if s["log"].startswith("Boltar uses Big Bolt")]
        gaps = [b - a for a, b in zip(turns, turns[1:])]
        assert turns and all(g >= 2 for g in gaps) and (4 in gaps)                   # locked after it (every tails)
        if "tails" in text:
            assert 2 in gaps                                                          # heads: free to attack again
        else:
            assert all(g >= 4 for g in gaps)
    m = LOCK.search("Flip a coin. If heads, this attack does 30 more damage. If tails, during your next turn, this Pokémon can't attack.")
    assert m.group("flip") and m.group("name") is None
    assert LOCK.search("During your next turn, this Pokémon can't use Big Bolt.").group("name") == "Big Bolt"
    assert not LOCK.search("You may do 30 more damage. If you do, during your next turn, this Pokémon can't attack.")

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
    for text in ("Shuffle your hand into your deck. Then, flip a coin. If heads, draw 8 cards. If tails, draw 3 cards.",
                 "Shuffle your hand into your deck. Flip a coin. If heads, draw 8 cards. If tails, draw 1 card.",
                 "Shuffle your hand into your deck and flip a coin. If heads, draw 7 cards. If tails, draw 4 cards."):
        assert plan(trainer("Flip draw", "Supporter", text)), text
    # a piece that isn't known leaves the whole card unplayed
    assert not plan(trainer("Half", "Item", "Draw 2 cards. Your opponent's Active Pokémon is now Asleep."))
    assert not plan(trainer("Stadium", "Stadium", "Once during each player's turn, that player may draw a card."))


def test_items_and_one_supporter_a_turn():
    t = game([EMBER] * 14 + [NEST] * 6 + [RESEARCH] * 6 + [FIRE] * 14, [EMBER] * 20 + [FIRE] * 20, seed=2)
    played = [(s["turn"], s["log"]) for s in t.steps if " plays " in s["log"]]
    assert any("Nest Ball" in l for _, l in played) and any("Professor's Research" in l for _, l in played)
    # each Trainer played is shown to the other side (the page puts it large in the middle)
    assert all(any(o["op"] == "reveal" for o in s["ops"]) for s in t.steps if " plays " in s["log"])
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
    # the HP beside it says what the card says and what the Charm adds: "60 + 50 HP"
    ops = [o for s in t.steps for o in s["ops"] if o["op"] == "limit" and "base" in o]
    assert ops and all(o["n"] - o["base"] == 50 for o in ops)


# --- A person plays seat 0 (Table.choose) ------------------------------------------------

def live(deck_a, deck_b, choices, seed=1):
    """Replay the game with seat 0's `choices` so far, up to the next one needed (t.pending) or the end."""
    from card_deck_tester.battle import Pending
    raws = {r["id"]: r for r in deck_a + deck_b}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(r) for r in deck_a], [card(r) for r in deck_b]], ["You", "AI"], seed)
    t.humans, t.choices = {0}, list(choices)
    try:
        Match(t, raws).play()
    except Pending:
        pass
    return t


def enabled(t):
    return [o["id"] for o in t.pending["options"] if not o.get("off")]


def off(t, id_):
    return next(o.get("off") for o in t.pending["options"] if o["id"] == id_)


def test_a_person_picks_their_active_and_bench():
    deck = [EMBER] * 20 + [FIRE] * 20
    t = live(deck, deck, [])
    assert t.pending["prompt"] == "Choose your Active Pokémon"
    basics = [x for x in t.zone(0, "hand") if x.card.id == "Embling"]
    assert {o["id"] for o in t.pending["options"]} == {f"active:{x.uid}" for x in basics}
    pick = basics[-1]
    t = live(deck, deck, [f"active:{pick.uid}"])
    assert [x.uid for x in t.zone(0, "active")] == [pick.uid] and t.pending["prompt"] == "Put Basic Pokémon on your Bench"
    assert enabled(t) == [f"bench:{x.uid}" for x in basics[:-1]] + ["done"]
    # the Active one clicked again has no move: the reason names the rule, not "not a Basic" (pic13)
    assert t.pending["unlisted"] == "Only a Basic Pokémon from your hand can go on your Bench"
    t = live(deck, deck, [f"active:{pick.uid}", "done"])
    assert t.zone(0, "bench") == [] and len(t.zone(0, "prizes")) == 6 and t.pending["prompt"] == "Your turn"


def test_one_basic_in_the_opening_hand_goes_active_unasked():
    deck = [EMBER] + [FIRE] * 39
    for seed in range(1, 40):
        t = live(deck, deck, [], seed)
        if sum(x.card.id == "Embling" for x in t.zone(0, "hand") + t.zone(0, "active")) == 1:
            break
    assert [x.card.id for x in t.zone(0, "active")] == ["Embling"] and t.pending["prompt"] == "Your turn"
    assert t.choices == [] and len(t.zone(0, "prizes")) == 6
    says = [s["log"] for s in t.steps if "in the Active Spot" in s["log"]]       # dev's 2026-12-23 21:01 shot: "Why was Nidoran auto-chosen?"
    assert says[0].endswith("puts Embling in the Active Spot (the only Basic Pokémon in their hand).") and "only" not in says[1], says


def turn_start(deck_a, deck_b, seed=1):
    """Choices that set up (first Basic Active, empty Bench) and reach seat 0's first turn."""
    choices = []
    t = live(deck_a, deck_b, choices, seed)
    while t.pending["prompt"] in ("Choose your Active Pokémon", "Put Basic Pokémon on your Bench"):     # one Basic asks neither
        choices.append(t.pending["options"][0]["id"] if t.pending["prompt"].startswith("Choose") else "done")
        t = live(deck_a, deck_b, choices, seed)
    return choices, t


def test_turn_options_say_why_a_move_is_off():
    mystery = {"id": "Odd Gadget", "name": "Odd Gadget", "category": "Trainer", "trainerType": "Item",
               "effect": "Do something nobody has written a rule for."}
    deck = [EMBER] * 15 + [FIRE] * 15 + [mystery] * 10
    for seed in range(1, 30):        # a seed where seat 0 goes first and holds Energy and the gadget
        choices, t = turn_start(deck, deck, seed)
        hand = t.zone(0, "hand")
        if t.turn == 1 and any(x.card.id == "Fire Energy" for x in hand) and any(x.card.id == "Odd Gadget" for x in hand):
            break
    else:
        raise AssertionError("no seed found")
    a = t.zone(0, "active")[0]
    assert off(t, "attack:0") == "The player going first can't attack on their first turn"
    gadget = next(x for x in t.zone(0, "hand") if x.card.id == "Odd Gadget")
    assert off(t, f"trainer:{gadget.uid}") == "This app can't play this card yet"
    report = next(o for o in t.pending["options"] if o["id"] == f"trainer:{gadget.uid}")["report"]     # a link to report it, filled in
    assert report.startswith("https://github.com/bradsk88/card-deck-tester-ptcg/issues/new?") and "Odd%20Gadget" in report
    e = next(x for x in t.zone(0, "hand") if x.card.id == "Fire Energy")
    t = live(deck, deck, choices + [f"energy:{e.uid}:{a.uid}"], seed)
    assert [x.card.id for x in t.pieces[a.uid].attached] == ["Fire Energy"]
    assert all(o.get("off") == "You already attached Energy this turn" for o in t.pending["options"] if o["id"].startswith("energy:"))
    t = live(deck, deck, choices + [f"energy:{e.uid}:{a.uid}", "end"], seed)
    assert t.pending["prompt"] == "Your turn" and t.turn == 3          # the AI played turn 2
    assert not off(t, "attack:0")


def test_a_person_plays_a_whole_game_by_replaying_their_choices():
    deck = [EMBER] * 10 + [BLAZE] * 6 + [NEST] * 4 + [RESEARCH] * 4 + [FIRE] * 16
    order = ("evolve:", "energy:", "trainer:", "bench:", "attack:", "active:", "done", "end")
    choices, t = [], live(deck, deck, [])
    for _ in range(500):
        if t.pending is None:
            break
        ids = enabled(t)
        choices.append(next(i for k in order for i in ids if i.startswith(k)))
        t = live(deck, deck, choices)
    assert t.pending is None and t.reason and t.used == len(choices)
    assert any(s["log"].startswith("You evolves") for s in t.steps) and any("You plays" in s["log"] for s in t.steps)
    for p in (0, 1):                                    # still every card somewhere
        assert sum(len(z) for z in t.players[p].values()) + sum(len(x.attached) + len(x.under) for z in t.players[p].values() for x in z) == 40


def test_a_person_picks_their_new_active_after_a_knock_out():
    weak = mon("Twig", 10, types=("Grass",), attacks=[("Poke", ["Grass"], "10", None)])
    deck_a = [weak] * 20 + [FIRE] * 20
    deck_b = [EMBER] * 20 + [FIRE] * 20
    for seed in range(1, 40):
        t = live(deck_a, deck_b, [], seed)
        choices = [t.pending["options"][0]["id"]]
        t = live(deck_a, deck_b, choices, seed)
        bench = [o["id"] for o in t.pending["options"] if o["id"].startswith("bench:")]
        if len(bench) < 2:
            continue
        choices += bench[:2] + ["done"]
        t = live(deck_a, deck_b, choices, seed)
        while t.pending and t.pending["prompt"] == "Your turn":
            choices.append("end")
            t = live(deck_a, deck_b, choices, seed)
        if t.pending and t.pending["prompt"] == "Choose your new Active Pokémon":
            break
    else:
        raise AssertionError("no seed found")
    pick = t.pending["options"][-1]["id"]
    t = live(deck_a, deck_b, choices + [pick], seed)
    assert t.zone(0, "active")[0].uid == int(pick.split(":")[1])


# --- "If <condition>, this attack does nothing." -------------------------------------------

CRAMORANT = mon("Hop's Cramorant", 110, types=("Colorless",), attacks=[("Fickle Spitting", ["Colorless"], "120",
                "If your opponent doesn't have exactly 3 or 4 Prize cards remaining, this attack does nothing.")])
HAWLUCHA = mon("Hawlucha", 70, types=("Fighting",), attacks=[("Flying Press", ["Colorless"], "130",
               "If your opponent's Active Pokémon isn't a Pokémon-EX, this attack does nothing.")])
PRIMEAPE = mon("Primeape", 90, types=("Fighting",), attacks=[("Frenzy", ["Colorless"], "100",
               "If this Pokémon isn't Confused, this attack does nothing.")])
COLORLESS = energy("Colorless")


def face_off(attacker, defender, prizes_left=6):
    """A table with `attacker` Active (one Energy on it) against `defender`, the opponent holding `prizes_left`."""
    raws = {r["id"]: r for r in (attacker, defender, COLORLESS, EMBER)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(attacker), card(COLORLESS)], [card(defender)] + [card(EMBER)] * prizes_left], ["A", "B"], 1)
    a, e = t.zone(0, "deck")
    d, *prizes = t.zone(1, "deck")
    t.move(a, "active"); t.attach(e, a); t.move(d, "active")
    for x in prizes:
        t.move(x, "prizes")
    t.turn = 3
    return t, Match(t, raws), a, d


def test_fickle_spitting_does_nothing_unless_the_opponent_has_3_or_4_prizes():
    for left, hits in ((6, False), (5, False), (4, True), (3, True), (2, False)):
        t, mt, a, d = face_off(CRAMORANT, mon("Big", 300), left)
        why = mt.does_nothing(a, mt.attacks(a)[0])
        assert (why is None) == hits, left
        assert mt.ready_damage(a) == (120 if hits else 0)
        mt.attack(0)        # the AI uses it only when it does something
        assert d.marks == (120 if hits else 0)
    t, mt, a, d = face_off(CRAMORANT, mon("Big", 300), 6)
    assert mt.does_nothing(a, mt.attacks(a)[0]) == "your opponent has 6 Prize cards left"
    mt.strike(0, mt.attacks(a)[0])                     # used anyway (a person may): no damage, said why
    assert d.marks == 0 and logs(t)[-1] == "Hop's Cramorant uses Fickle Spitting, which does nothing: your opponent has 6 Prize cards left."


def test_flying_press_only_hits_a_pokemon_ex_and_frenzy_needs_confusion():
    t, mt, a, d = face_off(HAWLUCHA, mon("Big", 300))
    assert mt.does_nothing(a, mt.attacks(a)[0]) == "the opponent's Active Pokémon isn't a Pokémon-EX"
    t, mt, a, d = face_off(HAWLUCHA, mon("Mewtwo-EX", 300))
    assert mt.does_nothing(a, mt.attacks(a)[0]) is None
    t, mt, a, d = face_off(PRIMEAPE, mon("Big", 300))
    assert "isn't Confused" in mt.does_nothing(a, mt.attacks(a)[0]) and mt.ready_damage(a) == 0


def test_a_persons_attack_button_says_when_it_does_nothing():
    t, mt, a, d = face_off(CRAMORANT, mon("Big", 300), 6)
    attack = next(o for o in mt.turn_options(0, False, False) if o["id"] == "attack:0")
    assert not attack.get("off") and attack["note"] == "Does nothing now: your opponent has 6 Prize cards left"
    assert effect_played(mt.attacks(a)[0])


def test_effects_that_need_no_choice():
    def hit(text, damage="30", attacker_hp=100, defender_marks=0, a_marks=0):
        t, mt, a, d = face_off(mon("Att", attacker_hp, attacks=[("Go", ["Colorless"], damage, text)]), mon("Big", 300))
        t.mark(d, defender_marks); t.mark(a, a_marks)
        mt.strike(0, mt.attacks(a)[0])
        return t, mt, a, d
    t, mt, a, d = hit("This Pokémon also does 10 damage to itself.")
    assert (a.marks, d.marks) == (10, 30) and effect_played(mt.attacks(a)[0])
    t, mt, a, d = hit("Heal 20 damage from this Pokémon.", a_marks=50)
    assert a.marks == 30
    t, mt, a, d = hit("This attack does 10 more damage for each damage counter on this Pokémon.", a_marks=40)
    assert d.marks == 70
    t, mt, a, d = hit("If your opponent's Active Pokémon already has any damage counters on it, this attack does 60 more damage.", defender_marks=10)
    assert d.marks == 100
    cross_cut = "If your opponent's Active Pokémon is an Evolution Pokémon, this attack does 50 more damage."
    t, mt, a, d = hit(cross_cut)
    assert d.marks == 30 and effect_played(mt.attacks(a)[0])     # "Big" is a Basic Pokémon
    t, mt, a, d = hit("If your opponent's Active Pokémon has 4 or more damage counters on it, that Pokémon is Knocked Out.", "0", defender_marks=40)
    assert d.zone == "discard" and t.winner == 0           # Knocked Out (B has no Bench, so A wins)
    t, mt, a, d = hit("During your opponent's next turn, this Pokémon takes 50 less damage from attacks (after applying Weakness and Resistance).")
    assert mt.adjusted(80, d, a) == 80                    # not until the opponent's turn
    t.turn += 1
    assert mt.adjusted(80, d, a) == 30


def test_paw_cket_pilfer_shuffles_a_card_from_their_hand_into_their_deck():
    t, mt, a, d = face_off(mon("Meowth", attacks=[("Paw-cket Pilfer", ["Colorless"], "", "Choose a random card from your opponent's hand. "
                                                   "Your opponent reveals that card and shuffles it into their deck.")]), mon("Big", 300))
    t.draw(1, 3, src="prizes", dst="hand")
    mt.strike(0, mt.attacks(a)[0])
    assert len(t.zone(1, "hand")) == 2 and len(t.zone(1, "deck")) == 1
    assert any(o["op"] == "reveal" for s in t.steps for o in s["ops"])


def test_knock_off_discards_a_random_card_from_their_hand():
    t, mt, a, d = face_off(mon("Inkay", attacks=[("Knock Off", ["Darkness"], "10", "Discard a random card from your opponent's hand.")]), mon("Big", 300))
    t.draw(1, 3, src="prizes", dst="hand")
    mt.strike(0, mt.attacks(a)[0])
    assert len(t.zone(1, "hand")) == 2 and len(t.zone(1, "discard")) == 1 and d.marks == 10
    assert any(o["op"] == "reveal" for s in t.steps for o in s["ops"])


def bench_search_table(text, basics=3):
    """face_off, with `basics` Embling in the attacker's deck and an attack that searches the deck for them."""
    att = mon("Morpeko", attacks=[("Call for Family", ["Colorless"], "", text)])
    raws = {r["id"]: r for r in (att, COLORLESS, EMBER, SPROUT)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(att), card(COLORLESS)] + [card(EMBER)] * basics, [card(SPROUT)]], ["A", "B"], 1)
    a, e, *_ = t.zone(0, "deck")
    d, = t.zone(1, "deck")
    t.move(a, "active"); t.attach(e, a); t.move(d, "active")
    t.turn = 3
    return t, Match(t, raws), a


def test_call_for_family_benches_basics_from_the_deck():
    for text, n in [("Search your deck for up to 2 Basic Pokémon and put them onto your Bench. Then, shuffle your deck.", 2),
                    ("Search your deck for a Basic Pokémon and put it onto your Bench. Shuffle your deck afterward.", 1),
                    ("Search your deck for 2 Basic Pokémon and put them onto your Bench. Shuffle your deck afterward.", 2)]:
        t, mt, a = bench_search_table(text)
        assert effect_played(mt.attacks(a)[0])
        mt.strike(0, mt.attacks(a)[0])
        assert [x.card.name for x in t.zone(0, "bench")] == ["Embling"] * n, text
    t, mt, a = bench_search_table("Search your deck for up to 2 Basic Pokémon and put them onto your Bench. Then, shuffle your deck.", basics=1)
    mt.strike(0, mt.attacks(a)[0])
    assert len(t.zone(0, "bench")) == 1                   # only what the deck has


def discard_attach_table(text):
    """face_off: the attacker's one attack is `text`; Embling (needs Fire) and Puddly (needs Water) on its Bench; a Fire
    and a Water Energy in its discard pile."""
    att = mon("Furfrou", attacks=[("Energy Assist", ["Colorless"], "", text)])
    puddle = mon("Puddly", types=("Water",), attacks=[("Splash", ["Water"], "30", None)])
    water = energy("Water")
    raws = {r["id"]: r for r in (att, FIRE, EMBER, puddle, water, SPROUT)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(att), card(FIRE), card(EMBER), card(puddle), card(FIRE), card(water)], [card(SPROUT)]], ["A", "B"], 1)
    a, e, ember, pud, f, w = t.zone(0, "deck")
    d, = t.zone(1, "deck")
    t.move(a, "active"); t.attach(e, a); t.move(ember, "bench"); t.move(pud, "bench"); t.move(f, "discard"); t.move(w, "discard")
    t.move(d, "active")
    t.turn = 3
    return t, Match(t, raws), a, ember, pud


def test_energy_from_the_discard_pile_onto_your_pokemon():
    on = lambda pk: [x.card.name for x in pk.attached]
    t, mt, a, ember, pud = discard_attach_table("Attach a Basic Energy card from your discard pile to 1 of your Benched Pokémon.")
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert sorted(on(ember) + on(pud)) in (["Fire Energy"], ["Water Energy"]) and len(t.zone(0, "discard")) == 1
    assert on(ember) in ([], ["Fire Energy"]) and on(pud) in ([], ["Water Energy"])     # each where it helps
    t, mt, a, ember, pud = discard_attach_table("Attach up to 2 Basic {R} Energy cards from your discard pile to this Pokémon.")
    mt.strike(0, mt.attacks(a)[0])
    assert on(a) == ["Fire Energy", "Fire Energy"] and [x.card.name for x in t.zone(0, "discard")] == ["Water Energy"]
    t, mt, a, ember, pud = discard_attach_table("Attach up to 2 basic Energy cards from your discard pile to your Pokémon in any way you like.")
    mt.strike(0, mt.attacks(a)[0])
    assert on(ember) == ["Fire Energy"] and on(pud) == ["Water Energy"]
    t, mt, a, ember, pud = discard_attach_table("Attach 2 Basic Energy cards from your discard pile to 1 of your Benched Pokémon.")
    mt.strike(0, mt.attacks(a)[0])
    assert sorted(on(ember) + on(pud)) == ["Fire Energy", "Water Energy"] and (not on(ember) or not on(pud))     # both on one
    t, mt, a, ember, pud = discard_attach_table("Attach a Fire Energy card from your discard pile to each of your Benched Pokémon.")
    mt.strike(0, mt.attacks(a)[0])
    assert on(ember) == ["Fire Energy"] and on(pud) == []
    assert any("from their discard pile" in l for l in logs(t))
    # mid-sentence it is not this effect
    t, mt, a, *_ = discard_attach_table("Flip a coin. If heads, attach a Basic Energy card from your discard pile to this Pokémon.")
    assert not effect_played(mt.attacks(a)[0])


def snipe_table(text, marks=(0, 30)):
    """face_off against Big (300 HP) with two Benched Sprig (60 HP) carrying `marks` damage; the attack is `text`."""
    att = mon("Sneasel", attacks=[("Strike the Sleeper", ["Colorless"], "", text)])
    big = mon("Big", 300)
    raws = {r["id"]: r for r in (att, FIRE, big, SPROUT, EMBER)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(att), card(FIRE)] + [card(EMBER)] * 3, [card(big), card(SPROUT), card(SPROUT)]], ["A", "B"], 1)
    a, e, *_ = t.zone(0, "deck")
    d, s1, s2, *_ = t.zone(1, "deck")
    t.move(a, "active"); t.attach(e, a); t.move(d, "active"); t.move(s1, "bench"); t.move(s2, "bench")
    t.mark(s1, marks[0]); t.mark(s2, marks[1])
    t.draw(0, 3, src="deck", dst="prizes")
    t.turn = 3
    return t, Match(t, raws), a, d, s1, s2


EXCITING_DANCE = ("Switch this Pokémon with 1 of your Benched Pokémon. If you do, switch out your opponent's Active Pokémon to the "
                  "Bench. (Your opponent chooses the new Active Pokémon.)")


def test_exciting_dance_switches_the_attacker_then_switches_their_active_out():
    """Exciting Dance (Quaquaval ex sv02-052, ptcg#67) and its siblings (Bounce, Wormhole, Rapid Spin): the attacker switches with
    1 of your Benched Pokémon first, then "If you do" switches their Active out."""
    for text in (EXCITING_DANCE, "Switch this Pokémon with 1 of your Benched Pokémon.", "Switch Exeggutor with 1 of your Benched Pokémon.",
                 "Switch this Pokémon with 1 of your Benched Pokémon. If you do, your opponent switches their Active Pokémon with 1 of "
                 "their Benched Pokémon.",
                 "Switch this Pokémon with 1 of your Benched Pokémon. Then, your opponent switches his or her Active Pokémon with 1 of "
                 "his or her Benched Pokémon.", "You may switch this Pokémon with 1 of your Benched Pokémon."):
        assert effect_played({"effect": text}), text
    t, mt, a, d, s1, s2 = snipe_table(EXCITING_DANCE)
    mine = t.zone(0, "prizes")[0]
    t.move(mine, "bench")
    mt.strike(0, mt.attacks(a)[0])
    assert a.zone == "bench" and t.zone(0, "active") == [mine] and d.zone == "bench" and t.zone(1, "active")[0] in (s1, s2)
    log = " ".join(s["log"] for s in t.steps)
    assert log.index("A switches Sneasel with Embling.") < log.index("B switches Big out for Sprig.")


def test_exciting_dance_with_no_bench_of_your_own_leaves_their_active_as_the_switch_needs_yours():
    t, mt, a, d, s1, s2 = snipe_table(EXCITING_DANCE)
    mt.strike(0, mt.attacks(a)[0])
    assert a.zone == "active" and d.zone == "active"


def test_you_may_switch_lets_a_person_keep_the_attacker_active_or_switch_it():
    for choice, zone in (("skip", "active"), ("switch", "bench")):
        t, mt, a, d, s1, s2 = snipe_table("You may switch this Pokémon with 1 of your Benched Pokémon.")
        t.move(t.zone(0, "prizes")[0], "bench")
        t.humans, t.choices = {0}, [choice]
        mt.strike(0, mt.attacks(a)[0])
        assert a.zone == zone, choice


def test_damage_to_the_other_sides_bench():
    sleeper = ("This attack does 20 damage to 1 of your opponent's Benched Pokémon for each damage counter on that Pokémon. "
               "(Don't apply Weakness and Resistance for Benched Pokémon.)")
    t, mt, a, d, s1, s2 = snipe_table(sleeper)
    assert effect_played(mt.attacks(a)[0])
    assert not mt.strike(0, mt.attacks(a)[0])
    assert s2.zone == "discard" and s1.marks == 0 and d.zone == "active" and len(t.zone(0, "hand")) == 1     # 3 counters: 60, a Knock Out
    assert not any("sends out" in l for l in logs(t))                                                         # the Active stays
    t, mt, a, d, s1, s2 = snipe_table("This attack also does 20 damage to 1 of your opponent's Benched Pokémon. "
                                      "(Don't apply Weakness and Resistance for Benched Pokémon.)")
    mt.strike(0, mt.attacks(a)[0])
    assert (s1.marks, s2.marks) == (0, 50)                                                                   # the one it comes closest to Knocking Out
    t, mt, a, d, s1, s2 = snipe_table("Does 10 damage to each of your opponent's Benched Pokémon. (Don't apply Weakness and "
                                      "Resistance for Benched Pokémon.)")
    mt.strike(0, mt.attacks(a)[0])
    assert (s1.marks, s2.marks) == (10, 40)
    t, mt, a, d, s1, s2 = snipe_table("This attack does 10 damage to each of your opponent's Benched Pokémon that has any damage counters on it.")
    mt.strike(0, mt.attacks(a)[0])
    assert (s1.marks, s2.marks) == (0, 40)
    t, mt, a, d, s1, s2 = snipe_table("Put 2 damage counters on 2 of your opponent's Benched Pokémon.")
    mt.strike(0, mt.attacks(a)[0])
    assert (s1.marks, s2.marks) == (20, 50)
    t, mt, a, d, s1, s2 = snipe_table("Flip a coin. If heads, this attack does 20 damage to each of your opponent's Benched Pokémon.")
    assert not effect_played(mt.attacks(a)[0])
    # the last Prize card from the Bench wins
    t, mt, a, d, s1, s2 = snipe_table(sleeper)
    t.draw(0, 2, src="prizes", dst="discard")
    assert mt.strike(0, mt.attacks(a)[0]) and t.winner == 0



def test_a_person_picks_the_benched_pokemon_an_attack_hits():
    """Stony Kick (Stonjourner me01-081, ptcg#25) picked its Benched target for the player; so did 2-of counters."""
    from card_deck_tester.battle import Pending
    kick = "This attack also does 20 damage to 1 of your opponent's Benched Pokémon. (Don't apply Weakness and Resistance for Benched Pokémon.)"
    t, mt, a, d, s1, s2 = snipe_table(kick)
    t.humans, t.choices = {0}, []
    try:
        mt.strike(0, mt.attacks(a)[0])
        assert False, "no choice asked"
    except Pending:
        pass
    assert t.pending["prompt"] == "Choose the Pokémon on B's Bench to do 20 damage to"
    assert sorted(o["id"] for o in t.pending["options"]) == sorted([f"in:{s1.uid}", f"in:{s2.uid}"])
    t, mt, a, d, s1, s2 = snipe_table(kick)
    t.humans, t.choices = {0}, [f"in:{s1.uid}"]
    mt.strike(0, mt.attacks(a)[0])
    assert (s1.marks, s2.marks) == (20, 30)                     # not the AI's pick (s2, nearer a Knock Out)
    t, mt, a, d, s1, s2 = snipe_table("Put 2 damage counters on 2 of your opponent's Benched Pokémon.")
    t.humans, t.choices = {0}, [f"in:{s1.uid}"]                 # the second has one left to pick: no question
    mt.strike(0, mt.attacks(a)[0])
    assert (s1.marks, s2.marks) == (20, 50)

def test_ai_knocks_out_a_damaged_benched_pokemon_with_strike_the_sleeper():
    att = mon("Sneasel", 70, attacks=[("Strike the Sleeper", ["Colorless"], "", "This attack does 20 damage to 1 of your opponent's "
                                       "Benched Pokémon for each damage counter on that Pokémon."), ("Slap", ["Colorless"], "20", None)])
    t, mt, a, d, s1, s2 = snipe_table("")
    mt.raws["Sneasel"] = att
    mt.attack(0)
    assert used(t) == ["Strike the Sleeper"] and s2.zone == "discard"


def hand_table(text, hand, damage=""):
    """face_off against a defender holding `hand` (raw cards), the attacker's one attack being `text`."""
    att = mon("Att", attacks=[("Go", ["Colorless"], damage, text)])
    big = mon("Big", 300)
    raws = {r["id"]: r for r in [att, big, COLORLESS, *hand]}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(att), card(COLORLESS)], [card(big)] + [card(r) for r in hand]], ["A", "B"], 1)
    a, e = t.zone(0, "deck")
    d, *rest = t.zone(1, "deck")
    t.move(a, "active"); t.attach(e, a); t.move(d, "active")
    for x in rest:
        t.move(x, "hand")
    t.turn = 3
    mt = Match(t, raws)
    assert effect_played(mt.attacks(a)[0]), text
    return t, mt, a, d


def test_random_cards_from_their_hand_every_wording():
    five = [EMBER] * 5
    for text, hand_left, discard, deck in [
            ("Choose 1 card from your opponent's hand without looking and discard it.", 4, 1, 0),
            ("Choose 2 random cards from your opponent's hand. Your opponent reveals those cards and shuffles them into their deck.", 3, 0, 2),
            ("Choose 1 card from your opponent's hand without looking. Look at the card you chose, then have your opponent shuffle "
             "that card into his or her deck.", 4, 0, 1),
            ("Choose a random card from your opponent's hand. Your opponent reveals that card and shuffles it into his or her deck.", 4, 0, 1),
            ("Discard random cards from your opponent's hand until they have 3 cards in their hand.", 3, 2, 0),
            ("If your opponent has 6 or more cards in his or her hand, discard a number of cards without looking until your opponent "
             "has 6 cards left in his or her hand.", 5, 0, 0)]:
        t, mt, a, d = hand_table(text, five)
        mt.strike(0, mt.attacks(a)[0])
        assert (len(t.zone(1, "hand")), len(t.zone(1, "discard")), len(t.zone(1, "deck"))) == (hand_left, discard, deck), text


def test_random_discard_on_heads_only():
    results = set()
    for seed in range(12):
        t, mt, a, d = hand_table("Flip a coin. If heads, discard a random card from your opponent's hand.", [EMBER] * 3)
        t.rng.seed(seed)
        mt.strike(0, mt.attacks(a)[0])
        heads = [o["heads"] for s in t.steps for o in s["ops"] if o["op"] == "flip"]
        assert len(heads) == 1 and len(t.zone(1, "discard")) == (1 if heads[0] else 0)
        results.add(heads[0])
    assert results == {True, False}


def test_damage_counting_their_hand():
    item = trainer("Ball", "Item", "x")
    sup = trainer("Prof", "Supporter", "x")
    for text, damage, hand, want in [
            ("This attack does 20 damage for each card in your opponent's hand.", "20×", [EMBER] * 4, 80),
            ("This attack does 10 more damage for each card in your opponent's hand.", "30+", [EMBER] * 2, 50),
            ("Your opponent reveals their hand. This attack does 30 damage for each Trainer card you find there.", "30×", [item, sup, EMBER], 60),
            ("Your opponent reveals their hand. This attack does 50 damage for each Supporter card you find there.", "50×", [item, sup], 50),
            ("If your opponent has 3 or fewer cards in their hand, this attack does 90 more damage.", "60+", [EMBER] * 3, 150),
            ("If your opponent has 3 or fewer cards in their hand, this attack does 90 more damage.", "60+", [EMBER] * 4, 60)]:
        t, mt, a, d = hand_table(text, hand, damage)
        mt.strike(0, mt.attacks(a)[0])
        assert d.marks == want, text
    t, mt, a, d = hand_table("Your opponent reveals their hand.", [item, EMBER], "10")
    mt.strike(0, mt.attacks(a)[0])
    assert "Att uses Go (seeing B's hand: Ball, Embling) for 10 damage." in logs(t)


def ai_table(att, opp, bench=(), deck=(), energy_on_bench=0, seed=1):
    """A's Active `att` (one Colorless Energy, plus Energy on each benched one if asked) against B's Active `opp`
    (also one Energy on it), A's Bench and deck as given; turn 3, B holding 3 cards."""
    raws = {r["id"]: r for r in [att, opp, COLORLESS, EMBER, *bench, *deck]}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(att), card(COLORLESS)] + [card(r) for r in bench] + [card(COLORLESS)] * (len(bench) * energy_on_bench)
                      + [card(r) for r in deck], [card(opp), card(COLORLESS)] + [card(EMBER)] * 3], ["A", "B"], seed)
    a, e, *rest = t.zone(0, "deck")
    t.move(a, "active"); t.attach(e, a)
    for b in rest[:len(bench)]:
        t.move(b, "bench")
        for x in [x for x in t.zone(0, "deck") if x.card.id == "Colorless Energy"][:energy_on_bench]:
            t.attach(x, b)
    d, de, *hand = t.zone(1, "deck")
    t.move(d, "active"); t.attach(de, d)
    for x in hand:
        t.move(x, "hand")
    t.turn = 3
    mt = Match(t, raws)
    mt.fuzz = 0
    return t, mt


def used(t):
    return [re.match(r"(.+?)(?: \(| for \d|,|$)", l.split(" uses ")[1]).group(1) for l in logs(t) if " uses " in l]


def test_ai_benches_with_call_for_family_on_an_empty_bench():
    att = mon("Morpeko", 70, attacks=[("Call for Family", ["Colorless"], "", "Search your deck for up to 2 Basic Pokémon and put them "
                                       "onto your Bench. Then, shuffle your deck."), ("Slap", ["Colorless"], "10", None)])
    t, mt = ai_table(att, mon("Big", 300), deck=[EMBER] * 3)
    mt.attack(0)
    assert used(t) == ["Call for Family"] and len(t.zone(0, "bench")) == 2
    t, mt = ai_table(att, mon("Big", 300), deck=[])       # nothing to find: it slaps
    mt.attack(0)
    assert used(t) == ["Slap"]


def test_ai_takes_the_knock_out_over_more_damage():
    att = mon("Att", 100, attacks=[("Poke", ["Colorless"], "30", None), ("Smash", ["Colorless"], "60", "This Pokémon also does 30 damage to itself.")])
    t, mt = ai_table(att, mon("Small", 30))
    mt.attack(0)
    assert used(t) == ["Poke"]                            # both Knock Out: the one that doesn't hurt itself


def test_ai_retreats_from_a_knock_out_to_one_that_survives():
    weak = mon("Weak", 60, attacks=[("Peck", ["Colorless"], "10", None)])
    tank = mon("Tank", 300, attacks=[("Thump", ["Colorless"], "20", None)])
    brute = mon("Brute", 300, attacks=[("Crush", ["Colorless"], "100", None)])
    t, mt = ai_table(weak, brute, bench=[tank], energy_on_bench=1)
    mt.retreat(0)
    assert t.zone(0, "active")[0].card.name == "Tank"
    t, mt = ai_table(weak, mon("Soft", 300, attacks=[("Pat", ["Colorless"], "10", None)]), bench=[tank], energy_on_bench=1)
    mt.retreat(0)
    assert t.zone(0, "active")[0].card.name == "Weak"     # no threat: it stays


def test_ai_fuzz_sometimes_picks_the_close_second_best():
    att = mon("Att", 100, attacks=[("A", ["Colorless"], "30", None), ("B", ["Colorless"], "32", None)])
    picks = set()
    for seed in range(30):
        t, mt = ai_table(att, mon("Big", 300), seed=seed)
        mt.fuzz = 0.15
        mt.attack(0)
        picks.update(used(t))
    assert picks == {"A", "B"}
    t, mt = ai_table(att, mon("Big", 300))
    mt.attack(0)
    assert used(t) == ["B"]                               # without fuzz, always the best


def test_damage_to_itself_can_knock_out_the_attacker():
    t, mt, a, d = face_off(mon("Att", 20, attacks=[("Go", ["Colorless"], "10", "This Pokémon also does 30 damage to itself.")]), mon("Big", 300))
    assert mt.strike(0, mt.attacks(a)[0])                 # A has no Bench: B wins
    assert a.zone == "discard"


def test_damage_counting_their_actives_retreat_cost():
    """Superpowered Throw (Heracross sv01-002, ptcg#31) and its siblings: more/less/plain/minus for each {C} in the Retreat Cost."""
    def hit(damage, text, retreat):
        t, mt, a, d = face_off(mon("Att", attacks=[("Go", ["Colorless"], damage, text)]), mon("Big", 300, retreat=retreat))
        assert effect_played(mt.attacks(a)[0]), text
        mt.strike(0, mt.attacks(a)[0])
        return d.marks
    assert hit("30+", "This attack does 30 more damage for each {C} in your opponent's Active Pokémon's Retreat Cost.", 3) == 120
    assert hit("30+", "This attack does 30 more damage for each {C} in your opponent's Active Pokémon's Retreat Cost.", 0) == 30
    assert hit("20×", "This attack does 20 damage for each Colorless in your opponent’s Active Pokémon’s Retreat Cost.", 2) == 40
    assert hit("90-", "This attack does 30 less damage for each {C} in your opponent's Active Pokémon's Retreat Cost.", 2) == 30
    assert hit("90-", "This attack does 30 less damage for each {C} in your opponent's Active Pokémon's Retreat Cost.", 4) == 0
    assert hit("50-", "Does 50 damage minus 10 damage for each Colorless in the Defending Pokémon's Retreat Cost.", 1) == 40
    assert hit("30+", "If your opponent's Active Pokémon has no Retreat Cost, this attack does 80 more damage.", 0) == 110
    assert hit("30+", "If your opponent's Active Pokémon has no Retreat Cost, this attack does 80 more damage.", 1) == 30


def test_more_damage_if_the_opponents_active_is_a_kind():
    """Cross-Cut (Seviper sv02-137) and its siblings: stage, ex/V/EX/GX by name, a type, two kinds with "or"."""
    def hit(kind, defender):
        t, mt, a, d = face_off(mon("Att", attacks=[("Go", ["Colorless"], "30", f"If your opponent's Active Pokémon is {kind}, this attack "
                                                   "does 50 more damage.")]), defender)
        assert effect_played(mt.attacks(a)[0]), kind
        mt.strike(0, mt.attacks(a)[0])
        return d.marks
    assert hit("an Evolution Pokémon", mon("Pawmo", 300, stage="Stage1", evolve_from="Pawmi")) == 80
    assert hit("a Basic Pokémon", mon("Big", 300)) == 80
    assert hit("a Stage 2 Pokémon", mon("Pawmo", 300, stage="Stage1")) == 30
    assert hit("a Pokémon ex", mon("Miraidon ex", 300)) == 80
    assert hit("a Pokémon ex", mon("Miraidon", 300)) == 30
    assert hit("a Pokémon ex or Pokémon V", mon("Zarude V", 300)) == 80
    assert hit("a Pokémon-EX", mon("Mewtwo-EX", 300)) == 80
    assert hit("a {G} Pokémon", mon("Big", 300, types=("Grass",))) == 80
    assert hit("a Grass or Metal Pokémon", mon("Big", 300, types=("Metal",))) == 80
    assert hit("a Dragon Pokémon", mon("Big", 300)) == 30
    t, mt, a, d = face_off(mon("Att", attacks=[("Cross-Cut", ["Colorless"], "30", "If your opponent’s Active Pokémon is an Evolution "
                                                "Pokémon, this attack does 60 more damage.")]), mon("Big", 300, stage="Stage2"))
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 90     # older printings write ’
    t, mt, a, d = face_off(mon("Att", attacks=[("Go", ["Colorless"], "30", "If your opponent's Active Pokémon is Poisoned, this attack does "
                                                "50 more damage.")]), mon("Big", 300))
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 30                            # not Poisoned
    t, mt, a, d = face_off(mt.raws["Att"], mon("Big", 300))
    mt.inflict(d, ["Poisoned"]); mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 80


def table_with(attacker, defender, mine=(), deck=()):
    """`attacker` Active with the cards in `mine` attached, its deck `deck`, against `defender`."""
    raws = {r["id"]: r for r in (attacker, defender, *mine, *deck)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(attacker), *map(card, mine), *map(card, deck)], [card(defender)]], ["A", "B"], 1)
    a, *rest = t.zone(0, "deck")
    t.move(a, "active")
    for e in rest[:len(mine)]:
        t.attach(e, a)
    d, = t.zone(1, "deck")
    t.move(d, "active")
    t.turn = 3
    return t, Match(t, raws), a, d


def test_lead_puts_a_supporter_from_the_deck_into_the_hand():
    """Lead (Zubat sv06.5-027), and searches for other kinds the same way."""
    lead = mon("Zubat", attacks=[("Lead", ["Colorless"], "", "Search your deck for a Supporter card, reveal it, and put it into your hand. "
                                  "Then, shuffle your deck.")])
    t, mt, a, d = table_with(lead, mon("Big", 300), deck=[NEST, RESEARCH, FIRE])
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert [mt.name(x) for x in t.zone(0, "hand")] == ["Professor's Research"] and len(t.zone(0, "deck")) == 2
    energies = mon("Att", attacks=[("Go", ["Colorless"], "", "Search your deck for up to 2 basic Energy cards, reveal them, and put them into "
                                    "your hand. Then, shuffle your deck.")])
    t, mt, a, d = table_with(energies, mon("Big", 300), deck=[FIRE, NEST, FIRE, FIRE])
    mt.strike(0, mt.attacks(a)[0])
    assert [mt.name(x) for x in t.zone(0, "hand")] == ["Fire Energy"] * 2
    melony = mon("Att", attacks=[("Go", ["Colorless"], "", "Search your deck for up to 2 Melony cards, reveal them, and put them into your "
                                  "hand. Then, shuffle your deck.")])
    assert not effect_played(table_with(melony, mon("Big", 300))[1].attacks(table_with(melony, mon("Big", 300))[2])[0])


def test_power_charger_attaches_energy_from_the_deck_to_the_attacker():
    """Power Charger (Bewear sv06.5-079, ptcg#33) and its siblings (Charge, Flame Charge): Energy from the deck onto this Pokémon."""
    bewear = mon("Bewear", attacks=[("Power Charger", ["Colorless"], "", "Search your deck for a Basic Energy card and attach it to this "
                                     "Pokémon. Then, shuffle your deck.")])
    t, mt, a, d = table_with(bewear, mon("Big", 300), deck=[NEST, FIRE, FIRE])
    assert effect_played(mt.attacks(a)[0])
    had = len(mt.energies(a))
    mt.strike(0, mt.attacks(a)[0])
    assert len(mt.energies(a)) == had + 1 and len(t.zone(0, "deck")) == 2 and d.marks == 0
    two = mon("Att", attacks=[("Go", ["Colorless"], "", "Search your deck for up to 2 Fire Energy cards and attach them to this Pokémon. "
                               "Shuffle your deck afterward.")])
    t, mt, a, d = table_with(two, mon("Big", 300), deck=[FIRE, NEST, FIRE, FIRE])
    had = len(mt.energies(a))
    mt.strike(0, mt.attacks(a)[0])
    assert len(mt.energies(a)) == had + 2 and [mt.name(x) for x in t.zone(0, "deck")].count("Fire Energy") == 1


def test_grass_kagura_attaches_energy_from_the_deck_to_1_of_your_pokemon():
    """Grass Kagura (Teal Mask Ogerpon sv10-026, ptcg#34) and its siblings (Synthesis, Energy Gift, Trinity Nova): Energy
    from the deck onto 1 of your Pokémon, or onto yours in any way you like; a person picks the card, then the Pokémon."""
    from card_deck_tester.battle import Pending
    grass = energy("Grass")
    text = "Search your deck for a Basic {G} Energy card and attach it to 1 of your Pokémon. Then, shuffle your deck."
    oger = mon("Ogerpon", types=("Grass",), attacks=[("Grass Kagura", ["Grass"], "", text)])
    on = lambda pk: [x.card.name for x in pk.attached]

    def kagura(deck=(grass, NEST, grass)):
        t, mt, a, d = table_with(oger, mon("Big", 300), deck=[SPROUT, *deck])
        sprig = next(x for x in t.zone(0, "deck") if x.card.name == "Sprig")
        t.move(sprig, "bench")
        return t, mt, a, sprig

    t, mt, a, sprig = kagura()
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert (on(a) + on(sprig)).count("Grass Energy") == 1 and len(t.zone(0, "deck")) == 2
    t, mt, a, sprig = kagura()
    g1 = next(x for x in t.zone(0, "deck") if x.card.name == "Grass Energy")
    t.humans, t.choices = {0}, [f"take:{g1.uid}"]
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"] == "Choose the Pokémon to attach Grass Energy to"
    assert {o["uids"][0] for o in t.pending["options"]} == {a.uid, sprig.uid}
    t, mt, a, sprig = kagura()
    g1 = next(x for x in t.zone(0, "deck") if x.card.name == "Grass Energy")
    t.humans, t.choices = {0}, [f"take:{g1.uid}", f"onto:{sprig.uid}"]
    mt.strike(0, mt.attacks(a)[0])
    assert on(sprig) == ["Grass Energy"] and on(a) == []
    t, mt, a, sprig = kagura(deck=(NEST, FIRE))
    t.humans = {0}
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"] == "No Basic {G} Energy in your deck"
    nova = mon("Arceus VSTAR", attacks=[("Trinity Nova", ["Colorless"], "", "Search your deck for up to 3 basic Energy cards and attach "
                                          "them to your Pokémon V in any way you like. Then, shuffle your deck.")])
    t, mt, a, d = table_with(nova, mon("Big", 300), deck=[SPROUT, FIRE, FIRE, FIRE, NEST])
    sprig = next(x for x in t.zone(0, "deck") if x.card.name == "Sprig")
    t.move(sprig, "bench")
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert on(a).count("Fire Energy") == 3 and on(sprig) == []      # Sprig isn't a Pokémon V; a VSTAR is


def test_a_person_picks_what_a_trainer_s_discard_cost_discards():
    """Earthen Vessel (ptcg#11) and the other 'only if you discard N other cards' Trainers: a person picks each card to
    discard, with no Done before all N; then its search asks as before. The AI keeps discarding what it needs least."""
    from card_deck_tester.battle import Pending
    vessel = trainer("Earthen Vessel", "Item", "You can use this card only if you discard another card from your hand.\n\nSearch your "
                     "deck for up to 2 Basic Energy cards, reveal them, and put them into your hand. Then, shuffle your deck.")
    assert trainers.auto_note(vessel) is None
    def setup():
        t, mt, a, d = table_with(EMBER, mon("Big", 300), deck=[vessel, NEST, RESEARCH, FIRE, FIRE])
        for x in list(t.zone(0, "deck"))[:3]:
            t.move(x, "hand")
        return t, mt, {mt.name(x): x for x in t.zone(0, "hand")}
    t, mt, h = setup()
    t.humans, t.choices = {0}, []
    with pytest.raises(Pending):
        trainers.play(mt, 0, h["Earthen Vessel"])
    assert t.pending["prompt"] == "Choose a card to discard for Earthen Vessel"
    assert [o["label"] for o in t.pending["options"]] == ["Nest Ball", "Professor's Research"]     # no Done: it's a cost
    t, mt, h = setup()
    t.humans, t.choices = {0}, [f"take:{h['Professor' + chr(39) + 's Research'].uid}"]
    t.choices.append(f"take:{next(x for x in t.zone(0, 'deck') if mt.name(x) == 'Fire Energy').uid}")
    t.choices.append("done")
    trainers.play(mt, 0, h["Earthen Vessel"])
    assert sorted(mt.name(x) for x in t.zone(0, "hand")) == ["Fire Energy", "Nest Ball"]
    assert "Professor's Research" in [mt.name(x) for x in t.zone(0, "discard")]


def test_a_search_that_finds_nothing_shows_a_person_the_deck_and_an_ok():
    """Lead with no Supporter in the deck: the person sees their deck's cards, none to take, and OK; the AI just logs it."""
    from card_deck_tester.battle import Pending
    lead = mon("Zubat", attacks=[("Lead", ["Colorless"], "", "Search your deck for a Supporter card, reveal it, and put it into your hand. "
                                  "Then, shuffle your deck.")])
    t, mt, a, d = table_with(lead, mon("Big", 300), deck=[NEST, FIRE, FIRE])
    t.humans, t.choices = {0}, []
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    ask = t.pending
    assert ask["prompt"] == "No Supporter in your deck"
    assert [(o["label"], o.get("off")) for o in ask["options"]] == [
        ("Nest Ball", "Not a Supporter"), ("Fire Energy", "Not a Supporter"), ("OK", None)]   # one per card name
    t, mt, a, d = table_with(lead, mon("Big", 300), deck=[NEST, FIRE, FIRE])
    t.humans, t.choices = {0}, ["done"]
    mt.strike(0, mt.attacks(a)[0])
    assert t.zone(0, "hand") == [] and len(t.zone(0, "deck")) == 3
    t, mt, a, d = table_with(lead, mon("Big", 300), deck=[NEST, FIRE])   # the AI: no question
    mt.strike(0, mt.attacks(a)[0])
    assert t.zone(0, "hand") == []
    t2, mt2, *_ = table_with(lead, mon("Big", 300), deck=[NEST, FIRE, FIRE])   # Nest Ball with no Basic in the deck
    ball = next(x for x in t2.zone(0, "deck") if mt2.name(x) == "Nest Ball")
    t2.move(ball, "hand")
    assert trainers.worth(mt2, 0, ball) is None   # the AI won't play it for nothing
    t2.humans = {0}
    assert trainers.worth(mt2, 0, ball) == 0.0    # a person may, and sees "No Basic Pokémon in your deck"


def test_darkfall_does_more_with_enough_energy_of_its_type_in_play():
    """Darkfall (Absol sv06.5-030): 'at least 3 {D} Energy in play'."""
    absol = mon("Absol", attacks=[("Darkfall", ["Darkness"], "30", "If you have at least 3 {D} Energy in play, this attack does 50 more damage.")])
    dark = energy("Darkness")
    for mine, marks in (([dark] * 3, 80), ([dark, dark, FIRE], 30)):
        t, mt, a, d = table_with(absol, mon("Big", 300), mine=mine)
        assert effect_played(mt.attacks(a)[0])
        mt.strike(0, mt.attacks(a)[0])
        assert d.marks == marks


def test_the_active_pokemons_hp_goes_with_the_steps_and_again_when_it_changes():
    t, mt, a, d = face_off(CRAMORANT, mon("Big", 300))
    t.say("look")
    ops = [o for o in t.steps[-1]["ops"] if o["op"] == "limit"]
    assert {o["uid"]: o["n"] for o in ops} == {a.uid: mt.hp(a), d.uid: 300} and t.to_dict()["limit_label"] == "HP"
    t.say("again")
    assert not any(o["op"] == "limit" for o in t.steps[-1]["ops"])     # unchanged: not sent again
    mt.raws["Big"] = {**mt.raws["Big"], "hp": 320}                     # e.g. a Tool that adds HP
    t.say("more")
    assert [o for o in t.steps[-1]["ops"] if o["op"] == "limit"] == [{"op": "limit", "uid": d.uid, "n": 320}]


def test_a_person_picks_deck_search_cards_one_at_a_time_from_one_picture_per_card():
    from card_deck_tester.battle import Pending
    from card_deck_tester_ptcg import trainers
    t, mt, a, d = face_off(CRAMORANT, mon("Big", 300))
    cards = t.zone(1, "prizes")             # 6 copies of one Energy card
    t.humans = {1}
    with pytest.raises(Pending):
        trainers.choose_cards(mt, 1, cards, 2, "Choose a card")
    opts = t.pending["options"]
    assert [o["id"] for o in opts] == [f"take:{cards[0].uid}", "done"] and t.pending["prompt"] == "Choose a card (1 of up to 2)"
    t.choices, t.used = [f"take:{cards[0].uid}", f"take:{cards[1].uid}"], 0
    assert trainers.choose_cards(mt, 1, cards, 2, "Choose a card") == cards[:2]
    t.choices, t.used = [f"take:{cards[0].uid}", "done"], 0
    assert trainers.choose_cards(mt, 1, cards, 2, "Choose a card") == cards[:1]
    t.humans = set()
    assert len(trainers.choose_cards(mt, 1, cards, 2, "Choose a card")) == 2     # the AI picks as before


def test_a_person_picks_the_energy_and_the_benched_pokemon_energy_assist_attaches_to():
    """ptcg#30: Energy Assist (Furfrou) asks a person for the Energy card from the discard pile (no 'Take none': it's
    'a', not 'up to'), then the Benched Pokémon; with no such Energy there, the discard pile still shows, greyed, and OK."""
    from card_deck_tester.battle import Pending
    on = lambda pk: [x.card.name for x in pk.attached]
    text = "Attach a Basic Energy card from your discard pile to 1 of your Benched Pokémon."
    t, mt, a, ember, pud = discard_attach_table(text)
    t.humans = {0}
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    fire, water = t.zone(0, "discard")
    assert t.pending["prompt"] == "Choose a Basic Energy card from your discard pile to attach"
    assert [o["id"] for o in t.pending["options"]] == [f"take:{fire.uid}", f"take:{water.uid}"]
    t, mt, a, ember, pud = discard_attach_table(text)
    fire, water = t.zone(0, "discard")
    t.humans, t.choices = {0}, [f"take:{fire.uid}"]
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"] == "Choose the Pokémon to attach Fire Energy to"
    assert {o["uids"][0] for o in t.pending["options"]} == {ember.uid, pud.uid}
    t, mt, a, ember, pud = discard_attach_table(text)
    fire, water = t.zone(0, "discard")
    t.humans, t.choices = {0}, [f"take:{fire.uid}", f"onto:{pud.uid}"]
    mt.strike(0, mt.attacks(a)[0])
    assert on(pud) == ["Fire Energy"] and on(ember) == []          # the picks, not the one that helps most (Water)
    t, mt, a, ember, pud = discard_attach_table(text)
    for x in list(t.zone(0, "discard")):
        t.move(x, "deck")
    t.humans = {0}
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"] == "No Basic Energy in your discard pile"


def test_a_stronger_poison_puts_more_counters_on_at_checkup():
    """Tormenting Poison (Ariados me06-059, ptcg#10) and its sibling wordings: N damage counters at each Checkup instead
    of 1, until a plain Poison replaces it; one that hangs on a condition (evolved from Skrelp) is not played."""
    sting = lambda text: mon("Ari", attacks=[("Sting", ["Colorless"], "", text)])
    t, mt, a, d = face_off(sting("Your opponent's Active Pokémon is now Poisoned. During Pokémon Checkup, place 4 damage counters on that "
                                 "Pokémon instead of 1."), mon("Big", 300))
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert d.tags == ["Poisoned"] and "4 damage counters at each Checkup" in " ".join(logs(t))
    assert not mt.checkup(0) and d.marks == 40 and logs(t)[-1] == "Big is Poisoned: 40 damage."
    mt.inflict(d, ["Confused"])                     # another condition keeps it
    mt.checkup(0); assert d.marks == 80
    mt.inflict(d, ["Poisoned"])                     # a plain Poison replaces it
    mt.checkup(0); assert d.marks == 90
    t, mt, a, d = face_off(sting("The Defending Pokémon is now Poisoned. It now takes 60 Poison damage instead of 10 after each "
                                 "player's turn (even if it was already Poisoned)."), mon("Big", 300))
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0]); mt.checkup(0)
    assert d.marks == 60
    assert not effect_played({"effect": "Your opponent's Active Pokémon is now Poisoned. If this Pokémon evolved from Skrelp during this "
                                        "turn, put 8 damage counters on that Pokémon instead of 1 during Pokémon Checkup."})


def test_special_conditions_from_attacks_checkup_and_what_they_stop():
    """Poison Sting (Spinarak me06-058) and its siblings: inflicted, the checkup between turns, no attacking or
    retreating while Asleep or Paralyzed, Confused hurting itself on tails, all gone when it leaves the Active Spot."""
    sting = lambda text: mon("Spin", attacks=[("Sting", ["Colorless"], "10", text)])
    t, mt, a, d = face_off(sting("Your opponent's Active Pokémon is now Poisoned."), mon("Big", 300))
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert d.tags == ["Poisoned"] and d.marks == 10
    assert not mt.checkup(0) and d.marks == 20 and logs(t)[-1] == "Big is Poisoned: 10 damage."
    t, mt, a, d = face_off(sting("The Defending Pokémon is now Asleep and Poisoned."), mon("Big", 300))
    mt.strike(0, mt.attacks(a)[0])
    assert d.tags == ["Asleep", "Poisoned"] and mt.stuck(d) == "Asleep"
    mt.inflict(d, ["Confused"])                     # Asleep, Confused and Paralyzed replace each other
    assert d.tags == ["Confused", "Poisoned"] and not mt.stuck(d)
    mt.inflict(d, ["Paralyzed"])
    assert mt.stuck(d) == "Paralyzed" and not mt.attack(1)
    t.turn += 1; mt.checkup(1)                      # wears off after its owner's next turn
    assert d.tags == ["Poisoned"]
    t, mt, a, d = face_off(sting("This Pokémon is now Confused."), mon("Big", 300))
    mt.strike(0, mt.attacks(a)[0])
    assert a.tags == ["Confused"] and d.tags == []
    hurt = []
    for seed in range(12):                          # a coin each time: tails, 30 to itself and no attack
        t, mt, a, d = face_off(sting(""), mon("Big", 300))
        t.rng.seed(seed); mt.inflict(a, ["Confused"]); mt.strike(0, mt.attacks(a)[0])
        hurt.append((a.marks, d.marks))
    assert set(hurt) == {(30, 0), (0, 10)}
    t, mt, a, d = face_off(sting(""), mon("Big", 300))
    mt.inflict(d, ["Burned"])
    assert d.tags == ["Burned"]
    t.move(d, "bench")                              # leaving the Active Spot: they come off
    assert d.tags == []


def test_fly_heads_shields_this_pokemon_tails_does_nothing():
    """Fly (Squawkabilly sv01-162) and its siblings: one coin; tails, no damage and nothing else; heads, the damage and
    during the other side's next turn no damage (or effects) from attacks on it."""
    fly = ("Flip a coin. If tails, this attack does nothing. If heads, during your opponent's next turn, prevent all damage "
           "from and effects of attacks done to this Pokémon.")
    seen = set()
    for seed in range(12):
        t, mt, a, d = face_off(mon("Squawk", attacks=[("Fly", ["Colorless"], "60", fly)]), mon("Big", 300))
        assert effect_played(mt.attacks(a)[0])
        t.rng.seed(seed); mt.strike(0, mt.attacks(a)[0])
        t.turn += 1
        seen.add((d.marks, mt.adjusted(80, d, a), mt.shielded(a)))
        said = " ".join(s["log"] for s in t.steps if s["log"])
        assert ("Heads: during B's next turn" in said) == mt.shielded(a)        # the coin is in the log, not only on the table
    assert seen == {(0, 80, False), (60, 0, True)}
    t, mt, a, d = face_off(mon("Kak", attacks=[("Hide", ["Colorless"], "", "Prevent all damage done to this Pokémon by attacks "
                                             "during your opponent's next turn.")]), mon("Big", 300, attacks=[("Sting", ["Colorless"], "10", "Your opponent's Active Pokémon is now Poisoned.")]))
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    t.turn += 1
    mt.strike(1, mt.attacks(d)[0])
    assert a.marks == 0 and a.tags == ["Poisoned", "No damage"]       # damage only: the Poison still lands
    assert "Big uses Sting for 0 damage (Kak's Hide: no damage)." in " ".join(s["log"] for s in t.steps if s["log"])
    t.turn += 1
    assert mt.adjusted(80, d, a) == 80                   # one turn only


def test_touring_draws_cards_after_the_attack():
    """Touring (Cyclizar sv01-164) and its siblings: a card, N, or up to a hand of N; fewer if the deck runs short."""
    def go(text, hand=0, deck=10):
        cyc, big = mon("Cyc", attacks=[("Touring", ["Colorless"], "", text)]), mon("Big", 300)
        raws = {r["id"]: r for r in (cyc, big, COLORLESS, EMBER)}
        card = lambda r: Card(r["id"], r["name"], "pokemon")
        t = Table(ZONES, [[card(cyc), card(COLORLESS)] + [card(EMBER)] * (hand + deck), [card(big)]], ["A", "B"], 1)
        a, e, *rest = t.zone(0, "deck")
        t.move(a, "active"); t.attach(e, a); t.move(t.zone(1, "deck")[0], "active")
        t.draw(0, hand)
        t.turn = 3
        mt = Match(t, raws)
        assert effect_played(mt.attacks(a)[0]), text
        mt.strike(0, mt.attacks(a)[0])
        return len(t.zone(0, "hand")), len(t.zone(0, "deck"))
    assert go("Draw 2 cards.") == (2, 8)
    assert go("Draw a card.") == (1, 9)
    assert go("Draw cards until you have 6 cards in your hand.", hand=4) == (6, 8)
    assert go("Draw cards until you have 6 cards in your hand.", hand=7) == (7, 10)
    assert go("Draw 2 cards.", deck=1) == (1, 0)


ACADEMY = trainer("Academy at Night", "Stadium", "Once during each player's turn, that player may put a card from their hand on top of "
                  "their deck.")
FIELD = trainer("Odd Field", "Stadium", "Something no rule here covers.")


def test_beach_court_takes_c_off_each_basic_pokemons_retreat_cost():
    """Beach Court (sv01-167, ptcg#32) and its siblings: a Stadium in play changes the Retreat Cost of the Pokémon it names."""
    court = trainer("Beach Court", "Stadium", "The Retreat Cost of each Basic Pokémon in play (both yours and your opponent's) is {C} less.")
    t, mt, a, d = table_with(mon("Att", retreat=2), mon("Big", 300, retreat=1), deck=[court])
    t.humans = {0}
    s = t.zone(0, "deck")[0]
    t.move(s, "hand")
    assert not {o["id"]: o for o in mt.turn_options(0, False, False)}[f"stadium:{s.uid}"].get("off")
    assert (mt.retreat_cost(a), mt.retreat_cost(d)) == (2, 1)
    t.move(s, "stadium")
    assert (mt.retreat_cost(a), mt.retreat_cost(d)) == (1, 0)
    stage1 = {"name": "Pawmo", "stage": "Stage1", "types": ["Lightning"]}
    assert trainers.stadium_retreat(court, stage1) is None
    wasteland = trainer("Calamitous Wasteland", "Stadium", "The Retreat Cost of each Basic non-{F} Pokémon in play (both yours and "
                        "your opponent's) is {C} more.")
    assert trainers.stadium_retreat(wasteland, {"name": "X", "stage": "Basic", "types": ["Fire"]}) == 1
    assert trainers.stadium_retreat(wasteland, {"name": "X", "stage": "Basic", "types": ["Fighting"]}) is None
    dark = trainer("Dark City", "Stadium", "Basic Darkness Pokémon in play (both yours and your opponent’s) have no Retreat Cost.")
    assert trainers.stadium_retreat(dark, {"name": "X", "stage": "Basic", "types": ["Darkness"]}) == "none"
    plaza = trainer("Peculiar Plaza", "Stadium", "The Retreat Cost of each {P} Pokémon in play (both yours and your opponent's) is 2 less.")
    assert trainers.stadium_retreat(plaza, {"name": "X", "stage": "Stage2", "types": ["Psychic"]}) == -2


def test_academy_at_night_puts_a_card_from_the_hand_on_top_of_the_deck():
    """Academy at Night (sv06.5-054, ptcg#9): a Stadium stays in play; once a turn a person may put a hand card back on top."""
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[ACADEMY, ACADEMY, NEST, FIRE, FIRE])
    t.humans = {0}
    for x in t.zone(0, "deck")[:4]:
        t.move(x, "hand")
    s1, s2, ball, fire = t.zone(0, "hand")
    opts = {o["id"]: o for o in mt.turn_options(0, False, False)}
    assert not opts[f"stadium:{s1.uid}"].get("off") and "topdeck" not in opts
    t.choices = [f"stadium:{s1.uid}", "topdeck", f"take:{ball.uid}", "end"]
    mt.human_turn(0)
    assert t.zone(0, "stadium") == [s1] and t.zone(0, "deck")[0] is ball and ball not in t.zone(0, "hand")
    opts = {o["id"]: o for o in mt.turn_options(0, False, False)}
    assert opts["topdeck"]["off"] == "You already used Academy at Night this turn"
    assert opts[f"stadium:{s2.uid}"]["off"] == "You already played a Stadium this turn"
    t.turn += 2
    opts = {o["id"]: o for o in mt.turn_options(0, False, False)}
    assert not opts["topdeck"].get("off") and opts[f"stadium:{s2.uid}"]["off"] == "Academy at Night is already in play"
    t.choices += ["topdeck", "done", "end"]          # Take none: nothing moves, and it's still there to use
    mt.human_turn(0)
    assert t.zone(0, "hand") == [s2, fire] and not {o["id"]: o for o in mt.turn_options(0, False, False)}["topdeck"].get("off")
    assert {o["id"]: o for o in mt.turn_options(1, False, False)}.get("topdeck") is None   # B's hand is empty


def test_a_new_stadium_sends_the_old_one_to_its_owners_discard_pile():
    second = trainer("Night Two", "Stadium", ACADEMY["effect"])
    raws = {r["id"]: r for r in (ACADEMY, second)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(ACADEMY)], [card(second), card(ACADEMY)]], ["A", "B"], 1)
    mt = Match(t, raws)
    (mine,), (theirs, same) = t.zone(0, "deck"), t.zone(1, "deck")
    t.turn = 3
    mt.play_stadium(0, mine)
    assert mt.stadium() is mine
    t.move(same, "hand")
    t.turn = 4
    assert next(o for o in mt.turn_options(1, False, False) if o["id"] == f"stadium:{same.uid}")["off"] == "Academy at Night is already in play"
    mt.play_stadium(1, theirs)
    assert mt.stadium() is theirs and t.zone(0, "discard") == [mine] and t.zone(0, "stadium") == []
    assert logs(t)[-1] == "B plays Night Two. Academy at Night goes to the discard pile."


PLAZA = trainer("Bench Plaza", "Stadium", "Once during each player's turn, that player may search their deck for a Basic Pokémon "
                "and put it onto their Bench. Then, that player shuffles their deck.")     # Artazon, Lumiose City without their extras


def test_a_stadium_each_player_may_use_reads_as_trainer_wording():
    from card_deck_tester_ptcg import trainers
    assert trainers.stadium_kind(PLAZA) == "use" and trainers.stadium_plan(PLAZA)
    assert trainers.stadium_plan(ACADEMY) is None and trainers.stadium_kind(ACADEMY) == "topdeck"
    turf = trainer("Turf", "Stadium", "Once during each player's turn, that player may search their deck for an Evolution Grass Pokémon, "
                   "reveal it, and put it into their hand. Then, that player shuffles their deck.")
    art = trainer("Art", "Stadium", "Once during each player's turn, that player may search their deck for a Basic Pokémon that doesn't "
                  "have a Rule Box and put it onto their Bench. Then, that player shuffles their deck. (Pokémon ex, Pokémon V, etc. have Rule Boxes.)")
    assert trainers.stadium_plan(turf) and trainers.stadium_plan(art) and trainers.stadium_plan(FIELD) is None


def test_the_ai_plays_a_stadium_it_gains_from_and_uses_it_once_a_turn():
    """Stadiums in the AI's hand were dead (dev, 2026-12-21: 'teach the computer to play a Stadium ... the same way it handles
    Items'): it plays one worth using now, never over one of the same name, and each player uses it once a turn."""
    ex = mon("Big ex", 200)
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[PLAZA, PLAZA, mon("Pal"), ex, mon("Pal")])
    s1, s2 = t.zone(0, "deck")[:2]
    t.move(s1, "hand"); t.move(s2, "hand")
    mt.ai_stadium(0)
    assert mt.stadium() is s1 and s2 in t.zone(0, "hand") and len(t.zone(0, "bench")) == 1
    assert "A uses Bench Plaza." in logs(t)
    mt.ai_stadium(0)                                 # once a turn, and no second copy over the first
    assert len(t.zone(0, "bench")) == 1 and s2 in t.zone(0, "hand")
    t.turn += 2
    mt.ai_stadium(0)
    assert len(t.zone(0, "bench")) == 2 and s2 in t.zone(0, "hand")
    t.humans = {1}
    t.turn += 1
    opts = {o["id"]: o for o in mt.turn_options(1, False, False)}
    assert opts["stadiumuse"]["label"] == "Use Bench Plaza" and not opts["stadiumuse"].get("off")   # B's deck is empty: a person's search still opens (none found), as with Nest Ball


def test_a_person_uses_the_stadium_in_play_once_a_turn():
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[PLAZA, mon("Pal"), mon("Pal")])
    t.humans = {0}
    s, = [x for x in t.zone(0, "deck") if mt.name(x) == "Bench Plaza"]
    mt.play_stadium(1, s)                             # B's Stadium: A may use it too
    t.choices = ["stadiumuse", *[f"take:{x.uid}" for x in t.zone(0, "deck")[:1]], "end"]
    mt.human_turn(0)
    assert len(t.zone(0, "bench")) == 1
    assert {o["id"]: o for o in mt.turn_options(0, False, False)}["stadiumuse"]["off"] == "You already used Bench Plaza this turn"


def test_a_stadium_this_app_cant_play_is_greyed_with_a_report_link():
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[FIELD])
    t.move(t.zone(0, "deck")[0], "hand")
    o = next(o for o in mt.turn_options(0, False, False) if o["id"].startswith("stadium:"))
    assert o["off"] == "This app can't play this card yet" and "report" in o


GAPEJAW = trainer("Gapejaw Bog", "Stadium", "Whenever either player puts a Basic Pokémon from their hand onto their Bench, put 2 damage "
                  "counters on that Pokémon.")
RUINS = trainer("Risky Ruins", "Stadium", "Whenever any player puts a Basic non-{D} Pokémon onto their Bench during their turn, place "
                "2 damage counters on that Pokémon.")


def stadium_table(stadium, mine=(), theirs=(), prizes=2):
    """Turn 3, Stadium `stadium` in play (A's): A holds `mine`, B holds `theirs` and has `prizes` Prize cards; both have a
    300-HP Active."""
    big = mon("Big", 300)
    raws = {r["id"]: r for r in (big, stadium, *mine, *theirs)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(big), card(stadium), *map(card, mine)], [card(big), *map(card, theirs)] + [card(big)] * prizes],
              ["A", "B"], 1)
    t.move(t.zone(0, "deck")[0], "active"); t.move(t.zone(1, "deck")[0], "active")
    t.turn = 3
    mt = Match(t, raws)
    mt.play_stadium(0, t.zone(0, "deck")[0])
    for x in list(t.zone(0, "deck")):
        t.move(x, "hand")
    held = list(t.zone(1, "deck"))
    for x in held[:len(theirs)]:
        t.move(x, "hand")
    for x in held[len(theirs):]:
        t.move(x, "prizes")
    return t, mt


def play_trainer(mt, p, raw, card):
    """`p` plays the Trainer `raw`'s effects, `card` standing in for the card played."""
    for (_, _, do, _), m in trainers.plan(raw):
        do(mt, p, m, card)


def marks_ops(t):
    return [o for st in t.steps for o in st["ops"] if o["op"] == "marks"]


def test_stadiums_that_damage_benched_basics_hit_only_the_basics_their_wording_names():
    """ptcg#71: Gapejaw Bog (swsh10-142) and its siblings."""
    old = "This card stays in play when you play it. Discard this card if another Stadium card comes into play. If another card " \
          "with the same name is in play, you can't play this card. "
    magma = trainer("Team Magma's Secret Base", "Stadium", "Whenever any player puts a Basic Pokémon (except for Team Magma Pokémon) "
                    "from his or her hand onto his or her Bench, put 2 damage counters on that Pokémon.")
    miasma = trainer("Miasma Valley", "Stadium", old + "Whenever any player puts a Basic Pokémon (excluding Grass or Psychic Pokémon) "
                     "from his or her hand onto his or her Bench, put 2 damage counters on that Pokémon.")
    fire, grass, dark = mon("Fire"), mon("Leaf", types=("Grass",)), mon("Dark", types=("Darkness",))
    groudon, stage1 = mon("Team Magma's Groudon"), mon("Evo", stage="Stage1", evolve_from="Fire")
    for stadium in (GAPEJAW, RUINS, magma, miasma):
        assert trainers.stadium_kind(stadium) == "bench-toll"
    assert [trainers.bench_toll(GAPEJAW, x, True) for x in (fire, grass, dark, stage1)] == [2, 2, 2, 0]   # Stage 1: only Basics
    assert trainers.bench_toll(GAPEJAW, fire, from_hand=False) == 0              # searched from the deck: not "from their hand"
    assert [trainers.bench_toll(RUINS, x, False) for x in (fire, dark)] == [2, 0]  # from anywhere, but not {D}
    assert [trainers.bench_toll(magma, x, True) for x in (fire, groudon)] == [2, 0]   # "except for Team Magma": by name
    assert [trainers.bench_toll(miasma, x, True) for x in (fire, grass)] == [2, 0]    # "excluding Grass or Psychic": by type


def test_gapejaw_bog_puts_2_damage_counters_on_a_basic_either_player_benches_from_the_hand():
    t, mt = stadium_table(GAPEJAW, mine=[mon("Pal")], theirs=[mon("Foe")])
    bog = mt.stadium()
    assert logs(t)[-1] == "A plays Gapejaw Bog."
    pal, = t.zone(0, "hand")
    mt.bench_basics(0, [pal])
    assert pal.marks == 20 and logs(t)[-1] == "Gapejaw Bog: 2 damage counters on Pal."
    assert marks_ops(t)[-1].get("from") == bog.uid                                 # shown flying from the Stadium
    t.turn = 4
    foe, = t.zone(1, "hand")
    mt.bench_basics(1, [foe])
    assert foe.marks == 20 and logs(t)[-1] == "Gapejaw Bog: 2 damage counters on Foe."


def test_gapejaw_bog_puts_none_on_a_basic_searched_from_the_deck_or_benched_at_setup_because_neither_is_from_the_hand():
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[GAPEJAW, mon("Pal"), mon("Pal2")])
    bog, pal, pal2 = t.zone(0, "deck")
    mt.play_stadium(0, bog)
    play_trainer(mt, 0, NEST, bog)
    assert len(t.zone(0, "bench")) == 1 and sum(x.marks for x in t.zone(0, "bench")) == 0
    t.turn = 0
    mt.bench_basics(0, [x for x in t.zone(0, "deck") if mt.name(x) in ("Pal", "Pal2")])
    assert len(t.zone(0, "bench")) == 2 and sum(x.marks for x in t.zone(0, "bench")) == 0


def test_risky_ruins_also_damages_a_basic_searched_from_the_deck_because_it_counts_any_bench():
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[RUINS, mon("Pal")])
    mt.play_stadium(0, t.zone(0, "deck")[0])
    play_trainer(mt, 0, NEST, a)
    assert [x.marks for x in t.zone(0, "bench")] == [20]


def test_a_basic_a_bench_damage_stadium_knocks_out_gives_up_a_prize_card_and_can_end_the_game():
    t, mt = stadium_table(GAPEJAW, mine=[mon("Tiny", 20)], prizes=1)
    tiny, = t.zone(0, "hand")
    assert mt.bench_basics(0, [tiny]) and tiny.zone == "discard" and t.winner == 1   # B takes its last Prize card


def test_a_basic_a_bench_damage_stadium_knocks_out_never_uses_its_ability_for_coming_down():
    zig = {**ZIG_ENTRY, "id": "t-zig-20", "hp": 20}
    t, mt = stadium_table(GAPEJAW, mine=[zig])
    x, = t.zone(0, "hand")
    assert not mt.bench_basics(0, [x]) and x.zone == "discard" and t.winner is None
    assert len(t.zone(1, "prizes")) == 1 and t.zone(1, "active")[0].marks == 0   # Headbutt Tantrum put no counter on B


def test_the_ai_holds_a_bench_damage_stadium_while_it_would_hurt_a_basic_in_its_hand():
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[GAPEJAW, mon("Pal"), mon("Evo", stage="Stage1", evolve_from="Att")])
    bog, pal, evo = t.zone(0, "deck")
    t.move(bog, "hand"); t.move(pal, "hand"); t.move(evo, "hand")
    mt.ai_stadium(0)
    assert mt.stadium() is None                                                    # it would hurt its own Pal
    t.move(pal, "discard")
    mt.ai_stadium(0)
    assert mt.stadium() is bog                                                     # a Stage 1 in hand takes no counters
    dark = mon("Dark", types=("Darkness",))
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[RUINS, dark])
    ruins, x = t.zone(0, "deck")
    t.move(ruins, "hand"); t.move(x, "hand")
    mt.ai_stadium(0)
    assert mt.stadium() is ruins                                                   # Risky Ruins spares its {D} Basic


def test_a_person_may_play_a_bench_damage_stadium_and_it_is_not_listed_as_unplayed():
    from card_deck_tester_ptcg.battle import battle_gaps
    t, mt, a, d = table_with(mon("Att"), mon("Big", 300), deck=[GAPEJAW])
    t.humans = {0}
    bog, = t.zone(0, "deck")
    t.move(bog, "hand")
    o = next(o for o in mt.turn_options(0, False, False) if o["id"] == f"stadium:{bog.uid}")
    assert not o.get("off") and "report" not in o and battle_gaps(GAPEJAW) == []


def test_switch_boss_and_generator_are_yours_to_play_and_to_choose():
    """Switch, Boss's Orders and Electric Generator (dev, 2026-12-21: option A): a person is greyed out only by the
    rule (a Benched Pokémon to switch in, to bring in, of the type to put Energy on), not by the AI's judgement of when
    they're worth it, and picks what comes in and where each Energy goes; no 'chosen for you' note is left."""
    from card_deck_tester.battle import Pending, Table
    switch = trainer("Switch", "Item", "Switch your Active Pokémon with 1 of your Benched Pokémon.")
    gen = trainer("Fire Generator", "Item", "Look at the top 5 cards of your deck and attach up to 2 Basic {R} Energy cards you find there "
                  "to your Benched {R} Pokémon in any way you like. Shuffle the other cards back into your deck.")
    for c in (NEST, RESEARCH, BOSS, switch, gen):
        assert trainers.auto_note(c) is None

    def table(hand, mine, theirs, deck=()):
        raws = {r["id"]: r for r in (*hand, *mine, *theirs, *deck)}
        card = lambda r: Card(r["id"], r["name"], "pokemon")
        t = Table(ZONES, [[*map(card, mine), *map(card, hand), *map(card, deck)], list(map(card, theirs))], ["A", "B"], 1)
        for side, n in ((0, len(mine)), (1, len(theirs))):
            for k, x in enumerate(list(t.zone(side, "deck"))[:n]):
                t.move(x, "active" if k == 0 else "bench")
        for x in list(t.zone(0, "deck"))[:len(hand)]:
            t.move(x, "hand")
        t.turn, t.humans = 3, {0}
        return t, Match(t, raws)
    ready = mon("Ready", attacks=[("Hit", [], "30", None)])
    # Switch with an Active that can attack: the AI wouldn't, a person may, and picks which of two comes in
    t, mt = table([switch], [ready, mon("B1"), mon("B2")], [mon("Big", 300)])
    card = t.zone(0, "hand")[0]
    assert trainers.worth(mt, 0, card) is None and trainers.playable(mt, 0, card)
    with pytest.raises(Pending):
        trainers.play(mt, 0, card)
    assert t.pending["prompt"] == "Choose the Benched Pokémon to switch in"
    t, mt = table([switch], [ready, mon("B1"), mon("B2")], [mon("Big", 300)])
    t.choices = [f"in:{next(x for x in t.zone(0, 'bench') if mt.name(x) == 'B2').uid}"]
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert mt.name(t.zone(0, "active")[0]) == "B2"
    t, mt = table([switch], [ready], [mon("Big", 300)])                  # the rule: no Bench, no Switch
    assert not trainers.playable(mt, 0, t.zone(0, "hand")[0])
    o = next(o for o in mt.turn_options(0, False, False) if o["id"].startswith("trainer:"))
    assert o["off"] == "No Benched Pokémon to switch in" and "note" not in o
    # Ryme against a person (ptcg#36): they choose their new Active, not the AI for them; with one on the Bench it just goes in
    ryme = trainer("Ryme", "Supporter", "Draw 3 cards. Switch out your opponent's Active Pokémon to the Bench. (Your opponent chooses the new Active Pokémon.)")
    t, mt = table([ryme], [mon("Me")], [mon("Big", 300), mon("T1", 300), mon("T2", 30)], [mon("D")] * 5)
    t.humans = {1}
    with pytest.raises(Pending):
        trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert t.pending["p"] == 1 and t.pending["prompt"] == "Choose your new Active Pokémon"
    t, mt = table([ryme], [mon("Me")], [mon("Big", 300), mon("T1", 300), mon("T2", 30)], [mon("D")] * 5)
    t.humans, t.choices = {1}, [f"in:{next(x for x in t.zone(1, 'bench') if mt.name(x) == 'T2').uid}"]
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert mt.name(t.zone(1, "active")[0]) == "T2"
    t, mt = table([ryme], [mon("Me")], [mon("Big", 300), mon("T1", 300)], [mon("D")] * 5)
    t.humans = {1}
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert mt.name(t.zone(1, "active")[0]) == "T1"
    # Boss's Orders when nothing on their Bench can be Knocked Out: a person picks which one comes in
    t, mt = table([BOSS], [mon("Weak")], [mon("Big", 300), mon("T1", 300), mon("T2", 300)])
    assert trainers.worth(mt, 0, t.zone(0, "hand")[0]) is None and trainers.playable(mt, 0, t.zone(0, "hand")[0])
    t.choices = [f"in:{next(x for x in t.zone(1, 'bench') if mt.name(x) == 'T2').uid}"]
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert mt.name(t.zone(1, "active")[0]) == "T2"
    # Fire Generator: each Energy found goes where the person says
    t, mt = table([gen], [mon("A"), mon("B1"), mon("B2")], [mon("Big", 300)], deck=[FIRE, FIRE, NEST])
    b2 = next(x for x in t.zone(0, "bench") if mt.name(x) == "B2")
    t.choices = [f"onto:{b2.uid}", f"onto:{b2.uid}"]
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert [mt.name(e) for e in b2.attached] == ["Fire Energy"] * 2
    t, mt = table([gen], [mon("A")], [mon("Big", 300)], deck=[FIRE])     # the rule: a Benched Pokémon of the type
    assert trainers.why_not(mt, 0, t.zone(0, "hand")[0]) == "No Benched Fire Pokémon"


def test_protection_shows_as_a_tag_with_a_look_until_its_turn_ends():
    """Fly on heads (damage and effects): 'Invincible'; less damage: '−N damage'; both shields on the table, off at the
    end of the turn they cover. Special Conditions look turned or coloured."""
    fly = ("Flip a coin. If tails, this attack does nothing. If heads, during your opponent's next turn, prevent all damage "
           "from and effects of attacks done to this Pokémon.")
    for seed in range(12):
        t, mt, a, d = face_off(mon("Squawk", attacks=[("Fly", ["Colorless"], "60", fly)]), mon("Big", 300))
        t.rng.seed(seed); mt.strike(0, mt.attacks(a)[0])
        if mt.shielded(a) or a.state.get("guard"):
            break
    assert a.tags == ["Invincible"] and t.looks["Invincible"] == "shield"
    mt.unguard()                                         # the attacker's turn ends: the turn it covers is still to come
    assert a.tags == ["Invincible"]
    t.turn += 1
    mt.unguard()                                         # the turn it covers ends
    assert a.tags == []
    t, mt, a, d = face_off(mon("Shell", attacks=[("Roll", ["Colorless"], "", "During your opponent's next turn, this Pokémon "
                                              "takes 50 less damage from attacks (after applying Weakness and Resistance).")]), mon("Big", 300))
    mt.strike(0, mt.attacks(a)[0])
    mt.inflict(a, ["Poisoned"])
    assert a.tags == ["Poisoned", "−50 damage"] and t.looks["−50 damage"] == "shield"
    t.turn += 1
    mt.unguard()
    assert a.tags == ["Poisoned"]
    assert [t.looks[c] for c in ("Asleep", "Paralyzed", "Confused")] == ["left", "right", "upside-down"]


CASSIOPEIA = trainer("Cassiopeia", "Supporter", "You can use this card only when it is the last card in your hand.\n\n"
                     "Search your deck for up to 2 cards and put them into your hand. Then, shuffle your deck.")


def test_cassiopeia_only_as_the_last_card_in_hand_takes_any_2_cards():
    """Cassiopeia (sv06.5-056, ptcg#13): played only as the last card in the hand (greyed, the rule named, before);
    a person takes any 2 cards from the deck; a search with no ', reveal them,' or kind reads as any card."""
    from card_deck_tester.battle import Pending
    assert trainers.plan(CASSIOPEIA) and trainers.auto_note(CASSIOPEIA) is None

    def table(hand, deck):
        raws = {r["id"]: r for r in (*hand, *deck, mon("A"), mon("Big", 300))}
        card = lambda r: Card(r["id"], r["name"], "pokemon")
        t = Table(ZONES, [[card(mon("A")), *map(card, hand), *map(card, deck)], [card(mon("Big", 300))]], ["A", "B"], 1)
        t.move(t.zone(0, "deck")[0], "active")
        t.move(t.zone(1, "deck")[0], "active")
        for x in list(t.zone(0, "deck"))[:len(hand)]:
            t.move(x, "hand")
        t.turn, t.humans = 3, {0}
        return t, Match(t, raws)
    deck = [FIRE, NEST, RESEARCH, mon("Z")]
    t, mt = table([CASSIOPEIA, NEST], deck)
    cas = next(x for x in t.zone(0, "hand") if mt.name(x) == "Cassiopeia")
    assert trainers.why_not(mt, 0, cas) == "Only when it's the last card in your hand"
    t, mt = table([CASSIOPEIA], deck)
    assert trainers.playable(mt, 0, t.zone(0, "hand")[0])
    with pytest.raises(Pending):
        trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert t.pending["prompt"] == "Choose a card from your deck to put into your hand (1 of up to 2)"
    assert {o["label"] for o in t.pending["options"]} >= {"Fire Energy", "Nest Ball", "Professor's Research", "Z"}
    t, mt = table([CASSIOPEIA], deck)
    uid = lambda n: next(x.uid for x in t.zone(0, "deck") if mt.name(x) == n)
    t.choices = [f"take:{uid('Z')}", f"take:{uid('Nest Ball')}"]
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert sorted(mt.name(x) for x in t.zone(0, "hand")) == ["Nest Ball", "Z"]
    t, mt = table([CASSIOPEIA], deck)                    # the AI plays it too, taking 2
    t.humans = set()
    assert trainers.worth(mt, 0, t.zone(0, "hand")[0]) is not None
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert len(t.zone(0, "hand")) == 2


def test_an_ability_is_greyed_with_a_report_missing_ability_link():
    """An Ability not played yet (dev, 2026-12-21: name it, not "Abilities"): each Pokémon's, in hand or in play, shows greyed with a link."""
    dragon = {**mon("Miraidon"), "id": "t-mir", "abilities": [{"type": "Ability", "name": "Tandem Unit",
                                                              "effect": "Once during your turn, you may search your deck for up to 2 ..."}]}
    t, mt, a, d = table_with(dragon, mon("Big", 300))
    o = next(o for o in mt.turn_options(0, False, False) if o["id"].startswith("ability:"))
    assert o["label"] == "Ability: Tandem Unit" and o["off"] == "This app can't play Tandem Unit yet" and o["uids"] == [a.uid]
    assert o["report_label"] == "Report missing ability"
    assert "title=Battles%3A%20play%20the%20Ability%20Tandem%20Unit%20%28Miraidon%20%28t-mir%29%29" in o["report"]


FLYING_ENTRY = {**mon("Hawlucha", 70), "id": "t-haw", "abilities": [{"type": "Ability", "name": "Flying Entry", "effect":
                "When you play this Pokémon from your hand onto your Bench during your turn, you may choose 2 of your opponent's "
                "Benched Pokémon and put 1 damage counter on each of them."}]}
ZIG_ENTRY = {**mon("Zigzagoon", 70), "id": "t-zig", "abilities": [{"type": "Ability", "name": "Headbutt Tantrum", "effect":
             "When you play this Pokémon from your hand onto your Bench during your turn, you may put 1 damage counter on 1 of "
             "your opponent's Pokémon."}]}


def entry_table(entry, theirs, humans=()):
    """Player 0: an Active, `entry` in hand, 2 Prize cards; player 1: theirs[0] Active, the rest Benched (hp, marks)."""
    raws = {r["id"]: r for r in (mon("A"), entry)}
    them = []
    for i, (hp, marks) in enumerate(theirs):
        r = mon(f"T{i}", hp)
        raws[r["id"]] = r
        them.append(r)
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(mon("A")), card(entry), card(mon("A")), card(mon("A"))], [*map(card, them)]], ["A", "B"], 1)
    t.move(t.zone(0, "deck")[0], "active")
    t.move(t.zone(0, "deck")[0], "hand")
    for x in list(t.zone(0, "deck")):
        t.move(x, "prizes")
    xs = list(t.zone(1, "deck"))
    t.move(xs[0], "active")
    for x in xs[1:]:
        t.move(x, "bench")
    for x, (hp, marks) in zip(xs, theirs):
        x.marks = marks
    t.turn, t.humans = 3, set(humans)
    return t, Match(t, raws), xs


def test_flying_entry_puts_a_counter_on_2_benched_pokemon_as_it_is_benched():
    """ptcg#14: Hawlucha's Flying Entry (sv01-118) and Zigzagoon's wording; the AI takes a Knock Out first."""
    from card_deck_tester.battle import Pending
    t, mt, xs = entry_table(FLYING_ENTRY, [(100, 0), (60, 0), (60, 50), (60, 20)])
    assert not any(o["id"].startswith("ability:") for o in mt.turn_options(0, False, False))     # played, not greyed
    mt.bench_basics(0, list(t.zone(0, "hand")))
    assert [x.marks for x in xs] == [0, 0, 0, 30]             # the one it Knocks Out (counters gone with it), then the nearest
    assert xs[2].zone == "discard" and len(t.zone(0, "prizes")) == 1 and t.winner is None     # Knocked Out: a Prize card
    t, mt, xs = entry_table(FLYING_ENTRY, [(100, 0), (60, 0), (60, 0)], humans=[0])
    t.choices = [f"counter:{xs[1].uid}", "skip"]
    mt.bench_basics(0, list(t.zone(0, "hand")))
    assert [x.marks for x in xs] == [0, 10, 0]                 # a person may stop after one
    hawlucha, = t.zone(0, "bench")
    put = [o for st in t.steps for o in st["ops"] if o["op"] == "marks" and o["uid"] == xs[1].uid]
    assert put and put[-1].get("from") == hawlucha.uid       # shown flying from Hawlucha to the counter
    t, mt, xs = entry_table(FLYING_ENTRY, [(100, 0), (60, 0)], humans=[0])
    t.choices = ["skip"]
    mt.bench_basics(0, list(t.zone(0, "hand")))
    assert [x.marks for x in xs] == [0, 0]                     # or not use it
    t, mt, xs = entry_table(FLYING_ENTRY, [(100, 0), (60, 0)], humans=[0])
    with pytest.raises(Pending):
        mt.bench_basics(0, list(t.zone(0, "hand")))
    assert t.pending["prompt"] == "Flying Entry: choose a Pokémon to put 1 damage counter on (1 of 2)"
    assert [o["id"] for o in t.pending["options"]] == [f"counter:{xs[1].uid}", "skip"]     # Benched only
    assert t.pending["options"][0]["pick"]
    t, mt, xs = entry_table(ZIG_ENTRY, [(60, 50), (60, 0)])
    mt.bench_basics(0, list(t.zone(0, "hand")))
    assert xs[0].zone == "discard" and t.zone(1, "active") == [xs[1]]     # any of their Pokémon: the Active too


TANDEM = {**mon("Miraidon ex", 220, types=("Lightning",)), "id": "t-mir-tandem", "abilities": [{"type": "Ability", "name": "Tandem Unit",
          "effect": "Once during your turn, you may search your deck for up to 2 Basic {L} Pokémon and put them onto your Bench. "
                    "Then, shuffle your deck."}]}


def test_tandem_unit_is_used_once_a_turn_from_play():
    """ptcg#15: Tandem Unit (Miraidon ex sv01-081): a once-a-turn Ability whose text is Trainer wording is played."""
    from card_deck_tester.battle import Pending
    zap, zap2, grass = mon("Zap", types=("Lightning",)), mon("Zap2", types=("Lightning",)), mon("Leaf", types=("Grass",))
    t, mt, a, d = table_with(TANDEM, mon("Big", 300), deck=[zap, zap2, grass, mon("Zap3", stage="Stage 1", types=("Lightning",))])
    t.humans = {0}
    o = next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:0")
    assert o["label"] == "Use Tandem Unit" and "off" not in o and "report" not in o
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert {o["label"] for o in t.pending["options"]} >= {"Zap", "Zap2"} and "Leaf" not in {o["label"] for o in t.pending["options"] if not o.get("off")}
    t, mt, a, d = table_with(TANDEM, mon("Big", 300), deck=[zap, zap2, grass])
    mt.use_abilities(0)                                       # the AI uses it
    assert sorted(mt.name(x) for x in t.zone(0, "bench")) == ["Zap", "Zap2"]
    assert next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:0")["off"] == \
        "Miraidon ex already used Tandem Unit this turn"
    mt.use_abilities(0)
    assert len(t.zone(0, "bench")) == 2                       # once a turn


ELECTRO = {**mon("Pawmot", 130, stage="Stage 2", types=("Lightning",)), "id": "t-pawmot", "abilities": [{"type": "Ability", "name": "Electrogenesis",
           "effect": "Once during your turn, you may search your deck for a Basic {L} Energy card and attach it to this Pokémon. "
                     "Then, shuffle your deck."}]}


def test_electrogenesis_attaches_a_searched_energy_to_itself():
    """ptcg#16: Electrogenesis (Pawmot sv01-076): the Energy found goes onto the Pokémon using the Ability."""
    from card_deck_tester.battle import Pending
    t, mt, a, d = table_with(ELECTRO, mon("Big", 300), deck=[energy("Lightning"), energy("Fire"), mon("Zap", types=("Lightning",))])
    t.humans = {0}
    o = next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:0")
    assert o["label"] == "Use Electrogenesis" and "off" not in o
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert [o["label"] for o in t.pending["options"] if not o.get("off") and o["id"] != "done"] == ["Lightning Energy"]
    t, mt, a, d = table_with(ELECTRO, mon("Big", 300), deck=[energy("Lightning"), energy("Fire")])
    mt.use_abilities(0)                                       # the AI uses it
    assert [mt.name(x) for x in a.attached] == ["Lightning Energy"] and len(t.zone(0, "deck")) == 1


FLASH = {**mon("Iono's Kilowattrel", 120, stage="Stage 1", types=("Lightning",)), "id": "t-kilowattrel", "abilities": [{"type": "Ability",
         "name": "Flashing Draw", "effect": "You must discard a Basic {L} Energy from this Pokémon in order to use this Ability. "
                                            "Once during your turn, you may draw cards until you have 6 cards in your hand."}]}
TRADE = {**mon("Trader", 90), "id": "t-trade", "abilities": [{"type": "Ability", "name": "Trade",
         "effect": "You must discard a card from your hand in order to use this Ability. Once during your turn, you may draw 2 cards."}]}


def test_flashing_draw_discards_energy_from_itself_then_draws_up_to_6():
    """ptcg#17: Flashing Draw (Iono's Kilowattrel sv09-055): its cost is a Basic {L} Energy on it; then draw to 6."""
    deck = [mon(f"Filler{i}") for i in range(10)]
    t, mt, a, d = table_with(FLASH, mon("Big", 300), deck=deck)
    o = next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:0")
    assert o["off"] == "Needs a Basic {L} Energy attached to discard"
    t, mt, a, d = table_with(FLASH, mon("Big", 300), mine=[energy("Lightning")], deck=deck)
    for x in t.zone(0, "deck")[:2]:
        t.move(x, "hand")
    o = next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:0")
    assert o["label"] == "Use Flashing Draw" and "off" not in o
    trainers.use_ability(mt, 0, a, 0)
    assert a.attached == [] and len(t.zone(0, "hand")) == 6 and [mt.name(x) for x in t.zone(0, "discard")] == ["Lightning Energy"]


def test_trade_discards_a_card_you_pick_from_your_hand_then_draws_2():
    """A hand discard cost (Trade and 17 other Abilities' wording) is picked by the person before the draw."""
    from card_deck_tester.battle import Pending
    t, mt, a, d = table_with(TRADE, mon("Big", 300), deck=[mon(f"Filler{i}") for i in range(6)])
    t.humans = {0}
    assert next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:0")["off"] == "Needs a card in your hand to discard"
    for x in t.zone(0, "deck")[:2]:
        t.move(x, "hand")
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert t.pending["prompt"] == "Choose a card to discard for Trader's Ability"


ADRENA = {**mon("Munkidori", 110, types=("Psychic",)), "id": "t-munkidori", "abilities": [{"type": "Ability", "name": "Adrena-Brain",
          "effect": "Once during your turn, if this Pokémon has any {D} Energy attached, you may move up to 3 damage counters from 1 of "
                    "your Pokémon to 1 of your opponent's Pokémon."}]}


def test_adrena_brain_needs_darkness_energy_and_damage_then_moves_counters():
    """ptcg#18: Adrena-Brain (Munkidori sv06-095): greyed without a {D} Energy on it or a damaged Pokémon of yours;
    the AI moves up to 3 counters onto one they Knock Out."""
    opt = lambda mt, a: next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:0")
    t, mt, a, d = table_with(ADRENA, mon("Small", 60))
    assert opt(mt, a)["off"] == "Needs a {D} Energy attached"
    t, mt, a, d = table_with(ADRENA, mon("Small", 60), mine=[energy("Darkness")])
    assert opt(mt, a)["off"] == "None of your Pokémon has damage counters"
    t.mark(a, 30)
    t.mark(d, 40)
    assert "off" not in opt(mt, a)
    t.draw(0, 1, src="deck", dst="prizes") if t.zone(0, "deck") else None
    mt.use_abilities(0)
    assert a.marks == 0 and d.zone == "discard"     # 3 counters moved: 40 + 30 >= 60, Knocked Out


SPOONS = {**mon("Radiant Alakazam", 130, types=("Psychic",)), "id": "t-ralakazam", "abilities": [{"type": "Ability", "name": "Painful Spoons",
          "effect": "Once during your turn, you may move up to 2 damage counters from 1 of your opponent's Pokémon to another of their Pokémon."}]}


def spoons_table(effect=SPOONS["abilities"][0]["effect"], card_id=SPOONS["id"]):
    """Seat 0: Radiant Alakazam (`card_id`: each wording its own, as plans cache by id) Active with an Ability of `effect`;
    seat 1: Big (300 HP) Active, two Sprig (60 HP) Benched."""
    spoons = {**SPOONS, "id": card_id, "abilities": [{**SPOONS["abilities"][0], "effect": effect}]}
    big = mon("Big", 300)
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(spoons)] + [card(FIRE)] * 3, [card(big), card(SPROUT), card(SPROUT)]], ["A", "B"], 1)
    a = t.zone(0, "deck")[0]
    t.move(a, "active"); t.draw(0, 3, src="deck", dst="prizes")
    d, s1, s2 = t.zone(1, "deck")
    t.move(d, "active"); t.move(s1, "bench"); t.move(s2, "bench")
    t.turn = 3
    return t, Match(t, {r["id"]: r for r in (spoons, FIRE, big, SPROUT)}), a, d, s1, s2


def test_painful_spoons_is_greyed_while_none_of_their_pokemon_has_damage_counters():
    """ptcg#69: Painful Spoons (Radiant Alakazam swsh12-059)."""
    t, mt, a, d, s1, s2 = spoons_table()
    opt = next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:0")
    assert opt["off"] == "None of your opponent's Pokémon has damage counters"


def test_painful_spoons_ai_moves_counters_onto_one_it_knocks_out():
    t, mt, a, d, s1, s2 = spoons_table()
    t.mark(d, 20); t.mark(s1, 40)
    mt.use_abilities(0)
    assert d.marks == 0 and s1.zone == "discard"     # 2 counters off Big: 40 + 20 >= 60, Knocked Out


def test_painful_spoons_ai_with_no_knock_out_moves_counters_onto_their_active():
    t, mt, a, d, s1, s2 = spoons_table()
    t.mark(s1, 20)
    mt.use_abilities(0)
    assert s1.marks == 0 and d.marks == 20 and s2.marks == 0


def test_painful_spoons_asks_a_person_how_many_and_onto_which():
    t, mt, a, d, s1, s2 = spoons_table()
    t.humans, t.choices = {0}, ["n:1", f"onto:{s2.uid}"]     # from Big (the only damaged one), 1 counter, onto the other Sprig
    t.mark(d, 20)
    trainers.use_ability(mt, 0, a, 0)
    assert d.marks == 10 and s2.marks == 10


def test_painful_spoons_marks_how_many_and_onto_which_options_as_dialog_picks():
    """ptcg#72"""
    from card_deck_tester.battle import Pending
    t, mt, a, d, s1, s2 = spoons_table()
    t.humans = {0}
    t.mark(d, 20)
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert [(o["label"], o.get("pick")) for o in t.pending["options"]] == [("2 damage counters", True), ("1 damage counter", True)]
    t, mt, a, d, s1, s2 = spoons_table()
    t.humans, t.choices = {0}, ["n:1"]
    t.mark(d, 20)
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert t.pending["prompt"] == "Choose your opponent's Pokémon to put 1 damage counter on"
    assert all(o.get("pick") for o in t.pending["options"])


def test_moving_an_exact_count_of_their_damage_counters_asks_a_person_only_onto_which():
    exact = "Once during your turn, you may move 2 damage counters from 1 of your opponent's Pokémon to another of their Pokémon."
    t, mt, a, d, s1, s2 = spoons_table(exact, "t-ralakazam-exact")
    t.humans, t.choices = {0}, [f"onto:{s2.uid}"]     # no "how many" question: an "n:" pick here would fail
    t.mark(d, 20)
    trainers.use_ability(mt, 0, a, 0)
    assert d.marks == 0 and s2.marks == 20


def test_adrena_brain_asks_a_person_how_many_and_onto_which():
    from card_deck_tester.battle import Pending
    t, mt, a, d = table_with(ADRENA, mon("Small", 60), mine=[energy("Darkness")])
    t.humans = {0}
    t.mark(a, 50)
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert [o["label"] for o in t.pending["options"]] == ["3 damage counters", "2 damage counters", "1 damage counter"]
    assert all(o.get("pick") for o in t.pending["options"])
    t, mt, a, d = table_with(ADRENA, mon("Small", 60), mine=[energy("Darkness")])
    t.humans, t.choices = {0}, ["n:2"]
    t.mark(a, 50)
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert [o["id"] for o in t.pending["options"]] == [f"onto:{d.uid}"] and t.pending["options"][0]["pick"]
    t2, mt2, a2, d2 = table_with(ADRENA, mon("Small", 60), mine=[energy("Darkness")])
    t2.humans, t2.choices = {0}, ["n:2", f"onto:{d2.uid}"]
    t2.mark(a2, 50)
    trainers.use_ability(mt2, 0, a2, 0)
    assert a2.marks == 30 and d2.marks == 20


BOUQUET = {**mon("Meowscarada ex", 310, "Stage2", types=("Grass",)), "id": "t-meowscarada", "abilities": [{"type": "Ability",
           "name": "Bouquet Magic", "effect": "You must discard a Basic {G} Energy card from your hand in order to use this Ability. "
                                              "Once during your turn, you may put 3 damage counters on 1 of your opponent's Benched Pokémon."}]}
GRASS = {**energy("Grass"), "id": "Grass Energy"}


def counters_on_ability(name, effect):
    """Meowscarada ex's card with an Ability `name` worded `effect` instead of Bouquet Magic."""
    return {**BOUQUET, "id": f"t-{name}", "abilities": [{"type": "Ability", "name": name, "effect": effect}]}


def bouquet_table(hand=(GRASS,), bench=2, user=BOUQUET, their_bench=()):
    """Seat 0: `user` (Meowscarada ex) Active, `hand` in hand, 3 Prize cards; seat 1: Big (300 HP) Active, `bench` Sprig
    (60 HP) Benched, then `their_bench`."""
    big = mon("Big", 300)
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    theirs = [card(big)] + [card(SPROUT)] * bench + [card(r) for r in their_bench]
    t = Table(ZONES, [[card(user), *map(card, hand)] + [card(FIRE)] * 3, theirs], ["A", "B"], 1)
    a, *held = t.zone(0, "deck")[:1 + len(hand)]
    t.move(a, "active")
    for x in held:
        t.move(x, "hand")
    t.draw(0, 3, src="deck", dst="prizes")
    d, *benched = t.zone(1, "deck")
    t.move(d, "active")
    for x in benched:
        t.move(x, "bench")
    t.turn = 3
    return t, Match(t, {r["id"]: r for r in (user, GRASS, FIRE, big, SPROUT, *their_bench)}), a, d, benched


def ability_option(mt, a, i=0):
    """`a`'s `i`th Ability as a move on seat 0's turn."""
    return next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{a.uid}:{i}")


def test_bouquet_magic_ai_discards_a_grass_energy_and_knocks_out_the_benched_pokemon_it_can():
    """ptcg#73: Bouquet Magic (Meowscarada ex sv02-015)."""
    t, mt, a, d, (s1, s2) = bouquet_table()
    t.mark(s2, 40)
    opt = ability_option(mt, a)
    assert "off" not in opt and "report" not in opt
    mt.use_abilities(0)
    assert [mt.name(x) for x in t.zone(0, "discard")] == ["Grass Energy"]
    assert s1.marks == 0 and s2.zone == "discard" and d.marks == 0
    assert len(t.zone(0, "prizes")) == 2 and [mt.name(x) for x in t.zone(0, "hand")] == ["Fire Energy"]   # its Prize card
    assert f"A puts 3 damage counters on {mt.name(s2)}." in logs(t)


def test_counters_on_ai_takes_the_knock_out_worth_most_prize_cards_else_the_nearest_one():
    ex = {**mon("Small ex", 30), "id": "t-small-ex"}
    t, mt, a, d, (s1, small_ex) = bouquet_table(bench=1, their_bench=(ex,))
    m = trainers.ability_plan(BOUQUET, 0)[-1][1]
    assert trainers.counter_picks(mt, 0, m) == [small_ex]                      # both Knocked Out: the ex gives 2 Prize cards
    t, mt, a, d, (s1, s2) = bouquet_table()
    t.mark(s1, 10)
    assert trainers.counter_picks(mt, 0, m) == [s1]                            # no Knock Out: the least HP left


def test_counters_on_2_asks_a_person_twice_and_not_for_the_same_pokemon():
    two = counters_on_ability("Two", "Once during your turn, you may put 2 damage counters on 2 of your opponent's Pokémon.")
    t, mt, a, d, (s1, s2) = bouquet_table(user=two)
    t.humans, t.choices = {0}, [f"onto:{s1.uid}"]
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert t.pending["prompt"] == "Choose your opponent's Pokémon to put 2 damage counters on (2 of 2)"
    assert [o["id"] for o in t.pending["options"]] == [f"onto:{d.uid}", f"onto:{s2.uid}"]
    t, mt, a, d, (s1, s2) = bouquet_table(user=two)
    mt.use_abilities(0)
    assert sorted(x.marks for x in (d, s1, s2)) == [0, 20, 20]


def test_bouquet_magic_asks_a_person_which_benched_pokemon_in_a_dialog():
    t, mt, a, d, (s1, s2) = bouquet_table()
    grass, = t.zone(0, "hand")
    t.humans, t.choices = {0}, [f"take:{grass.uid}"]                           # the cost first: the Grass Energy to discard
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert t.pending["prompt"] == "Choose your opponent's Pokémon to put 3 damage counters on"
    assert [o["id"] for o in t.pending["options"]] == [f"onto:{s1.uid}", f"onto:{s2.uid}"] and all(o["pick"] for o in t.pending["options"])
    t, mt, a, d, (s1, s2) = bouquet_table()
    grass, = t.zone(0, "hand")
    t.humans, t.choices = {0}, [f"take:{grass.uid}", f"onto:{s2.uid}"]
    trainers.use_ability(mt, 0, a, 0)
    assert s2.marks == 30 and s1.marks == 0 and grass.zone == "discard"


def test_bouquet_magic_is_greyed_with_no_grass_energy_in_hand_or_no_benched_pokemon():
    t, mt, a, d, _ = bouquet_table(hand=(FIRE,))
    assert ability_option(mt, a)["off"].startswith("Needs a Basic {G} Energy card in your hand")
    t, mt, a, d, _ = bouquet_table(bench=0)
    assert ability_option(mt, a)["off"] == "Your opponent has no Benched Pokémon"


def test_counters_on_any_of_their_pokemon_is_never_greyed_while_they_have_an_active():
    anyone = counters_on_ability("Anyone", "Once during your turn, you may put 2 damage counters on 1 of your opponent's Pokémon.")
    t, mt, a, d, _ = bouquet_table(bench=0, user=anyone)
    assert "off" not in ability_option(mt, a)
    m = trainers.ability_plan(anyone, 0)[-1][1]
    assert trainers.CAN_WHY[trainers.do_counters_on](m) == "Your opponent has no Pokémon in play"


CURSED_BLAST = {**BOUQUET, "id": "t-dusknoir", "name": "Dusknoir", "abilities": [{"type": "Ability", "name": "Cursed Blast", "effect":
                "Once during your turn, you may put 13 damage counters on 1 of your opponent's Pokémon. If you use this Ability, this "
                "Pokémon is Knocked Out."}]}
BIG_EX = {**mon("Big ex", 130), "id": "t-big-ex"}


def blast_table(their_bench=(BIG_EX,), their_prizes=3, humans=()):
    """Seat 0: Dusknoir (Cursed Blast) Active, Spare Benched, 3 Prize cards; seat 1: Big (300 HP) Active, `their_bench`
    Benched, `their_prizes` Prize cards."""
    big, spare = mon("Big", 300), mon("Spare")
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(CURSED_BLAST), card(spare)] + [card(FIRE)] * 3,
                      [card(big), *map(card, their_bench)] + [card(FIRE)] * their_prizes], ["A", "B"], 1)
    a, s = t.zone(0, "deck")[:2]
    t.move(a, "active")
    t.move(s, "bench")
    t.draw(0, 3, src="deck", dst="prizes")
    d, *benched = t.zone(1, "deck")[:1 + len(their_bench)]
    t.move(d, "active")
    for x in benched:
        t.move(x, "bench")
    t.draw(1, their_prizes, src="deck", dst="prizes")
    t.turn, t.humans = 3, set(humans)
    return t, Match(t, {r["id"]: r for r in (CURSED_BLAST, spare, big, FIRE, *their_bench)}), a, s, benched


def test_cursed_blast_knocks_out_dusknoir_after_its_counters_so_the_opponent_takes_its_prize_card():
    """Cursed Blast (Dusknoir sv06.5-020)"""
    t, mt, a, spare, (e,) = blast_table()
    mt.use_abilities(0)
    assert e.zone == "discard" and len(t.zone(0, "prizes")) == 1      # Big ex (2 Prize cards) Knocked Out
    assert a.zone == "discard" and len(t.zone(1, "prizes")) == 2 and t.zone(0, "active") == [spare]   # Dusknoir too: B's Prize card


def test_cursed_blast_ai_skips_it_with_no_knock_out_since_it_only_gives_away_a_prize_card():
    t, mt, a, spare, _ = blast_table(their_bench=())
    mt.use_abilities(0)
    assert a.zone == "active"


def test_cursed_blast_knocks_out_dusknoir_for_a_person_too():
    t, mt, a, spare, (e,) = blast_table(humans=[0])
    t.choices = [f"onto:{e.uid}", f"active:{spare.uid}"]                # then Spare to the Active Spot
    trainers.use_ability(mt, 0, a, 0)
    assert e.zone == "discard" and a.zone == "discard" and len(t.zone(1, "prizes")) == 2 and t.zone(0, "active") == [spare]


def test_cursed_blast_taking_the_last_prize_cards_wins_before_dusknoir_is_knocked_out():
    """The game is over once its counters take A's last Prize cards: B takes none for Dusknoir."""
    t, mt, a, spare, (e,) = blast_table(their_prizes=1)
    t.draw(0, 1, src="prizes", dst="hand")                           # A on 2 Prize cards: Big ex's 2 are its last
    mt.use_abilities(0)
    assert t.winner == 0 and a.zone == "active" and len(t.zone(1, "prizes")) == 1


def test_voltaic_chain_counts_lightning_energy_on_all_your_ionos_pokemon():
    """ptcg#19: Voltaic Chain (Iono's Voltorb sv09-047, +60 attacks' wording): 20 more for each {L} Energy on your Iono's Pokémon."""
    atk = {"name": "Voltaic Chain", "cost": ["Lightning"], "damage": "20+",
           "effect": "This attack does 20 more damage for each {L} Energy attached to all of your Iono's Pokémon."}
    volt = {**mon("Iono's Voltorb", 70, types=("Lightning",)), "id": "t-ivolt", "attacks": [atk]}
    other = {**mon("Iono's Wattrel", 60, types=("Lightning",)), "id": "t-iwat"}
    plain = {**mon("Pikachu", 60, types=("Lightning",)), "id": "t-pika"}
    t, mt, a, d = table_with(volt, mon("Big", 300), mine=[energy("Lightning"), energy("Fire")], deck=[other, plain, energy("Lightning"), energy("Lightning")])
    o, p2, e1, e2 = t.zone(0, "deck")
    t.move(o, "bench"); t.move(p2, "bench"); t.attach(e1, o); t.attach(e2, p2)
    assert effect_played(atk)
    assert mt.damage(a, d, atk, 2, lambda: False) == 20 + 20 * 2      # a's {L} and Wattrel's; not Pikachu's, not the Fire


def ab_mon(name, ab_name, text, hp=110):
    return {**mon(name, hp), "id": f"t-{name}", "abilities": [{"type": "Ability", "name": ab_name, "effect": text}]}


def ab_opt(mt, x):
    return next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{x.uid}:0")


def test_roaring_resolve_puts_damage_on_itself_first_and_not_when_that_knocks_it_out():
    """A self-damage cost ('put N damage counters on this Pokémon. If you do, ...': Roaring Resolve, Scar Charge, Zooming Draw)."""
    rr = ab_mon("Arcanine", "Roaring Resolve", "Once during your turn (before your attack), you may put 2 damage counters on this Pokémon. "
                "If you do, search your deck for up to 2 Fire Energy cards and attach them to this Pokémon. Then, shuffle your deck.", hp=60)
    t, mt, a, d = table_with(rr, mon("Big", 300), deck=[FIRE, energy("Fire"), mon("Filler")])
    assert "off" not in ab_opt(mt, a)
    trainers.use_ability(mt, 0, a, 0)
    assert a.marks == 20 and [mt.name(x) for x in a.attached] == ["Fire Energy", "Fire Energy"]
    t.turn += 2
    t.mark(a, 40)
    assert ab_opt(mt, a)["off"] == "The damage counters would Knock it Out"


def test_an_ability_condition_on_where_the_pokemon_is():
    """'if this Pokémon is in the Active Spot' / 'on your Bench' / 'is your Active Pokémon' before 'you may'."""
    ff = ab_mon("Runner", "Fleet-Footed", "Once during your turn, if this Pokémon is in the Active Spot, you may draw a card.")
    sr = ab_mon("Sunny", "Sunrise", "Once during your turn, if this Pokémon is on your Bench, you may use this Ability. Search your deck "
                "for up to 2 Basic Metal Energy cards and attach them to this Pokémon. Then, shuffle your deck.")
    t, mt, a, d = table_with(ff, mon("Big", 300), deck=[sr, energy("Metal"), mon("F1"), mon("F2")])
    assert "off" not in ab_opt(mt, a)
    b = next(x for x in t.zone(0, "deck") if mt.name(x) == "Sunny")
    t.move(b, "bench")
    assert ab_opt(mt, b)["label"] == "Use Sunrise" and "off" not in ab_opt(mt, b)
    t.move(a, "bench"); t.move(b, "active")
    assert ab_opt(mt, a)["off"] == "Only while it's in the Active Spot" and ab_opt(mt, b)["off"] == "Only while it's on your Bench"


def test_frilled_generator_only_in_a_turn_you_played_canari():
    canari = trainer("Canari", "Supporter", "Draw 2 cards.")
    fg = ab_mon("Iono's Bellibolt", "Frilled Generator", "Once during your turn, if you played Canari from your hand this turn, you may use "
                "this Ability. Search your deck for up to 2 Basic {L} Energy cards and attach them to this Pokémon. Then, shuffle your deck.")
    t, mt, a, d = table_with(fg, mon("Big", 300), deck=[canari, mon("F1"), mon("F2"), mon("F3"), energy("Lightning")])
    assert ab_opt(mt, a)["off"] == "Only in a turn you played Canari from your hand"
    c = next(x for x in t.zone(0, "deck") if mt.name(x) == "Canari")
    t.move(c, "hand")
    trainers.play(mt, 0, c)
    assert "off" not in ab_opt(mt, a)
    t.turn += 2
    assert ab_opt(mt, a)["off"] == "Only in a turn you played Canari from your hand"


def test_fermented_juice_heals_1_of_your_pokemon_a_person_picks():
    """'Heal N damage from 1 of your Pokémon' (Fermented Juice; Potion's wording too), after its {G} Energy condition."""
    from card_deck_tester.battle import Pending
    fj = ab_mon("Shiinotic", "Fermented Juice", "Once during your turn, if this Pokémon has any {G} Energy attached, you may use this "
                "Ability. Heal 30 damage from 1 of your Pokémon.")
    t, mt, a, d = table_with(fj, mon("Big", 300), mine=[energy("Grass")], deck=[mon("Hurt")])
    assert ab_opt(mt, a)["off"] == "None of your Pokémon has damage counters"
    h, = t.zone(0, "deck")
    t.move(h, "bench")
    t.mark(h, 20); t.mark(a, 50)
    trainers.use_ability(mt, 0, a, 0)
    assert a.marks == 20 and h.marks == 20          # the AI heals the most it can: 30 off the Active
    t2, mt2, a2, d2 = table_with(fj, mon("Big", 300), mine=[energy("Grass")], deck=[mon("Hurt")])
    h2, = t2.zone(0, "deck")
    t2.move(h2, "bench"); t2.mark(h2, 20); t2.mark(a2, 50)
    t2.humans = {0}
    with pytest.raises(Pending):
        trainers.use_ability(mt2, 0, a2, 0)
    assert t2.pending["prompt"] == "Choose your Pokémon to heal"


def test_fresh_picked_fruit_heals_1_of_your_benched_pokemon_a_person_picks():
    """ptcg#29: Fresh-Picked Fruit (Tropius sv01-007) and its siblings: 1 of / each of your (Benched) Pokémon, 'Remove N damage
    counters' too."""
    fruit = "Heal 60 damage from 1 of your Benched Pokémon."
    trop = mon("Tropius", 110, attacks=[("Fresh-Picked Fruit", ["Colorless"], "", fruit)])
    t, mt, a, d = table_with(trop, mon("Big", 300), mine=[FIRE], deck=[mon("Hurt"), mon("Worse")])
    h1, h2 = t.zone(0, "deck")
    t.move(h1, "bench"); t.move(h2, "bench")
    t.mark(h1, 30); t.mark(h2, 90); t.mark(a, 100)
    mt.attack(0)                                        # worth something with no damage: the AI uses it
    assert used(t) == ["Fresh-Picked Fruit"] and (h1.marks, h2.marks, a.marks) == (30, 30, 100)   # the most healed, never the Active
    t, mt, a, d = table_with(trop, mon("Big", 300), mine=[FIRE], deck=[mon("Hurt"), mon("Worse")])
    h1, h2 = t.zone(0, "deck")
    t.move(h1, "bench"); t.move(h2, "bench"); t.mark(h1, 30); t.mark(h2, 90)
    t.humans, t.choices = {0}, [f"in:{h1.uid}"]
    mt.strike(0, mt.attacks(a)[0])
    assert (h1.marks, h2.marks) == (0, 90)
    assert effect_played({"effect": fruit})
    for text in ("Remove 6 damage counters from 1 of your Benched Pokémon.", "Heal 30 damage from each of your Pokémon.",
                 "Heal 20 damage from each of your Benched Pokémon.", "Heal 30 damage from 1 of your Pokémon."):
        assert effect_played({"effect": text}), text
    t, mt, a, d = table_with(mon("Healer", 100, attacks=[("Wave", ["Colorless"], "", "Heal 30 damage from each of your Pokémon.")]),
                             mon("Big", 300), mine=[FIRE], deck=[mon("Hurt")])
    h, = t.zone(0, "deck")
    t.move(h, "bench"); t.mark(h, 20); t.mark(a, 50)
    mt.strike(0, mt.attacks(a)[0])
    assert (h.marks, a.marks) == (0, 20)


def test_potion_and_healing_leaves_heal():
    potion = trainer("Potion", "Item", "Heal 30 damage from 1 of your Pokémon.")
    hl = ab_mon("Leafy", "Healing Leaves", "Once during your turn, you may heal 20 damage from your Active Pokémon.")
    t, mt, a, d = table_with(hl, mon("Big", 300), deck=[potion])
    assert trainers.plan(potion) and not trainers.playable(mt, 0, t.zone(0, "deck")[0])
    assert ab_opt(mt, a)["off"] == "Your Active Pokémon has no damage counters"
    t.mark(a, 40)
    trainers.use_ability(mt, 0, a, 0)
    assert a.marks == 20
    p, = t.zone(0, "deck")
    t.move(p, "hand")
    trainers.play(mt, 0, p)
    assert a.marks == 0


def test_voltaic_float_and_dark_cloak_take_away_the_retreat_cost():
    """ptcg#20: Voltaic Float (Zapdos ex sv03.5-145) and the other 'has no Retreat Cost' wordings (67 TCGdex entries)."""
    vf = {**ab_mon("Zapdos ex", "Voltaic Float", "If this Pokémon has any {L} Energy attached, it has no Retreat Cost."), "retreat": 1}
    t, mt, a, d = table_with(vf, mon("Big", 300), mine=[FIRE], deck=[mon("Next")])
    t.move(t.zone(0, "deck")[0], "bench")
    assert mt.retreat_cost(a) == 1
    o = next(o for o in mt.turn_options(0, False, False) if o["id"].startswith("retreat:"))
    assert o["label"] == "Retreat Zapdos ex for Next (discard 1 Energy)"
    assert not any(o["id"].startswith("ability:") for o in mt.turn_options(0, False, False))     # always on: no move of its own
    t2, mt2, a2, d2 = table_with(vf, mon("Big", 300), mine=[energy("Lightning")], deck=[mon("Next")])
    t2.move(t2.zone(0, "deck")[0], "bench")
    o = next(o for o in mt2.turn_options(0, False, False) if o["id"].startswith("retreat:"))
    assert mt2.retreat_cost(a2) == 0 and o["label"] == "Retreat Zapdos ex for Next (free: Voltaic Float)"
    mt2.do_retreat(0, a2, t2.zone(0, "bench")[0])
    assert a2.zone == "bench" and len(a2.attached) == 1          # nothing discarded


def test_an_ability_on_the_bench_frees_your_other_pokemon():
    cloak = ab_mon("Darkrai", "Dark Cloak", "Each of your Pokémon that has any Darkness Energy attached to it has no Retreat Cost.")
    basic = ab_mon("Dodrio", "Rapid Strike", "Your Basic Pokémon in play have no Retreat Cost.")
    heavy = {**mon("Snorlax", 150), "id": "t-snor", "retreat": 4}
    t, mt, a, d = table_with(heavy, mon("Big", 300), mine=[energy("Darkness")], deck=[cloak])
    assert mt.retreat_cost(a) == 4
    t.move(t.zone(0, "deck")[0], "bench")
    assert mt.retreat_cost(a) == 0 and mt.free_retreat(a) == "Dark Cloak"
    t2, mt2, a2, d2 = table_with(heavy, mon("Big", 300), deck=[basic])
    t2.move(t2.zone(0, "deck")[0], "bench")
    assert mt2.free_retreat(a2) == "Rapid Strike"


DEFIANT_HORN = "When you play this Pokémon from your hand to evolve 1 of your Pokémon during your turn, you may switch in 1 of your opponent's Benched Pokémon to the Active Spot."


def horn_table(humans, choices=()):
    """Wooloo Active (1 Energy), Dubwool (Ram: 40) in the hand; the opponent has Big Active and Small ex (on 30 HP) on the Bench."""
    dub = {**mon("Dubwool", 120, stage="Stage1", evolve_from="Wooloo", attacks=[("Ram", ["Colorless"], "40", "")]), "id": "t-dub",
           "abilities": [{"type": "Ability", "name": "Defiant Horn", "effect": DEFIANT_HORN}]}
    raws = {r["id"]: r for r in (mon("Wooloo"), dub, FIRE, mon("Big", 300), mon("Small ex", 30))}
    card = lambda i: Card(i, raws[i]["name"], "pokemon")
    t = Table(ZONES, [[card("Wooloo"), card("t-dub"), card(FIRE["id"])], [card("Big"), card("Small ex")]], ["A", "B"], 1)
    w, h, e = t.zone(0, "deck")
    t.move(w, "active")
    t.attach(e, w)
    t.move(h, "hand")
    big, small = t.zone(1, "deck")
    t.move(big, "active")
    t.move(small, "bench")
    t.turn, t.humans, t.choices = 3, set(humans), list(choices)
    return t, Match(t, raws), h, big, small

def test_defiant_horn_fires_as_it_evolves():
    """ptcg#21: Defiant Horn (Hop's Dubwool sv09-136): 'When you play this Pokémon from your hand to evolve ..., you may <Trainer
    wording>' (38 TCGdex entries / 21 Abilities: on evolve or onto the Bench); it is no once-a-turn move of its own."""
    assert trainers.trigger_plan({"id": "x", "abilities": [{"name": "Defiant Horn", "effect": DEFIANT_HORN}]}, 0)[0] == "evolve"
    bench = DEFIANT_HORN.replace("to evolve 1 of your Pokémon", "onto your Bench").replace("switch in 1 of your opponent's Benched Pokémon to the Active Spot", "draw 2 cards")
    assert trainers.trigger_plan({"id": "y", "abilities": [{"name": "B", "effect": bench}]}, 0)[0] == "bench"
    assert trainers.trigger_plan({"id": "z", "abilities": [{"name": "B", "effect": bench.replace("draw 2 cards", "fly to the moon")}]}, 0) is None
    sneaky = "When you play this Pokémon from your hand to evolve 1 of your Pokémon, you may put 2 damage counters on 1 of your opponent's Pokémon."
    how, pl = trainers.trigger_plan({"id": "g1-31", "abilities": [{"name": "Sneaky Bite", "effect": sneaky}]}, 0)   # Golbat g1-31
    assert how == "evolve" and [do for (_, _, do, _), _ in pl] == [trainers.do_counters_on]

    t, mt, h, big, small = horn_table(())
    assert not any(o["id"].startswith("ability:") for o in mt.turn_options(0, False, False))
    mt.evolve(0)
    assert h.zone == "active" and small.zone == "active" and big.zone == "bench"
    t, mt, h, big, small = horn_table([0])
    w = t.zone(0, "active")[0]
    t.choices = [f"evolve:{h.uid}:{w.uid}", "use", "end"]
    mt.human_turn(0)
    assert small.zone == "active"
    t, mt, h, big, small = horn_table([0])
    t.choices = [f"evolve:{h.uid}:{t.zone(0, 'active')[0].uid}", "skip", "end"]
    mt.human_turn(0)
    assert h.zone == "active" and big.zone == "active"          # declined: nothing switched


def test_beset_stops_the_defending_pokemon_retreating_next_turn():
    """ptcg#22: Beset (Sneasel sv06.5-013) and its siblings (361 TCGdex attack sentences): the Defending Pokémon can't
    retreat during the other side's next turn ('Can't retreat' on the card, Retreat greyed with why), then it can."""
    sneasel = mon("Sneasel", attacks=[("Beset", ["Colorless"], "30", "During your opponent's next turn, the Defending Pokémon can't retreat.")])
    raws = {r["id"]: r for r in (sneasel, FIRE, mon("Big", 300), mon("Next"))}
    card = lambda i: Card(i, raws[i]["name"], "pokemon")
    t = Table(ZONES, [[card("Sneasel"), card(FIRE["id"])], [card("Big"), card("Next")]], ["A", "B"], 1)
    a, e = t.zone(0, "deck")
    t.move(a, "active")
    t.attach(e, a)
    d, nxt = t.zone(1, "deck")
    t.move(d, "active")
    t.move(nxt, "bench")
    t.turn = 3
    mt = Match(t, raws)
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 30 and "Can't retreat" in d.tags
    mt.unguard()
    t.turn = 4                                                  # their turn
    o = next(o for o in mt.turn_options(1, False, False) if o["id"].startswith("retreat:"))
    assert o["off"] == "Big can't retreat this turn (Beset)"
    mt.retreat(1)
    assert d.zone == "active"
    mt.unguard()
    t.turn = 5
    assert "Can't retreat" not in d.tags and mt.pinned(d) is None
    for text in ("The Defending Pokémon can’t retreat during your opponent’s next turn.", "Flip a coin. If tails, the Defending Pokémon can't "
                 "retreat during your opponent's next turn.", "During your opponent's next turn, that Pokémon can't retreat."):
        assert effect_played({"effect": text}), text
    assert effect_played({"effect": "Your opponent's Active Pokémon is now Poisoned. During your opponent's next turn, that Pokémon can't retreat."})


SALVATORE = {"id": "t-salv", "name": "Salvatore", "category": "Trainer", "trainerType": "Supporter",
             "effect": "Search your deck for a card that has no Abilities and evolves from 1 of your Pokémon, and put it onto that Pokémon to "
                       "evolve it. Then, shuffle your deck. You can use this card on a Pokémon you put down when you were setting up to play or "
                       "on a Pokémon that was put into play this turn."}
EVOSODA = {**SALVATORE, "id": "t-evo", "name": "Evosoda", "trainerType": "Item",
           "effect": "Search your deck for a card that evolves from 1 of your Pokémon and put it onto that Pokémon. (This counts as evolving "
                     "that Pokémon.) Shuffle your deck afterward. You can't use this card during your first turn or on a Pokémon that was "
                     "put into play this turn."}


def salvatore_table(trainer, humans=()):
    """Wooloo Active, put down this turn; the deck: Dubwool with an Ability, Dubwool without one (as 'Plain Dubwool')."""
    horn = {**mon("Dubwool", 120, stage="Stage1", evolve_from="Wooloo"), "abilities": [{"type": "Ability", "name": "Defiant Horn", "effect": DEFIANT_HORN}]}
    plain = {**mon("Plain Dubwool", 100, stage="Stage1", evolve_from="Wooloo")}
    raws = {r["id"]: r for r in (mon("Wooloo"), trainer, horn, plain, mon("Big", 300))}
    card = lambda i: Card(i, raws[i]["name"], "pokemon")
    t = Table(ZONES, [[card("Wooloo"), card(trainer["id"]), card("Dubwool"), card("Plain Dubwool")], [card("Big")]], ["A", "B"], 1)
    w, s, *_ = t.zone(0, "deck")
    t.move(w, "active")
    t.move(s, "hand")
    t.move(t.zone(1, "deck")[0], "active")
    t.turn, t.humans, t.choices = 3, set(humans), []
    w.state["in"] = 3
    return t, Match(t, raws), w, s


def test_salvatore_evolves_from_the_deck_even_a_pokemon_put_down_this_turn():
    """ptcg#23: Salvatore (sv05-160), Wally and Evosoda (8 TCGdex printings): a card from the deck that evolves from 1 of
    yours goes onto it; Salvatore's only one with no Abilities, even onto a Pokémon put down this turn; Evosoda can't."""
    from card_deck_tester.battle import Pending
    t, mt, w, s = salvatore_table(SALVATORE)
    assert trainers.plan(mt.raw(s)) and trainers.worth(mt, 0, s) > 0
    trainers.play(mt, 0, s)
    top = t.zone(0, "active")[0]
    assert mt.name(top) == "Plain Dubwool" and w.zone != "active"
    t, mt, w, s = salvatore_table(SALVATORE, humans=[0])
    with pytest.raises(Pending):
        trainers.play(mt, 0, s)
    assert [o["label"] for o in t.pending["options"] if o.get("pick")] == ["Plain Dubwool"]    # Dubwool has an Ability
    t, mt, w, s = salvatore_table(EVOSODA)
    assert trainers.evolve_pairs(mt, 0, *trainers.evolve_search_terms(re.fullmatch(trainers.EVOLVE_SEARCH, EVOSODA["effect"]))) == []    # Wooloo came in this turn
    w.state["in"] = 1
    assert len(trainers.evolve_pairs(mt, 0, *trainers.evolve_search_terms(re.fullmatch(trainers.EVOLVE_SEARCH, EVOSODA["effect"])))) == 2


def test_expert_nurturer_evolves_a_pokemon_from_the_deck():
    """Expert Nurturer (Indeedee sv01-153, ptcg#64) and Ascension (Dwebble sv10-011): a card from the deck that evolves from 1 of
    your Pokémon (Ascension: from the attacker) goes onto it; an attack evolves even a Pokémon put down this turn."""
    nurturer = "Search your deck for a card that evolves from 1 of your Pokémon and put it onto that Pokémon to evolve it. Then, shuffle your deck."
    ascension = "Search your deck for a card that evolves from this Pokémon and put it onto this Pokémon to evolve it. Then, shuffle your deck."
    for text, deck, top in ((nurturer, [mon("Big Indeedee", stage="Stage1", evolve_from="Indeedee"), FIRE], "Big Indeedee"),
                            # from this Pokémon: the attacker evolves
                            (ascension, [mon("Big Indeedee", stage="Stage1", evolve_from="Indeedee"), FIRE], "Big Indeedee"),
                            # nothing in the deck evolves from the attacker: no evolving
                            (ascension, [mon("Crustle", stage="Stage1", evolve_from="Dwebble"), FIRE], "Indeedee")):
        indeedee = mon("Indeedee", attacks=[("Expert Nurturer", ["Colorless"], "", text)])
        t, mt, a, d = table_with(indeedee, mon("Big", 300), deck=deck)
        a.state["in"] = t.turn
        assert effect_played(mt.attacks(a)[0]), text
        mt.strike(0, mt.attacks(a)[0])
        assert mt.name(t.zone(0, "active")[0]) == top, (text, top)
    assert effect_played({"effect": "Search your deck for a card that evolves from this Pokémon and put it onto this Pokémon. (This counts as "
                                    "evolving this Pokémon.) Shuffle your deck afterward."})


def test_invite_and_strike_brings_one_in_then_hits_it():
    """ptcg#24: Invite and Strike (Mawile sv05-112) and its siblings: 1 of their Benched Pokémon comes into the Active Spot
    (you pick; the AI one it Knocks Out), then the attack's damage goes to it; with no Bench there's no new Active to hit."""
    from card_deck_tester.battle import Pending
    mawile = mon("Mawile", attacks=[("Invite and Strike", ["Colorless"], "", "Switch in 1 of your opponent's Benched Pokémon to the "
                                     "Active Spot. This attack does 30 damage to the new Active Pokémon.")])
    def table(bench, humans=()):
        raws = {r["id"]: r for r in (mawile, FIRE, mon("Big", 300), *bench)}
        card = lambda i: Card(i, raws[i]["name"], "pokemon")
        t = Table(ZONES, [[card("Mawile"), card(FIRE["id"])], [card("Big"), *(card(b["id"]) for b in bench)]], ["A", "B"], 1)
        a, e = t.zone(0, "deck")
        t.move(a, "active")
        t.attach(e, a)
        d, *rest = t.zone(1, "deck")
        t.move(d, "active")
        for x in rest:
            t.move(x, "bench")
        t.turn, t.humans, t.choices = 3, set(humans), []
        return t, Match(t, raws), a, d
    assert effect_played(mawile["attacks"][0])
    t, mt, a, d = table([mon("Tough", 200), mon("Weak ex", 30)])
    mt.strike(0, mt.attacks(a)[0])
    weak = next(x for x in t.pieces.values() if mt.name(x) == "Weak ex")
    assert weak.zone == "discard" and d.marks == 0                # brought in and Knocked Out; Big untouched
    t, mt, a, d = table([mon("Tough", 200), mon("Mid", 100)], humans=[0])
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"] == "Choose the Pokémon to bring into B's Active Spot"
    t, mt, a, d = table([])
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 0                                          # no Bench: no new Active Pokémon to do the damage to
    assert effect_played({"effect": "Switch 1 of your opponent's Benched Pokémon with their Active Pokémon. The new Active Pokémon is now Confused."})


def test_a_played_trainer_carries_a_link_to_say_it_did_the_wrong_thing():
    t = game([EMBER] * 20 + [FIRE] * 10 + [NEST] * 10, [EMBER] * 30 + [FIRE] * 10)
    cards = t.to_dict()["cards"]
    assert cards["Nest Ball"]["report_label"] == "Report a wrong effect"
    report = cards["Nest Ball"]["report"]
    assert report.startswith("https://github.com/bradsk88/card-deck-tester-ptcg/issues/new?") and "didn%27t%20do%20what%20it%20says" in report
    assert "report" not in cards["Embling"] and "report" not in cards["Fire Energy"]     # Trainers only


def test_battle_gaps_name_what_test_battles_leave_out():
    """Deck Lab warns beside a verdict (dev, 2026-12-21): an Ability, the rest of an attack, a Trainer or a Stadium that
    test battles don't play, each with a link to report it; what they do play is left out."""
    from card_deck_tester_ptcg.battle import battle_gaps
    fairy = {**mon("Fairy"), "id": "t-fai", "abilities": [{"type": "Ability", "name": "Fairy Zone",
                                                           "effect": "Your opponent's Dragon Pokémon have Weakness to Psychic."}]}
    gaps = battle_gaps(fairy)
    assert [g["text"] for g in gaps] == ["Ability Fairy Zone: not played in test battles"]
    assert gaps[0]["report_label"] == "Report missing ability" and "play%20the%20Ability%20Fairy%20Zone" in gaps[0]["report"]
    assert battle_gaps(FLYING_ENTRY) == []          # played as it is benched
    odd = {**mon("Odd"), "id": "t-odd", "attacks": [{"name": "Riddle", "damage": 10, "effect": "Your opponent tells you a riddle."}]}
    assert [g["text"] for g in battle_gaps(odd)] == ["Riddle: only its damage is played in test battles"]
    assert [g["text"] for g in battle_gaps(FIELD)] == ["Not played in test battles"]
    assert battle_gaps(PLAZA) == []                 # the AI plays and uses it (stadium_plan)
    weird = {"id": "t-wi", "name": "Weird Item", "category": "Trainer", "trainerType": "Item", "effect": "Sing a song."}
    assert [g["text"] for g in battle_gaps(weird)] == ["Not played in test battles"]


def with_ability(m, text, name="Guard"):
    return {**m, "abilities": [{"type": "Ability", "name": name, "effect": text}]}


def test_always_on_abilities_take_less_damage_and_add_hp():
    """Always-on Abilities (dev, 2026-12-21, item 3): the commonest unplayed wordings, damage reduction and +HP."""
    from card_deck_tester_ptcg.battle import ability_played
    shell = with_ability(mon("Shell", 100, types=("Grass",)), "This Pokémon takes 30 less damage from attacks (after applying Weakness and Resistance).")
    t, mt, a, d = table_with(mon("Att", types=("Fire",)), shell)
    assert ability_played(shell, 0) and mt.adjusted(100, a, d) == 70 and mt.adjusted(20, a, d) == 0
    pocket = with_ability(mon("Pocket", 100), "This Pokémon takes −20 damage from attacks.")
    t, mt, a, d = table_with(mon("Att"), pocket)
    assert mt.adjusted(50, a, d) == 30
    typed = with_ability(mon("Typed", 100), "This Pokémon takes −20 damage from attacks from {R} or {W} Pokémon.")
    t, mt, a, d = table_with(mon("Att", types=("Grass",)), typed)
    assert mt.adjusted(50, a, d) == 50                       # a Grass attacker: no less
    t, mt, a, d = table_with(mon("Att", types=("Water",)), typed)
    assert mt.adjusted(50, a, d) == 30
    full = with_ability(mon("Full", 100), "If this Pokémon has full HP, it takes 50 less damage from attacks from your opponent's Pokémon (after applying Weakness and Resistance).")
    t, mt, a, d = table_with(mon("Att"), full)
    assert mt.adjusted(60, a, d) == 10
    t.mark(d, 10)
    assert mt.adjusted(60, a, d) == 60
    front = with_ability(mon("Front", 100), "As long as this Pokémon is in the Active Spot, attacks used by your opponent's Active Pokémon do 20 less damage (before applying Weakness and Resistance).")
    t, mt, a, d = table_with(mon("Att", types=("Fire",)), {**front, "weaknesses": [{"type": "Fire", "value": "×2"}]})
    assert mt.adjusted(50, a, d) == 60                       # (50 - 20) x 2
    big = with_ability(mon("Big", 100), "This Pokémon gets +20 HP for each {P} Energy attached to it.")
    t, mt, a, d = table_with(big, mon("Def"), mine=[energy("Psychic"), energy("Psychic"), FIRE])
    assert mt.hp(a) == 140 and ability_played(big, 0)
    team = with_ability(mon("Leader", 60, types=("Grass",)), "Each of your {G} Pokémon gets +30 HP.")
    t, mt, a, d = table_with(mon("Leaf", 70, types=("Grass",)), mon("Def"), deck=[team])
    assert mt.hp(a) == 70
    t.move(t.zone(0, "deck")[0], "bench")
    assert mt.hp(a) == 100 and mt.hp(t.zone(0, "bench")[0]) == 90


URSA = {**mon("Ursaluna", 260, types=("Fighting",)), "id": "t-urs", "abilities": [{"type": "Ability", "name": "Battle-Hardened", "effect":
        "When you play this Pokémon from your hand onto your Bench during your turn, you may attach up to 2 Basic {F} Energy "
        "cards from your hand to this Pokémon."}]}


def ursa_table(humans=()):
    """Player 0: an Active, Ursaluna, 3 Fighting Energy and a Fire Energy in hand; player 1: one Active."""
    fight = energy("Fighting")
    raws = {r["id"]: r for r in (mon("A"), URSA, fight, FIRE, mon("B", 300))}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(mon("A")), card(URSA), card(fight), card(fight), card(fight), card(FIRE)], [card(mon("B", 300))]], ["A", "B"], 1)
    t.move(t.zone(0, "deck")[0], "active")
    for x in list(t.zone(0, "deck")):
        t.move(x, "hand")
    t.move(t.zone(1, "deck")[0], "active")
    t.turn, t.humans = 3, set(humans)
    return t, Match(t, raws)


def test_battle_hardened_attaches_up_to_2_fighting_energy_from_the_hand_as_it_is_benched():
    """ptcg#26: Bloodmoon Ursaluna's Battle-Hardened (sv06.5-025); a person picks each card, or none."""
    from card_deck_tester.battle import Pending
    t, mt = ursa_table()
    assert not any(o["id"].startswith("ability:") for o in mt.turn_options(0, False, False))     # played, not greyed
    urs = next(x for x in t.zone(0, "hand") if mt.name(x) == "Ursaluna")
    mt.bench_basics(0, [urs])
    assert sorted(mt.name(x) for x in urs.attached) == ["Fighting Energy", "Fighting Energy"]
    assert sorted(mt.name(x) for x in t.zone(0, "hand")) == ["Fighting Energy", "Fire Energy"]
    t, mt = ursa_table(humans=[0])
    urs = next(x for x in t.zone(0, "hand") if mt.name(x) == "Ursaluna")
    with pytest.raises(Pending):
        mt.bench_basics(0, [urs])
    assert t.pending["prompt"] == "Ursaluna's Battle-Hardened: use it?"
    t, mt = ursa_table(humans=[0])
    urs = next(x for x in t.zone(0, "hand") if mt.name(x) == "Ursaluna")
    t.choices = ["use"]
    with pytest.raises(Pending):
        mt.bench_basics(0, [urs])
    assert [o["label"] for o in t.pending["options"]] == ["Fighting Energy", "Take none"]     # no Fire Energy
    t, mt = ursa_table(humans=[0])
    urs = next(x for x in t.zone(0, "hand") if mt.name(x) == "Ursaluna")
    one = next(x for x in t.zone(0, "hand") if mt.name(x) == "Fighting Energy")
    t.choices = ["use", f"take:{one.uid}", "done"]
    mt.bench_basics(0, [urs])
    assert [mt.name(x) for x in urs.attached] == ["Fighting Energy"]     # a person may stop after one


def test_teal_dance_attaches_from_the_hand_then_draws():
    """Teal Dance (Teal Mask Ogerpon ex sv06-025): once a turn, a Basic {G} Energy from the hand, then a card if it did."""
    leaf = energy("Grass")
    ogre = {**mon("Ogerpon", 210, types=("Grass",)), "id": "t-ogr", "abilities": [{"type": "Ability", "name": "Teal Dance", "effect":
            "Once during your turn, you may attach a Basic {G} Energy card from your hand to this Pokémon. If you attached Energy to a "
            "Pokémon in this way, draw a card."}]}
    t, mt, a, d = table_with(ogre, mon("Big", 300), deck=[leaf, leaf, FIRE])
    from card_deck_tester_ptcg.battle import ability_played
    assert ability_played(ogre, 0)
    t.move(t.zone(0, "deck")[0], "hand")
    trainers.use_ability(mt, 0, a, 0)
    assert [mt.name(x) for x in a.attached] == ["Grass Energy"] and len(t.zone(0, "hand")) == 1     # attached, drew 1


def test_mad_bite_counts_the_damage_counters_on_their_active():
    """ptcg#27: Mad Bite (Bloodmoon Ursaluna sv06.5-025); and Rage's own name for 'this Pokémon'."""
    bite = mon("Ursa", 260, attacks=[("Mad Bite", ["Fire"], "100+", "This attack does 30 more damage for each damage counter on "
                                      "your opponent's Active Pokémon.")])
    t, mt, a, d = table_with(bite, mon("Big", 600))
    assert effect_played(mt.attacks(a)[0])
    d.marks = 40
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 40 + 100 + 4 * 30
    rage = mon("Tauros", 100, attacks=[("Rage", ["Fire"], "10+", "Does 10 damage plus 10 more damage for each damage counter on Tauros.")])
    t, mt, a, d = table_with(rage, mon("Big", 600))
    a.marks, d.marks = 30, 50
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 50 + 10 + 3 * 10                  # its own counters, not the Defending Pokémon's


BELT = trainer("Black Belt's Training", "Supporter", "During this turn, attacks used by your Pokémon do 40 more damage to your opponent's "
               "Active Pokémon ex (before applying Weakness and Resistance).")


def test_black_belts_training_adds_40_to_their_active_ex_this_turn():
    """ptcg#28: Black Belt's Training (sv09-143); not to a non-ex, not next turn."""
    hitter = mon("Hitter", 100, attacks=[("Punch", ["Fire"], "30", None)])
    for them, more in ((mon("Big ex", 600), 40), (mon("Big", 600), 0)):
        t, mt, a, d = table_with(hitter, them, mine=[FIRE], deck=[BELT])
        belt = t.zone(0, "deck")[0]
        t.move(belt, "hand")
        trainers.play(mt, 0, belt)
        mt.strike(0, mt.attacks(a)[0])
        assert d.marks == 30 + more
        t.turn += 2
        d.marks = 0
        mt.strike(0, mt.attacks(a)[0])
        assert d.marks == 30                            # the next turn: gone


DRASNA = trainer("Drasna", "Supporter", "Shuffle your hand into your deck. Then, flip a coin. If heads, draw 8 cards. If tails, draw 3 cards.")


def test_drasna_shuffles_the_hand_flips_and_draws_8_or_3():
    t = game([EMBER] * 14 + [DRASNA] * 12 + [FIRE] * 14, [EMBER] * 20 + [FIRE] * 20, seed=3)
    i = next(i for i, s in enumerate(t.steps) if "plays Drasna" in s["log"])
    flips = [o for s in t.steps[i:i + 4] for o in s["ops"] if o["op"] == "flip" and o["label"] == "Drasna"]
    assert flips and any("shuffles their hand" in s["log"] for s in t.steps[i:i + 3])
    draws = next(s["log"] for s in t.steps[i:i + 5] if " draws " in s["log"])
    assert ("8 cards" in draws) == flips[0]["heads"] and ("3 cards" in draws) != flips[0]["heads"], draws


# --- ptcg#37-#39: Energy Retrieval, Judge, Zisu ------------------------------------------------

RETRIEVAL = trainer("Energy Retrieval", "Item", "Put up to 2 Basic Energy cards from your discard pile into your hand.")
SUPERIOR = trainer("Superior Energy Retrieval", "Item", "You can use this card only if you discard 2 other cards from your hand.\n\n"
                   "Put up to 4 Basic Energy cards from your discard pile into your hand. (You can't choose a card you discarded "
                   "with the effect of this card.)")
JUDGE = trainer("Judge", "Supporter", "Each player shuffles their hand into their deck and draws 4 cards.")
ROXANNE = trainer("Roxanne", "Supporter", "You can use this card only if your opponent has 3 or fewer Prize cards remaining.\n"
                  "Each player shuffles their hand into their deck. Then, you draw 6 cards, and your opponent draws 2 cards.")
ZISU = trainer("Zisu", "Supporter", "Draw cards until you have 1 more card in your hand than your opponent.")


def trainer_table(cards, discard=(), deck=20, opp_hand=0):
    """A table: seat 0 holds `cards` (raws) in hand and `discard` in its discard pile, both decks `deck` Fire Energy."""
    raws = [EMBER, FIRE, *cards, *discard]
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(EMBER), *map(card, cards), *map(card, discard)] + [card(FIRE)] * deck,
                      [card(EMBER)] + [card(FIRE)] * (deck + opp_hand)], ["A", "B"], 1)
    mine = t.zone(0, "deck")
    t.move(mine[0], "active")
    for x in list(t.zone(0, "deck"))[:len(cards)]:
        t.move(x, "hand")
    for x in list(t.zone(0, "deck"))[:len(discard)]:
        t.move(x, "discard")
    t.move(t.zone(1, "deck")[0], "active")
    for x in list(t.zone(1, "deck"))[:opp_hand]:
        t.move(x, "hand")
    t.turn = 3
    return t, Match(t, {r["id"]: r for r in raws})


def test_energy_retrieval_puts_up_to_2_basic_energy_from_the_discard_into_the_hand():
    t, mt = trainer_table([RETRIEVAL], discard=[FIRE, FIRE, FIRE, EMBER])
    assert trainers.plan(RETRIEVAL) and trainers.worth(mt, 0, t.zone(0, "hand")[0]) > 0
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert [mt.name(x) for x in t.zone(0, "hand")] == ["Fire Energy"] * 2
    assert sorted(mt.name(x) for x in t.zone(0, "discard")) == ["Embling", "Energy Retrieval", "Fire Energy"]
    t, mt = trainer_table([RETRIEVAL])                      # nothing to take: not worth playing
    assert trainers.worth(mt, 0, t.zone(0, "hand")[0]) is None


def test_a_person_picks_the_energy_energy_retrieval_takes_or_none():
    from card_deck_tester.battle import Pending
    for choices, took in (([], None), (["done"], 0)):
        t, mt = trainer_table([RETRIEVAL], discard=[FIRE, FIRE])
        t.humans, t.choices = {0}, list(choices)
        try:
            trainers.play(mt, 0, t.zone(0, "hand")[0])
        except Pending:
            assert took is None
            assert t.pending["prompt"].startswith("Choose a Basic Energy card from your discard pile to put into your hand (1 of up to 2)")
            assert [o["id"] for o in t.pending["options"] if not o.get("pick")] == ["done"]       # "Take none"
            assert all(o.get("pick") for o in t.pending["options"] if o["id"] != "done")
            continue
        assert len(t.zone(0, "hand")) == took


def test_superior_energy_retrieval_cant_take_back_the_cards_it_discarded():
    t, mt = trainer_table([SUPERIOR, FIRE, FIRE], discard=[FIRE])
    assert trainers.plan(SUPERIOR)
    trainers.play(mt, 0, next(x for x in t.zone(0, "hand") if mt.name(x) == "Superior Energy Retrieval"))
    assert [mt.name(x) for x in t.zone(0, "hand")] == ["Fire Energy"]            # the one already there, not the 2 just discarded
    assert len(t.zone(0, "discard")) == 3


def test_judge_shuffles_both_hands_away_and_each_player_draws_4():
    t, mt = trainer_table([JUDGE, FIRE, FIRE, FIRE, FIRE, FIRE, FIRE], opp_hand=7)
    assert trainers.plan(JUDGE) and trainers.worth(mt, 0, t.zone(0, "hand")[0]) is not None
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert len(t.zone(0, "hand")) == 4 and len(t.zone(1, "hand")) == 4


def test_roxanne_only_when_the_opponent_has_3_or_fewer_prizes_then_6_and_2():
    t, mt = trainer_table([ROXANNE], opp_hand=6)
    assert trainers.plan(ROXANNE)
    for x in list(t.zone(1, "deck"))[:4]:
        t.move(x, "prizes")
    assert trainers.worth(mt, 0, t.zone(0, "hand")[0]) is None                   # 4 left
    t.move(t.zone(1, "prizes")[0], "deck")
    assert trainers.worth(mt, 0, t.zone(0, "hand")[0]) is not None               # 3 left
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert len(t.zone(0, "hand")) == 6 and len(t.zone(1, "hand")) == 2


def test_zisu_draws_until_one_more_card_than_the_opponent():
    t, mt = trainer_table([ZISU, FIRE], opp_hand=5)
    assert trainers.plan(ZISU) and trainers.worth(mt, 0, t.zone(0, "hand")[0]) > 0
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert len(t.zone(0, "hand")) == 6
    t, mt = trainer_table([ZISU, FIRE, FIRE, FIRE], opp_hand=2)                     # 3 already: nothing to draw
    assert trainers.worth(mt, 0, t.zone(0, "hand")[0]) is None


def test_older_energy_discard_wordings_name_the_attacker():
    """Ember (Charmander base1-46, ptcg#40): "Discard 1 Energy card attached to Charmander in order to use this attack.", and its
    siblings: "attached to this Pokémon", a type ("a Fire Energy card", "{R}"), "or this attack does nothing"."""
    for text, left in (("Discard 1 Energy card attached to Charmander in order to use this attack.", ["Fire Energy"]),   # the AI keeps the Fire it attacks with
                       ("Discard a Fire Energy attached to this Pokémon.", ["Water Energy"]),
                       ("Discard 1 {R} Energy card attached to Charmander or this attack does nothing.", ["Water Energy"]),
                       ("Discard all Energy cards attached to Charmander in order to use this attack.", [])):
        char = mon("Charmander", attacks=[("Ember", ["Fire", "Colorless"], "30", text)])
        t, mt, a, d = table_with(char, mon("Big", 300), mine=[energy("Water"), FIRE])
        assert effect_played(mt.attacks(a)[0]), text
        mt.strike(0, mt.attacks(a)[0])
        assert d.marks == 30 and [mt.name(x) for x in a.attached] == left, text
    from card_deck_tester.battle import Pending
    char = mon("Charmander", attacks=[("Ember", ["Fire"], "30", "Discard 1 Energy card attached to Charmander in order to use this attack.")])
    t, mt, a, d = table_with(char, mon("Big", 300), mine=[energy("Water"), FIRE])
    t.humans = {0}
    try:
        mt.strike(0, mt.attacks(a)[0])
        raise AssertionError("no choice")
    except Pending:
        assert t.pending["prompt"] == "Choose an Energy to discard from Charmander"
        assert sorted(o["label"] for o in t.pending["options"]) == ["Fire Energy", "Water Energy"]          # no "Take none": a cost
    assert effect_played({"effect": "Discard an Energy card attached to the Defending Pokémon."})     # theirs: DISCARD_THEIRS (ptcg#59)


def test_energy_attached_to_the_attacker_goes_back_to_the_hand():
    """Spiral Shot (Quaquaval ex sv02-052, ptcg#63): "Put 2 Energy attached to this Pokémon into your hand.", and its siblings:
    "an", "all", a type, and older wordings that name the attacker ("Return ... attached to Kyogre to your hand")."""
    for text, left in (("Put 2 Energy attached to this Pokémon into your hand.", []),
                       ("Put an Energy attached to this Pokémon into your hand.", ["Fire Energy"]),     # the AI keeps the Fire it attacks with
                       ("Return 1 Water Energy attached to Quaquaval ex to your hand.", ["Fire Energy"]),     # names the attacker; Water only
                       ("Put all Energy attached to this Pokémon into your hand.", [])):     # all: none left
        quaquaval = mon("Quaquaval ex", attacks=[("Spiral Shot", ["Fire"], "230", text)])
        t, mt, a, d = table_with(quaquaval, mon("Big", 300), mine=[energy("Water"), FIRE])
        held = len(t.zone(0, "hand"))
        assert effect_played(mt.attacks(a)[0]), text
        mt.strike(0, mt.attacks(a)[0])
        assert d.marks == 230 and [mt.name(x) for x in a.attached] == left, text
        assert len(t.zone(0, "hand")) - held == 2 - len(left), text
    assert not effect_played({"effect": "You may put an Energy attached to this Pokémon into your hand."})    # a choice: not this


def test_older_switch_and_gust_wordings_are_played():
    """Switch (base1-95, dev's 2026-12-23 20:07 shot: "Why can't I use this?"), ex-era Switch, Lysandre, Guzma."""
    for i, text in enumerate(("Switch 1 of your own Benched Pokémon with your Active Pokémon.", "Switch 1 of your Benched Pokémon with your Active Pokémon.",
                 "Switch 1 of your Active Pokémon with 1 of your Benched Pokémon.",
                 "Switch 1 of your opponent's Benched Pokémon with his or her Active Pokémon.",
                 "Switch 1 of your opponent’s Benched Pokémon with their Active Pokémon. If you do, switch your Active Pokémon with 1 of your "
                 "Benched Pokémon.")):
        assert trainers.plan(trainer(f"Switch {i}", "Item", text)), text     # its own id: plans cache by id


ESCAPE_ROPE = ("Each player switches their Active Pokémon with 1 of their Benched Pokémon. Your opponent switches first. (If a player does "
               "not have a Benched Pokémon, they don't switch Pokémon.)")


def escape_rope_table(my_bench=True, their_bench=True):
    """Seat 0 holds Escape Rope, with Front Active and (`my_bench`) Back on the Bench; seat 1 has Their Front and
    (`their_bench`) Their Back."""
    rope, mine, theirs = trainer("Escape Rope", "Item", ESCAPE_ROPE), [mon("Front", 100), mon("Back", 100)], [mon("Their Front", 100), mon("Their Back", 100)]
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[*map(card, mine[:1 + my_bench]), card(rope)], list(map(card, theirs[:1 + their_bench]))], ["A", "B"], 1)
    for q, bench in ((0, my_bench), (1, their_bench)):
        t.move(t.zone(q, "deck")[0], "active")
        if bench:
            t.move(t.zone(q, "deck")[0], "bench")
    t.move(t.zone(0, "deck")[0], "hand")
    t.turn = 3
    return t, Match(t, {r["id"]: r for r in (rope, *mine, *theirs)})


def test_escape_rope_switches_both_active_pokemon_the_opponent_first():
    """Escape Rope (swsh5-125, ptcg#66), its older wordings and Warp Point: each player switches in a Benched Pokémon, the opponent first;
    a player with no Bench doesn't switch."""
    for i, text in enumerate((ESCAPE_ROPE,
                              "Each player switches their Active Pokémon with 1 of their Benched Pokémon. Your opponent switches first. (If a player "
                              "does not have a Benched Pokémon, that player doesn’t switch Pokémon.)",
                              "Each player switches his or her Active Pokémon with 1 of his or her Benched Pokémon. (Your opponent switches first. "
                              "If a player does not have a Benched Pokémon, he or she doesn't switch Pokémon.)",
                              "Your opponent switches 1 of his or her Defending Pokémon with 1 of his or her Benched Pokémon, if any. You switch 1 of "
                              "your Active Pokémon with 1 of your Benched Pokémon, if any.",     # Warp Point
                              "Your opponent switches the Defending Pokémon with 1 of his or her Benched Pokémon, if any; then you switch your Active "
                              "Pokémon with 1 of your Benched Pokémon, if any.",
                              "If your opponent has any Benched Pokémon, he or she chooses 1 of them and switches it with his or her Active Pokémon, "
                              "then, if you have any Benched Pokémon, you switch 1 of them with your Active Pokémon.")):
        assert trainers.plan(trainer(f"Escape Rope {i}", "Item", text)), text     # its own id: plans cache by id
    for my_bench, their_bench, mine, theirs in ((True, True, "Back", "Their Back"),
                                                (False, True, "Front", "Their Back"),     # no Bench of mine: only theirs switches
                                                (True, False, "Back", "Their Front")):    # no Bench of theirs: only mine switches
        t, mt = escape_rope_table(my_bench, their_bench)
        trainers.play(mt, 0, t.zone(0, "hand")[0])
        assert [mt.name(x) for x in t.zone(0, "active") + t.zone(1, "active")] == [mine, theirs], (my_bench, their_bench)
    t, mt = escape_rope_table()
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    logs = [s["log"] for s in t.steps]
    assert logs.index("B switches Their Front out for Their Back.") < logs.index("A switches Front with Back.")


def test_escape_rope_is_greyed_when_neither_player_has_a_bench():
    t, mt = escape_rope_table(my_bench=False, their_bench=False)
    t.humans = {0}
    rope = t.zone(0, "hand")[0]
    assert {o["id"]: o for o in mt.turn_options(0, False, False)}[f"trainer:{rope.uid}"]["off"] == "Neither player has a Benched Pokémon"


IRIDA = trainer("Irida", "Supporter", "Search your deck for a Water Pokémon and an Item card, reveal them, and put them into your hand. "
                "Then, shuffle your deck.")


def test_irida_puts_a_water_pokemon_and_an_item_from_the_deck_into_the_hand():
    """Irida (swsh10-147, ptcg#65) and its siblings (Arven, Piers, Hilda, Korrina): one card of each kind named; none of a
    kind leaves just the other."""
    for i, text in enumerate(("Search your deck for an Item card and a Pokémon Tool card, reveal them, and put them into your hand. Then, shuffle your deck.",
                              "Search your deck for an Energy card and a Darkness Pokémon, reveal them, and put them into your hand. Then, shuffle your deck.",
                              "Search your deck for a Fighting Pokémon and an Item card, reveal them, and put them into your hand. Shuffle your deck afterward.")):
        assert trainers.plan(trainer(f"Two kinds {i}", "Supporter", text)), text     # its own id: plans cache by id
    splash = mon("Splash", types=("Water",))
    for deck, got in (([splash, NEST, FIRE, FIRE], ["Nest Ball", "Splash"]),
                      ([FIRE, NEST, FIRE], ["Nest Ball"])):     # no Water Pokémon in the deck: only the Item comes back
        t, mt = irida_table(deck)
        assert trainers.plan(IRIDA) and trainers.worth(mt, 0, t.zone(0, "hand")[0]) > 0
        trainers.play(mt, 0, t.zone(0, "hand")[0])
        assert sorted(mt.name(x) for x in t.zone(0, "hand")) == got, got


def irida_table(deck):
    """Seat 0: Embling Active, Irida in hand, `deck` (raws) as the deck; seat 1: Embling Active."""
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(EMBER), card(IRIDA), *map(card, deck)], [card(EMBER), card(FIRE)]], ["A", "B"], 1)
    t.move(t.zone(0, "deck")[0], "active"); t.move(t.zone(0, "deck")[0], "hand"); t.move(t.zone(1, "deck")[0], "active")
    t.turn = 3
    return t, Match(t, {r["id"]: r for r in (EMBER, IRIDA, FIRE, *deck)})


def test_irida_with_neither_kind_in_the_deck_is_worth_nothing_to_the_ai_but_a_person_may_search():
    t, mt = irida_table([FIRE, FIRE])
    assert trainers.worth(mt, 0, t.zone(0, "hand")[0]) is None
    t.humans = {0}
    assert trainers.worth(mt, 0, t.zone(0, "hand")[0]) == 0.0


def test_a_two_kind_search_naming_a_kind_not_read_is_not_played():
    assert not trainers.plan(trainer("Two kinds unread", "Supporter", "Search your deck for a Team Aqua Pokémon and a Team Aqua Energy card, "
                                     "reveal them, and put them into your hand. Then, shuffle your deck."))


def test_lass_shows_both_hands_and_shuffles_every_trainer_back():
    """Lass (base1-75, dev's 2026-12-23 20:54 shot: "Why can't I do anything with this?")."""
    lass = trainer("Lass", "Trainer", "You and your opponent show each other your hands, then shuffle all the Trainer cards from your hands "
                   "into your decks.")
    t, mt = trainer_table([lass, RETRIEVAL, FIRE])
    for _ in range(3):
        x = next(x for x in t.zone(1, "deck") if mt.name(x) == "Fire Energy")
        t.move(x, "hand")
    assert trainers.plan(lass) and trainers.worth(mt, 0, t.zone(0, "hand")[0]) is None        # they hold no Trainer: not worth it
    mt.raws[RETRIEVAL["id"]] = RETRIEVAL
    their = Card(RETRIEVAL["id"], RETRIEVAL["name"], "pokemon")
    t2 = Table(ZONES, [[Card(EMBER["id"], "Embling", "pokemon"), *[Card(r["id"], r["name"], "pokemon") for r in (lass, FIRE)]] + [Card(FIRE["id"], "Fire Energy", "pokemon")] * 5,
                       [Card(EMBER["id"], "Embling", "pokemon"), their, their] + [Card(FIRE["id"], "Fire Energy", "pokemon")] * 5], ["A", "B"], 1)
    mt2 = Match(t2, {r["id"]: r for r in (EMBER, FIRE, lass, RETRIEVAL)})
    for q in (0, 1):
        t2.move(t2.zone(q, "deck")[0], "active")
        for x in list(t2.zone(q, "deck"))[:2]:
            t2.move(x, "hand")
    t2.turn = 3
    me = next(x for x in t2.zone(0, "hand") if mt2.name(x) == "Lass")
    assert trainers.worth(mt2, 0, me) > 0
    trainers.play(mt2, 0, me)
    assert [mt2.name(x) for x in t2.zone(0, "hand")] == ["Fire Energy"] and t2.zone(1, "hand") == []
    assert [mt2.name(x) for x in t2.zone(1, "deck")].count("Energy Retrieval") == 2
    assert any("B shows their hand: Energy Retrieval, Energy Retrieval" in s["log"] for s in t2.steps)


def test_every_card_gets_a_report_unexpected_behaviour_link():
    # a card's popup is never without a button: every card has `odd` (its corner link), a Trainer also its wrong-effect one
    from urllib.parse import parse_qs, urlparse
    t = game([EMBER] * 20 + [NEST] * 4 + [FIRE] * 16, [EMBER] * 20 + [FIRE] * 20)
    cards = t.to_dict()["cards"]
    q = parse_qs(urlparse(cards["Embling"]["odd"]).query)
    assert q["title"] == ["Battles: Embling (Embling) did something unexpected"]
    assert "> Ember: 30" in q["body"][0] and "report" not in cards["Embling"]
    assert cards["Nest Ball"]["odd"] and cards["Nest Ball"]["report_label"] == "Report a wrong effect"


def test_old_trainers_with_no_type_get_one_from_their_text():
    """TCGdex gives 221 Wizards-era Trainers no trainerType (Gust of Wind base1-93, ptcg#41: "NO action available"), so
    battles never offered them; their rule text says which kind they are."""
    from card_deck_tester_ptcg.tcgdex import trainer_kind
    assert trainer_kind("Choose 1 of your opponent's Benched Pokémon and switch it with his or her Active Pokémon.") == "Item"
    assert trainer_kind("This card stays in play when you play it. Discard this card if another Stadium card comes into play. "
                        "Once during each player's turn ...") == "Stadium"
    assert trainer_kind("Attach Focus Band to 1 of your Pokémon that doesn't have a Pokémon Tool attached to it. ...") == "Tool"


def test_gust_of_wind_and_the_coin_flip_gusts_are_played():
    """Gust of Wind (base1-93, ptcg#41), and its coin-flip siblings Pokémon Catcher and Pokémon Reversal."""
    for i, text in enumerate(("Choose 1 of your opponent's Benched Pokémon and switch it with his or her Active Pokémon.",
                 "Flip a coin. If heads, switch 1 of your opponent’s Benched Pokémon with his or her Active Pokémon.",
                 "Flip a coin. If heads, switch in 1 of your opponent's Benched Pokémon to the Active Spot.",
                 "Flip a coin. If heads, choose 1 of your opponent's Benched Pokémon, and switch it with your opponent's Active Pokémon.",
                 "Flip a coin. If heads, choose 1 of your opponent's Benched Pokémon and switch it with 1 of the Defending Pokémon. Your "
                 "opponent chooses the Defending Pokémon to switch.",
                 "Choose 1 of your opponent's Benched Pokémon. Flip a coin. If heads, switch that Pokémon with the Defending Pokémon.")):
        assert trainers.plan(trainer(f"Gust {i}", "Item", text)), text     # its own id: plans cache by id
    flip = trainers.plan(trainer("Pokémon Catcher", "Item", "Flip a coin. If heads, switch in 1 of your opponent's Benched Pokémon to the Active Spot."))
    assert flip[0][0][2] is trainers.do_flip_gust


def test_gust_of_wind_from_tcgdex_with_no_type_is_offered_and_played():
    """ptcg#41: Gust of Wind (base1-93) comes from TCGdex with trainerType None; filled in, a person can play it."""
    import asyncio
    from card_deck_tester_ptcg.tcgdex import TcgdexClient
    gust = {"id": "base1-93", "name": "Gust of Wind", "category": "Trainer", "trainerType": None,
            "effect": "Choose 1 of your opponent's Benched Pokémon and switch it with his or her Active Pokémon."}
    client = TcgdexClient(None)
    async def raw(card_id):
        return gust
    client._raw = raw
    filled = asyncio.run(client.card("base1-93"))
    assert filled["trainerType"] == "Item"
    t, mt = trainer_table([filled])
    benched = t.zone(1, "deck")[0]
    t.move(benched, "bench")
    t.humans = {0}
    card = next(x for x in t.zone(0, "hand") if x.card.id == "base1-93")
    assert trainers.playable(mt, 0, card)
    trainers.play(mt, 0, card)          # one Benched card: it comes in unasked
    assert t.zone(1, "active") == [benched] and any(s["log"] == "A plays Gust of Wind." for s in t.steps)


def test_base_set_poison_sting_is_played():
    """ptcg#42: Weedle (base1-69)'s "Flip a coin. If heads, Defending Pokémon is now Poisoned." (no "The")."""
    from card_deck_tester_ptcg.battle import INFLICT
    sting = {"name": "Poison Sting", "cost": ["Grass"], "damage": "10", "effect": "Flip a coin. If heads, Defending Pokémon is now Poisoned."}
    assert effect_played(sting)
    m = INFLICT.search(sting["effect"])
    assert m and m.group("flip") and m.group("who") == "Defending Pokémon"


def test_potion_removes_damage_counters():
    """ptcg#43: Potion (base1-94) "Remove up to 2 damage counters from 1 of your Pokémon.", and the later Potions' and
    Brock's counter wordings."""
    for i, text in enumerate(("Remove 2 damage counters from 1 of your Pokémon (remove 1 damage counter if that Pokémon has only 1).",
                              "Remove 1 damage counter from each of your Pokémon that has any damage counters on it.")):
        assert trainers.plan(trainer(f"Counters {i}", "Item", text)), text
    potion = {**trainer("Potion", "Item", "Remove up to 2 damage counters from 1 of your Pokémon."), "id": "base1-94"}   # plans cache by id
    t, mt = trainer_table([potion])
    card = next(x for x in t.zone(0, "hand") if x.card.id == "base1-94")
    assert not trainers.playable(mt, 0, card)             # nothing damaged yet
    t.mark(t.zone(0, "active")[0], 30)
    assert trainers.playable(mt, 0, card) and trainers.worth(mt, 0, card) > 0
    trainers.play(mt, 0, card)
    assert t.zone(0, "active")[0].marks == 10 and any(s["log"] == "A heals 20 damage from Embling." for s in t.steps)


def test_wizards_times_the_number_of_heads_is_played():
    """ptcg#44: Misty's Goldeen's Fury Attack (gym1-85) "does 10 damage times the number of heads" did its printed 10 with no coins."""
    fury = {"name": "Fury Attack", "damage": "10×", "effect": "Flip 2 coins. This attack does 10 damage times the number of heads."}
    assert effect_played(fury)
    assert [attack_damage(fury, 0, iter(f).__next__) for f in ((True, True), (True, False), (False, False))] == [20, 10, 0]
    for text in ("Flip a coin until you get tails. This attack does 10 damage times the number of heads.",
                 "Flip 3 coins. This attack does 20 times the number of heads.",
                 "Flip a coin for each Energy attached to this Pokémon. This attack does 20 damage times the number of heads."):
        assert effect_played({"effect": text}), text


def test_base_set_energy_retrieval_trades_a_card_for_2_basic_energy():
    """ptcg#46: Energy Retrieval (base1-81) "Trade 1 of the other cards in your hand for up to 2 basic Energy cards from your
    discard pile.", and Super Energy Retrieval's trade of 2 for 4."""
    old = {**trainer("Energy Retrieval", "Item", "Trade 1 of the other cards in your hand for up to 2 basic Energy cards from your discard pile."), "id": "base1-81"}
    assert trainers.plan(trainer("Super Energy Retrieval", "Item", "Trade 2 of the other cards in your hand for 4 basic Energy cards from your "
                                 "discard pile. If you have fewer than 4 basic Energy cards there, take all of them."))
    t, mt = trainer_table([old], discard=[FIRE, FIRE, FIRE])
    card = next(x for x in t.zone(0, "hand") if x.card.id == "base1-81")
    assert not trainers.playable(mt, 0, card)            # no other card in the hand to trade
    t.move(t.zone(0, "deck")[0], "hand")                  # a Fire Energy to trade
    assert trainers.playable(mt, 0, card) and trainers.worth(mt, 0, card) > 0
    trainers.play(mt, 0, card)
    assert [mt.name(x) for x in t.zone(0, "hand")] == ["Fire Energy", "Fire Energy"]
    assert sorted(mt.name(x) for x in t.zone(0, "discard")) == ["Energy Retrieval", "Fire Energy", "Fire Energy"]


def test_crystal_beam_stops_energy_being_attached_to_the_defending_pokemon_next_turn():
    """ptcg#45: Crystal Beam (Misty's Tentacool gym1-57): on heads, no Energy can be attached to the Defending Pokémon
    during the other side's next turn ('No Energy' on the card, its Attach greyed with why, the computer attaches elsewhere)."""
    beam = mon("Tentacool", attacks=[("Crystal Beam", ["Water"], "10", "Flip a coin. If heads, your opponent can't attach Energy cards to "
                                                                         "the Defending Pokémon during his or her next turn.")])
    raws = {r["id"]: r for r in (beam, FIRE, mon("Big", 300), mon("Next"))}
    card = lambda i: Card(i, raws[i]["name"], "pokemon")
    t = Table(ZONES, [[card("Tentacool"), card(FIRE["id"])], [card("Big"), card("Next"), card(FIRE["id"]), card(FIRE["id"])]], ["A", "B"], 1)
    a, e = t.zone(0, "deck")
    t.move(a, "active")
    t.attach(e, a)
    d, nxt, f1, f2 = t.zone(1, "deck")
    t.move(d, "active")
    t.move(nxt, "bench")
    t.move(f1, "hand")
    t.move(f2, "hand")
    t.turn = 3
    mt = Match(t, raws)
    t.flip = lambda *_a, **_k: True
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 10 and "No Energy" in d.tags
    mt.unguard()
    t.turn = 4                                                  # their turn
    offs = {o["id"]: o.get("off") for o in mt.turn_options(1, False, False) if o["id"].startswith("energy:")}
    assert offs[f"energy:{f1.uid}:{d.uid}"] == "Big can't have Energy attached this turn (Crystal Beam)"
    assert offs[f"energy:{f1.uid}:{nxt.uid}"] is None
    mt.attach_energy(1)                                         # the computer: to the Bench
    assert not d.attached and nxt.attached
    mt.unguard()
    t.turn = 5
    assert "No Energy" not in d.tags and mt.no_attach(d) is None


def test_energy_removal_discards_an_energy_attached_to_the_opponents_pokemon():
    """ptcg#47: Energy Removal (base1-92) "Choose 1 Energy card attached to 1 of your opponent's Pokémon and discard it.",
    and its siblings: Energy Removal 2 and Crushing Hammer (heads only), Team Flare Grunt (the Active's), Enhanced Hammer."""
    removal = {**trainer("Energy Removal", "Item", "Choose 1 Energy card attached to 1 of your opponent's Pokémon and discard it."), "id": "base1-92"}
    for i, text in enumerate(("Flip a coin. If heads, choose 1 Energy card attached to 1 of your opponent's Pokémon and discard it.",
                              "Flip a coin. If heads, discard an Energy attached to 1 of your opponent’s Pokémon.",
                              "Discard an Energy attached to your opponent's Active Pokémon.",
                              "Discard a Special Energy attached to 1 of your opponent's Pokémon.")):
        assert trainers.plan(trainer(f"Removal {i}", "Item", text)), text
    t, mt = trainer_table([removal])
    card = next(x for x in t.zone(0, "hand") if x.card.id == "base1-92")
    assert not trainers.playable(mt, 0, card)            # nothing attached to theirs
    e = t.zone(1, "deck")[0]
    t.attach(e, t.zone(1, "active")[0])
    assert trainers.playable(mt, 0, card) and trainers.worth(mt, 0, card) > 0
    trainers.play(mt, 0, card)
    assert not t.zone(1, "active")[0].attached and e in t.zone(1, "discard")
    assert any(s["log"] == "A discards Fire Energy from Embling." for s in t.steps)


def test_pluspower_adds_10_to_this_turns_attack():
    """ptcg#49: PlusPower (base1-84 and BW's bw1-96): 10 more damage to the Defending (Active) Pokémon this turn only."""
    hitter = mon("Hitter", 100, attacks=[("Punch", ["Fire"], "30", None)])
    for i, text in enumerate(("Attach PlusPower to your Active Pokémon. At the end of your turn, discard PlusPower. If this Pokémon's attack does "
                              "damage to the Defending Pokémon (after applying Weakness and Resistance), the attack does 10 more damage to the "
                              "Defending Pokémon.",
                              "During this turn, your Pokémon’s attacks do 10 more damage to the Active Pokémon (before applying Weakness and Resistance).")):
        plus = {**trainer("PlusPower", "Item", text), "id": f"plus-{i}"}
        t, mt, a, d = table_with(hitter, mon("Big", 600), mine=[FIRE], deck=[plus])
        card = t.zone(0, "deck")[0]
        t.move(card, "hand")
        assert trainers.plan(plus), text
        trainers.play(mt, 0, card)
        mt.strike(0, mt.attacks(a)[0])
        assert d.marks == 40, text
        t.turn += 2
        d.marks = 0
        mt.strike(0, mt.attacks(a)[0])
        assert d.marks == 30                            # the next turn: gone


def test_damage_for_each_card_in_a_discard_pile():
    """United Wings (Dartrix sv06.5-004, ptcg#50) and its siblings (~110 attacks): Pokémon with an attack, a type, a kind,
    card names, the opponent's pile; a trait TCGdex doesn't hold stays unplayed."""
    wings = mon("Rowlet", attacks=[("United Wings", ["Colorless"], "20×", "This attack does 20 damage for each Pokémon in your discard pile "
                                    "that has the United Wings attack.")])
    other = mon("Pidgey", attacks=[("Gust", ["Colorless"], "10", None)])
    grass = energy("Grass")

    def hit(text, damage, mine=(), theirs=()):
        att = mon("Att", attacks=[("Go", ["Colorless"], damage, text)])
        t, mt, a, d = table_with(att, mon("Big", 500), deck=[*mine, *theirs])
        for x in t.zone(0, "deck")[:len(mine)]:
            t.move(x, "discard")
        for x in list(t.zone(0, "deck")):          # theirs: moved to the opponent's pile
            t.move(x, "discard")
            t.players[0]["discard"].remove(x)
            x.owner = 1
            t.players[1]["discard"].append(x)
        assert effect_played(mt.attacks(a)[0]), text
        mt.strike(0, mt.attacks(a)[0])
        return d.marks
    text = "This attack does 20 damage for each Pokémon in your discard pile that has the United Wings attack."
    assert hit(text, "20×", [wings, wings, other, grass]) == 40
    assert hit(text, "20×", [other]) == 0
    assert hit("This attack does 10 more damage for each Pokémon in your discard pile.", "10+", [wings, other, grass]) == 30
    assert hit("This attack does 30 damage for each {G} Pokémon in your discard pile.", "30×", [SPROUT, other]) == 30
    assert hit("This attack does 20 more damage for each Supporter card in your discard pile.", "20+", [RESEARCH, NEST]) == 40
    assert hit("This attack does 20 damage for each Basic {G} Energy card in your discard pile.", "20×", [grass, grass, FIRE]) == 40
    assert hit("This attack does 30 damage for each Rowlet in your discard pile.", "30×", [wings, other]) == 30
    assert hit("This attack does 10 more damage for each Rowlet and Pidgey in your discard pile.", "10+", [wings, other]) == 30
    assert hit("Does 10 damage plus 10 more damage for each Basic Pokémon and each Evolution card in your discard pile.", "10+",
               [wings, other]) == 30
    assert hit("This attack does 10 more damage for each type of basic Energy card in your discard pile.", "10+", [grass, grass, FIRE]) == 30
    assert hit("This attack does 20 damage for each Energy card in your opponent's discard pile.", "20×", [], [grass, FIRE]) == 40
    assert hit("This attack does 20 more damage for each Pokémon in your discard pile. You can't add more than 40 damage in this way.", "10+",
               [wings, other, wings]) == 50
    assert not effect_played({"effect": "This attack does 20 more damage for each Ancient card in your discard pile."})
    assert not effect_played({"effect": "This attack does 20 more damage for each Single Strike Pokémon in your discard pile."})


def test_power_shot_discards_from_the_hand_or_does_nothing():
    """Power Shot (Decidueye sv06.5-005, ptcg#51) and its siblings: the cost is paid from the hand (a person picks, the AI
    what it needs least); with too few, the attack does nothing; without "does nothing" it still hits."""
    from card_deck_tester.battle import Pending
    shot = mon("Decidueye", attacks=[("Power Shot", ["Grass"], "170", "Discard a Basic {G} Energy card from your hand. If you can't, "
                                      "this attack does nothing.")])
    grass = energy("Grass")

    def table(hand):
        t, mt, a, d = table_with(shot, mon("Big", 500), deck=hand)
        for x in list(t.zone(0, "deck")):
            t.move(x, "hand")
        return t, mt, a, d
    t, mt, a, d = table([grass, FIRE, grass])
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 170 and [mt.name(x) for x in t.zone(0, "discard")] == ["Grass Energy"]
    assert sorted(mt.name(x) for x in t.zone(0, "hand")) == ["Fire Energy", "Grass Energy"]
    t, mt, a, d = table([FIRE])
    assert mt.does_nothing(a, mt.attacks(a)[0]) == "A has no Basic {G} Energy card in hand to discard"
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 0 and len(t.zone(0, "hand")) == 1
    t, mt, a, d = table([grass, grass])
    t.humans, t.choices = {0}, []
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"] == "Choose a Basic {G} Energy card to discard for Power Shot"
    assert not any(o["id"] == "done" for o in t.pending["options"])      # a cost: no Take none
    slash = {"effect": "Discard 2 Basic {R} Energy cards from your hand. If you can't discard 2 cards in this way, this attack does nothing."}
    assert effect_played(slash)
    t, mt, a, d = table_with(mon("Att", attacks=[("Slash", ["Colorless"], "100", slash["effect"])]), mon("Big", 500), deck=[FIRE])
    t.move(t.zone(0, "deck")[0], "hand")
    assert mt.does_nothing(a, mt.attacks(a)[0]) == "A has only 1 Basic {R} Energy card in hand, not 2"
    hidden = mon("Unown", attacks=[("Hidden Power", ["Colorless"], "30", "Discard a card from your hand.")])
    t, mt, a, d = table_with(hidden, mon("Big", 500))
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 30                         # nothing to discard: it still hits
    assert not effect_played({"effect": "Discard a Team Plasma card from your hand."})
    cycle = mon("Att", attacks=[("Cycle Draw", ["Colorless"], "", "Discard a card from your hand. If you do, draw 3 cards.")])
    t, mt, a, d = table_with(cycle, mon("Big", 500), deck=[FIRE, grass, grass, grass, FIRE])
    t.move(t.zone(0, "deck")[0], "hand")
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert len(t.zone(0, "hand")) == 3 and len(t.zone(0, "discard")) == 1
    t, mt, a, d = table_with(cycle, mon("Big", 500), deck=[FIRE, grass])
    mt.strike(0, mt.attacks(a)[0])
    assert len(t.zone(0, "hand")) == 0           # nothing discarded: no draw
    for text in ("Discard a card from your hand. (If you can't discard a card from your hand, this attack does nothing.)",
                 "Discard a card from your hand. If you don't, this attack does nothing."):
        assert effect_played({"effect": text}), text
        t, mt, a, d = table_with(mon("Att", attacks=[("Go", ["Colorless"], "50", text)]), mon("Big", 500))
        assert mt.does_nothing(a, mt.attacks(a)[0]) == "A has no card in hand to discard"


def test_weaponized_swords_counts_the_cards_revealed_from_the_hand():
    """Weaponized Swords (Doublade me03-057, ptcg#55) and its siblings: 60 for each named card revealed (the AI shows all,
    a person picks), for each different type (Colorful Whip); the cards stay in the hand; a trait stays unplayed."""
    from card_deck_tester.battle import Pending
    text = ("Reveal any number of Honedge, Doublade, and Aegislash from your hand, and this attack does 60 damage for each card you "
            "revealed in this way.")
    blade = mon("Doublade", attacks=[("Weaponized Swords", ["Colorless"], "60×", text)])
    honedge, aegis, other = mon("Honedge"), mon("Aegislash"), mon("Pidgey")

    def table(hand, attacker=blade):
        t, mt, a, d = table_with(attacker, mon("Big", 500), deck=hand)
        for x in list(t.zone(0, "deck")):
            t.move(x, "hand")
        return t, mt, a, d
    t, mt, a, d = table([honedge, aegis, other, honedge])
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 180 and len(t.zone(0, "hand")) == 4
    t, mt, a, d = table([honedge, aegis])
    h = {mt.name(x): x for x in t.zone(0, "hand")}
    t.humans, t.choices = {0}, [f"take:{h['Honedge'].uid}", "done"]
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 60                          # a person showed one
    t, mt, a, d = table([honedge])
    t.humans, t.choices = {0}, []
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"] == "Choose the cards to reveal for Weaponized Swords"
    whip = mon("Att", attacks=[("Colorful Whip", ["Colorless"], "40×", "Reveal any number of Pokémon from your hand, and this attack does 40 "
                                "damage for each different type of Pokémon you revealed in this way.")])
    t, mt, a, d = table([SPROUT, mon("Embling"), mon("Ember2")], whip)
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 80                          # Grass and Fire
    assert not effect_played({"effect": "Reveal any number of Rapid Strike cards from your hand. This attack does 30 damage for each card "
                                        "you revealed in this way."})


def test_fury_cutter_does_more_by_how_many_coins_are_heads():
    """Fury Cutter (Bisharp sv03-149, ptcg#56) and its siblings: 3 coins, more damage for 1, 2 or all heads; the older
    'N damage plus N more' and plain 'N damage' wordings."""
    cutter = {"damage": "20+", "effect": "Flip 3 coins. If 1 of them is heads, this attack does 20 more damage. If 2 of them are heads, "
              "this attack does 60 more damage. If all of them are heads, this attack does 120 more damage."}
    assert effect_played(cutter)
    for coins, want in (([False] * 3, 20), ([True, False, False], 40), ([True, True, False], 80), ([True] * 3, 140)):
        it = iter(coins)
        assert attack_damage(cutter, 0, lambda: next(it)) == want, coins
    old = {"damage": "10+", "effect": "Flip 3 coins. If 1 of them is heads, this attack does 10 damage plus 10 more damage. If 2 of them "
           "are heads, this attack does 10 damage plus 20 more damage. If all of them are heads, this attack does 10 damage plus 60 more damage."}
    it = iter([True, True, False])
    assert effect_played(old) and attack_damage(old, 0, lambda: next(it)) == 30
    rattle = {"damage": "", "effect": "Flip 3 coins. If 1 of them is heads, this attack does 10 damage. If 2 of them are heads, this attack "
              "does 30 damage. If all of them are heads, this attack does 60 damage."}
    it = iter([True, True, True])
    assert effect_played(rattle) and attack_damage(rattle, 0, lambda: next(it)) == 60


CAPSULE = trainer("Ancient Booster Energy Capsule", "Tool", "The Ancient Pokémon this card is attached to gets +60 HP, "
                  "recovers from all Special Conditions, and can't be affected by any Special Conditions.")


def test_ancient_booster_energy_capsule_goes_only_on_an_ancient_pokemon_cures_it_and_keeps_conditions_off():
    """ptcg#74: Ancient Booster Energy Capsule (sv04-159) adds 60 HP; attaching it cures, and nothing sticks after."""
    moon = {**mon("Roaring Moon", 130, types=("Darkness",)), "id": "sv04-124"}         # printed Ancient
    t, mt, a, d = table_with(moon, mon("Big", 300), deck=[CAPSULE, mon("Plain")])
    cap, plain = t.zone(0, "deck")
    t.move(cap, "hand"); t.move(plain, "bench")
    t.humans = {0}
    opts = {o["id"]: o for o in mt.turn_options(0, False, False)}
    assert not opts[f"tool:{cap.uid}:{a.uid}"].get("off") and "report" not in opts[f"tool:{cap.uid}:{a.uid}"]
    assert opts[f"tool:{cap.uid}:{plain.uid}"]["off"] == "Only goes on an Ancient Pokémon"
    mt.inflict(a, ["Poisoned", "Confused"])
    mt.attach_tool(0, cap, a)
    assert mt.hp(a) == 190 and a.tags == []                               # +60 HP, and it recovers
    mt.inflict(a, ["Asleep"])
    assert a.tags == []


def test_a_special_condition_tool_keeps_them_off_only_the_pokemon_it_fits():
    """Sparkling Robe on any Pokémon, and Ancient Booster Energy Capsule on an Ancient one, take Special Conditions off
    when attached and keep an attack's off (its log says so, and the AI stops counting on it); the Capsule on a Pokémon
    that isn't Ancient does neither."""
    robe = trainer("Sparkling Robe", "Tool", "The Pokémon this card is attached to can't be affected by any Special Conditions. "
                   "(Remove any Special Conditions affecting that Pokémon.)")
    sting = mon("Spin", attacks=[("Sting", ["Colorless"], "10", "Your opponent's Active Pokémon is now Asleep.")])
    ancient = {**mon("Roaring Moon", 300), "id": "sv04-124"}
    cases = [(robe, mon("Big", 300), True), (CAPSULE, ancient, True), (CAPSULE, mon("Big", 300), False)]
    for tool, target, immune in cases:
        t, mt, a, d = table_with(target, sting, deck=[tool])
        x, = t.zone(0, "deck")
        t.move(x, "hand")
        mt.inflict(a, ["Poisoned"])
        worth_before = mt.attack_worth(d, a, mt.attacks(d)[0])
        mt.attach_tool(0, x, a)
        assert (a.tags == []) == immune, (tool["name"], target["name"])
        assert (mt.attack_worth(d, a, mt.attacks(d)[0]) < worth_before) == immune, (tool["name"], target["name"])
        mt.strike(1, mt.attacks(d)[0])
        assert ("Asleep" in a.tags) != immune, (tool["name"], target["name"])
        blocked = f"{target['name']} can't be affected by Special Conditions."
        assert (blocked in " ".join(logs(t))) == immune, (tool["name"], target["name"])


def test_an_hp_tool_adds_hp_only_to_the_pokemon_its_wording_names():
    """HP Tools that name Basic, a Stage, a type, an owner's or Future Pokémon add their HP to those only, and say what
    they need on the rest; one that names none (Hero's Cape) fits any and is played; a Pokémon holds one Tool."""
    from card_deck_tester_ptcg import trainers
    from card_deck_tester_ptcg.battle import battle_gaps
    leafy = mon("Leafy", 70, types=("Grass",))
    garchomp = mon("Cynthia's Garchomp", 150, "Stage1", "Cynthia's Gabite", types=("Fighting",))
    hands = {**mon("Iron Hands", 160, types=("Lightning",)), "id": "sv04-070"}         # printed Future
    cape = trainer("Hero's Cape", "Tool", "The Pokémon this card is attached to gets +100 HP.")
    charm = trainer("Bravery Charm", "Tool", "The Basic Pokémon this card is attached to gets +50 HP.")
    leaf = trainer("Leaf Cape", "Tool", "The {G} Pokémon this card is attached to gets +100 HP.")
    dumbbells = trainer("Bodybuilding Dumbbells", "Tool", "The Stage 1 Pokémon this card is attached to gets +40 HP.")
    weight = trainer("Cynthia's Power Weight", "Tool", "The Cynthia's Pokémon this card is attached to gets +70 HP.")
    future = trainer("Future Charm", "Tool", "The Future Pokémon this card is attached to gets +20 HP.")
    cases = [  # (Tool, Pokémon, HP it adds there, why it can't go there)
        (cape, garchomp, 100, None),
        (charm, leafy, 50, None), (charm, garchomp, 0, "Only goes on a Basic Pokémon"),
        (leaf, leafy, 100, None), (leaf, garchomp, 0, "Only goes on a Grass Pokémon"),
        (dumbbells, garchomp, 40, None), (dumbbells, leafy, 0, "Only goes on a Stage 1 Pokémon"),
        (weight, garchomp, 70, None), (weight, leafy, 0, "Only goes on a Cynthia's Pokémon"),
        (future, hands, 20, None), (future, leafy, 0, "Only goes on a Future Pokémon"),
    ]
    for tool, pokemon, hp, why_not in cases:
        t, mt, a, d = table_with(pokemon, mon("Big", 300), deck=[tool, tool])
        x, second = t.zone(0, "deck")
        assert trainers.tool_why_not(mt, x, a) == why_not, (tool["name"], pokemon["name"])
        t.attach(x, a)
        assert mt.hp(a) == pokemon["hp"] + hp, (tool["name"], pokemon["name"])
        assert trainers.tool_why_not(mt, second, a) == f"{pokemon['name']} already has a Tool"
    assert battle_gaps(cape) == []


def test_bravery_charm_adds_hp_only_while_the_pokemon_is_basic():
    """Bravery Charm (+50 HP to the Basic Pokémon it is attached to) stops counting once that Pokémon evolves."""
    charm = trainer("Bravery Charm", "Tool", "The Basic Pokémon this card is attached to gets +50 HP.")
    stage1 = mon("Bewear", 120, "Stage1", "Stufful")
    t, mt, a, d = table_with(mon("Stufful", 80), mon("Big", 300), mine=[charm], deck=[stage1])
    assert mt.hp(a) == 130
    evo, = t.zone(0, "deck")
    t.stack(evo, a)
    assert mt.name(evo) == "Bewear" and [mt.name(x) for x in evo.attached] == ["Bravery Charm"]
    assert mt.hp(evo) == 120                              # the Charm stays attached, adding nothing


def test_shred_ignores_damage_cuts_and_guards_on_the_defender_but_not_weakness():
    """Shred (Koraidon sv05-119, ptcg#57): 'isn't affected by any effects on your opponent's Active Pokémon'."""
    from card_deck_tester_ptcg.battle import battle_gaps
    shred = {"name": "Shred", "damage": 130, "effect": "This attack's damage isn't affected by any effects on your opponent's Active Pokémon."}
    old = {"name": "Old Shred", "damage": 60, "effect": "This attack’s damage isn’t affected by any effects on the Defending Pokémon."}
    plain = {"name": "Hit", "damage": 130}
    shell = with_ability({**mon("Shell", 300, types=("Grass",)), "weaknesses": [{"type": "Fire", "value": "×2"}]},
                         "This Pokémon takes 30 less damage from attacks (after applying Weakness and Resistance).")
    t, mt, a, d = table_with(mon("Kora", types=("Fire",)), shell)
    assert mt.adjusted(130, a, d, plain) == 230 and mt.adjusted(130, a, d, shred) == 260 and mt.adjusted(60, a, d, old) == 120
    d.state["guard"] = (t.turn, None, False)                 # "prevent all damage done to this Pokémon" this turn
    assert mt.adjusted(130, a, d, plain) == 0 and mt.adjusted(130, a, d, shred) == 260
    kora = {**mon("Koraidon"), "attacks": [shred]}
    assert not battle_gaps(kora)


def test_primordial_beatdown_counts_your_ancient_pokemon_in_play():
    """Primordial Beatdown (Koraidon sv05-119, ptcg#57): 30 for each of your Ancient Pokémon in play, the Active one too;
    Ancient is printed from Paradox Rift on (sv01's Great Tusk ex wasn't) and on the SV promos from 050."""
    beatdown = {"name": "Primordial Beatdown", "damage": "30×", "effect": "This attack does 30 damage for each of your Ancient Pokémon in play."}
    kora = {**mon("Koraidon"), "id": "sv05-119", "attacks": [beatdown]}
    tusk = {**mon("Great Tusk"), "id": "sv05-097"}
    old_tusk = {**mon("Great Tusk ex"), "id": "sv01-123"}
    promo_wake = {**mon("Walking Wake ex"), "id": "svp-066"}
    promo_before_traits = {**mon("Roaring Moon"), "id": "svp-049"}
    first_promo_with_traits = {**mon("Scream Tail"), "id": "svp-050"}
    t, mt, a, d = table_with(kora, mon("Big", 300), deck=[tusk, old_tusk, promo_wake, promo_before_traits, first_promo_with_traits])
    for x in list(t.zone(0, "deck")):
        t.move(x, "bench")
    assert effect_played(beatdown)
    assert mt.damage(a, d, beatdown, 0, lambda: False) == 120      # Koraidon, Great Tusk, Walking Wake ex and Scream Tail
    plus = {"damage": "10+", "effect": "Does 10 damage plus 10 more damage for each of your Pokémon in play."}
    assert effect_played(plus) and mt.damage(a, d, plus, 0, lambda: False) == 70


def test_in_play_counts_read_each_kind_and_side_the_same_way():
    """The other in-play counts (64 attacks): a name prefix, a Stage, a Basic trait, the opponent's side, a name in <em>."""
    rocket, stage2, maushold = mon("Team Rocket's Porygon"), mon("Blazer", stage="Stage2"), mon("Maushold")
    basic_future, future_stage1 = {**mon("Iron Hands"), "id": "sv04-070"}, {**mon("Iron Moth", stage="Stage1"), "id": "sv04-091"}
    t, mt, a, d = table_with(mon("Attacker"), mon("Big", 300), deck=[rocket, stage2, maushold, basic_future, future_stage1])
    for x in list(t.zone(0, "deck")):
        t.move(x, "bench")
    for kind, damage in (("Team Rocket's Pokémon", 20), ("Stage 2 Pokémon", 20), ("Basic Future Pokémon", 20),
                         ("Future Pokémon", 40), ("opponent's Pokémon", 20),    # their side: Big alone
                         ("<em>Maushold</em>", 20)):
        atk = {"damage": "20×", "effect": f"This attack does 20 damage for each of your {kind} in play."}
        assert effect_played(atk) and mt.damage(a, d, atk, 0, lambda: False) == damage, kind


def test_in_play_counts_of_traits_tcgdex_lacks_are_not_played():
    for kinds in ("Ultra Beasts", "Pokémon-GX and Pokémon-EX", "Rapid Strike Pokémon"):
        assert not effect_played({"effect": f"This attack does 20 damage for each of your {kinds} in play."}), kinds


def test_roar_has_the_opponent_switch_their_active_pokemon_after_the_damage():
    """Roar (Growlithe me06-018, ptcg#58) and its siblings: the opponent picks their new Active Pokémon (you, when it's you);
    "You may have your opponent switch" lets a person attacking say no (the AI always switches)."""
    from card_deck_tester.battle import Pending
    roar = ("Switch out your opponent's Active Pokémon to the Bench. <em>(Your opponent chooses the new Active Pokémon.)</em>")
    t, mt, a, d, s1, s2 = snipe_table(roar)
    assert effect_played({"effect": roar})
    mt.strike(0, {**mt.attacks(a)[0], "damage": "30"})
    assert d.zone == "bench" and d.marks == 30 and t.zone(1, "active")[0] in (s1, s2)
    t, mt, a, d, s1, s2 = snipe_table("Your opponent switches the Defending Pokémon with 1 of his or her Benched Pokémon.")
    t.humans, t.choices = {1}, []
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"] == "Choose your new Active Pokémon"
    may = "You may have your opponent switch their Active Pokémon with 1 of their Benched Pokémon."
    for humans, choices, zone in (({0}, ["skip"], "active"), ({0}, ["switch"], "bench"), (set(), [], "bench")):     # the AI: always
        t, mt, a, d, s1, s2 = snipe_table(may)
        t.humans, t.choices = humans, choices
        mt.strike(0, mt.attacks(a)[0])
        assert d.zone == zone, (humans, choices)


JET = {"id": "Jet Energy", "name": "Jet Energy", "category": "Energy", "energyType": "Special",
       "effect": "As long as this card is attached to a Pokémon, it provides {C} Energy."}


def their_energy_table(text, theirs):
    """Heatmor (Fire Energy attached, Fire-cost Destructive Flame `text`) against Big (300 HP, Water-cost Slam) with the
    Energy in `theirs` attached."""
    heat = mon("Heatmor", attacks=[("Destructive Flame", ["Fire"], "30", text)])
    big = {**mon("Big", 300), "attacks": [{"name": "Slam", "cost": ["Water"], "damage": "50"}]}
    raws = {r["id"]: r for r in (heat, big, FIRE, *theirs)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(heat), card(FIRE)], [card(big), *map(card, theirs)]], ["A", "B"], 1)
    a, e = t.zone(0, "deck")
    d, *es = t.zone(1, "deck")
    t.move(a, "active"); t.attach(e, a); t.move(d, "active")
    for x in es:
        t.attach(x, d)
    t.turn = 3
    return t, Match(t, raws), a, d


def test_destructive_flame_discards_an_energy_from_the_defending_pokemon():
    """Destructive Flame (Heatmor me06-024, ptcg#59): on heads, an Energy off the opponent's Active, the attacker's pick (the
    AI takes the one that pays their attacks); "a Special Energy" only takes Special ones, "a random" any."""
    from card_deck_tester.battle import Pending
    flame = "Flip a coin. If heads, discard an Energy from your opponent's Active Pokémon."
    special = "Discard a Special Energy from your opponent's Active Pokémon."
    for text, theirs, heads, left in (
            (flame, [energy("Water"), energy("Grass")], True, ["Grass Energy"]),     # Water pays their Slam
            (flame, [energy("Water"), energy("Grass")], False, ["Grass Energy", "Water Energy"]),     # tails: nothing
            (special, [energy("Water")], True, ["Water Energy"]),                     # a basic Energy: not Special
            (special, [energy("Water"), JET], True, ["Water Energy"]),
            ("Discard a random Energy from your opponent's Active Pokémon.", [energy("Water")] * 2, True, ["Water Energy"])):
        t, mt, a, d = their_energy_table(text, theirs)
        assert effect_played(mt.attacks(a)[0])
        t.flip = lambda *_a, heads=heads, **_k: heads
        mt.effects(a, d, mt.attacks(a)[0])
        assert sorted(mt.name(x) for x in d.attached) == left and [mt.name(x) for x in a.attached] == ["Fire Energy"], (text, heads)
    t, mt, a, d = their_energy_table(flame, [energy("Water"), energy("Grass")])
    t.humans, t.choices, t.flip = {0}, [], lambda *_a, **_k: True
    with pytest.raises(Pending):
        mt.effects(a, d, mt.attacks(a)[0])
    assert t.pending["prompt"] == "Choose an Energy to discard from Big"


def hand_discard_table(text, mine, theirs):
    """Sneasel (attack `text`) with `mine` cards in hand against Big with `theirs` in hand and a Benched Sprig."""
    att = mon("Sneasel", attacks=[("Hacking", ["Colorless"], "", text)])
    big = mon("Big", 300)
    raws = {r["id"]: r for r in (att, FIRE, big, SPROUT)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(att)] + [card(FIRE)] * mine, [card(big), card(SPROUT)] + [card(FIRE)] * theirs], ["A", "B"], 1)
    a, *hand = t.zone(0, "deck")
    d, s1, *their_hand = t.zone(1, "deck")
    t.move(a, "active"); t.move(d, "active"); t.move(s1, "bench")
    for x in hand + their_hand:
        t.move(x, "hand")
    t.turn = 3
    return t, Match(t, raws), a, d


def test_hacking_has_the_opponent_discard_only_once_you_did():
    """Hacking (Team Rocket's Porygon sv10-153, ptcg#60): you discard a card, then the opponent discards one of their pick
    (the AI the one it needs least); with no card in your hand, they keep theirs."""
    from card_deck_tester.battle import Pending
    hacking = "Discard a card from your hand. If you do, your opponent discards a card from their hand."
    for mine, theirs_left in ((1, 1),          # you paid: they discard 1 of their 2
                              (0, 2)):         # nothing to pay with: they keep both
        t, mt, a, d = hand_discard_table(hacking, mine, 2)
        assert effect_played(mt.attacks(a)[0])
        mt.strike(0, mt.attacks(a)[0])
        assert (len(t.zone(0, "hand")), len(t.zone(1, "hand"))) == (0, theirs_left), mine
    t, mt, a, d = hand_discard_table("Your opponent discards 2 cards from their hand.", 0, 3)
    t.humans, t.choices = {1}, []
    with pytest.raises(Pending):
        mt.strike(0, mt.attacks(a)[0])
    assert t.pending["prompt"].startswith("Choose 2 cards to discard from your hand")


def test_energizing_present_takes_an_energy_from_the_top_six_and_puts_the_rest_on_the_bottom():
    """Energizing Present (Delibird me06-079, ptcg#61): Active only; the top 6 cards' Energy into the hand, the other 5 shuffled
    onto the bottom; Great Ball's 'You may reveal a Pokémon ... Shuffle the other cards back into your deck' reads the same way."""
    ep = ab_mon("Delibird", "Energizing Present", "Once during your turn, if this Pokémon is in the Active Spot, you may use this Ability. "
                "Look at the top 6 cards of your deck, reveal an Energy card you find there, and put it into your hand. Shuffle the other "
                "cards and put them on the bottom of your deck.")
    fillers = [mon(f"F{i}") for i in range(1, 8)]
    t, mt, a, d = table_with(ep, mon("Big", 300), deck=[fillers[0], energy("Water"), *fillers[1:]])
    assert "off" not in ab_opt(mt, a)
    trainers.use_ability(mt, 0, a, 0)
    assert [mt.name(x) for x in t.zone(0, "hand")] == ["Water Energy"]
    deck = [mt.name(x) for x in t.zone(0, "deck")]
    assert deck[:2] == ["F6", "F7"] and sorted(deck[2:]) == ["F1", "F2", "F3", "F4", "F5"]
    great_ball = trainer("Great Ball W", "Item", "Look at the top 7 cards of your deck. You may reveal a Pokémon you find there and put it into "
                         "your hand. Shuffle the other cards back into your deck.")
    drayton = trainer("Drayton W", "Supporter", "Look at the top 8 cards of your deck. You may reveal a Pokémon and a Trainer card you find "
                      "there and put them into your hand. Shuffle the other cards back into your deck.")
    assert trainers.plan(great_ball) and not trainers.plan(drayton)


def test_buddy_boost_attaches_one_of_each_type_to_electivire_and_magmortar():
    """Buddy Boost (Magmortar me06-021, ptcg#62): a Basic Fire, a Basic Lightning or 1 of each from the hand, onto Electivire and
    Magmortar only (in any way you like); Clairvoyant Sense's 'to 1 of your Benched Pokémon' reads the same way."""
    from card_deck_tester.battle import Pending
    bb = ab_mon("Magmortar", "Buddy Boost", "Once during your turn, you may use this Ability. Attach a Basic Fire Energy card, a Basic "
                "Lightning Energy card, or 1 of each from your hand to your Electivire and Magmortar in any way you like.")
    elec = {**mon("Electivire", types=("Lightning",)), "attacks": [{"name": "Zap", "cost": ["Lightning", "Lightning"], "damage": "90"}]}
    other = mon("Other")
    t, mt, a, d = table_with(bb, mon("Big", 300), deck=[elec, other, FIRE, energy("Lightning"), energy("Fire")])
    for x in list(t.zone(0, "deck")):
        t.move(x, "bench" if mt.is_pokemon(x) else "hand")
    assert "off" not in ab_opt(mt, a)
    trainers.use_ability(mt, 0, a, 0)
    on = {mt.name(x): sorted(mt.name(e) for e in x.attached) for x in t.zone(0, "active") + t.zone(0, "bench")}
    assert sorted(e for es in on.values() for e in es) == ["Fire Energy", "Lightning Energy"] and on["Other"] == []
    assert [mt.name(x) for x in t.zone(0, "hand")] == ["Fire Energy"]                  # 1 of each at most
    t, mt, a, d = table_with(bb, mon("Big", 300), deck=[elec, FIRE])
    for x in list(t.zone(0, "deck")):
        t.move(x, "bench" if mt.is_pokemon(x) else "hand")
    t.humans, t.choices = {0}, [f"take:{t.zone(0, 'hand')[0].uid}"]
    with pytest.raises(Pending):
        trainers.use_ability(mt, 0, a, 0)
    assert t.pending["prompt"] == "Choose the Pokémon to attach Fire Energy to"
    sense = trainer("Sense W", "Item", "Attach a Basic {P} Energy card from your hand to 1 of your Benched Pokémon.")
    therapy = trainer("Therapy W", "Item", "Attach a Therapeutic Energy card from your hand to 1 of your Pokémon.")
    assert trainers.plan(sense) and not trainers.plan(therapy)


def test_look_for_takes_as_many_as_its_wording_and_shuffles_the_rest_back():
    """Great Ball, Pokégear 3.0 and the other LOOK_FOR wordings: "a" takes 1, "up to 2" 2, "any number of" all found; "Shuffle
    the other cards back into your deck" puts them back in the deck."""
    for word, took in (("a", 1), ("up to 2", 2), ("any number of", 3)):
        ball = trainer(f"Ball {word}", "Item", f"Look at the top 6 cards of your deck. You may reveal {word} Pokémon you find there "
                       "and put them into your hand. Shuffle the other cards back into your deck.")
        t, mt = trainer_table([ball, EMBER, EMBER, EMBER], deck=3)
        for x in [x for x in t.zone(0, "hand") if mt.name(x) == "Embling"]:
            t.move(x, "deck")
        assert trainers.plan(ball), word
        trainers.play(mt, 0, t.zone(0, "hand")[0])
        assert [mt.name(x) for x in t.zone(0, "hand")] == ["Embling"] * took, word
        assert sorted(mt.name(x) for x in t.zone(0, "deck")) == ["Embling"] * (3 - took) + ["Fire Energy"] * 3, word


def test_clairvoyant_sense_attaches_only_to_a_benched_pokemon():
    """Clairvoyant Sense's "to 1 of your Benched Pokémon": the Active Pokémon is no target."""
    sense = trainer("Sense Bench W", "Item", "Attach a Basic {P} Energy card from your hand to 1 of your Benched Pokémon.")
    t, mt = trainer_table([sense, energy("Psychic"), EMBER])
    benched = next(x for x in t.zone(0, "hand") if mt.name(x) == "Embling")
    t.move(benched, "bench")
    trainers.play(mt, 0, t.zone(0, "hand")[0])
    assert [mt.name(e) for e in benched.attached] == ["Psychic Energy"] and not t.zone(0, "active")[0].attached


def test_basic_owner_kind_takes_only_that_owners_basics_and_owner_kind_takes_every_stage():
    """"Basic Lillie's Pokémon" means Lillie's Basic Pokémon, not Pokémon whose name starts "Basic Lillie's"; "Lillie's
    Pokémon" takes every stage of Lillie's Pokémon and no one else's."""
    t, mt, a, d = table_with(mon("Lillie's Clefairy"), mon("Big", 300), deck=[mon("Lillie's Clefable", 90, "Stage1", "Lillie's Clefairy")])
    clefable, = t.zone(0, "deck")
    basic_lillies, lillies = trainers.kind_test(mt, "Basic Lillie's Pokémon"), trainers.kind_test(mt, "Lillie's Pokémon")
    assert basic_lillies(a) and not basic_lillies(clefable) and not basic_lillies(d)
    assert lillies(a) and lillies(clefable) and not lillies(d)


def test_buddy_boost_puts_each_energy_where_it_pays_an_attack():
    """Buddy Boost's AI: the Fire onto Magmortar (Fire attack), the Lightning onto Electivire (Lightning attack)."""
    bb = {**ab_mon("Magmortar", "Buddy Boost", "Once during your turn, you may use this Ability. Attach a Basic Fire Energy card, a Basic "
                   "Lightning Energy card, or 1 of each from your hand to your Electivire and Magmortar in any way you like."),
          "attacks": [{"name": "Heat Crash", "cost": ["Fire", "Fire"], "damage": "120"}]}
    elec = {**mon("Electivire", types=("Lightning",)), "attacks": [{"name": "Zap", "cost": ["Lightning", "Lightning"], "damage": "90"}]}
    t, mt, a, d = table_with(bb, mon("Big", 300), deck=[elec, energy("Lightning"), FIRE])
    for x in list(t.zone(0, "deck")):
        t.move(x, "bench" if mt.is_pokemon(x) else "hand")
    trainers.use_ability(mt, 0, a, 0)
    on = {mt.name(x): [mt.name(e) for e in x.attached] for x in t.zone(0, "active") + t.zone(0, "bench")}
    assert on == {"Magmortar": ["Fire Energy"], "Electivire": ["Lightning Energy"]}


def test_ai_attaches_an_energy_to_the_pokemon_whose_colorless_cost_it_pays():
    """A Lightning Energy pays a Colorless cost but not a Fire one, so the AI puts it on the Colorless attacker."""
    fire_cost = mon("Magmar", attacks=[("Flare", ["Fire", "Fire"], "60", None)])
    colorless_cost = mon("Snorlax", types=("Colorless",), attacks=[("Body Slam", ["Colorless", "Colorless"], "60", None)])
    t, mt, a, d = table_with(fire_cost, mon("Big", 300), deck=[colorless_cost, energy("Lightning")])
    snorlax, lightning = t.zone(0, "deck")
    t.move(snorlax, "bench")
    assert trainers.attach_target(mt, 0, lightning, [a, snorlax], "Choose") is snorlax


def evolved_face_off(evolved, under, defender):
    """A table with `evolved` Active, evolved this turn from `under` (one Energy on it), against `defender`."""
    raws = {r["id"]: r for r in (evolved, under, defender, COLORLESS)}
    card = lambda r: Card(r["id"], r["name"], "pokemon")
    t = Table(ZONES, [[card(under), card(evolved), card(COLORLESS)], [card(defender)]], ["A", "B"], 1)
    basic, a, e = t.zone(0, "deck")
    [d] = t.zone(1, "deck")
    t.move(basic, "active"); t.attach(e, basic); t.move(d, "active")
    t.turn = 3
    t.stack(a, basic)
    a.state["in"] = t.turn
    return t, Match(t, raws), a, d


def damage(mt, a, d):
    """What `a`'s first attack does to `d` before Weakness and Resistance."""
    return mt.damage(a, d, mt.attacks(a)[0], len(mt.energies(a)), lambda: False)


def test_raid_does_more_damage_only_in_the_turn_it_evolved_from_the_named_pokemon():
    """ptcg#75: Raid (Kilowattrel me06-041)."""
    wattrel = mon("Wattrel", 60)
    raid = "If this Pokémon evolved from Wattrel during this turn, this attack does 90 more damage."
    for text, expected in ((raid, 120),
                           (raid.replace("Wattrel", "Shinx"), 30)):   # evolved, but not from the Pokémon it names
        t, mt, a, d = evolved_face_off(mon("Kilowattrel", 110, "Stage1", "Wattrel", [("Raid", ["Colorless"], "30", text)]),
                                       wattrel, mon("Big", 300))
        assert effect_played(mt.attacks(a)[0]) and damage(mt, a, d) == expected, text
    kilowattrel = mon("Kilowattrel", 110, "Stage1", "Wattrel", [("Raid", ["Colorless"], "30", raid)])
    t, mt, a, d = evolved_face_off(kilowattrel, wattrel, mon("Big", 300))
    mt.strike(0, mt.attacks(a)[0])
    assert d.marks == 120
    t.turn += 2                                          # its next turn: no longer evolved this turn
    assert damage(mt, a, d) == 30


def test_beginning_bolt_does_more_damage_only_when_it_evolved_this_turn():
    """ptcg#75: "If this Pokémon evolved during this turn, this attack does 80 more damage." (Beginning Bolt, Jolteon)."""
    bolt = [("Beginning Bolt", ["Colorless"], "20", "If this Pokémon evolved during this turn, this attack does 80 more damage.")]
    t, mt, a, d = evolved_face_off(mon("Jolteon", 110, "Stage1", "Eevee", bolt), mon("Eevee", 60), mon("Big", 300))
    assert damage(mt, a, d) == 100
    t, mt, a, d = face_off(mon("Jolteon", 110, attacks=bolt), mon("Big", 300))
    a.state["in"] = t.turn                               # put down this turn, not evolved
    assert damage(mt, a, d) == 20


def test_sudden_grip_paralyzes_only_in_the_turn_it_evolved_from_shellder():
    """ptcg#75: Sudden Grip (Cloyster xy9-24), and the older "If Pikachu evolved from Pichu ..." (Numb, Pikachu pop9-15)."""
    grip = "If this Pokémon evolved from Shellder during this turn, your opponent's Active Pokémon is now Paralyzed."
    cloyster = mon("Cloyster", 120, "Stage1", "Shellder", [("Sudden Grip", ["Colorless"], "30", grip)])
    t, mt, a, d = evolved_face_off(cloyster, mon("Shellder", 60), mon("Big", 300))
    assert effect_played(mt.attacks(a)[0])
    worth_evolved = mt.attack_worth(a, d, mt.attacks(a)[0])
    t.turn += 2                                          # its next turn: no longer evolved this turn
    assert mt.attack_worth(a, d, mt.attacks(a)[0]) < worth_evolved
    mt.strike(0, mt.attacks(a)[0])
    assert mt.stuck(d) is None and d.marks == 30

    t, mt, a, d = evolved_face_off(cloyster, mon("Shellder", 60), mon("Big", 300))
    mt.strike(0, mt.attacks(a)[0])
    assert mt.stuck(d) == "Paralyzed"
    t, mt, a, d = evolved_face_off(cloyster, mon("Shelgon", 60), mon("Big", 300))
    mt.strike(0, mt.attacks(a)[0])
    assert mt.stuck(d) is None                           # evolved, but not from the Pokémon it names

    numb = "If Pikachu evolved from Pichu during this turn, the Defending Pokémon is now Paralyzed."
    pikachu = mon("Pikachu", 60, "Stage1", "Pichu", [("Numb", ["Colorless"], "10", numb)])
    t, mt, a, d = evolved_face_off(pikachu, mon("Pichu", 30), mon("Big", 300))
    assert effect_played(mt.attacks(a)[0])
    mt.strike(0, mt.attacks(a)[0])
    assert mt.stuck(d) == "Paralyzed"


def test_overspin_does_nothing_only_in_the_turn_it_evolved():
    """ptcg#75: "If this Pokémon evolved during this turn, this attack does nothing." (Overspin, Donphan)."""
    overspin = [("Overspin", ["Colorless"], "120", "If this Pokémon evolved during this turn, this attack does nothing.")]
    t, mt, a, d = evolved_face_off(mon("Donphan", 140, "Stage1", "Phanpy", overspin), mon("Phanpy", 70), mon("Big", 300))
    assert effect_played(mt.attacks(a)[0]) and mt.does_nothing(a, mt.attacks(a)[0]) == "it evolved this turn"
    t.turn += 2                                          # its next turn: no longer evolved this turn
    assert mt.does_nothing(a, mt.attacks(a)[0]) is None and mt.ready_damage(a) == 120
    t, mt, a, d = face_off(mon("Donphan", 140, attacks=overspin), mon("Big", 300))
    a.state["in"] = t.turn                               # put down this turn, not evolved
    assert mt.does_nothing(a, mt.attacks(a)[0]) is None


FEZANDIPITI = {**mon("Fezandipiti ex", 210, types=("Darkness",)), "id": "t-fez", "abilities": [{"type": "Ability", "name": "Flip the Script",
               "effect": "Once during your turn, if any of your Pokémon were Knocked Out during your opponent's last turn, you may draw "
                         "3 cards. You can't use more than 1 Flip the Script Ability each turn."}]}


def test_flip_the_script_draws_3_in_the_turn_after_a_knock_out_once_for_all_of_them():
    """ptcg#76: Flip the Script (Fezandipiti ex sv06.5-038): only in the turn after one of your Pokémon was Knocked Out,
    and one Flip the Script a turn however many Fezandipiti ex are in play."""
    t, mt, a, d = table_with(FEZANDIPITI, mon("Big", 300), deck=[FEZANDIPITI, EMBER] + [EMBER] * 8)
    second, victim = t.zone(0, "deck")[:2]
    t.move(second, "bench"); t.move(victim, "bench")
    t.humans = {0}
    off = lambda x: next(o for o in mt.turn_options(0, False, False) if o["id"] == f"ability:{x.uid}:0").get("off")
    assert off(a) == "Only in the turn after one of your Pokémon was Knocked Out"
    t.turn = 2                                   # the opponent's turn: a Benched Pokémon of A's is Knocked Out
    mt.knock_out(1, victim)
    t.turn = 3
    assert off(a) is None
    trainers.use_ability(mt, 0, a, 0)
    assert len(t.zone(0, "hand")) == 3
    assert off(second) == "You already used Flip the Script this turn"
    mt.use_abilities(0)                          # nor does the AI use the second one
    assert len(t.zone(0, "hand")) == 3
    t.turn = 5
    assert off(a) == "Only in the turn after one of your Pokémon was Knocked Out"
