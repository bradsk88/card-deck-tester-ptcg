"""Pokémon TCG support for card-deck-tester, using TCGdex card data."""

from card_deck_tester.game import Game
from card_deck_tester.model import Card, CardRules, TurnNotes

from . import battle, deck_lab, overrides, rules, turns
from .tcgdex import TcgdexClient


class PokemonTCG(Game):
    key = "ptcg"
    label = "Pokémon TCG"
    cardhub_game = "pokemon"
    cardhub_id_field = "tcgdex_id"   # card-hub v1.0.8-rc5 records the TCGdex id of a card the tester adds
    sections = rules.SECTIONS
    sorts, groups = rules.COLLECTION_SORTS, rules.COLLECTION_GROUPS
    limits = rules.LIMITS
    tallies = rules.TALLIES
    opening_hand = rules.OPENING_HAND
    any_resource = "accepts any energy"
    battle_zones = battle.ZONES
    variant_word = "printing"   # another set's card with the same name
    support_label = "A Trainer"   # Deck Lab: a card with no attack cost that is no Energy
    unpaid_label = "off-type"   # a recommendation with an attack cost the deck's Energy types can't pay
    measure = "damage"          # Analyze charts the damage done each turn

    def __init__(self):
        super().__init__()
        self.tcgdex = TcgdexClient(self.cache)

    def resource_label(self, resource):
        return rules.resource_label(resource)

    basic_resource_label = "Basic Energy"
    basic_resource_kinds = frozenset(rules.SYMBOL_TYPE)
    support_fit = staticmethod(deck_lab.trainer_fit)

    def is_basic_resource(self, card):
        return "basic-energy" in card.tags

    async def basic_resource(self, kind):
        if kind in deck_lab.BASIC_ENERGY:
            return await self.get_card(deck_lab.BASIC_ENERGY[kind])
        if kind == "Y":
            for entry in await self.tcgdex.named("Fairy Energy"):
                card = await self.get_card(entry["id"])
                if card and self.is_basic_resource(card):
                    return card
        return None

    def card_kinds(self, card):
        """A Pokémon's types as Energy symbols (Deck Lab keeps a deck to its Energy types): none for Colorless, which
        fits any deck; a type with no Energy (Dragon) by its name, so only an attack cost the deck pays brings it in."""
        if card.section != "pokemon":
            return None
        names = card.attrs.get("type_names") or []
        if not names:
            return None
        return {rules.TYPE_SYMBOL.get(n, n) for n in names if n != "Colorless"}

    async def get_card(self, card_id):
        raw = await self.tcgdex.card(card_id)
        return overrides.fix_card(raw, rules.to_card(raw)) if raw else None

    async def external_row(self, card_id):
        # card-hub's TCGdex autofill writes the set's name and the card's number in the set
        raw = await self.tcgdex.card(card_id)
        if not raw:
            return card_id, None, None
        return raw.get("name"), (raw.get("set") or {}).get("name"), raw.get("localId")

    async def search(self, query):
        # Brief rows (id, localId, name, image): enough for a result tile
        return [rules.to_card(r) for r in await self.tcgdex.search(query)]

    async def leads_to_names(self, card):
        # Every Pokémon that evolves from this one, so its popup lists the ones you don't own too
        if card.section != "pokemon":
            return {}
        return {"Evolves into": await self.tcgdex.evolves_into(card.name)}

    async def resolve(self, name, set_name, number):
        return await self.tcgdex.resolve(name, set_name, number)

    async def simulate_turns(self, hand, set_aside, draws):
        raws = {c.id: await self.tcgdex.card(c.id) for c in hand + draws}
        known = lambda cards: [raws[c.id] for c in cards if raws.get(c.id)]
        lines, damage = turns.simulate_damage(known(hand), known(draws))
        return TurnNotes(lines, turns.NOTE, damage=damage, measure="damage")

    def solo_opponent(self):
        # A Pokémon too big to Knock Out that never acts, with Prize cards so "opponent's Prize cards" effects work
        return "Practice target", ([Card(battle.TARGET, "Practice target", "pokemon")]
                                   + [Card(battle.PRIZE, "Prize card", "trainer") for _ in range(battle.PRIZES)])

    run_battle = staticmethod(battle.run)

    async def battle_data(self, cards):
        raws = {c.id: battle.SOLO_RAWS.get(c.id) or await self.tcgdex.card(c.id) for c in cards}
        if any(raw and raw.get("name") == "Rare Candy" for raw in raws.values()):
            for key, raw in raws.items():
                if raw and raw.get("stage") == "Stage2" and raw.get("evolveFrom"):
                    prior = await self.tcgdex.evolves_from(raw["evolveFrom"])
                    raws[key] = {**raw, "priorStage": prior}
        return raws

    async def play_battle(self, table):
        battle.run(table, await self.battle_data({x.card.id: x.card for x in table.pieces.values()}.values()))

    async def battle_gaps(self, card):
        raw = await self.tcgdex.card(card.id)
        return battle.battle_gaps(raw) if raw else []

    async def card_rules(self, card):
        raw = await self.tcgdex.card(card.id)
        if not raw:
            return CardRules()
        prior = None
        if raw.get("stage") == "Stage2" and raw.get("evolveFrom"):
            prior = await self.tcgdex.evolves_from(raw["evolveFrom"])
        out = rules.to_rules(raw, prior)
        needed = [n for n in rules.play_condition_refs(raw) if await self.is_card_name(n)]
        if needed:
            out.requirements.append(rules.play_requirement(needed))
        for name in sorted(rules.named_refs(raw) - set(needed)):     # a needed card is a requirement, not an opportunity
            if await self.is_card_name(name):
                out.wants.append(rules.named_want(name))
        return overrides.fix_rules(raw, card, out)

    async def is_card_name(self, name):
        """Whether some card is named exactly `name` (cached: card text repeats the same few phrases)."""
        key = f"isname:{name}"
        known = self.cache.get(key)
        if known is None:
            known = bool(await self.tcgdex.named(name))
            self.cache.set(key, known)
        return known
