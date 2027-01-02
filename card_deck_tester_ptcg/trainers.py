"""Trainer cards in test battles. A Trainer's text is read as a run of known pieces (EFFECTS: draw, search,
switch, ...); a card is played only when pieces cover all of its text, so nothing is half played. Each piece
can say what it's worth now (None: it can't be played) and do itself; a card is worth the sum of its pieces.

Pokémon Tools (TOOLS) stay attached and change HP, damage or Special Conditions; the Match asks `tool_why_not` where one
may go, then `tool_hp`, `tool_immune` and `tool_damage`.
Stadiums (STADIUMS) stay in play for both players; the Match offers what one lets a player do as a move of its own.
Not played yet: Trainers whose text has a piece not listed here."""

import re

from .rules import SYMBOL_TYPE, TYPE_SYMBOL, energy_provides, has_paradox_trait, is_basic_energy

SYMBOLS = "".join(TYPE_SYMBOL.values())


# --- Choosing cards --------------------------------------------------------------------

def need(mt, p, x):
    """How much player `p` wants card `x` now (for searching, drawing to hand, or keeping it over discarding)."""
    t, raw = mt.t, mt.raw(x)
    in_play = t.zone(p, "active") + t.zone(p, "bench")
    names = {mt.name(pk) for pk in in_play}
    if mt.is_pokemon(x):
        if raw.get("evolveFrom") in names:
            return 6
        if mt.is_basic(x):
            return 4 if len(t.zone(p, "bench")) < 5 else 1
        return 3 if raw.get("evolveFrom") in {mt.name(h) for h in t.zone(p, "hand")} else 1
    if raw.get("category") == "Energy":
        provides = energy_provides(raw)
        helps = any(mt.best_attack_need(pk, [provides])[0] < mt.best_attack_need(pk)[0] for pk in in_play)
        return 5 if helps else 2
    if raw.get("trainerType") in ("Supporter", "Item"):
        return 3 if plan(raw) else 0
    return 1


def pick(mt, p, cards, n):
    return sorted(cards, key=lambda x: -need(mt, p, x))[:n]


def none_found(kind):
    """'Supporter card' -> ('Supporter', 'a Supporter'): how a search that found nothing names what it looked for."""
    kind = re.sub(r"\s*\bcards?$", "", kind).strip()
    return kind, f"{'an' if kind[:1] in 'AEIOU' else 'a'} {kind}"


def choose_cards(mt, p, cards, n, prompt, ai=None, among=None, kind=None, exact=False, place="your deck"):
    """Up to `n` of `cards` for `p` to take: a person picks them one at a time from pictures of them (one per card,
    not per copy or printing), Done stopping early; the AI takes `ai` (default: `pick`). A search that finds nothing
    (`cards` empty, `among` the cards it looked through, `kind` what it looked for, e.g. 'Supporter card') still
    shows a person those cards, none of them one to take, and an OK: they learn it as they make the move. `exact`: all
    `n` must be taken (a cost), so there's no Done. `place`: where a search that found nothing looked."""
    t = mt.t
    if p not in t.humans:
        return pick(mt, p, cards, n) if ai is None else ai
    if not cards and among is not None and kind and n:
        name, one = none_found(kind)
        firsts = {}
        for x in among:
            firsts.setdefault(mt.name(x), x)
        opts = [{"id": f"take:{x.uid}", "label": mt.name(x), "uids": [x.uid], "pick": True, "off": f"Not {one}"}
                for x in firsts.values()]
        t.choose(p, f"No {name} in {place}", opts + [{"id": "done", "label": "OK", "uids": []}])
        return []
    got, left = [], list(cards)
    while left and len(got) < n:
        firsts = {}
        for x in left:
            firsts.setdefault(mt.name(x), x)
        k = f" ({len(got) + 1} of {'' if exact else 'up to '}{n})" if n > 1 else ""
        opts = [{"id": f"take:{x.uid}", "label": mt.name(x), "uids": [x.uid], "pick": True} for x in firsts.values()]
        c = t.choose(p, f"{prompt}{k}", opts + ([] if exact else [{"id": "done", "label": "Done" if got else "Take none", "uids": []}]))
        if c == "done":
            break
        x = t.pieces[int(c.split(":")[1])]
        got.append(x)
        left.remove(x)
    return got


def count(word):
    return 1 if word in ("a", "an", "another") else int(word)


RULE_BOX = re.compile(r"(?:\bex|[ -](?:EX|GX|V|VMAX|VSTAR|V-UNION)|\bPrism Star|◇)$")
REMINDER = re.compile(r"\s*\(Pokémon ex, [^)]*have Rule Boxes\.\)")

def kind_test(mt, kind):
    """A test for the cards a search names, e.g. 'Basic Energy cards', 'Evolution Pokémon'. None if not understood."""
    kind = re.sub(r"\bcards?$", "", kind).strip()
    if m := re.fullmatch(r"(.+?) that doesn't have a Rule Box", kind):        # Artazon: not ex, V, GX, ...
        base = kind_test(mt, m.group(1))
        return base and (lambda x: base(x) and not RULE_BOX.search(mt.name(x)))
    if " or " in kind:                                    # "Basic Lightning Pokémon or Basic Dragon Pokémon"
        tests = [kind_test(mt, k) for k in kind.split(" or ")]
        return None if None in tests else (lambda x: any(f(x) for f in tests))
    if m := re.fullmatch(rf"Evolution (?:\{{([{SYMBOLS}])\}}|({'|'.join(TYPE_SYMBOL)})) Pokémon", kind):   # Turffield Stadium
        sym = m.group(1) or TYPE_SYMBOL[m.group(2)]
        return lambda x: mt.is_pokemon(x) and not mt.is_basic(x) and sym in {TYPE_SYMBOL.get(y) for y in mt.raw(x).get("types") or []}
    if kind == "":                                        # "up to 2 cards": any
        return lambda x: True
    if kind == "Pokémon":
        return mt.is_pokemon
    if m := re.fullmatch(r"Pokémon with a Retreat Cost of exactly (\d+)", kind):
        return lambda x: mt.is_pokemon(x) and int(mt.raw(x).get("retreat") or 0) == int(m[1])
    if kind == "Shedinja":
        return lambda x: mt.is_pokemon(x) and mt.name(x) == kind
    if kind == "Evolution Pokémon":
        return lambda x: mt.is_pokemon(x) and not mt.is_basic(x)
    if kind == "Basic Pokémon":
        return mt.is_basic
    if m := re.fullmatch(r"(?:(Basic) )?(Ancient|Future) Pokémon", kind):     # Primordial Beatdown, Professor Sada's Vitality
        return lambda x: (mt.is_basic(x) if m.group(1) else mt.is_pokemon(x)) and has_paradox_trait(mt.raw(x), m.group(2))
    if m := re.fullmatch(r"Stage ([12]) Pokémon", kind):
        return lambda x: mt.is_pokemon(x) and mt.raw(x).get("stage") == f"Stage{m.group(1)}"
    if m := re.fullmatch(r"Basic (.+'s) Pokémon", kind):
        return lambda x: mt.is_basic(x) and mt.name(x).startswith(m.group(1) + " ")
    # After "Basic X's Pokémon": this pattern also matches "Basic Lillie's Pokémon" and would read "Basic Lillie's" as the owner
    if m := re.fullmatch(r"([A-Z][\w.]*(?: [A-Z][\w.]*)*'s) Pokémon", kind):    # "Team Rocket's Pokémon" (Rocket Rush)
        return lambda x: mt.is_pokemon(x) and mt.name(x).startswith(m.group(1) + " ")
    if kind == "Basic Energy":
        return lambda x: is_basic_energy(mt.raw(x))
    if m := re.fullmatch(rf"Basic \{{([{SYMBOLS}])\}} Energy", kind):
        return lambda x: is_basic_energy(mt.raw(x)) and m.group(1) in energy_provides(mt.raw(x))
    if m := re.fullmatch(r'Supporter(?: card)? that has "(.+)" in its name', kind):
        return lambda x: mt.raw(x).get("trainerType") == "Supporter" and m.group(1) in mt.name(x)
    if kind in ("Supporter", "Item", "Stadium", "Pokémon Tool"):
        return lambda x: mt.raw(x).get("trainerType") == kind.removeprefix("Pokémon ")
    if kind == "Trainer":
        return lambda x: mt.raw(x).get("category") == "Trainer"
    if kind == "Energy":
        return lambda x: mt.raw(x).get("category") == "Energy"
    # a type: "{R} Pokémon", "Fire Pokémon", "Water Energy" / "basic {W} Energy" (basic Energy of that type)
    if m := re.fullmatch(rf"(?:([Bb]asic) )?(?:\{{([{SYMBOLS}])\}}|({'|'.join(TYPE_SYMBOL)})) (Pokémon|Energy)", kind):
        sym = m.group(2) or TYPE_SYMBOL[m.group(3)]
        if m.group(4) == "Pokémon":
            return lambda x: ((mt.is_basic(x) if m.group(1) else mt.is_pokemon(x))
                              and sym in {TYPE_SYMBOL.get(y) for y in mt.raw(x).get("types") or []})
        return lambda x: is_basic_energy(mt.raw(x)) and sym in energy_provides(mt.raw(x))
    if kind == "basic Energy":
        return lambda x: is_basic_energy(mt.raw(x))
    return None


# --- Pieces: each is (pattern, worth(mt, p, m, card) -> float or None, do(mt, p, m, card)) ----------------

def draw_worth(mt, p, n, hand_after):
    if len(mt.t.zone(p, "deck")) <= n + 2:
        return None if len(mt.t.zone(p, "deck")) < n else 0.1   # don't deck out
    return max(0.0, n - 0.6 * hand_after)


def less(v, cost):
    """`v` minus `cost`, keeping None (can't be played)."""
    return None if v is None else v - cost


def hand_left(mt, p, card, cost=0):
    return len(mt.t.zone(p, "hand")) - 1 - cost


def draw(mt, p, n):
    t = mt.t
    with t.step(f"{t.names[p]} draws {mt.plural(min(n, len(t.zone(p, 'deck'))), 'card')}.", p):
        t.draw(p, n)


def do_draw(mt, p, m, card):
    draw(mt, p, num(m.group(1)))


def do_more(mt, p, m, card):
    if len(mt.t.zone(1 - p, "prizes")) <= int(m.group(1)):
        draw(mt, p, int(m.group(2)))


def do_discard_hand_draw(mt, p, m, card):
    t = mt.t
    rest = [x for x in t.zone(p, "hand") if x is not card]
    if rest:
        with t.step(f"{t.names[p]} discards their hand ({mt.plural(len(rest), 'card')}).", p):
            for x in rest:
                t.move(x, "discard")
    draw(mt, p, int(m.group(1)))


def shuffle_draw_n(mt, p, m):
    if m.group(2) and len(mt.t.zone(p, "prizes")) == int(m.group(2)):
        return int(m.group(3))
    return int(m.group(1))


def shuffle_hand(mt, p, card):
    t = mt.t
    rest = [x for x in t.zone(p, "hand") if x is not card]
    with t.step(f"{t.names[p]} shuffles their hand ({mt.plural(len(rest), 'card')}) into their deck.", p):
        for x in rest:
            t.move(x, "deck")
        t.shuffle(p)


def do_shuffle_hand_draw(mt, p, m, card):
    shuffle_hand(mt, p, card)
    draw(mt, p, shuffle_draw_n(mt, p, m))


def flip_draw_worth(mt, p, m, card):
    n = (num(m.group(2)) + num(m.group(3) or "0")) // 2
    return less(draw_worth(mt, p, n, 0), hand_left(mt, p, card) * 0.8) if m.group(1) else draw_worth(mt, p, n, hand_left(mt, p, card))


def do_flip_draw(mt, p, m, card):
    if m.group(1):
        shuffle_hand(mt, p, card)
    n = num(m.group(2)) if mt.t.flip(mt.name(card)) else num(m.group(3) or "0")
    if n:
        draw(mt, p, n)


def discard_cost(m):
    return count(m.group(1).split()[0])


def cost_worth(mt, p, m, card):
    n = discard_cost(m)
    rest = [x for x in mt.t.zone(p, "hand") if x is not card]
    if len(rest) < n:
        return None
    return -sum(need(mt, p, x) for x in sorted(rest, key=lambda x: need(mt, p, x))[:n]) / 3


def do_cost(mt, p, m, card):
    t = mt.t
    n = discard_cost(m)
    hand = [x for x in t.zone(p, "hand") if x is not card]
    rest = choose_cards(mt, p, hand, n, f"Choose {'a card' if n == 1 else 'the cards'} to discard for {mt.name(card)}",
                        ai=sorted(hand, key=lambda x: need(mt, p, x))[:n], exact=True)
    with t.step(f"{t.names[p]} discards {', '.join(mt.name(x) for x in rest)}.", p):
        for x in rest:
            t.move(x, "discard")
    mt.cost_paid = (card.uid, rest)      # "You can't choose a card you discarded with the effect of this card"


def ability_cost_cards(mt, p, m, card):
    """The cards an Ability's discard cost may take: from the hand, or attached to the Pokémon using it (`card`)."""
    test = kind_test(mt, m.group(2))
    src = mt.t.zone(p, "hand") if m.group(3) == "your hand" else card.attached
    return [x for x in src if test and test(x)]


def ability_cost_n(m):
    return 1 if m.group(1) in ("a", "an") else int(m.group(1))


def ability_cost_worth(mt, p, m, card):
    cands = ability_cost_cards(mt, p, m, card)
    n = ability_cost_n(m)
    if len(cands) < n:
        return None
    if m.group(3) != "your hand":
        return -0.8 * n                                   # Energy already on a Pokémon
    return -sum(need(mt, p, x) for x in sorted(cands, key=lambda x: need(mt, p, x))[:n]) / 3


def do_ability_cost(mt, p, m, card):
    """'You must discard ... in order to use this Ability' (Flashing Draw, Iono's Kilowattrel sv09-055; Trade): paid first."""
    t = mt.t
    cands, n = ability_cost_cards(mt, p, m, card), ability_cost_n(m)
    source = mt.name(card) if mt.raw(card).get("trainerType") == "Stadium" else f"{mt.name(card)}'s Ability"
    got = choose_cards(mt, p, cands, n, f"Choose {'a card' if n == 1 else 'the cards'} to discard for {source}",
                       ai=sorted(cands, key=lambda x: need(mt, p, x))[:n], exact=True)
    with t.step(f"{t.names[p]} discards {', '.join(mt.name(x) for x in got)}{' from ' + mt.name(card) if m.group(3) != 'your hand' else ''}.", p):
        for x in got:
            t.move(x, "discard")


def has_energy(mt, card, sym):
    return any(mt.raw(x).get("category") == "Energy" and sym in energy_provides(mt.raw(x)) for x in card.attached)


def do_need_energy(mt, p, m, card):
    """'if this Pokémon has any {D} Energy attached' (an Ability's condition): checked before (CAN), nothing to do."""


TRAINER_SHIELD = re.compile(r"Whenever your opponent plays (an Item or Supporter|a Supporter|an Item) card from their hand, "
                            r"prevent all effects of that card done to this Pokémon\.")


def affected(mt, card, pieces):
    """Opponent Pokémon open to this card's effects. Abilities bypass Item and Supporter immunity."""
    kind = mt.raw(card).get("trainerType") if card else None
    if kind not in ("Item", "Supporter"):
        return list(pieces)
    return [x for x in pieces if not any((m := TRAINER_SHIELD.fullmatch((ab.get("effect") or "").strip()))
                                         and kind in m[1] for ab in mt.raw(x).get("abilities") or [])]


def mover_plan(mt, p, m, card=None):
    """(from, how many, onto) for moving damage counters from 1 of `p`'s Pokémon to 1 of the other side's (Adrena-Brain):
    the most it can from the most damaged (their Active, if it ties), onto one it Knocks Out (most Prizes), else their Active."""
    from .battle import prize_value
    t = mt.t
    mine = [y for y in t.zone(p, "active") + t.zone(p, "bench") if y.marks > 0]
    theirs = affected(mt, card, t.zone(1 - p, "active") + t.zone(1 - p, "bench"))
    if not mine or not theirs:
        return None
    src = max(mine, key=lambda y: (y.marks, y.zone == "active"))
    k = min(int(m.group(1)), src.marks // 10)
    kos = [y for y in theirs if y.marks + 10 * k >= mt.hp(y)]
    return src, k, max(kos, key=lambda y: prize_value(mt.raw(y))) if kos else theirs[0]


def their_mover_plan(mt, p, m, card=None):
    """(from, how many, onto) for moving damage counters from 1 of the other side's Pokémon to another of theirs (Painful
    Spoons): onto one it Knocks Out (most Prizes), else from their Bench onto their Active; None if nothing to move."""
    from .battle import prize_value
    theirs = affected(mt, card, mt.t.zone(1 - p, "active") + mt.t.zone(1 - p, "bench"))
    best = None
    for src in (y for y in theirs if y.marks > 0):
        k = min(int(m.group(2)), src.marks // 10) if m.group(1) else int(m.group(2))
        if k * 10 > src.marks:
            continue
        for dst in (y for y in theirs if y is not src):
            score = 3.0 * prize_value(mt.raw(dst)) if dst.marks + 10 * k >= mt.hp(dst) else 0.2 * k * (dst.zone == "active")
            if best is None or score > best[3]:
                best = (src, k, dst, score)
    return best


def their_mover_worth(mt, p, m, card):
    pl = their_mover_plan(mt, p, m, card)
    return pl[3] if pl and pl[3] > 0 else None


def onto_option(mt, y):
    """A dialog pick of the other side's `y` to put damage counters on."""
    return {"id": f"onto:{y.uid}", "label": f"Onto {mt.name(y)}", "short": "Put them here", "uids": [y.uid], "pick": True}


def ask_counter_count(mt, p, src, most):
    """How many of `src`'s damage counters (1 to `most`) a person moves, picked in a dialog."""
    c = mt.t.choose(p, f"How many damage counters to move from {mt.name(src)}?",
                    [{"id": f"n:{i}", "label": mt.plural(i, "damage counter"), "uids": [], "pick": True} for i in range(most, 0, -1)])
    return int(c.split(":")[1])


def pick_their_move(mt, p, m, src, card=None):
    """(from, how many, onto) a person picks for moving damage counters between the other side's Pokémon; `src` the AI's
    from, offered first."""
    t = mt.t
    theirs = affected(mt, card, t.zone(1 - p, "active") + t.zone(1 - p, "bench"))
    src = pick_in_play(mt, p, [y for y in theirs if y.marks >= (10 if m.group(1) else 10 * int(m.group(2)))],
                       "Choose your opponent's Pokémon to move damage counters from", "Move from", src)
    most = min(int(m.group(2)), src.marks // 10) if m.group(1) else int(m.group(2))
    k = most
    if m.group(1) and most > 1:
        k = ask_counter_count(mt, p, src, most)
    c = t.choose(p, f"Choose your opponent's Pokémon to put {mt.plural(k, 'damage counter')} on",
                 [onto_option(mt, y) for y in theirs if y is not src])
    return src, k, t.pieces[int(c.split(":")[1])]


def do_their_mover(mt, p, m, card):
    t = mt.t
    src, k, dst, _ = their_mover_plan(mt, p, m, card)
    if p in t.humans:
        src, k, dst = pick_their_move(mt, p, m, src, card)
    with t.step(f"{t.names[p]} moves {mt.plural(k, 'damage counter')} from {mt.name(src)} to {mt.name(dst)}.", p):
        t.mark(src, src.marks - 10 * k)
        t.mark(dst, dst.marks + 10 * k, source=src)
    if dst.marks >= mt.hp(dst):
        mt.knock_out(p, dst)


def mover_worth(mt, p, m, card):
    from .battle import prize_value
    pl = mover_plan(mt, p, m, card)
    if not pl:
        return None
    src, k, dst = pl
    return 0.6 * k + (3.0 * prize_value(mt.raw(dst)) if dst.marks + 10 * k >= mt.hp(dst) else 0.0)


def do_mover(mt, p, m, card):
    t = mt.t
    src, k, dst = mover_plan(mt, p, m, card)
    if p in t.humans:
        mine = [y for y in t.zone(p, "active") + t.zone(p, "bench") if y.marks > 0]
        src = pick_in_play(mt, p, mine, "Choose your Pokémon to move damage counters from", "Move from", src)
        most = min(int(m.group(1)), src.marks // 10)
        k = ask_counter_count(mt, p, src, most) if most > 1 else most
        theirs = affected(mt, card, t.zone(1 - p, "active") + t.zone(1 - p, "bench"))
        c = t.choose(p, f"Choose your opponent's Pokémon to put {mt.plural(k, 'damage counter')} on",
                     [onto_option(mt, y) for y in theirs])
        dst = t.pieces[int(c.split(":")[1])]
    with t.step(f"{t.names[p]} moves {mt.plural(k, 'damage counter')} from {mt.name(src)} to {mt.name(dst)}.", p):
        t.mark(src, src.marks - 10 * k)
        t.mark(dst, dst.marks + 10 * k, source=src)
    if dst.marks >= mt.hp(dst):
        mt.knock_out(p, dst)


def counter_targets(mt, p, m, card=None):
    """The other side's Pokémon 'put N damage counters on 1 to 3 of your opponent's (Benched) Pokémon' may pick from."""
    o = 1 - p
    return affected(mt, card, mt.t.zone(o, "bench") if m.group(3) else mt.t.zone(o, "active") + mt.t.zone(o, "bench"))


def counters_knock_out(mt, y, per):
    """Whether `per` more damage counters Knock `y` Out."""
    return y.marks + 10 * per >= mt.hp(y)


def rank_counter_targets(mt, pool, per):
    """`pool` best first for the AI to put `per` damage counters on each: those they Knock Out first (most Prize cards),
    then those nearest a Knock Out."""
    from .battle import prize_value

    def rank(y):
        knocks = counters_knock_out(mt, y, per)
        return knocks, prize_value(mt.raw(y)) if knocks else 0, y.marks - mt.hp(y)
    return sorted(pool, key=rank, reverse=True)


def knock_out_marked(mt, p, picks):
    """Knock Out each of `picks` (the other side's, still in play) whose damage counters reach its HP; `p` takes the Prize
    cards. -> True if the game ended."""
    return any(y.zone in ("active", "bench") and y.marks >= mt.hp(y) and mt.knock_out(p, y) for y in picks)


def counter_picks(mt, p, m, card=None):
    """The AI's targets for 'put N damage counters on 1 to 3 of your opponent's (Benched) Pokémon'."""
    return rank_counter_targets(mt, counter_targets(mt, p, m, card), num(m.group(1)))[:int(m.group(2))]


def ask_counter_targets(mt, p, pool, per, many):
    """The `many` of `pool` (fewer if it has fewer) a person picks one by one in a dialog to put `per` damage counters on."""
    picks = []
    while len(picks) < min(many, len(pool)):
        c = mt.t.choose(p, f"Choose your opponent's Pokémon to put {mt.plural(per, 'damage counter')} on"
                           + (f" ({len(picks) + 1} of {many})" if many > 1 else ""),
                        [onto_option(mt, y) for y in pool if y not in picks])
        picks.append(mt.t.pieces[int(c.split(":")[1])])
    return picks


def counters_on_worth(mt, p, m, card):
    from .battle import prize_value
    picks = counter_picks(mt, p, m, card)
    if not picks:
        return None
    per = num(m.group(1))
    return sum(3.0 * prize_value(mt.raw(y)) if counters_knock_out(mt, y, per) else 0.3 * per for y in picks)


def do_counters_on(mt, p, m, card):
    """'Put N damage counters on 1 to 3 of your opponent's (Benched) Pokémon' (Bouquet Magic, Meowscarada ex sv02-015;
    Cursed Blast, Dusknoir sv06.5-020): a person picks each one in a dialog, the AI as counter_picks; a Pokémon they Knock
    Out gives `p` Prize cards."""
    t, per = mt.t, num(m.group(1))
    if p in t.humans:
        picks = ask_counter_targets(mt, p, counter_targets(mt, p, m, card), per, int(m.group(2)))
    else:
        picks = counter_picks(mt, p, m, card)
    with t.step(f"{t.names[p]} puts {mt.plural(per, 'damage counter')} on {', '.join(mt.name(y) for y in picks)}.", p):
        for y in picks:
            t.mark(y, y.marks + 10 * per, source=card)
    knock_out_marked(mt, p, picks)


def type_draw_count(mt, p, m):
    return mt.in_play_count(p, lambda match, pk: match.has_type(pk, m[4])) - len(mt.t.zone(p, "hand"))


def type_draw_worth(mt, p, m, card):
    cost = ability_cost_worth(mt, p, m, card)
    n = type_draw_count(mt, p, m) + ability_cost_n(m)
    if cost is None or n <= 0:
        return None
    return less(draw_worth(mt, p, n, 0), -cost)


def do_type_draw(mt, p, m, card):
    do_ability_cost(mt, p, m, card)
    draw(mt, p, type_draw_count(mt, p, m))


def until_n(mt, p, m):
    return int(m.group(1)) - len(mt.t.zone(p, "hand"))


def until_more_n(mt, p, m, card):
    """'Draw cards until you have 1 more card in your hand than your opponent' (Zisu), '... the same number ...'."""
    mine = len([x for x in mt.t.zone(p, "hand") if x is not card])
    return len(mt.t.zone(1 - p, "hand")) + int(m.group(1) or 0) - mine


def do_until_more(mt, p, m, card):
    if (n := until_more_n(mt, p, m, card)) > 0:
        draw(mt, p, n)


def do_until(mt, p, m, card):
    if (n := until_n(mt, p, m)) > 0:
        draw(mt, p, n)


def search_count(m):
    return int(m.group(2)) if m.group(2) else 1


def bench_worth(mt, p, m, card):
    test = kind_test(mt, m.group(3))
    room = 5 - len(mt.t.zone(p, "bench"))
    found = [x for x in mt.t.zone(p, "deck") if test and test(x)] if test else None
    if found is None:
        return None
    k = min(search_count(m), room, len(found))
    if not k and room > 0 and p in mt.t.humans:   # a person may search a deck that holds none: they learn it then
        return 0.0
    return 1.5 * k if k else None


def do_bench(mt, p, m, card):
    t = mt.t
    test = kind_test(mt, m.group(3))
    found = sorted((x for x in t.zone(p, "deck") if test(x)), key=mt.setup_rank)
    k = min(search_count(m), 5 - len(t.zone(p, "bench")))
    got = choose_cards(mt, p, found, k, "Choose a card from your deck to put on your Bench", found[:k],
                       t.zone(p, "deck"), m.group(3))
    with t.step(f"{t.names[p]} searches their deck and benches {', '.join(mt.name(x) for x in got) or 'nothing'}.", p):
        for x in got:
            t.move(x, "bench")
            t.played(x)
            x.state["in"] = t.turn
        t.shuffle(p)
    mt.apply_bench_toll(got, from_hand=False)


def hand_worth(mt, p, m, card):
    test = kind_test(mt, m.group(3))
    if test is None:
        return None
    found = [x for x in mt.t.zone(p, "deck") if test(x)]
    if not found:
        return 0.0 if p in mt.t.humans else None   # a person may search a deck that holds none: they learn it then
    value = sum(need(mt, p, x) for x in pick(mt, p, found, search_count(m))) / 3
    return value / 2 if card is not None and m[0].startswith("Flip a coin.") else value


def do_hand(mt, p, m, card):
    t = mt.t
    if card is not None and m[0].startswith("Flip a coin.") and not t.flip(mt.name(card)):
        return
    test = kind_test(mt, m.group(3))
    got = choose_cards(mt, p, [x for x in t.zone(p, "deck") if test(x)], search_count(m),
                       "Choose a card from your deck to put into your hand", among=t.zone(p, "deck"), kind=m.group(3))
    with t.step(f"{t.names[p]} searches their deck for {', '.join(mt.name(x) for x in got) or 'nothing'}.", p):
        for x in got:
            if card is not None and m["reveal"]:
                t.reveal(x)
            t.move(x, "hand")
        t.shuffle(p)


# Irida (swsh10-147, ptcg#65) and its siblings (Arven, Piers, Hilda): one card of each of two kinds from the deck into the hand
TWO_SEARCH = (r"Search your deck for (?:a|an) (?P<first>[^.,]+?) and (?:a|an) (?P<second>[^.,]+?), reveal them, and put them into your hand\. "
              r"(?:Then, shuffle your deck|Shuffle your deck afterward)\.")


def two_search_kinds(m):
    return [m.group("first"), m.group("second")]


def two_search_worth(mt, p, m, card):
    deck, best = mt.t.zone(p, "deck"), []
    for kind in two_search_kinds(m):
        test = kind_test(mt, kind)
        if test is None:
            return None
        best += pick(mt, p, [x for x in deck if test(x) and x not in best], 1)
    if not best:
        return 0.0 if p in mt.t.humans else None   # a person may search a deck that holds none: they learn it then
    return sum(need(mt, p, x) for x in best) / 3


def do_two_search(mt, p, m, card):
    t, got = mt.t, []
    for kind in two_search_kinds(m):
        test = kind_test(mt, kind)
        got += choose_cards(mt, p, [x for x in t.zone(p, "deck") if test(x) and x not in got], 1,
                            f"Choose {'an' if kind[0] in 'AEIOU' else 'a'} {kind} from your deck to put into your hand", among=t.zone(p, "deck"), kind=kind)
    with t.step(f"{t.names[p]} searches their deck for {', '.join(mt.name(x) for x in got) or 'nothing'}.", p):
        for x in got:
            t.move(x, "hand")
            t.reveal(x)
        t.shuffle(p)


# Salvatore (sv05-160), Evosoda, Wally: a card from the deck that evolves from 1 of your Pokémon goes onto it; Salvatore's
# only one with no Abilities, and it and Wally lift the rule against evolving a Pokémon put down this turn (group "any")
EVOLVE_SEARCH = (r"Search your deck for a card that (has no Abilities and )?evolves from 1 of your Pokémon(?: \(excluding Pokémon-EX\))?,? and "
                 r"put it onto that Pokémon(?: to evolve it\.|\. \(This counts as evolving that Pokémon\.\)) (?:Then, shuffle your deck|"
                 r"Shuffle your deck afterward)\. You can(?P<any>)(?:'t(?P<rule>))? use this card (?:during your first turn|on a Pokémon you put "
                 r"down when you were setting up to play) or on a Pokémon that was put into play this turn\.")


def evolve_search_terms(m):
    """(no Abilities, the rule against evolving a Pokémon put down this turn) as an EVOLVE_SEARCH match prints them."""
    return m.group(1) is not None, m.group("rule") is not None


def hand_evolutions(mt, p, card, candy):
    t = mt.t
    if t.turn <= 2 or mt.hand_evolution_block.get(p) == t.turn:
        return []
    if not candy:
        return [(x, card) for x in t.zone(p, "hand") if mt.is_pokemon(x) and mt.raw(x).get("evolveFrom") == mt.name(card)]
    basics = [pk for pk in t.zone(p, "active") + t.zone(p, "bench")
              if mt.is_basic(pk) and pk.state.get("in", 0) < t.turn]
    pairs = []
    for x in t.zone(p, "hand"):
        raw = mt.raw(x)
        if raw.get("stage") != "Stage2":
            continue
        basic = raw.get("priorStage") or next((r.get("evolveFrom") for r in mt.raws.values() if r and r.get("evolveFrom")
                                               and r.get("name") == raw.get("evolveFrom")), None)
        pairs.extend((x, pk) for pk in basics if mt.name(pk) == basic)
    return pairs


def hand_evolution_worth(mt, p, m, card):
    candy = "counters" not in m.groupdict()
    if not hand_evolutions(mt, p, card, candy):
        return None
    if not candy and card.state.get("in", 0) < mt.t.turn:
        return 0
    return 4


def do_hand_evolution(mt, p, m, card):
    counters = m.groupdict().get("counters")
    pairs = hand_evolutions(mt, p, card, counters is None)
    if not pairs:
        return
    best, target = max(pairs, key=lambda pair: (pair[1].zone == "active", mt.hp(pair[0])))
    targets = list({pk.uid: pk for _, pk in pairs}.values())
    pk = pick_in_play(mt, p, targets, "Choose a Pokémon to evolve", "Evolve", target)
    cards = [x for x, onto in pairs if onto is pk]
    evo = choose_cards(mt, p, cards, 1, f"Choose an evolution for {mt.name(pk)}", ai=[best], exact=True)[0]
    mt.evolve_from_hand(p, pk, evo, int(counters or 0))


def named_evolutions(mt, p, m, card):
    names = m["names"].split(" or ")
    return [x for x in mt.t.zone(p, "deck") if mt.is_pokemon(x) and mt.name(x) in names]


def named_evolution_worth(mt, p, m, card):
    if mt.name(card) != m["base"] or mt.hp(card) - card.marks > int(m["hp"]):
        return None
    if named_evolutions(mt, p, m, card):
        return 4
    return 0 if p in mt.t.humans else None


def do_named_evolution(mt, p, m, card):
    t = mt.t
    cards = sorted(named_evolutions(mt, p, m, card), key=mt.hp, reverse=True)
    got = choose_cards(mt, p, cards, 1, f"Choose an evolution for {mt.name(card)}", ai=cards[:1],
                       among=t.zone(p, "deck"), kind=m["names"])
    if got:
        stack_from_deck(mt, p, got[0], card)
    with t.step(f"{t.names[p]} shuffles their deck.", p):
        t.shuffle(p)


def stack_from_deck(mt, p, x, pk):
    t = mt.t
    with t.step(f"{t.names[p]} searches their deck and evolves {mt.name(pk)} into {mt.name(x)}.", p):
        t.stack(x, pk)
        t.played(x)
        x.state["in"] = t.turn
        t.reveal(x)


def evolve_pairs(mt, p, no_abilities=False, rule=False, only=None):
    """(card in the deck, the Pokémon in play it evolves) pairs a search may make; `only`: that Pokémon alone."""
    t = mt.t
    mine = [pk for pk in t.zone(p, "active") + t.zone(p, "bench") if (only is None or pk is only)
            and (not rule or (t.turn > 2 and pk.state.get("in", 0) < t.turn))]
    return [(x, pk) for x in t.zone(p, "deck") if mt.is_pokemon(x) and not (no_abilities and mt.raw(x).get("abilities"))
            for pk in mine if mt.raw(x).get("evolveFrom") == mt.name(pk)]


def evolve_kind(no_abilities):
    return f"Pokémon{' with no Abilities' if no_abilities else ''} that evolves from 1 of yours"


def evolve_search_worth(mt, p, m, card):
    if evolve_pairs(mt, p, *evolve_search_terms(m)):
        return 2.5
    return 0.0 if p in mt.t.humans and mt.t.zone(p, "deck") else None   # a person may search a deck that holds none


def do_evolve_search(mt, p, m, card):
    evolve_from_deck(mt, p, *evolve_search_terms(m))


def evolve_from_deck(mt, p, no_abilities=False, rule=False, only=None):
    """A card from `p`'s deck evolves 1 of their Pokémon (`only`: that one), their pick; the deck is shuffled after."""
    t = mt.t
    pairs = evolve_pairs(mt, p, no_abilities, rule, only)
    best = max(pairs, key=lambda xy: (xy[1].zone == "active", mt.hp(xy[0])), default=None)
    got = choose_cards(mt, p, [x for x, _ in pairs], 1, "Choose a card from your deck to evolve 1 of your Pokémon",
                       ai=[best[0]] if best else [], among=t.zone(p, "deck"), kind=evolve_kind(no_abilities))
    if got:
        x = got[0]
        onto = list({pk.uid: pk for y, pk in pairs if mt.name(y) == mt.name(x)}.values())
        pk = pick_in_play(mt, p, onto, f"Choose the Pokémon to evolve into {mt.name(x)}", "Evolve", best[1] if best and best[1] in onto else onto[0])
        stack_from_deck(mt, p, x, pk)
    with t.step(f"{t.names[p]} shuffles their deck.", p):
        t.shuffle(p)


def discarded_energy(mt, p, m, card):
    if mt.no_attach(card):
        return []
    kind = m['energy']
    test = kind_test(mt, kind)
    return [x for x in mt.t.zone(p, "discard") if mt.raw(x).get("category") == "Energy"
            and (test(x) if test else mt.name(x) == kind)]


def discard_attach_worth(mt, p, m, card):
    n = min(count(m["number"]), len(discarded_energy(mt, p, m, card)))
    return 1.5 * n if n else None


def do_discard_attach(mt, p, m, card):
    t = mt.t
    cards = discarded_energy(mt, p, m, card)
    chosen = choose_cards(mt, p, cards, count(m["number"]), f"Attach {m['energy']} from your discard pile to {mt.name(card)}",
                          exact=not m["optional"])
    for energy in chosen:
        with t.step(f"{t.names[p]} attaches {mt.name(energy)} from their discard pile to {mt.name(card)}.", p):
            t.attach(energy, card)


def invite_basics(mt, p, m, card):
    from .battle import BENCH_SIZE
    t, other = mt.t, 1 - p
    hand = list(t.zone(other, "hand"))
    names = ", ".join(mt.name(x) for x in hand) or "no cards"
    with t.step(f"{t.names[other]} reveals their hand ({names}).", other):
        for x in hand:
            t.reveal(x)
    room = BENCH_SIZE - len(t.zone(other, "bench"))
    basics = [x for x in hand if mt.is_basic(x)]
    picks = sorted(basics, key=mt.hp)[:room]
    got = choose_cards(mt, p, basics, room, "Choose a Basic Pokémon for the opposing Bench", ai=picks)
    mt.bench_basics(other, got, from_hand=False)


def attach_self_worth(mt, p, m, card):
    """An Ability's search that attaches what it finds to the Pokémon using it (Electrogenesis, Pawmot sv01-076)."""
    test = kind_test(mt, m.group(3))
    if test is None:
        return None
    if not any(test(x) for x in mt.t.zone(p, "deck")):
        return 0.0 if p in mt.t.humans else None   # a person may search a deck that holds none: they learn it then
    return 1.5


def do_attach_self(mt, p, m, card):
    t = mt.t
    test = kind_test(mt, m.group(3))
    got = choose_cards(mt, p, [x for x in t.zone(p, "deck") if test(x)], search_count(m),
                       f"Choose a card from your deck to attach to {mt.name(card)}", among=t.zone(p, "deck"), kind=m.group(3))
    with t.step(f"{t.names[p]} searches their deck and attaches {', '.join(mt.name(x) for x in got) or 'nothing'} to {mt.name(card)}.", p):
        for x in got:
            t.attach(x, card)
        t.shuffle(p)


def hand_energy(mt, p, m, card):
    """The Energy cards in `p`'s hand an "attach ... from your hand to this Pokémon" Ability may attach (Battle-Hardened,
    Bloodmoon Ursaluna sv06.5-025: group 2 "Basic ", group 3 the type)."""
    return [x for x in mt.t.zone(p, "hand") if x is not card and mt.raw(x).get("category") == "Energy"
            and not mt.ace_block(p, x) and (not m.group(2) or is_basic_energy(mt.raw(x))) and m.group(3) in energy_provides(mt.raw(x))]


def hand_attach_worth(mt, p, m, card):
    got = hand_energy(mt, p, m, card)
    return min(len(got), num(m.group(1).replace("up to ", ""))) * 1.0 if got else (0.0 if p in mt.t.humans else None)


def do_hand_attach(mt, p, m, card):
    t = mt.t
    n = num(m.group(1).replace("up to ", ""))
    got = choose_cards(mt, p, hand_energy(mt, p, m, card), n, f"Choose an Energy card from your hand to attach to {mt.name(card)}",
                       ai=hand_energy(mt, p, m, card)[:n])
    with t.step(f"{t.names[p]} attaches {', '.join(mt.name(x) for x in got) or 'nothing'} from their hand to {mt.name(card)}.", p):
        for x in got:
            t.attach(x, card)
    if got:
        card.state["hand_attached"] = t.turn     # for "If you attached Energy to a Pokémon in this way, draw a card." (Teal Dance)


def do_draw_if_attached(mt, p, m, card):
    if card.state.get("hand_attached") == mt.t.turn:
        do_draw(mt, p, m, card)


# Buddy Boost (Magmortar me06-021, ptcg#62), Pyro Dance: a Basic Energy of one type, the other or 1 of each from the hand onto your
# Pokémon in any way you like; Ripening Charge, Clairvoyant Sense, Golden Flame: Energy of a kind onto 1 of your (Benched) Pokémon
# of a kind or by name. Groups: "n" how many, "energy" its kind (or "e1" and "e2"), "one" all onto the same one, "bench", "who"
HAND_ATTACH_TO = (r"Attach (?:(?P<n>a|an|up to \d+) (?P<energy>[^,.]+?) cards?|a (?P<e1>[^,.]+?) card, a (?P<e2>[^,.]+?) card, or 1 of each) "
                  r"from your hand to (?P<one>1 of )?your (?P<bench>Benched )?(?P<who>[^.]+?)(?: in any way you like)?\.")


def pokemon_test(mt, who):
    """A test for the Pokémon `who` names: a kind ('{P} Pokémon', "Ethan's Pokémon") or names ('Electivire and Magmortar');
    None if not understood."""
    if test := kind_test(mt, who):
        return test
    names = who.split(" and ")
    if all(re.fullmatch(r"[A-Z][\w'’.-]*(?: [A-Z][\w'’.-]*)*", n) and "Pokémon" not in n for n in names):
        return lambda x: mt.is_pokemon(x) and re.sub(r" ex$", "", mt.name(x)) in names
    return None


def hand_attach_to_kinds(m):
    return [m.group("energy")] if m.group("energy") else [m.group("e1"), m.group("e2")]


def hand_attach_to_known(m):
    return all(kind_test(_ANY_MT, k) for k in hand_attach_to_kinds(m)) and pokemon_test(_ANY_MT, m.group("who")) is not None


def hand_attach_to_options(mt, p, m):
    """(the Energy cards in `p`'s hand a HAND_ATTACH_TO match may attach, the Pokémon they may go onto)."""
    t = mt.t
    tests = [kind_test(mt, k) for k in hand_attach_to_kinds(m)]
    onto = pokemon_test(mt, m.group("who"))
    cards = [x for x in t.zone(p, "hand") if any(f(x) for f in tests) and not mt.ace_block(p, x)]
    targets = [x for x in (t.zone(p, "bench") if m.group("bench") else t.zone(p, "active") + t.zone(p, "bench")) if onto(x)]
    return cards, targets


def hand_attach_to_count(m):
    return 2 if m.group("e1") else num(m.group("n").replace("up to ", ""))


def hand_attach_to_worth(mt, p, m, card):
    cards, targets = hand_attach_to_options(mt, p, m)
    if not targets:
        return None
    return min(len(cards), hand_attach_to_count(m)) * 1.0 if cards else (0.0 if p in mt.t.humans else None)


def attach_target(mt, p, energy, targets, prompt):
    """The Pokémon of `targets` `p` attaches `energy` to: a person picks, the AI the one it brings nearest paying for its
    strongest attack (Fire onto Magmortar, not onto an Electivire waiting on Lightning)."""
    t = mt.t
    if p in t.humans and len(targets) > 1:
        c = t.choose(p, prompt, [{"id": f"onto:{x.uid}", "label": f"Attach to {mt.name(x)}", "short": "Attach here", "uids": [x.uid]}
                                 for x in targets])
        return t.pieces[int(c.split(":")[1])]
    provided = energy_provides(mt.raw(energy))
    def need_drop_then_need_left(x):
        before = mt.best_attack_need(x)[0]
        after = mt.best_attack_need(x, [provided])[0]
        return (after - before, after)
    return min(targets, key=need_drop_then_need_left)


def choose_hand_energy(mt, p, m, cards):
    """The Energy cards of `cards` (in `p`'s hand) a HAND_ATTACH_TO match attaches: a person picks, the AI the first ones."""
    prompt = "Choose an Energy card from your hand to attach"
    one_of_each_type = m.group("e1") is not None
    if not one_of_each_type:
        n = hand_attach_to_count(m)
        return choose_cards(mt, p, cards, n, prompt, ai=cards[:n], place="your hand")
    first_kind = kind_test(mt, m.group("e1"))
    ai = [x for x in (next((x for x in cards if first_kind(x)), None), next((x for x in cards if not first_kind(x)), None)) if x]
    got = choose_cards(mt, p, cards, 1, prompt, ai=ai[:1], place="your hand")
    other = [x for x in cards if got and first_kind(x) != first_kind(got[0])]
    return got + (choose_cards(mt, p, other, 1, prompt, ai=ai[1:], place="your hand") if other else [])


def do_hand_attach_to(mt, p, m, card):
    t = mt.t
    cards, targets = hand_attach_to_options(mt, p, m)
    got = choose_hand_energy(mt, p, m, cards)
    if not got or not targets:
        return
    same_prompt = f"Choose the Pokémon to attach {mt.plural(len(got), 'Energy card')} to"
    same = m.group("one") and attach_target(mt, p, got[0], targets, same_prompt)
    onto = [(e, same or attach_target(mt, p, e, targets, f"Choose the Pokémon to attach {mt.name(e)} to")) for e in got]
    with t.step(f"{t.names[p]} attaches {', '.join(f'{mt.name(e)} to {mt.name(pk)}' for e, pk in onto)} from their hand.", p):
        for e, pk in onto:
            t.attach(e, pk)


def look_worth(mt, p, m, card):
    top = mt.t.zone(p, "deck")[:int(m.group(1))]
    return sum(need(mt, p, x) for x in pick(mt, p, top, int(m.group(2)))) / 3 if top else None


def do_look(mt, p, m, card):
    t = mt.t
    top = t.zone(p, "deck")[:int(m.group(1))]
    got = choose_cards(mt, p, top, int(m.group(2)), f"Choose a card from the top {len(top)} of your deck to put into your hand")
    with t.step(f"{t.names[p]} looks at the top {mt.plural(len(top), 'card')} and takes {', '.join(mt.name(x) for x in got)}; "
                f"the rest go to the bottom of the deck.", p):
        for x in got:
            t.move(x, "hand")
        for x in top:
            if x not in got:
                t.move(x, "deck")


# Energizing Present (Delibird me06-079, ptcg#61), Great Ball, Pokégear 3.0, Energy Loto, Bill's Analysis: of the top N cards
# of the deck, those of a kind into the hand, the rest shuffled back in or onto the bottom; group 1 the N, 2 how many, 3 the kind
LOOK_FOR = (r"Look at the top (\d+) cards of your deck(?:\.|,)(?: and)? (?:[Yy]ou may )?reveal (a|an|up to \d+|any number of) (.+?) you find "
            r"there,? and put (?:it|them) into your hand\. Shuffle the other cards (?:back into your deck|and put them on the bottom of your deck)\.")


def look_for_count(m, top):
    if m.group(2) == "any number of":
        return len(top)
    return int(m.group(2).removeprefix("up to ")) if m.group(2).startswith("up to") else 1


def look_for_worth(mt, p, m, card):
    test, top = kind_test(mt, m.group(3)), mt.t.zone(p, "deck")[:int(m.group(1))]
    if test is None or not top:
        return None
    return sum(need(mt, p, x) for x in pick(mt, p, [x for x in top if test(x)], look_for_count(m, top))) / 3


def do_look_for(mt, p, m, card):
    t, test = mt.t, kind_test(mt, m.group(3))
    top = t.zone(p, "deck")[:int(m.group(1))]
    found = [x for x in top if test(x)]
    got = choose_cards(mt, p, found, look_for_count(m, top), f"Choose a card from the top {len(top)} of your deck to put into your hand",
                       among=top, kind=m.group(3), place=f"the top {mt.plural(len(top), 'card')} of your deck")
    to_bottom = m.group(0).endswith("on the bottom of your deck.")
    with t.step(f"{t.names[p]} looks at the top {mt.plural(len(top), 'card')} and takes {', '.join(mt.name(x) for x in got) or 'nothing'}; "
                f"the rest are shuffled {'and go to the bottom of the deck' if to_bottom else 'back into the deck'}.", p):
        for x in got:
            t.move(x, "hand")
        if to_bottom:
            rest = [x for x in top if x not in got]
            t.rng.shuffle(rest)
            for x in rest:
                t.move(x, "deck")
        else:
            t.shuffle(p)


def energy_targets(mt, p, m):
    t = mt.t
    pieces = list(t.zone(p, "bench"))
    if not m.groupdict().get("bench"):
        pieces += t.zone(p, "active")
    kind = m.groupdict().get("kind")
    return [x for x in pieces if not mt.no_attach(x) and (not kind or kind in (mt.raw(x).get("types") or [])
            or mt.has_type(x, kind.strip("{}")))]


def top_energy_worth(mt, p, m, card):
    if energy_targets(mt, p, m) and mt.t.zone(p, "deck"):
        return 2.5
    return None


def top_energy(mt, p, m, card):
    t = mt.t
    top = t.zone(p, "deck")[:int(m["top"])]
    pool = [x for x in top if is_basic_energy(mt.raw(x))]
    targets = energy_targets(mt, p, m)
    if not targets:
        return
    chosen = choose_cards(mt, p, pool, len(top), "Choose Basic Energy to attach", among=top, kind="Basic Energy")
    with t.step(f"{t.names[p]} looks at the top {mt.plural(len(top), 'card')} and shuffles the remaining deck.", p):
        for energy in chosen:
            target = attach_target(mt, p, energy, targets, f"Attach {mt.name(energy)} to which Pokémon?")
            with t.step(f"Attaches {mt.name(energy)} to {mt.name(target)}."):
                t.attach(energy, target)
        t.shuffle(p)


def targeted_energy_worth(mt, p, m, card):
    targets = energy_targets(mt, p, m)
    if not targets or not mt.t.zone(p, "deck"):
        return None
    cards = [x for x in mt.t.zone(p, "deck") if is_basic_energy(mt.raw(x)) and m["energy"] in energy_provides(mt.raw(x))]
    return min(len(cards), len(targets), int(m["limit"]))


def targeted_energy(mt, p, m, card):
    t = mt.t
    targets = energy_targets(mt, p, m)
    picked = []
    for _ in range(min(int(m["limit"]), len(targets))):
        if p in t.humans:
            pick = t.choose(p, "Choose a Pokémon to receive Energy", [
                {"id": f"onto:{x.uid}", "label": mt.name(x), "uids": [x.uid]} for x in targets]
                + [{"id": "done", "label": "Done"}])
            if pick == "done":
                break
            target = t.pieces[int(pick.split(":")[1])]
        else:
            def gain(x):
                need = mt.best_attack_need(x)[0]
                return need - mt.best_attack_need(x, [{m["energy"]}])[0], x.zone == "bench" if m["poison"] else x.zone == "active"
            target = max(targets, key=gain)
        picked.append(target)
        targets.remove(target)
    if not picked:
        return
    deck = t.zone(p, "deck")
    pool = [x for x in deck if is_basic_energy(mt.raw(x)) and m["energy"] in energy_provides(mt.raw(x))]
    poisoned = None
    with t.step(f"{t.names[p]} searches their deck.", p):
        for target in picked:
            got = choose_cards(mt, p, pool, 1, f"Choose Energy for {mt.name(target)}", among=deck,
                               kind=f"Basic {SYMBOL_TYPE[m['energy']]} Energy")
            if got:
                energy = got[0]
                pool.remove(energy)
                with t.step(f"Attaches {mt.name(energy)} to {mt.name(target)}."):
                    t.attach(energy, target)
                if m["poison"] and target.zone == "active":
                    poisoned = target
            if not pool:
                break
        t.shuffle(p)
        if poisoned and not tool_immune(mt, poisoned):
            with t.step(f"{mt.name(poisoned)} is Poisoned."):
                mt.inflict(poisoned, ["Poisoned"])


def generator_targets(mt, p, sym):
    return [x for x in mt.t.zone(p, "bench") if sym in {TYPE_SYMBOL.get(y) for y in mt.raw(x).get("types") or []}]


def generator_worth(mt, p, m, card):
    return 2.5 if generator_targets(mt, p, m.group(3)) and len(mt.t.zone(p, "deck")) > 5 else None


def do_generator(mt, p, m, card):
    t, sym = mt.t, m.group(3)
    top = t.zone(p, "deck")[:int(m.group(1))]
    found = [x for x in top if is_basic_energy(mt.raw(x)) and sym in energy_provides(mt.raw(x))][:int(m.group(2))]
    targets = generator_targets(mt, p, sym)
    with t.step(f"{t.names[p]} looks at the top {mt.plural(len(top), 'card')} and finds {mt.plural(len(found), 'Energy card')}.", p):
        for k, e in enumerate(found):
            pk = min(targets, key=lambda x: mt.best_attack_need(x)[0] or 99)
            if p in t.humans and len(targets) > 1:      # a person puts each one where they like
                c = t.choose(p, f"Choose the Pokémon to attach {mt.name(e)} to" + (f" ({k + 1} of {len(found)})" if len(found) > 1 else ""),
                             [{"id": f"onto:{x.uid}", "label": f"Attach to {mt.name(x)}", "short": "Attach here", "uids": [x.uid]}
                              for x in targets])
                pk = t.pieces[int(c.split(":")[1])]
            t.attach(e, pk)
        t.shuffle(p)


def generator_can(mt, p, m, card):
    """The rule, not the AI's judgement: a Benched Pokémon of the type to put the Energy on."""
    return bool(generator_targets(mt, p, m.group(3)))


def pick_in_play(mt, p, cands, prompt, verb, ai):
    """One of `cands` (Pokémon in play) for `p`: a person picks it when there's more than one, the AI takes `ai`.
    The person picks from the cards' pictures in a dialog ("pick"), not by clicking them on the table."""
    t = mt.t
    if p not in t.humans or len(cands) < 2:
        return ai if ai is not None else (cands[0] if cands else None)
    c = t.choose(p, prompt, [{"id": f"in:{x.uid}", "label": f"{verb} {mt.name(x)}", "short": verb, "uids": [x.uid], "pick": True}
                             for x in cands])
    return t.pieces[int(c.split(":")[1])]


def switch_pick(mt, p):
    return max(mt.t.zone(p, "bench"), key=lambda x: (mt.ready_damage(x), mt.hp(x) - x.marks))


def switch_worth(mt, p, m, card):
    t = mt.t
    if not t.zone(p, "active") or not t.zone(p, "bench") or t.turn < 2:
        return None
    a, b = t.zone(p, "active")[0], switch_pick(mt, p)
    return 3.0 if not mt.ready_damage(a) and mt.ready_damage(b) else None


def switch_can(mt, p, m, card):
    return bool(mt.t.zone(p, "active") and mt.t.zone(p, "bench"))


def do_switch(mt, p, m, card):
    t = mt.t
    a = t.zone(p, "active")[0]
    b = pick_in_play(mt, p, t.zone(p, "bench"), "Choose the Benched Pokémon to switch in", "Switch in",
                     None if p in t.humans else switch_pick(mt, p))
    with t.step(f"{t.names[p]} switches {mt.name(a)} with {mt.name(b)}.", p):
        t.swap(a, b)


def switch_targets(mt, p, card):
    side = 1 - p
    if not affected(mt, card, mt.t.zone(side, "active")):
        return []
    return affected(mt, card, mt.t.zone(side, "bench"))


def gust_target(mt, p, card=None):
    """The opponent's Benched Pokémon the Active Pokémon can Knock Out (most Prize cards first), if the current
    Active Pokémon can't be."""
    t, o = mt.t, 1 - p
    if not t.zone(p, "active") or not t.zone(o, "active"):
        return None
    a = t.zone(p, "active")[0]
    if mt.knocks_out(a, t.zone(o, "active")[0]):
        return None
    targets = [x for x in switch_targets(mt, p, card) if mt.knocks_out(a, x)]
    from .battle import prize_value
    return max(targets, key=lambda x: prize_value(mt.raw(x)), default=None)


def gust_worth(mt, p, m, card):
    from .battle import prize_value
    x = gust_target(mt, p, card)
    return 3.0 * prize_value(mt.raw(x)) if x else None


def do_flip_gust(mt, p, m, card):
    """Pokémon Catcher, Pokémon Reversal (hgss1-99, ex6-97, ecard1-146): heads, as Gust of Wind; tails, nothing."""
    if mt.t.flip(mt.name(card)):
        do_gust(mt, p, m, card)


def opp_energy_cards(mt, p, m):
    """The Energy an Energy Removal can take: attached to the other side's Pokémon (its Active only, for 'your opponent's
    Active Pokémon'), Special Energy only for 'a Special Energy'."""
    o = 1 - p
    zones = mt.t.zone(o, "active") + ([] if m.group(3) and "Active" in m.group(3) else mt.t.zone(o, "bench"))
    return [e for pk in zones for e in pk.attached if mt.raw(e).get("category") == "Energy" and not (m.group(2) and is_basic_energy(mt.raw(e)))]


def opp_energy_worth(mt, p, m, card):
    cards = opp_energy_cards(mt, p, m)
    return (0.4 if m.group(1) else 0.8) if cards else None


def do_opp_energy(mt, p, m, card):
    """Energy Removal (base1-92, ptcg#47), Energy Removal 2, Crushing Hammer (heads only), Team Flare Grunt, Enhanced Hammer:
    the player picks the Energy; the AI takes one from the Active first."""
    t, o = mt.t, 1 - p
    if m.group(1) and not t.flip(mt.name(card)):
        return
    cards = opp_energy_cards(mt, p, m)
    active = set(id(e) for pk in t.zone(o, "active") for e in pk.attached)
    got = choose_cards(mt, p, cards, 1, f"Choose an Energy attached to {t.names[o]}'s Pokémon to discard",
                       ai=sorted(cards, key=lambda e: id(e) not in active)[:1], exact=True)
    for e in got:
        on = next(pk for pk in t.zone(o, "active") + t.zone(o, "bench") if e in pk.attached)
        with t.step(f"{t.names[p]} discards {mt.name(e)} from {mt.name(on)}.", p):
            t.move(e, "discard")


def gust_can(mt, p, m, card):
    return bool(switch_targets(mt, p, card))


def do_gust(mt, p, m, card):
    t, o = mt.t, 1 - p
    targets = switch_targets(mt, p, card)
    if not targets:
        return
    x = pick_in_play(mt, p, targets, f"Choose the Pokémon to bring into {t.names[o]}'s Active Spot", "Bring in",
                     None if p in t.humans else gust_target(mt, p, card))
    with t.step(f"{t.names[p]} brings {mt.name(x)} into {t.names[o]}'s Active Spot.", p):
        t.swap(t.zone(o, "active")[0], x)


def do_switch_out(mt, p, m, card):
    t, o = mt.t, 1 - p
    targets = switch_targets(mt, p, card)
    if not targets:
        return
    best = max(targets, key=lambda x: (mt.ready_damage(x), mt.hp(x) - x.marks))
    b = pick_in_play(mt, o, targets, "Choose your new Active Pokémon", "Make Active", best)
    with t.step(f"{t.names[o]} switches {mt.name(t.zone(o, 'active')[0])} out for {mt.name(b)}.", o):
        t.swap(t.zone(o, "active")[0], b)


def escape_rope_can(mt, p, m, card):
    return bool(mt.t.zone(p, "active") and mt.t.zone(p, "bench") or switch_targets(mt, p, card))


def do_escape_rope(mt, p, m, card):
    """Each player switches in 1 of their Benched Pokémon, the opponent first; a player with no Bench doesn't switch."""
    do_switch_out(mt, p, m, card)
    if switch_can(mt, p, m, card):
        do_switch(mt, p, m, card)


def rod_cards(mt, p):
    return [x for x in mt.t.zone(p, "discard") if mt.is_pokemon(x) or is_basic_energy(mt.raw(x))]


def rod_worth(mt, p, m, card):
    k = min(int(m.group(1)), len(rod_cards(mt, p)))
    return k * (0.8 if len(mt.t.zone(p, "deck")) < 15 else 0.3) if k >= 2 else None


def do_rod(mt, p, m, card):
    t = mt.t
    got = choose_cards(mt, p, rod_cards(mt, p), int(m.group(1)), "Choose a card from your discard pile to shuffle into your deck")
    with t.step(f"{t.names[p]} shuffles {', '.join(mt.name(x) for x in got)} from their discard pile into their deck.", p):
        for x in got:
            t.move(x, "deck")
        t.shuffle(p)


def trim_worth(mt, p, m, card):
    extra = len(mt.t.zone(1 - p, "hand")) - int(m.group(1))
    return 0.8 * extra if extra > 1 else None


def do_trim(mt, p, m, card):
    t, o = mt.t, 1 - p
    hand = t.zone(o, "hand")
    gone = sorted(hand, key=lambda x: need(mt, o, x))[:max(0, len(hand) - int(m.group(1)))]
    with t.step(f"{t.names[o]} discards {', '.join(mt.name(x) for x in gone)}.", o):
        for x in gone:
            t.move(x, "discard")


def retrieve_cards(mt, p, m, card):
    """Basic Energy (and, for 'a Pokémon or a Basic Energy card', Pokémon) in `p`'s discard pile, but not the cards
    discarded to play `card` (Superior Energy Retrieval)."""
    paid = getattr(mt, "cost_paid", (None, []))
    paid = paid[1] if paid[0] == card.uid else []
    return [x for x in mt.t.zone(p, "discard") if (is_basic_energy(mt.raw(x)) or m.group(2) and mt.is_pokemon(x)) and x not in paid]


def retrieve_worth(mt, p, m, card):
    got = pick(mt, p, retrieve_cards(mt, p, m, card), num(m.group(1).replace("up to ", "")))
    return 0.3 + sum(need(mt, p, x) for x in got) / 3 if got else None


def do_retrieve(mt, p, m, card):
    """'Put up to 2 Basic Energy cards from your discard pile into your hand' (Energy Retrieval): a person picks them
    ('up to': fewer, or none, too); a count with no 'up to' takes that many, or all there are."""
    t, n = mt.t, num(m.group(1).replace("up to ", ""))
    what = "Pokémon or Basic Energy card" if m.group(2) else "Basic Energy card"
    got = choose_cards(mt, p, retrieve_cards(mt, p, m, card), n, f"Choose a {what} from your discard pile to put into your hand",
                       exact=not m.group(1).startswith("up to"))
    if got:
        with t.step(f"{t.names[p]} puts {', '.join(mt.name(x) for x in got)} from their discard pile into their hand.", p):
            for x in got:
                t.move(x, "hand")


class _Trade:
    """'Trade N of the other cards in your hand for (up to) M basic Energy cards from your discard pile' (Base Set
    Energy Retrieval base1-81, ptcg#46; Super Energy Retrieval) as the discard cost and the retrieve it is."""
    def __init__(self, m, part):
        self.m, self.part = m, part

    def group(self, i):
        if self.part == "cost":
            return self.m.group(1) if i == 1 else None
        return {1: self.m.group(2), 2: None}[i]


def trade_worth(mt, p, m, card):
    paid, got = cost_worth(mt, p, _Trade(m, "cost"), card), retrieve_worth(mt, p, _Trade(m, "get"), card)
    return None if paid is None or got is None else paid + got


def do_trade(mt, p, m, card):
    do_cost(mt, p, _Trade(m, "cost"), card)
    do_retrieve(mt, p, _Trade(m, "get"), card)


def everyone_draws(mt, p, m):
    """-> (cards p draws, cards the opponent draws) after 'Each player shuffles their hand into their deck ...'."""
    if m.group(1):
        return int(m.group(1)), int(m.group(1))
    if m.group(2):
        return int(m.group(2)), int(m.group(3))
    return len(mt.t.zone(p, "prizes")), len(mt.t.zone(1 - p, "prizes"))


def everyone_worth(mt, p, m, card):
    mine, theirs = everyone_draws(mt, p, m)
    return less(less(draw_worth(mt, p, mine, 0), hand_left(mt, p, card) * 0.8), -0.5 * (len(mt.t.zone(1 - p, "hand")) - theirs))


def do_everyone_shuffle_draw(mt, p, m, card):
    """Judge (each player draws 4), Rocket's Admin. (each draws one per Prize card left), 'you draw 6, your opponent 2'."""
    mine, theirs = everyone_draws(mt, p, m)
    for q in (p, 1 - p):
        shuffle_hand(mt, q, card)
    for q, n in ((p, mine), (1 - p, theirs)):
        draw(mt, q, n)


def hand_trainers(mt, q, card):
    return [x for x in mt.t.zone(q, "hand") if x is not card and mt.raw(x).get("category") == "Trainer"]


def lass_worth(mt, p, m, card):
    """Worth it when it sends back more of the opponent's Trainer cards than of `p`'s own."""
    v = 0.4 * (len(hand_trainers(mt, 1 - p, card)) - len(hand_trainers(mt, p, card)))
    return v if v > 0 else None


def do_lass(mt, p, m, card):
    """Lass (base1-75): 'You and your opponent show each other your hands, then shuffle all the Trainer cards from your
    hands into your decks.'"""
    t = mt.t
    for q in (p, 1 - p):
        hand = [x for x in t.zone(q, "hand") if x is not card]
        with t.step(f"{t.names[q]} shows their hand: {', '.join(mt.name(x) for x in hand) or 'no cards'}.", p):
            pass
    for q in (p, 1 - p):
        back = hand_trainers(mt, q, card)
        with t.step(f"{t.names[q]} shuffles {', '.join(mt.name(x) for x in back) or 'no Trainer cards'} into their deck.", p):
            for x in back:
                t.move(x, "deck")
            t.shuffle(q)


ZERO = lambda *a: 0.0


def last_can(mt, p, m, card):
    """'Only when it is the last card in your hand' (Cassiopeia)."""
    return all(x is card for x in mt.t.zone(p, "hand"))


def do_last(mt, p, m, card):
    pass


def num(s):
    """'a'/'an' -> 1, else the number."""
    return 1 if s in ("a", "an") else int(s)


HEAL_WHO = r"(1 of your Pokémon|your Active Pokémon|this Pokémon|each of your Pokémon)"


def heal_damaged(mt, p, m, card):
    """The Pokémon a heal piece may heal that have damage on them."""
    t, who = mt.t, m.group(2)
    cands = [card] if who == "this Pokémon" else t.zone(p, "active") if who == "your Active Pokémon" else t.zone(p, "active") + t.zone(p, "bench")
    return [y for y in cands if y.marks > 0]


def heal_worth(mt, p, m, card):
    n, ds = mt.healing(int(m.group(1))), heal_damaged(mt, p, m, card)
    if not ds:
        return None
    healed = [min(n, y.marks) for y in ds]
    return (sum(healed) if m.group(2) == "each of your Pokémon" else max(healed)) / 30


def do_heal(mt, p, m, card):
    """'Heal N damage from 1 of your Pokémon' (Fermented Juice, Potion), your Active, this Pokémon or each of yours."""
    t, n, ds = mt.t, mt.healing(int(m.group(1))), heal_damaged(mt, p, m, card)
    if m.group(2) == "1 of your Pokémon" and ds:
        ds = [pick_in_play(mt, p, ds, "Choose your Pokémon to heal", "Heal", max(ds, key=lambda y: (min(n, y.marks), y.zone == "active")))]
    for y in ds:
        with t.step(f"{t.names[p]} heals {min(n, y.marks)} damage from {mt.name(y)}.", p):
            t.mark(y, max(0, y.marks - n))


class _Counters:
    """'Remove (up to) N damage counters from 1 of your Pokémon' as the heal it is: N0 damage (Potion base1-94, ptcg#43)."""
    def __init__(self, m):
        self.m = m

    def group(self, i):
        if i == 1:
            return str(10 * num(self.m.group(1)))
        return "each of your Pokémon" if self.m.group(2).startswith("each") else self.m.group(2)


def counters_worth(mt, p, m, card):
    return heal_worth(mt, p, _Counters(m), card)


def do_heal_counters(mt, p, m, card):
    do_heal(mt, p, _Counters(m), card)


def self_damage_can(mt, p, m, card):
    return card.marks + 10 * num(m.group(1)) < mt.hp(card)


def do_self_damage(mt, p, m, card):
    """'put N damage counters on this Pokémon. If you do, ...' (Roaring Resolve, Scar Charge, Zooming Draw): a cost, paid
    first; not when it would Knock this Pokémon Out."""
    t, n = mt.t, num(m.group(1))
    with t.step(f"{t.names[p]} puts {mt.plural(n, 'damage counter')} on {mt.name(card)}.", p):
        t.mark(card, card.marks + 10 * n)


def self_ko_worth(mt, p, m, card):
    """'If you use this Ability, this Pokémon is Knocked Out': the Prize cards it gives away, and the Pokémon itself."""
    from .battle import prize_value
    return -3.0 * prize_value(mt.raw(card)) - 1.0


def do_self_ko(mt, p, m, card):
    """'If you use this Ability, this Pokémon is Knocked Out' (Cursed Blast, Dusknoir sv06.5-020): the other side takes its
    Prize cards; not once the Ability's damage counters have ended the game."""
    if mt.t.winner is None and card.zone in ("active", "bench"):
        mt.knock_out(1 - p, card)


def played_this_turn(mt, p, m, card):
    return (p, m.group(1)) in getattr(mt, "played_now", {}).get(mt.t.turn, set())


def lost_last_turn(mt, p, m, card):
    """Whether any of `p`'s Pokémon were Knocked Out in the turn before this one (the opponent's)."""
    return mt.t.turn - 1 in mt.knocked_out_on.get(p, set())


def first_of_its_name(mt, p, m, card):
    """Whether `p` has used no Ability named m.group(1) this turn ("You can't use more than 1 Flip the Script Ability
    each turn": a second Fezandipiti ex can't draw again)."""
    return (p, m.group(1)) not in getattr(mt, "abilities_now", {}).get(mt.t.turn, set())


def have_in_play(mt, p, m, card):
    names = {mt.name(y) for y in mt.t.zone(p, "active") + mt.t.zone(p, "bench")}
    return all(n in names for n in m.group(1).split(" and "))


# An Ability's condition ("Once during your turn, if <it>, you may ..."), read as a sentence of its own: (pattern, the
# rule's test, why it's greyed). Nothing to do when used; ability_plan turns the condition into the sentence.
CONDS = [
    (r"This Pokémon is on your Bench\.", lambda mt, p, m, c: c.zone == "bench", lambda m: "Only while it's on your Bench"),
    (r"This Pokémon is in the Active Spot\.", lambda mt, p, m, c: c.zone == "active", lambda m: "Only while it's in the Active Spot"),
    (r"You played (.+?) from your hand this turn\.", played_this_turn, lambda m: f"Only in a turn you played {m.group(1)} from your hand"),
    (r"You have ([A-Z][^,{]*?) in play\.", have_in_play, lambda m: f"Needs {m.group(1)} in play"),
    (r"A Stadium is in play\.", lambda mt, p, m, c: mt.stadium() is not None, lambda m: "Needs a Stadium in play"),
    # Flip the Script (Fezandipiti ex sv06.5-038, ptcg#76), Dance of Tribute, Trump Card, Plus and Minus Charge
    (r"Any of your Pokémon were Knocked Out during your opponent['’]s last turn\.", lost_last_turn,
     lambda m: "Only in the turn after one of your Pokémon was Knocked Out"),
    (r"You can['’]t use more than 1 (.+?) Ability each turn\.", first_of_its_name,
     lambda m: f"You already used {m.group(1)} this turn"),
    (r"You have no cards in your hand\.", lambda mt, p, m, c: not [x for x in mt.t.zone(p, "hand") if x is not c],
     lambda m: "Only when you have no cards in your hand"),
    (r"(?:You can (?:use|play) this card only if y|Y)our opponent has (\d+) or fewer Prize cards remaining\.",     # Roxanne
     lambda mt, p, m, c: len(mt.t.zone(1 - p, "prizes")) <= int(m.group(1)), lambda m: f"Only when your opponent has {m.group(1)} or fewer Prize cards left"),
]
CONDS = [(pat, test, why, (lambda: lambda mt, p, m, card: None)()) for pat, test, why in CONDS]     # a do of its own each, for CAN


SEARCH = r"Search your deck for (up to (\d+)|a|an) (.+?)"
HAND_SEARCH = (r"(?:Search|Flip a coin\. If heads, search) your deck for (up to (\d+)|a|an) (.+?)"
               r"(?P<reveal>, reveal (?:it|them),)? and put (?:it|them) into your hand\. Then, shuffle your deck\.")
# "During this turn, attacks used by your Pokémon do 40 more damage to your opponent's Active Pokémon ex (before applying
# Weakness and Resistance)." (Black Belt's Training sv09-143; Premium Power Pro's "your {F} Pokémon", Gladion's Final Battle's
# "your Pokémon that don't have a Rule Box"): group 1 whose attacks, 2 how much, 3 " ex" (only to their ex)
BOOST = (rf"During this turn, attacks used by your (Pokémon that don't have a Rule Box|\{{[{SYMBOLS}]\}} Pokémon|Pokémon) do (\d+) more "
         r"damage to your opponent's Active Pokémon( ex)? \(before applying Weakness and Resistance\)\.")


def boost_holds(mt, m, attacker, defender):
    who = m.group(1)
    if who.startswith("{") and who[1] not in {TYPE_SYMBOL.get(y) for y in mt.raw(attacker).get("types") or []}:
        return False
    if who.endswith("Rule Box") and RULE_BOX.search(mt.name(attacker)):
        return False
    return defender is not None and defender.zone == "active" and (not m.group(3) or bool(re.search(r"\bex$", mt.name(defender))))


def boost_worth(mt, p, m, card):
    a, d = (mt.t.zone(p, "active") or [None])[0], (mt.t.zone(1 - p, "active") or [None])[0]
    if p in mt.t.humans:
        return 0.0
    return int(m.group(2)) / 30 if a is not None and mt.payable(a) and boost_holds(mt, m, a, d) else None


def do_boost(mt, p, m, card):
    if not hasattr(mt, "boosts"):
        mt.boosts = {}
    mt.boosts.setdefault(p, []).append((mt.t.turn, m))


EX_SHIELD = "Protected from Pokémon ex"


def ex_shield_worth(mt, p, m, card):
    if not mt.t.zone(p, "active") and not mt.t.zone(p, "bench"):
        return None
    return 5 if any(mt.active_is(x, "Pokémon ex") for x in mt.t.zone(1 - p, "active")) else 0


def do_ex_shield(mt, p, m, card):
    t = mt.t
    targets = t.zone(p, "active") + t.zone(p, "bench")
    x = pick_in_play(mt, p, targets, "Choose a Pokémon to protect from Pokémon ex", "Protect", targets[0])
    with t.step(f"{mt.name(card)} protects {mt.name(x)} from attacks by Pokémon ex next turn.", p):
        x.state["ex_shield"] = t.turn + 1
        t.looks[EX_SHIELD] = "shield"
        t.tag(x, x.tags + [EX_SHIELD])


EFFECTS = [  # (pattern, worth, do, played just before attacking)
    (r"You can (?:use|play) this card only if you discard (another card|\d+ other cards) from your hand\.", cost_worth, do_cost, False),
    (r"You can (?:use|play) this card only when it is the last card in your hand\.", lambda mt, p, m, c: 0.0 if last_can(mt, p, m, c) else None,
     do_last, False),
    (r"You must discard (a|an|\d+) (.+?) from (your hand|this Pokémon) in order to use this Ability\.", ability_cost_worth, do_ability_cost, False),
    (rf"Discard (an) (Energy card) from (your hand) in order to draw cards until you have as many cards "
     rf"in your hand as you have \{{([{SYMBOLS}])\}} Pokémon in play\.", type_draw_worth, do_type_draw, False),
    (r"Draw cards until you have (?:exactly )?(\d+) cards in your hand\.", lambda mt, p, m, c: draw_worth(mt, p, until_n(mt, p, m), 0) if until_n(mt, p, m) > 0 else None,
     do_until, False),
    (rf"This Pokémon has any \{{([{SYMBOLS}])\}} Energy attached\.", lambda mt, p, m, c: 0.0 if has_energy(mt, c, m.group(1)) else None,
     do_need_energy, False),                   # an Ability's "if this Pokémon has any {D} Energy attached"
    (r"Move up to (\d+) damage counters from 1 of your Pokémon to 1 of your opponent's Pokémon\.", mover_worth, do_mover, False),
    (r"Move (up to )?(\d+) damage counters? from 1 of your opponent['’]s Pokémon to another of (?:their|his or her|your opponent['’]s) Pokémon\.",
     their_mover_worth, do_their_mover, False),     # Painful Spoons (Radiant Alakazam swsh12-059, ptcg#69)
    (r"Put (\d+|a) damage counters? on (1|2|3) of your opponent['’]s (Benched )?Pokémon\.", counters_on_worth, do_counters_on, False),
    (r"If you use this Ability, this Pokémon is Knocked Out\.", self_ko_worth, do_self_ko, False),
    (r"Put (\d+|a) damage counters? on this Pokémon\.", lambda mt, p, m, c: -num(m.group(1)) / 4 if self_damage_can(mt, p, m, c) else None,
     do_self_damage, False),                   # an Ability's "put N damage counters on this Pokémon. If you do, ..."
    (r"Choose 1 of your Pokémon in play\. During your opponent['’]s next turn, prevent all damage from and effects of attacks "
     r"done to that Pokémon by your opponent['’]s Pokémon ex\.", ex_shield_worth, do_ex_shield, True),
    *[(pat, lambda mt, p, m, c, test=test: 0.0 if test(mt, p, m, c) else None, do, False) for pat, test, _, do in CONDS],
    (rf"Heal (\d+) damage from {HEAL_WHO}\.", heal_worth, do_heal, False),
    (r"Remove (?:up to )?(\d+|a|an) damage counters? from (1 of your Pokémon|each of your Pokémon that has any damage counters on it)"
     r"(?: \(remove 1 damage counter if that Pokémon has only 1\))?\.", counters_worth, do_heal_counters, False),    # Potion (base1-94)
    (r"(Flip a coin\. If heads, )?(?:[Cc]hoose 1 Energy card attached to 1 of your opponent['’]s Pokémon and discard it|"
     r"[Dd]iscard an? (Special )?Energy attached to (1 of your opponent['’]s Pokémon|your opponent['’]s Active Pokémon))\.", opp_energy_worth, do_opp_energy, False),
    (r"Draw (a|\d+) cards?\.", lambda mt, p, m, c: draw_worth(mt, p, num(m.group(1)), hand_left(mt, p, c)), do_draw, False),
    (r"If your opponent has (\d+) or fewer Prize cards remaining, draw (\d+) more cards\.", ZERO, do_more, False),
    (r"Draw cards until you have (?:(\d+) more cards? in your hand than your opponent|the same number of cards in your hand as your opponent)\.",
     lambda mt, p, m, c: draw_worth(mt, p, n, hand_left(mt, p, c)) if (n := until_more_n(mt, p, m, c)) > 0 else None, do_until_more, False),
    (r"Each player shuffles (?:their|his or her) hand into (?:their|his or her) deck(?: and draws (\d+) cards|\. Then, you draw (\d+) cards, "
     r"and your opponent draws (\d+) cards|\. Then, each player draws a card for each of (?:their|his or her) remaining Prize cards)\.",
     everyone_worth, do_everyone_shuffle_draw, False),         # Judge, Rocket's Admin., Peonia-like "you draw 6, your opponent 2"
    (r"You and your opponent show each other your hands, then shuffle all the Trainer cards from your hands into your decks\.",
     lass_worth, do_lass, False),                                                                    # Lass (base1-75)
    (r"Trade (\d+) of the other cards in your hand for (up to \d+|\d+) basic Energy cards from your discard pile\."
     r"(?: If you have fewer than \d+ basic Energy cards there, take all of them\.)?", trade_worth, do_trade, False),    # Energy Retrieval (base1-81)
    (r"Put (a|\d+|up to \d+) (Pokémon or a )?[Bb]asic Energy cards? from your discard pile into your hand\."
     r"(?: \(You can't choose a card you discarded with the effect of this card\.\))?", retrieve_worth, do_retrieve, False),
    (r"Discard the top (?:(?P<count>\d+) )?cards? of your deck\.",
     lambda mt, p, m, c: mt.self_mill_worth(p, int(m["count"] or 1)),
     lambda mt, p, m, c: mt.mill(p, m, mt.name(c)), False),
    (r"Discard your hand and draw (\d+) cards\.",
     lambda mt, p, m, c: less(draw_worth(mt, p, int(m.group(1)), 0), sum(need(mt, p, x) for x in mt.t.zone(p, "hand") if x is not c) / 4),
     do_discard_hand_draw, False),
    (r"Shuffle your hand into your deck\. Then, draw (\d+) cards\.(?: If you have exactly (\d+) Prize cards remaining, draw (\d+) cards instead\.)?",
     lambda mt, p, m, c: less(draw_worth(mt, p, shuffle_draw_n(mt, p, m), 0), hand_left(mt, p, c) * 0.8), do_shuffle_hand_draw, False),
    (r"(?:(Shuffle your hand into your deck)(?:\. Then, f|\. F| and f)|F)lip a coin\. If heads, draw (a|\d+) (?:more )?cards?\.(?: If tails, "
     r"draw (a|\d+) (?:more )?cards?\.)?", flip_draw_worth, do_flip_draw, False),
     # Drasna sv08-173, Gambler, Professor Birch's Observations (hand shuffled first); Picnicker, Roller Skates, Bug Catcher's "more"
    (rf"Attach (?P<optional>up to )?(?P<number>a|an|\d+) (?P<energy>(?:Basic(?: \{{[{SYMBOLS}]\}})? |[A-Z][\w-]+ )?Energy) "
     r"cards? from your discard pile to this Pokémon\.", discard_attach_worth, do_discard_attach, False),
    (r"Have your opponent reveal their hand and you put any number of Basic Pokémon you find there onto their Bench\.",
     lambda mt, p, m, card: 1 if mt.t.zone(1 - p, "hand") else None, invite_basics, False),
    (SEARCH + r" and put (?:it|them) onto your Bench\. Then, shuffle your deck\.", bench_worth, do_bench, False),
    (TWO_SEARCH, two_search_worth, do_two_search, False),     # before SEARCH, which would read "X and a Y" as one kind
    (r"Choose 1 of your Basic Pokémon in play\. If you have a Stage 2 card in your hand that evolves from that Pokémon, "
     r"put that card onto the Basic Pokémon to evolve it, skipping the Stage 1\. You can['’]t use this card during your first turn "
     r"or on a Basic Pokémon that was put into play this turn\.", hand_evolution_worth, do_hand_evolution, False),
    (r"Choose a card in your hand that evolves from this Pokémon and put it onto this Pokémon to evolve it\. "
     r"If you do, place (?P<counters>\d+) damage counters on the Pokémon you evolved in this way\. "
     r"You can['’]t use this Ability during your first turn\.", hand_evolution_worth, do_hand_evolution, False),
    (r"This Pokémon['’]s remaining HP is (?P<hp>\d+) or less\. Search your deck for an? (?P<names>[^.,]+?) "
     r"and put it onto this (?P<base>[^.,]+?) to evolve it\. Then, shuffle your deck\.",
     named_evolution_worth, do_named_evolution, False),
    (HAND_SEARCH, hand_worth, do_hand, False),
    (SEARCH + r" and attach (?:it|them) to this Pokémon\. Then, shuffle your deck\.", attach_self_worth, do_attach_self, False),     # Abilities
    (rf"Attach (a|up to \d+) (Basic )?\{{([{SYMBOLS}])\}} Energy cards? from your hand to this Pokémon\.", hand_attach_worth, do_hand_attach,
     False),                                   # Abilities: Battle-Hardened (as it's benched), Fiery Flapping
    (r"If you attached Energy to a Pokémon in this way, draw (a|\d+) cards?\.", ZERO, do_draw_if_attached, False),     # Teal Dance
    (HAND_ATTACH_TO, hand_attach_to_worth, do_hand_attach_to, False),
    (r"Look at the top (?P<top>\d+) cards of your deck and attach any number of Basic Energy cards you find there "
     r"to your (?:(?P<kind>Dragon|Grass|Fire|Water|Lightning|Psychic|Fighting|Darkness|Metal|Fairy|Colorless) )?Pokémon "
     r"in any way you like\. Shuffle the other cards back into your deck\.", top_energy_worth, top_energy, False),
    (rf"Choose up to (?P<limit>\d+) of your (?:(?P<bench>Benched)|(?P<kind>\{{[{SYMBOLS}]\}})) Pokémon\. "
     rf"For each of those Pokémon, search your deck for a Basic \{{(?P<energy>[{SYMBOLS}])\}} Energy card and attach it to that Pokémon\. "
     r"Then, shuffle your deck\.(?P<poison> If you attached Energy to your Active Pokémon in this way, it is now Poisoned\.)?",
     targeted_energy_worth, targeted_energy, False),
    (r"Look at the top (\d+) cards of your deck and put (\d+) of them into your hand\. Shuffle the other cards and put them on the bottom of your deck\.",
     look_worth, do_look, False),
    (LOOK_FOR, look_for_worth, do_look_for, False),
    (rf"Look at the top (\d+) cards of your deck and attach up to (\d+) Basic \{{([{SYMBOLS}])\}} Energy cards you find there to your Benched "
     r"\{\3\} Pokémon in any way you like\. Shuffle the other cards back into your deck\.", generator_worth, do_generator, False),
    (r"(?:If you do, s|S)witch (?:your Active Pokémon with 1 of your Benched Pokémon|1 of your (?:own )?Benched Pokémon with your Active "
     r"Pokémon|1 of your Active Pokémon with 1 of your Benched Pokémon)\.", switch_worth, do_switch, True),    # Switch (base1-95), Guzma
    (EVOLVE_SEARCH, evolve_search_worth, do_evolve_search, False),
    (r"Switch in 1 of your opponent['’]s Benched Pokémon to the Active Spot\.|Switch 1 of your opponent['’]s Benched Pokémon with (?:their|his or "
     r"her) Active Pokémon\.|Choose 1 of your opponent['’]s Benched Pokémon and switch it with (?:their|his or her) Active Pokémon\.",   # Gust of Wind (base1-93)
     gust_worth, do_gust, True),
    (r"Flip a coin\. If heads, choose 1 of your opponent['’]s Benched Pokémon,? and switch it with (?:(?:their|his or her|your opponent['’]s) "
     r"Active Pokémon|1 of the Defending Pokémon)\.(?: Your opponent chooses the Defending Pokémon to switch\.)?"
     r"|Choose 1 of your opponent['’]s Benched Pokémon\. Flip a coin\. If heads, switch that Pokémon with the Defending Pokémon\."
     r"|Flip a coin\. If heads, switch 1 of your opponent['’]s Benched Pokémon with (?:their|his or her) Active Pokémon\."
     r"|Flip a coin\. If heads, switch in 1 of your opponent['’]s Benched Pokémon to the Active Spot\.",
     lambda mt, p, m, c: (w := gust_worth(mt, p, m, c)) and w / 2, do_flip_gust, True),     # Pokémon Reversal, Pokémon Catcher
    (r"Switch out your opponent's Active Pokémon to the Bench\. \(Your opponent chooses the new Active Pokémon\.\)"     # Ryme, Sabrina
     r"|Your opponent switches (?:their|his or her) Active Pokémon with 1 of (?:their|his or her) Benched Pokémon\.", ZERO, do_switch_out, False),  # Repel, Pokémon Circulator
    (r"Each player switches (?:their|his or her) Active Pokémon with 1 of (?:their|his or her) Benched Pokémon\. \(?Your opponent switches first\.\)?"
     r"(?: \(?If a player does not have a Benched Pokémon, (?:they|he or she|that player) (?:don|doesn)['’]t switch Pokémon\.\))?"
     r"|Your opponent switches (?:1 of his or her Defending Pokémon|the Defending Pokémon) with 1 of his or her Benched Pokémon, if any[.;] "
     r"(?:You|then you) switch (?:1 of your|your) Active Pokémon with 1 of your Benched Pokémon, if any\."
     r"|If your opponent has any Benched Pokémon, he or she chooses 1 of them and switches it with his or her Active Pokémon, then, if you "
     r"have any Benched Pokémon, you switch 1 of them with your Active Pokémon\.",
     switch_worth, do_escape_rope, True),     # Escape Rope (swsh5-125, ptcg#66), Warp Point
    (r"Shuffle up to (\d+) in any combination of Pokémon and Basic Energy cards from your discard pile into your deck\.", rod_worth, do_rod, False),
    (r"Your opponent discards cards from their hand until they have (\d+) cards in their hand\.", trim_worth, do_trim, False),
    (BOOST, boost_worth, do_boost, True),
    # PlusPower's older wordings as the same boost (BW's "your Pokémon's attacks", Base Set's attached to the Active and
    # discarded at the turn's end: discarded at once here, its 10 added before Weakness and Resistance; ptcg#49)
    (r"During this turn, your (Pokémon)[’']s attacks do (\d+) more damage to the Active Pokémon \(before applying Weakness and Resistance\)\.()",
     boost_worth, do_boost, True),
    (r"Attach \S+ to your Active (Pokémon)\. At the end of your turn, discard \S+\. If this Pokémon's attack does damage to the Defending "
     r"Pokémon \(after applying Weakness and Resistance\), the attack does (\d+) more damage to the Defending Pokémon\.()", boost_worth, do_boost, True),
]
EFFECTS = [(re.compile(pat), worth, do, late) for pat, worth, do, late in EFFECTS]

TOOLS = [  # (pattern, kind, ...): HP, damage or protection a Tool gives the Pokémon it's attached to
    # HP, only for the Pokémon "who" names: none (Hero's Cape), Basic (Bravery Charm), Stage 1 or 2 (Bodybuilding Dumbbells),
    # Ancient or Future (Ancient Booster Energy Capsule sv04-159, ptcg#74), a type (Leaf Cape), an owner's (Cynthia's Power
    # Weight); "immune": it also keeps Special Conditions off that Pokémon
    (re.compile(r"The (?:(?P<who>Basic|Stage 1|Stage 2|Ancient|Future|\{[GRWLPFDMY]\}|[A-Z]\w*'s) )?"
                r"Pokémon this card is attached to gets \+(?P<hp>\d+) HP"
                r"(?P<immune>, recovers from all Special Conditions, and can't be affected by any Special Conditions)?\."), "hp"),
    (re.compile(r"The Pokémon this card is attached to can't be affected by any Special Conditions\."
                r"(?: \(Remove any Special Conditions affecting that Pokémon\.\))?"), "immune"),     # Sparkling Robe
    (re.compile(r"Attacks used by the (?P<owner>[A-Z][\w-]*['’]s) Pokémon this card is attached to cost (?P<cost>(?:\{C\})+) "
                r"less and do (?P<bonus>\d+) more damage to your opponent['’]s Active Pokémon "
                r"\(before applying Weakness and Resistance\)\."), "choice band"),
    (re.compile(r"Attacks used by the Poisoned Pokémon this card is attached to do (\d+) more damage to your opponent['’]s "
                r"Active Pokémon \(before applying Weakness and Resistance\)\."), "poison damage"),
    (re.compile(r"If the (?:Fire|\{R\}) Pokémon this card is attached to is in the Active Spot and is damaged by an opponent['’]s "
                r"attack \(even if it is Knocked Out\), the Attacking Pokémon is now Burned\."), "scarf"),
    (re.compile(r"Attacks used by the Pokémon this card is attached to do (\d+) more damage to your opponent's Active Pokémon ex "
                r"\(before applying Weakness and Resistance\)\."), "ex damage"),
]

# Stadiums that change the Retreat Cost of the Pokémon in play it names (Beach Court sv01-167, ptcg#32: "each Basic Pokémon in
# play (both yours and your opponent's) is {C} less"); who: Basic, a type (non-), an owner ("N's"), one name ("Psyduck")
_WHO = (r"(?P<basic>Basic )?(?:(?P<non>non-)?(?:\{(?P<sym>[GRWLPFDMY])\}|(?P<type>Grass|Fire|Water|Lightning|Psychic|Fighting|Darkness|"
        r"Metal|Fairy|Dragon)) )?(?:(?P<owner>[A-Z]\w*['’]s) )?Pokémon|(?P<name>[A-Z]\w+)")
RETREAT_STADIUM = re.compile(rf"The Retreat Cost of each (?:{_WHO}) in play(?: \(both yours and your opponent['’]s\))? is "
                             r"(?P<n>(?:\{C\}|Colorless)+|\d+) (?P<how>less|more)\.")
RETREAT_NONE_STADIUM = re.compile(rf"(?:{_WHO}) in play \(both yours and your opponent['’]s\) have no Retreat Cost\.")

# Damage counters on each Basic Pokémon put onto a Bench (Gapejaw Bog swsh10-142, Team Magma's Secret Base, Miasma Valley:
# from the hand; Risky Ruins me01-127: from anywhere, during that player's turn); older printings open with the Stadium rules
BENCH_TOLL = re.compile(r"(?:This card stays in play when you play it\. Discard this card if another Stadium card comes into play\. If "
                        r"another card with the same name is in play, you can't play this card\. )?"
                        r"Whenever (?:either|any) player puts a Basic (?:(?P<non>non-)?\{(?P<sym>[GRWLPFDMY])\} )?Pokémon"
                        r"(?: \((?:except for|excluding) (?P<exempt>[^)]+) Pokémon\))? (?P<hand>from (?:their|his or her) hand )?"
                        r"onto (?:their|his or her) Bench(?: during their turn)?, (?:put|place) (?P<n>\d+) damage counters? on that Pokémon\.")

STADIUMS = [  # (pattern, kind): what a Stadium in play lets each player do on their turn (a move the Match offers), or
    # what it does by being in play: "retreat" (Match.retreat_cost), "bench-toll" (Match.apply_bench_toll)
    (re.compile(r"Once during each player's turn, that player may put a card from their hand on top of their deck\."), "topdeck"),
    (re.compile(r"You can put this card into play only if you discard a Prism Tower in play, and you can put this card into play "
                r"during the same turn you play Prism Tower\.\s+Each Mega Floette ex in play \(both yours and your opponent['’]s\) "
                r"gets \+150 HP\."), "ange"),
    (RETREAT_STADIUM, "retreat"), (RETREAT_NONE_STADIUM, "retreat"), (BENCH_TOLL, "bench-toll"),
]


def bench_toll(raw, mon, from_hand):
    """The damage counters Stadium `raw` in play puts on Pokémon `mon` (its card) as it is put onto a Bench during a turn
    (`from_hand`: from the hand, else from elsewhere, e.g. the deck), or 0."""
    m = BENCH_TOLL.fullmatch((raw.get("effect") or "").strip())
    if not m or mon.get("stage") != "Basic" or m["hand"] and not from_hand:
        return 0
    if not _is_named_type(m, mon) or m["exempt"] and _is_exempt(m["exempt"], mon):
        return 0
    return int(m["n"])


def _is_named_type(m, mon):
    """Whether `mon` is of the type BENCH_TOLL match `m` names: "Basic {D}", "Basic non-{D}", or any type when it names none."""
    if not m["sym"]:
        return True
    has_type = SYMBOL_TYPE.get(m["sym"]) in (mon.get("types") or [])
    return not has_type if m["non"] else has_type


def _is_exempt(words, mon):
    """Whether `mon` is one of "<words> Pokémon", each part a type ("Grass or Psychic") or a name part ("Team Magma")."""
    types, name = mon.get("types") or [], mon.get("name") or ""
    return any(k in types if k in SYMBOL_TYPE.values() else k in name for k in words.split(" or "))


def stadium_retreat(raw, mon):
    """What Stadium `raw` in play does to the Retreat Cost of Pokémon `mon` (its card): +N more, -N less, "none" (it has no
    Retreat Cost) or None (no change)."""
    text = (raw.get("effect") or "").strip()
    for pat in (RETREAT_STADIUM, RETREAT_NONE_STADIUM):
        if not (m := pat.fullmatch(text)):
            continue
        kind = SYMBOL_TYPE.get(m["sym"]) if m["sym"] else m["type"]
        name = mon.get("name") or ""
        if (m["basic"] and mon.get("stage") != "Basic" or kind and (kind in (mon.get("types") or [])) == bool(m["non"])
                or m["owner"] and not name.startswith(m["owner"].replace("’", "'") + " ") or m["name"] and name != m["name"]):
            return None
        if pat is RETREAT_NONE_STADIUM:
            return "none"
        n = int(m["n"]) if m["n"].isdigit() else m["n"].count("C")       # "{C}", "Colorless", "ColorlessColorless"
        return n if m["how"] == "more" else -n
    return None


STADIUM_ONCE = re.compile(r"Once during each player[’']s turn, (?:if ([^,]+), )?(?:that player|he or she|they) may (\w)(.*)", re.S)
YOU = [(r"\b(?:that player|he or she|they)\b(?! (?:played|discarded))", "you"), (r"\b(?:their|his or her)\b(?= (?:hand|deck|discard|Active|Benched|Bench|Pokémon|turn))", "your"),
       (r"\byou (shuffle|search|reveal|put|draw|discard|attach|heal|switch|look)(?:e?s)\b", r"you \1"), (r"\byou does\b", "you do"),
       (r"\byou has\b", "you have"), (r"\b(?:Then|If you do), you (shuffle|search|draw)\b", lambda m: m.group(0).replace("you ", ""))]


def stadium_plan(raw):
    """The plan (as `plan`) of a Stadium every player may use once a turn ("Once during each player's turn, [if ...,] that
    player may ...": Artazon, Turffield Stadium) when the rest, said to "you", is Trainer wording this app plays; else None."""
    m = STADIUM_ONCE.fullmatch((raw.get("effect") or "").strip())
    if not m:
        return None
    text = (f"{m.group(1)[:1].upper()}{m.group(1)[1:]}. " if m.group(1) else "") + m.group(2).upper() + m.group(3)
    for pat, to in YOU:
        text = re.sub(pat, to, text)
    text = re.sub(r"(?<=[.!] )you\b|^you\b", "You", text)
    if text == "Discard 2 cards from your hand in order to draw a card.":
        text = "You can use this card only if you discard 2 other cards from your hand. Draw a card."
    return plan({"id": f"{raw.get('id')}#stadium", "effect": text})


TRENCH_PAIRS = {"me06-098": "me06-099", "me06-099": "me06-098"}


def ai_plays_stadium(raw):
    """Whether the AI plays Stadium `raw`: including one that can prevent deck-out."""
    kind = stadium_kind(raw)
    if kind == "retreat":
        match = RETREAT_STADIUM.fullmatch(raw["effect"].strip())
        return not match or match["how"] == "less"
    return kind in ("use", "bench-toll", "topdeck", "ange", "trench")


def stadium_kind(raw):
    """The STADIUMS kind covering all of a Stadium's text ("use": one stadium_plan reads), or None if this app can't
    play it yet."""
    text = (raw.get("effect") or "").strip()
    if raw.get("id") in TRENCH_PAIRS:
        return "trench"
    return next((kind for pat, kind in STADIUMS if pat.fullmatch(text)), None) or ("use" if stadium_plan(raw) else None)


_plans = {}
_ANY_MT = type("AnyMatch", (), {"__getattr__": lambda self, k: (lambda *a: True)})()     # kind_test's reading only


def plan(raw):
    """[(effect, match)] covering all of a Trainer's text, or None if some of it isn't played."""
    key = raw.get("id")
    if key not in _plans:
        text, out = REMINDER.sub("", (raw.get("effect") or "")).strip(), []
        if raw.get("trainerType") == "Tool":
            out = [((pat, kind), m) for pat, kind in TOOLS if (m := pat.fullmatch(text))]
        else:
            while text:
                for eff in EFFECTS:
                    if m := eff[0].match(text):
                        out.append((eff, m))
                        text = text[m.end():].strip()
                        break
                else:
                    out = None
                    break
        if out and raw.get("trainerType") != "Tool" and any(reads_unknown_kind(eff, m) for eff, m in out):
            out = None
        _plans[key] = out or None
    return _plans[key]


def reads_unknown_kind(eff, m):
    """Whether the effect `eff` (matched as `m`) names a kind of card this app can't read yet: what a search finds, an
    Ability's cost, or the Energy and Pokémon a HAND_ATTACH_TO attaches."""
    if eff[2] in (do_hand, do_bench, do_attach_self, do_look_for):
        return kind_test(_ANY_MT, m.group(3)) is None
    if eff[2] is do_two_search:
        return any(kind_test(_ANY_MT, kind) is None for kind in two_search_kinds(m))
    if eff[2] is do_ability_cost:
        return kind_test(_ANY_MT, m.group(2)) is None
    if eff[2] is do_hand_attach_to:
        return not hand_attach_to_known(m)
    return False


ONCE = re.compile(r"(You must discard .+? in order to use this Ability\. )?Once during your turn(?: \(before your attack\))?, "
                  r"(?:if ([^,]+), )?you may (?:use this Ability\. )?(\w)(.*)", re.S)
SAME_COND = [(r"^this Pokémon is your Active Pokémon$", "this Pokémon is in the Active Spot"),
             (r"^(?:you have )?a Stadium (?:is )?in play$", "a Stadium is in play")]
SELF_DAMAGE = re.compile(r"^(Put (?:\d+|a) damage counters? on this Pokémon\.) If you do, (\w)")


def ability_plan(raw, i):
    """The plan (as `plan`) of the `i`th Ability on Pokémon `raw` when it is one a player uses ("Once during your turn,
    [if <a condition CONDS reads>,] you may ...") and the rest is Trainer wording this app plays (Tandem Unit, Miraidon ex
    sv01-081); else None. A condition is read as a sentence before the rest, a "put N damage counters on this Pokémon.
    If you do," as a cost."""
    ab = (raw.get("abilities") or [])[i]
    m = ONCE.fullmatch((ab.get("effect") or "").strip())
    if not m:
        return None
    cond = m.group(2) or ""
    for pat, to in SAME_COND:
        cond = re.sub(pat, to, cond)
    need = cond[:1].upper() + cond[1:] + ". " if cond else ""
    body = SELF_DAMAGE.sub(lambda k: f"{k.group(1)} {k.group(2).upper()}", m.group(3).upper() + m.group(4))
    return plan({"id": f"{raw.get('id')}#ability{i}", "effect": (m.group(1) or "") + need + body})


TRIGGER = re.compile(r"(?:Once during your turn, )?[Ww]hen you play this Pokémon from your hand (to evolve 1 of your Pokémon|onto your Bench)"
                     r"(?: during your turn)?, you may (?:use this Ability\. )?(\w)(.*)", re.S)


def trigger_plan(raw, i):
    """('evolve' or 'bench', plan) for the `i`th Ability on Pokémon `raw` when it fires as the Pokémon is played from the
    hand that way ("When you play this Pokémon from your hand to evolve 1 of your Pokémon during your turn, you may ...":
    Defiant Horn, Hop's Dubwool sv09-136) and the rest is Trainer wording this app plays; else None."""
    ab = (raw.get("abilities") or [])[i]
    m = TRIGGER.fullmatch((ab.get("effect") or "").strip())
    pl = m and plan({"id": f"{raw.get('id')}#trigger{i}", "effect": m.group(2).upper() + m.group(3)})
    return ("evolve" if "evolve" in m.group(1) else "bench", pl) if pl else None


def worth(mt, p, card, pl=None):
    """What playing this Item or Supporter (or using an Ability: its plan `pl`) is worth now; None if it can't be played."""
    total = 0.0
    for (_, w, _, _), m in (pl or plan(mt.raw(card))) or [(None, None)]:
        if w is None:
            return None
        v = w(mt, p, m, card)
        if v is None:
            return None
        total += v
    return total


# The pieces whose choice is still made for a person by the AI's rule (the rest ask them, or have nothing to choose);
# empty since Switch, Boss's Orders and Electric Generator ask (2026-12-21): a new one gets a note and a Report link
CHOSEN_FOR_YOU = {}

# What lets a person play a piece when the AI's worth (which also says when it's worth playing) would grey it: the rule
CAN = {do_need_energy: lambda mt, p, m, card: has_energy(mt, card, m.group(1)), do_mover: lambda mt, p, m, card: mover_plan(mt, p, m, card) is not None,
       do_their_mover: lambda mt, p, m, card: their_mover_plan(mt, p, m, card) is not None,
       do_counters_on: lambda mt, p, m, card: bool(counter_targets(mt, p, m, card)),
       do_ability_cost: lambda mt, p, m, card: len(ability_cost_cards(mt, p, m, card)) >= ability_cost_n(m),
       do_until: lambda mt, p, m, card: until_n(mt, p, m) > 0, do_switch: switch_can,
       do_escape_rope: escape_rope_can,
       do_self_damage: self_damage_can,
       do_heal: lambda mt, p, m, card: bool(heal_damaged(mt, p, m, card)), do_heal_counters: lambda mt, p, m, card: bool(heal_damaged(mt, p, _Counters(m), card)), do_opp_energy: lambda mt, p, m, card: bool(opp_energy_cards(mt, p, m)), do_trade: lambda mt, p, m, card: len([x for x in mt.t.zone(p, 'hand') if x is not card]) >= int(m.group(1)), **{do: test for _, test, _, do in CONDS}, do_gust: gust_can, do_flip_gust: gust_can, do_generator: generator_can, do_last: last_can}


# Why the rule stops it, shown on the greyed move
CAN_WHY = {do_need_energy: lambda m: f"Needs a {{{m.group(1)}}} Energy attached", do_mover: lambda m: "None of your Pokémon has damage counters",
           do_their_mover: lambda m: "None of your opponent's Pokémon has damage counters",
           do_counters_on: lambda m: "Your opponent has no Benched Pokémon" if m.group(3) else "Your opponent has no Pokémon in play",
           do_ability_cost: lambda m: f"Needs {m.group(1)} {m.group(2)} {'in your hand' if m.group(3) == 'your hand' else 'attached'} to discard",
           do_until: lambda m: f"You already have {m.group(1)} or more cards in your hand", do_switch: lambda m: "No Benched Pokémon to switch in",
           do_escape_rope: lambda m: "Neither player has a Benched Pokémon",
           do_gust: lambda m: "Your opponent has no Benched Pokémon", do_flip_gust: lambda m: "Your opponent has no Benched Pokémon",
           do_last: lambda m: "Only when it's the last card in your hand", do_self_damage: lambda m: "The damage counters would Knock it Out",
           do_heal_counters: lambda m: "None of your Pokémon has damage counters",
           do_opp_energy: lambda m: f"Your opponent's {'Active Pokémon has' if m.group(3) and 'Active' in m.group(3) else 'Pokémon have'} no {'Special ' if m.group(2) else ''}Energy attached",
           do_trade: lambda m: f"Needs {'another card' if m.group(1) == '1' else m.group(1) + ' other cards'} in your hand to trade",
           do_heal: lambda m: {"this Pokémon": "This Pokémon has", "your Active Pokémon": "Your Active Pokémon has"}.get(m.group(2), "None of your Pokémon has")
                              + (" no damage counters" if m.group(2) in ("this Pokémon", "your Active Pokémon") else " damage counters"),
           **{do: why for _, _, why, do in CONDS},
           do_generator: lambda m: f"No Benched {next((k for k, v in TYPE_SYMBOL.items() if v == m.group(3)), m.group(3))} Pokémon"}


def why_not(mt, p, card, pl=None):
    """Why a person may not play this Item or Supporter (or use an Ability: its plan `pl`) now (the rule's check where
    CAN has one, else `worth`'s: "Can't be played now"), or None if they may."""
    for (_, w, do, _), m in (pl or plan(mt.raw(card))) or [(None, None)]:
        if do in (do_gust, do_flip_gust) and mt.t.zone(1 - p, "bench") and not gust_can(mt, p, m, card):
            return "The opposing Pokémon are protected from this switch"
        if w is None:
            return "Can't be played now"
        if do in CAN:
            if not CAN[do](mt, p, m, card):
                return CAN_WHY[do](m)
        elif w(mt, p, m, card) is None:
            return "Can't be played now"
    return None


def playable(mt, p, card):
    return why_not(mt, p, card) is None


def auto_note(raw):
    """What playing this Trainer chooses for a person rather than asking them ('; '-joined), or None."""
    notes = [CHOSEN_FOR_YOU[eff[2]] for eff, _ in plan(raw) or [] if eff[2] in CHOSEN_FOR_YOU]
    return "; ".join(dict.fromkeys(notes)) or None


def is_late(raw):
    return any(eff[3] for eff, _ in plan(raw) or [])


def play(mt, p, card):
    t = mt.t
    with t.step(f"{t.names[p]} plays {mt.name(card)}.", p):
        t.move(card, "discard")
        t.played(card)
        t.reveal(card)
    mt.__dict__.setdefault("played_now", {}).setdefault(t.turn, set()).add((p, mt.name(card)))     # "if you played X this turn"
    for (_, _, do, _), m in plan(mt.raw(card)):
        do(mt, p, m, card)


def note_ability(mt, p, name):
    """`p` used an Ability named `name` this turn (for "You can't use more than 1 <name> Ability each turn")."""
    mt.__dict__.setdefault("abilities_now", {}).setdefault(mt.t.turn, set()).add((p, name))


def use_ability(mt, p, piece, i):
    """`piece` (in play) uses its `i`th Ability (see ability_plan)."""
    t = mt.t
    name = (mt.raw(piece).get('abilities') or [])[i].get('name')
    with t.step(f"{mt.name(piece)} uses {name}.", p):
        piece.state[f"ability{i}"] = t.turn
    note_ability(mt, p, name)
    for (_, _, do, _), m in ability_plan(mt.raw(piece), i):
        do(mt, p, m, piece)


def tool_effects(mt, piece):
    """(kind, match) for each Tool attached to `piece` that is played."""
    for x in piece.attached:
        if mt.raw(x).get("trainerType") == "Tool":
            for (_, kind), m in plan(mt.raw(x)) or []:
                yield kind, m


def tool_fits(mt, piece, who):
    """Whether Pokémon `piece` is one of the Pokémon an HP Tool's "who" names ("Basic", "{G}"), or any for None."""
    return kind_test(mt, f"{who} Pokémon" if who else "Pokémon")(piece)


def tool_why_not(mt, tool, piece):
    """Why `tool` (a Tool trainers.plan reads) can't go on `piece`, or None: a Pokémon holds one Tool, and an HP Tool goes
    only on the Pokémon its "who" names."""
    if any(mt.raw(x).get("trainerType") == "Tool" for x in piece.attached):
        return f"{mt.name(piece)} already has a Tool"
    misfit = next((m["who"] for (_, kind), m in plan(mt.raw(tool)) or []
                   if kind == "hp" and not tool_fits(mt, piece, m["who"])), None)
    return misfit and only_goes_on(misfit)


def only_goes_on(who):
    """'Only goes on a Grass Pokémon' for an HP Tool's "who" ("{G}")."""
    who = SYMBOL_TYPE.get(who.strip("{}"), who)
    return f"Only goes on {'an' if who[0] in 'AEIOU' else 'a'} {who} Pokémon"


def tool_hp(mt, piece):
    return sum(int(m["hp"]) for kind, m in tool_effects(mt, piece) if kind == "hp" and tool_fits(mt, piece, m["who"]))


def tool_immune(mt, piece):
    """Whether a Tool attached to `piece` keeps Special Conditions off it."""
    return any(kind == "immune" or (kind == "hp" and m["immune"] and tool_fits(mt, piece, m["who"]))
               for kind, m in tool_effects(mt, piece))


def band_fits(mt, piece, match):
    return mt.name(piece).replace("’", "'").startswith(match["owner"].replace("’", "'") + " ")


def choice_bands(mt, piece):
    return [m for kind, m in tool_effects(mt, piece) if kind == "choice band" and band_fits(mt, piece, m)]


def tool_damage(mt, attacker, defender):
    """More damage from the attacker's Tools and its player's Supporters this turn (BOOST)."""
    ex = re.search(r"\bex$", mt.name(defender))
    turn = [b for b in getattr(mt, "boosts", {}).get(attacker.owner, []) if b[0] == mt.t.turn]
    return (sum(int(m.group(1)) for kind, m in tool_effects(mt, attacker) if kind == "ex damage" and ex)
            + sum(int(m.group(1)) for kind, m in tool_effects(mt, attacker)
                  if kind == "poison damage" and "Poisoned" in attacker.tags and defender.zone == "active")
            + sum(int(m["bonus"]) for m in choice_bands(mt, attacker) if defender.zone == "active")
            + sum(int(m.group(2)) for _, m in turn if boost_holds(mt, m, attacker, defender)))


