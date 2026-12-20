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
}


class Client(TcgdexClient):
    async def _get(self, path, params=None):
        if path.startswith("/cards/"):
            return dict(CARDS[path.removeprefix("/cards/")])
        if "evolveFrom" in params:
            prev = params["evolveFrom"].removeprefix("eq:")
            return [{"id": c["id"], "name": c["name"]} for c in CARDS.values() if c.get("evolveFrom") == prev]
        name = params["name"].removeprefix("eq:")
        return [{"id": c["id"]} for c in CARDS.values() if c["name"] == name]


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


def test_pocket_cards_are_left_out_of_search():
    class Search(TcgdexClient):
        async def _get(self, path, params=None):
            return [{"id": "A2b-027", "name": "Pawmo"}, {"id": "sv01-075", "name": "Pawmo"}, {"id": "P-A-001", "name": "Potion"}]
    assert [r["id"] for r in asyncio.run(Search(Cache()).search("Pawmo"))] == ["sv01-075"]
