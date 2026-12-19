"""Pokémon TCG support for card-deck-tester, using TCGdex card data."""

from card_deck_tester.game import Game
from card_deck_tester.model import CardRules

from . import overrides, rules
from .tcgdex import TcgdexClient


class PokemonTCG(Game):
    key = "ptcg"
    label = "Pokémon TCG"
    cardhub_game = "pokemon"
    sections = rules.SECTIONS
    limits = rules.LIMITS
    opening_hand = rules.OPENING_HAND

    def __init__(self):
        super().__init__()
        self.tcgdex = TcgdexClient(self.cache)

    def resource_label(self, resource):
        return rules.resource_label(resource)

    async def get_card(self, card_id):
        raw = await self.tcgdex.card(card_id)
        return overrides.fix_card(raw, rules.to_card(raw)) if raw else None

    async def search(self, query):
        # Brief rows (id, localId, name, image): enough for a result tile
        return [rules.to_card(r) for r in await self.tcgdex.search(query)]

    async def resolve(self, name, set_name, number):
        return await self.tcgdex.resolve(name, set_name, number)

    async def card_rules(self, card):
        raw = await self.tcgdex.card(card.id)
        if not raw:
            return CardRules()
        prior = None
        if raw.get("stage") == "Stage2" and raw.get("evolveFrom"):
            prior = await self.tcgdex.evolves_from(raw["evolveFrom"])
        return overrides.fix_rules(raw, card, rules.to_rules(raw, prior))
