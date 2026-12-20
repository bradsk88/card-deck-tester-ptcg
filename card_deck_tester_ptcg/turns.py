"""Turn draws for a test hand: for each draw (one per turn), the most damage one Pokémon could do that
turn. Pure (no I/O): works on TCGdex card JSON.

Each turn's number is a best case on its own, not one plan played through: for every Pokémon in play
it assumes every Energy attachment since that Pokémon came into play went to it (one a turn, only
Energy cards already in hand by then), and that it evolved as soon as allowed (the evolution card in
hand, not on your first turn, one stage a turn) if that does more damage. Basic Pokémon go into play
the turn they're drawn. No Items, Supporters, Stadiums or Abilities. Coin flips are all heads."""

import re
from itertools import combinations

from .rules import TYPE_SYMBOL, energy_provides

NOTE = ("Each draw is one turn. A turn's number is the most damage one Pokémon could do that turn if every Energy "
        "attached since it came into play went to it (one a turn, from Energy cards already in hand) and it evolved "
        "when it could (evolution card in hand, not on your first turn). No Items, Supporters, Stadiums or Abilities. "
        "Coin flips count as heads (\"until you get tails\" counts none). Going first, you can't attack on turn 1.")
NUM = r"(\d+|a)"


def damage_of(attack, energy_count=0):
    """Printed damage ("30+" counts 30) with every coin flip heads."""
    m = re.match(r"\d+", str(attack.get("damage") or ""))
    base = int(m.group()) if m else 0
    text = attack.get("effect") or ""
    coins = lambda s: 1 if s == "a" else int(s)
    if "until you get tails" in text:
        return base
    if m2 := re.search(rf"Flip a coin for each Energy attached to this Pokémon\. This attack does (\d+) damage for each heads", text):
        return int(m2.group(1)) * energy_count
    if m2 := re.search(rf"Flip {NUM} coins?\. This attack does (\d+) damage for each heads", text):
        return coins(m2.group(1)) * int(m2.group(2))
    if m2 := re.search(rf"Flip {NUM} coins?\. This attack does (\d+) more damage for each heads", text):
        return base + coins(m2.group(1)) * int(m2.group(2))
    if m2 := re.search(r"Flip (?:a coin|\d+ coins)\. If (?:heads|both of them are heads|all of them are heads), this attack does (\d+) more damage", text):
        return base + int(m2.group(1))
    return base


def can_pay(cost, energies):
    """cost: TCGdex type names; energies: [set of symbols each Energy card can provide]. One card pays one symbol."""
    typed = [TYPE_SYMBOL[t] for t in cost if t in TYPE_SYMBOL]
    colorless = len(cost) - len(typed)
    if len(energies) < len(cost):
        return False

    def assign(i, free):
        if i == len(typed):
            return len(free) >= colorless
        return any(typed[i] in energies[j] and assign(i + 1, free - {j}) for j in free)
    return assign(0, frozenset(range(len(energies))))


def best_attack(raw, energies):
    """-> (damage, attack name) of the strongest attack payable, or (0, None)."""
    best = (0, None)
    for a in raw.get("attacks") or []:
        d = damage_of(a, len(energies))
        if d > best[0] and can_pay(a.get("cost") or [], energies):
            best = (d, a.get("name"))
    return best


def attachable(energy, first, turn):
    """Energy sets for the largest groups of Energy cards that could all be attached one a turn from turn `first`
    to `turn`. energy: [(turn the card reached the hand, set of symbols)]. Yields lists of sets."""
    slots = turn - first + 1
    for k in range(min(slots, len(energy)), 0, -1):
        for group in combinations(energy, k):
            arrived = sorted(t for t, _ in group)
            # attach the latest arrivals on the latest turns: the i-th of k needs turn - (k - 1 - i)
            if all(a <= turn - (k - 1 - i) for i, a in enumerate(arrived)):
                yield [s for _, s in group]


def forms_by(raw, entered, cards, turn):
    """The Pokémon this Basic could be by `turn`: itself, then each evolution whose card was in hand in time.
    cards: [(turn the card reached the hand, raw)]."""
    forms, frontier = [raw], [(raw, entered)]
    while frontier:
        nxt = []
        for prev, since in frontier:
            for arrived, c in cards:
                if c.get("category") == "Pokemon" and c.get("evolveFrom") == prev.get("name"):
                    at = max(arrived, since + 1, 2)
                    if at <= turn:
                        forms.append(c)
                        nxt.append((c, at))
        frontier = nxt
    return forms


def simulate(hand, draws):
    """hand, draws: TCGdex card JSON. -> one line per draw."""
    return simulate_damage(hand, draws)[0]


def simulate_damage(hand, draws):
    """-> (one line per draw, the most damage each turn as a number: 0 with nothing to attack with)."""
    cards = [(0, r) for r in hand] + [(t, r) for t, r in enumerate(draws, 1)]
    basics = [(t, r) for t, r in cards if r.get("category") == "Pokemon" and r.get("stage") == "Basic"]
    energy = [(t, energy_provides(r)) for t, r in cards if r.get("category") == "Energy"]
    lines, damage = [], []
    for turn in range(1, len(draws) + 1):
        best = (0, None, None)
        in_play = [(t, r) for t, r in basics if t <= turn]
        for entered, raw in in_play:
            groups = list(attachable([e for e in energy if e[0] <= turn], max(entered, 1), turn)) or [[]]
            for form in forms_by(raw, entered, cards, turn):
                for g in groups:
                    d, attack = best_attack(form, g)
                    if d > best[0]:
                        best = (d, form.get("name"), attack)
        if not in_play:
            lines.append("No Pokémon in play")
        elif not best[0]:
            lines.append("0 damage")
        else:
            lines.append(f"{best[0]} damage: {best[1]}'s {best[2]}")
        damage.append(best[0])
    return lines, damage
