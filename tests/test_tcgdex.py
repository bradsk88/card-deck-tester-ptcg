"""Evolution lines filled in for cards TCGdex has no evolveFrom for (new sets)."""

import asyncio

from card_deck_tester_ptcg.tcgdex import TcgdexClient


class Cache(dict):
    def set(self, key, value):
        self[key] = value


CARDS = {
    "me06-069": {"id": "me06-069", "name": "Mega Malamar ex", "category": "Pokemon", "stage": "Basic"},
    "me05-052": {"id": "me05-052", "name": "Malamar", "category": "Pokemon", "stage": "Stage1", "evolveFrom": "Inkay"},
    "me06-068": {"id": "me06-068", "name": "Inkay", "category": "Pokemon", "stage": "Basic"},
    "me06-003": {"id": "me06-003", "name": "Masquerain", "category": "Pokemon", "stage": "Stage1"},
    "sv08-010": {"id": "sv08-010", "name": "Masquerain", "category": "Pokemon", "stage": "Stage1", "evolveFrom": "Surskit"},
    "sm1-167": {"id": "sm1-167", "name": "Lightning Energy", "category": "Energy", "image": "https://assets.tcgdex.net/en/sm/sm1/167"},
    "swsh7-235": {"id": "swsh7-235", "name": "Lightning Energy", "category": "Energy", "image": "https://assets.tcgdex.net/en/swsh/swsh7/235"},
    "sve-004": {"id": "sve-004", "name": "Lightning Energy", "category": "Energy"},
    "sve-099": {"id": "sve-099", "name": "Odd Energy", "category": "Energy"},
    "base1-46": {"id": "base1-46", "name": "Charmander", "category": "Pokemon", "stage": "Basic", "attacks": [
        {"name": "Scratch"}, {"name": "Ember", "effect": "Discard 1 Energy card attached to Charmander in order to use this attack."}]},
}
FR_CARDS = {"base1-46": {"attacks": [{"name": "Griffe"}, {"name": "Flammèche", "effect": "Défaussez 1 carte Énergie {R} attachée à Salamèche pour "
                                                                                       "pouvoir utiliser cette attaque."}]}}


class Client(TcgdexClient):
    async def _get(self, path, params=None):
        if path.startswith("https://api.tcgdex.net/v2/fr/cards/"):
            return FR_CARDS.get(path.rsplit("/", 1)[1])
        if path.startswith("/cards/"):
            return dict(CARDS[path.removeprefix("/cards/")])
        if "evolveFrom" in params:
            prev = params["evolveFrom"].removeprefix("eq:")
            return [{"id": c["id"], "name": c["name"]} for c in CARDS.values() if c.get("evolveFrom") == prev]
        name = params["name"].removeprefix("eq:")
        return [{"id": c["id"], **({"image": c["image"]} if "image" in c else {})} for c in CARDS.values() if c["name"] == name]


def card(card_id):
    raw = asyncio.run(Client(Cache()).card(card_id))
    return raw["stage"], raw.get("evolveFrom")


def test_mega_ex_takes_the_line_of_its_base_pokemon():
    assert card("me06-069") == ("Stage1", "Inkay")


def test_missing_evolve_from_comes_from_another_printing():
    assert card("me06-003") == ("Stage1", "Surskit")


def test_basic_with_no_evolving_printing_stays_basic():
    assert card("me06-068") == ("Basic", None)


def test_evolves_into_names_every_card_listing_it_as_evolve_from():
    client = Client(Cache())
    assert asyncio.run(client.evolves_into("Inkay")) == ["Malamar"]
    assert asyncio.run(client.evolves_into("Malamar")) == []


def test_an_energy_with_no_picture_shows_the_newest_printing_that_has_one():
    raw = lambda card_id: asyncio.run(Client(Cache()).card(card_id))
    assert raw("sve-004")["image"] == "https://assets.tcgdex.net/en/swsh/swsh7/235"
    assert "image" not in raw("sve-099")     # no printing has one
    assert "image" not in raw("me06-068")    # Pokémon keep their own (another printing can be another card)


def test_pocket_cards_are_left_out_of_search():
    class Search(TcgdexClient):
        async def _get(self, path, params=None):
            return [{"id": "A2b-027", "name": "Pawmo"}, {"id": "sv01-075", "name": "Pawmo"}, {"id": "P-A-001", "name": "Potion"}]
    assert [r["id"] for r in asyncio.run(Search(Cache()).search("Pawmo"))] == ["sv01-075"]


def test_an_untyped_discard_cost_takes_its_type_from_the_french_text():
    """base1-46 Ember: TCGdex's English text lost the {R} ("Discard 1 Energy card attached to Charmander"), so a Grass
    Energy was offered too (dev's 2026-12-24 00:09 shot); the French text keeps it."""
    raw = asyncio.run(Client(Cache()).card("base1-46"))
    assert raw["attacks"][1]["effect"] == "Discard 1 {R} Energy card attached to Charmander in order to use this attack."
    assert "effect" not in raw["attacks"][0]
    from card_deck_tester_ptcg.battle import DISCARD
    assert DISCARD.search(raw["attacks"][1]["effect"]).group(2) == "{R}"
