"""Test battles: two decks played against each other by a simple AI, on the core's battle table.
Pure (no I/O): works on TCGdex card JSON.

Played: setup (7 cards, mulligans, Active and Bench, 6 Prize cards, a coin flip for who goes first), drawing,
benching Basic Pokémon, evolving, one Energy attachment a turn, retreating, attacking with Weakness and
Resistance, Knock Outs, Prize cards, and the three ways to win. Attack effects played: coin-flip damage,
"can't attack during your next turn", and discarding Energy from the attacker.
Not played yet: Trainers, Abilities, other attack effects, Special Conditions.

The AI is greedy: it attacks for a Knock Out if it can, otherwise for the most damage; it puts Energy where it
gets an attack ready soonest (the Active Pokémon first); it retreats when the Active Pokémon can't attack but
one on the Bench can."""

import re

from card_deck_tester.battle import BattleZone

from .rules import TYPE_SYMBOL, energy_provides
from .turns import can_pay

ZONES = [BattleZone("deck", "Deck", "pile", hidden=True, area="right", line=0),
         BattleZone("discard", "Discard pile", "pile", area="right", line=1),
         BattleZone("prizes", "Prize cards", "spread", hidden=True, area="left", line=0),
         BattleZone("active", "Active", "slot", line=0),
         BattleZone("bench", "Bench", "row", line=1),
         BattleZone("hand", "Hand", "hand", line=2)]
BENCH_SIZE = 5
PRIZES = 6
ALL_TYPES = set(TYPE_SYMBOL.values())
NUM = r"(\d+|a)"
LOCK = re.compile(r"During your next turn, this Pokémon can't (?:attack|use ([\w'’ -]+))\.")
DISCARD = re.compile(r"Discard (an|a|\d+|all) (?:(\w+) )?Energy from this Pokémon\.")
PLAYED = [re.compile(x) for x in (
    r"Flip a coin until you get tails\. This attack does \d+ (?:more )?damage for each heads\.",
    r"Flip a coin for each Energy attached to this Pokémon\. This attack does \d+ damage for each heads\.",
    r"Flip (?:\d+|a) coins?\. This attack does \d+ (?:more )?damage for each heads\.",
    r"Flip (?:a coin|\d+ coins)\. If (?:heads|both of them are heads|all of them are heads), this attack does \d+ more damage\.",
    r"Flip a coin\. If tails, this attack does nothing\.")] + [LOCK, DISCARD]


def coins(s):
    return 1 if s == "a" else int(s)


def attack_damage(attack, energy_count, flip):
    """Damage before Weakness and Resistance, flipping coins with `flip()` (True = heads)."""
    m = re.match(r"\d+", str(attack.get("damage") or ""))
    base = int(m.group()) if m else 0
    text = attack.get("effect") or ""
    if m2 := re.search(r"Flip a coin until you get tails\. This attack does (\d+) (more )?damage for each heads", text):
        heads = 0
        while heads < 20 and flip():
            heads += 1
        return (base if m2.group(2) else 0) + heads * int(m2.group(1))
    if m2 := re.search(r"Flip a coin for each Energy attached to this Pokémon\. This attack does (\d+) damage for each heads", text):
        return int(m2.group(1)) * sum(flip() for _ in range(energy_count))
    if m2 := re.search(rf"Flip {NUM} coins?\. This attack does (\d+) damage for each heads", text):
        return int(m2.group(2)) * sum(flip() for _ in range(coins(m2.group(1))))
    if m2 := re.search(rf"Flip {NUM} coins?\. This attack does (\d+) more damage for each heads", text):
        return base + int(m2.group(2)) * sum(flip() for _ in range(coins(m2.group(1))))
    if m2 := re.search(r"Flip (a coin|(\d+) coins)\. If (?:heads|both of them are heads|all of them are heads), this attack does (\d+) more damage", text):
        n = int(m2.group(2)) if m2.group(2) else 1
        return base + (int(m2.group(3)) if all([flip() for _ in range(n)]) else 0)
    if re.search(r"Flip a coin\. If tails, this attack does nothing", text):
        return base if flip() else 0
    return base


def effect_played(attack):
    """Whether all of the attack's text is played (see PLAYED)."""
    text = attack.get("effect") or ""
    for pattern in PLAYED:
        text = pattern.sub("", text)
    return not text.strip()


def expected_damage(attack, energy_count):
    return (attack_damage(attack, energy_count, lambda: True) + attack_damage(attack, energy_count, lambda: False)) / 2


def prize_value(raw):
    name = raw.get("name", "")
    if re.search(r"\b(ex|EX)$", name):
        return 3 if name.startswith("Mega ") else 2
    if re.search(r"\b(VMAX)$", name):
        return 3
    if re.search(r"\b(V|VSTAR|GX)$", name):
        return 2
    return 1


def missing(cost, energies):
    """How many more Energy (of the right types) the cost needs beyond `energies`."""
    for k in range(len(cost) + 1):
        if can_pay(cost, energies + [ALL_TYPES] * k):
            return k
    return len(cost)


class Match:
    def __init__(self, table, raws):
        self.t, self.raws = table, raws

    # --- Card facts ---------------------------------------------------------------------

    def raw(self, piece):
        return self.raws.get(piece.card.id) or {}

    def name(self, piece):
        return self.raw(piece).get("name") or piece.card.name

    def is_pokemon(self, piece):
        return self.raw(piece).get("category") == "Pokemon"

    def is_basic(self, piece):
        return self.is_pokemon(piece) and self.raw(piece).get("stage") == "Basic"

    def hp(self, piece):
        return int(self.raw(piece).get("hp") or 0)

    def energies(self, piece):
        return [energy_provides(self.raw(e)) for e in piece.attached if self.raw(e).get("category") == "Energy"]

    def attacks(self, piece):
        return self.raw(piece).get("attacks") or []

    def payable(self, piece):
        e = self.energies(piece)
        locked = piece.state.get("locked")       # (turn, attack name or None for every attack)
        return [a for a in self.attacks(piece) if can_pay(a.get("cost") or [], e)
                and not (locked and locked[0] == self.t.turn and locked[1] in (None, a.get("name")))]

    def ready_damage(self, piece):
        """The best expected damage it can do now (0 if no attack is paid for)."""
        n = len(self.energies(piece))
        return max((expected_damage(a, n) for a in self.payable(piece)), default=0)

    def best_attack_need(self, piece, extra=()):
        """(Energy still needed for its strongest attack, that attack's damage), with `extra` attached too."""
        e = self.energies(piece) + list(extra)
        best = None
        for a in self.attacks(piece):
            d = expected_damage(a, len(e))
            if d and (best is None or d > best[1]):
                best = (missing(a.get("cost") or [], e), d)
        return best or (99, 0)

    def adjusted(self, damage, attacker, defender):
        types = set(self.raw(attacker).get("types") or [])
        out = damage
        if damage and any(w.get("type") in types for w in self.raw(defender).get("weaknesses") or []):
            out *= 2
        if damage and any(r.get("type") in types for r in self.raw(defender).get("resistances") or []):
            out = max(0, out - 30)
        return out

    def plural(self, n, word):
        return f"{n} {word}{'' if n == 1 else 's'}"

    # --- The game ----------------------------------------------------------------------

    def play(self):
        t = self.t
        for p in (0, 1):
            t.shuffle(p)
        with t.step(f"Coin flip: heads, {t.names[0]} goes first; tails, {t.names[1]} does."):
            first = 0 if t.flip("Who goes first") else 1
        mulligans = [0, 0]
        for p in (0, 1):
            if not any(self.is_basic(x) for x in t.zone(p, "deck")):
                return t.end(1 - p, f"{t.names[p]} has no Basic Pokémon, so {t.names[1 - p]} wins.")
            while True:
                with t.step(f"{t.names[p]} draws 7 cards.", p):
                    t.draw(p, 7)
                if any(self.is_basic(x) for x in t.zone(p, "hand")):
                    break
                mulligans[p] += 1
                with t.step(f"{t.names[p]} has no Basic Pokémon in hand: shuffles it back and draws again (mulligan).", p):
                    for x in list(t.zone(p, "hand")):
                        t.move(x, "deck")
                    t.shuffle(p)
        for p in (0, 1):
            if mulligans[1 - p]:
                with t.step(f"{t.names[p]} draws {self.plural(mulligans[1 - p], 'card')} for {t.names[1 - p]}'s mulligans.", p):
                    t.draw(p, mulligans[1 - p])
        for p in (0, 1):
            basics = sorted((x for x in t.zone(p, "hand") if self.is_basic(x)), key=self.setup_rank)
            with t.step(f"{t.names[p]} puts {self.name(basics[0])} in the Active Spot.", p):
                t.move(basics[0], "active")
                basics[0].state["in"] = 0
            self.bench_basics(p, basics[1:])
            with t.step(f"{t.names[p]} sets aside {PRIZES} Prize cards.", p):
                t.draw(p, PRIZES, dst="prizes")
        p = first
        while True:
            t.next_turn(p)
            if not t.zone(p, "deck"):
                return t.end(1 - p, f"{t.names[p]} can't draw a card, so {t.names[1 - p]} wins.")
            with t.step(f"{t.names[p]} draws a card.", p):
                t.draw(p)
            self.bench_basics(p, [x for x in t.zone(p, "hand") if self.is_basic(x)])
            if t.turn > 2:
                self.evolve(p)
            self.attach_energy(p)
            self.retreat(p)
            if t.turn > 1 and self.attack(p):
                return
            p = 1 - p

    def after_effects(self, a, atk):
        """The attacker's own effects: discarding Energy from it, not attacking next turn."""
        t, text = self.t, atk.get("effect") or ""
        if m := DISCARD.search(text):
            kind = m.group(2)
            pool = [x for x in a.attached if self.raw(x).get("category") == "Energy"
                    and (not kind or TYPE_SYMBOL.get(kind, "?") in energy_provides(self.raw(x)))]
            n = len(pool) if m.group(1) == "all" else coins(m.group(1)) if m.group(1) != "an" else 1
            if pool[:n]:
                with t.step(f"{self.name(a)} discards {self.plural(len(pool[:n]), 'Energy')}.", a.owner):
                    for x in pool[:n]:
                        t.move(x, "discard")
        if m := LOCK.search(text):
            a.state["locked"] = (t.turn + 2, m.group(1))

    def setup_rank(self, piece):
        """Best Active to start with first: the cheapest attack, then the most HP."""
        cheapest = min((len(a.get("cost") or []) for a in self.attacks(piece)), default=9)
        return (cheapest, -self.hp(piece))

    def bench_basics(self, p, basics):
        t = self.t
        room = BENCH_SIZE - len(t.zone(p, "bench"))
        basics = basics[:max(0, room)]
        if not basics:
            return
        with t.step(f"{t.names[p]} benches {', '.join(self.name(x) for x in basics)}.", p):
            for x in basics:
                t.move(x, "bench")
                x.state["in"] = t.turn

    def evolve(self, p):
        t = self.t
        changed = True
        while changed:
            changed = False
            for pk in t.zone(p, "active") + t.zone(p, "bench"):
                if pk.state.get("in", 0) >= t.turn:
                    continue
                evo = next((x for x in t.zone(p, "hand") if self.is_pokemon(x)
                            and self.raw(x).get("evolveFrom") == self.name(pk)), None)
                if evo:
                    with t.step(f"{t.names[p]} evolves {self.name(pk)} into {self.name(evo)}.", p):
                        t.stack(evo, pk)
                        evo.state["in"] = t.turn
                    changed = True
                    break

    def attach_energy(self, p):
        t = self.t
        cards = [x for x in t.zone(p, "hand") if self.raw(x).get("category") == "Energy"]
        targets = t.zone(p, "active") + t.zone(p, "bench")
        if not cards or not targets:
            return
        best = None
        for e in cards:
            provides = energy_provides(self.raw(e))
            for pk in targets:
                before, dmg = self.best_attack_need(pk)
                after, _ = self.best_attack_need(pk, [provides])
                active = pk.zone == "active"
                score = (after < before, after == 0 and active, active, -after, dmg)
                if best is None or score > best[0]:
                    best = (score, e, pk)
        _, e, pk = best
        with t.step(f"{t.names[p]} attaches {self.name(e)} to {self.name(pk)}.", p):
            t.attach(e, pk)

    def retreat(self, p):
        t = self.t
        active, bench = t.zone(p, "active"), t.zone(p, "bench")
        if not active or not bench or self.ready_damage(active[0]):
            return
        cost = int(self.raw(active[0]).get("retreat") or 0)
        if len(self.energies(active[0])) < cost:
            return
        ready = max(bench, key=lambda x: (self.ready_damage(x), self.hp(x) - x.marks))
        if not self.ready_damage(ready):
            return
        a = active[0]
        paid = f" (discarding {self.plural(cost, 'Energy')})" if cost else ""
        with t.step(f"{t.names[p]} retreats {self.name(a)}{paid} and sends out {self.name(ready)}.", p):
            for e in [x for x in a.attached if self.raw(x).get("category") == "Energy"][:cost]:
                t.move(e, "discard")
            t.swap(a, ready)

    def attack(self, p):
        """-> True if the game ended."""
        t = self.t
        o = 1 - p
        if not t.zone(p, "active") or not t.zone(o, "active"):
            return False
        a, d = t.zone(p, "active")[0], t.zone(o, "active")[0]
        n = len(self.energies(a))
        left = self.hp(d) - d.marks
        choices = []
        for atk in self.payable(a):
            low = self.adjusted(attack_damage(atk, n, lambda: False), a, d)
            avg = self.adjusted(expected_damage(atk, n), a, d)
            choices.append(((low >= left, avg), atk))
        choices = [c for c in choices if c[0][1] > 0]
        if not choices:
            return False
        atk = max(choices, key=lambda c: c[0])[1]
        with t.step(f"{self.name(a)} uses {atk.get('name')}", p):
            t.hit(a, d)
            dmg = self.adjusted(attack_damage(atk, n, lambda: t.flip(atk.get("name", ""))), a, d)
            note = "" if effect_played(atk) else " (its other effect isn't played yet)"
            with t.step(f"for {dmg} damage{note}."):
                if dmg:
                    t.mark(d, d.marks + dmg)
            self.after_effects(a, atk)
        if d.marks < self.hp(d):
            return False
        prizes = prize_value(self.raw(d))
        with t.step(f"{self.name(d)} is Knocked Out.", o):
            t.move(d, "discard", spill=True)
        with t.step(f"{t.names[p]} takes {self.plural(prizes, 'Prize card')}.", p):
            t.draw(p, prizes, src="prizes", dst="hand")
        if not t.zone(p, "prizes"):
            t.end(p, f"{t.names[p]} took all their Prize cards and wins.")
            return True
        bench = t.zone(o, "bench")
        if not bench:
            t.end(p, f"{t.names[o]} has no Pokémon left in play, so {t.names[p]} wins.")
            return True
        nxt = max(bench, key=lambda x: (self.ready_damage(x), self.hp(x) - x.marks))
        with t.step(f"{t.names[o]} sends out {self.name(nxt)}.", o):
            t.move(nxt, "active")
        return False
