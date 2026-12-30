# card-deck-tester-ptcg

Pokémon TCG plugin for [card-deck-tester](https://github.com/bradsk88/card-deck-tester). Card data comes from [TCGdex](https://tcgdex.dev).

![A deck with its checks](docs/deck.jpg)

## Checks

- Exactly 60 cards, at most 4 of a name (Basic Energy aside), at least one Basic Pokémon
- At most one ACE SPEC and one Radiant Pokémon
- Every Stage 1 and Stage 2 has what it evolves from, or Rare Candy and the Basic
- Energy for every attack cost
- Group bonuses ("Team Rocket's", "Iono's") that need every Pokémon in play, or N of them, from the group

Cards the defaults read wrongly get a fix in `card_deck_tester_ptcg/overrides.py`.

![A card as the plugin reads it](docs/card.jpg)

## Recommendations

What the deck needs first, then cards its Energy already pays for.

![Recommendations](docs/edit.jpg)

## Battles

Test battles play two decks against each other, with the card text the plugin can read.

Anything not played yet says so on the card and on its move, with a link to report it.

![Battle replay](docs/replay.jpg)

## Install

Clone into the core's `plugins/` folder, then build the core:

```sh
git clone https://github.com/bradsk88/card-deck-tester-ptcg plugins/card-deck-tester-ptcg
docker compose up -d --build
```

## Tests

With the core checked out beside this repo:

```sh
pip install -e ../card-deck-tester -e . pytest
python -m pytest tests
```

Unofficial fan project. Not affiliated with or endorsed by Nintendo, The Pokémon Company, Creatures or GAME FREAK.
