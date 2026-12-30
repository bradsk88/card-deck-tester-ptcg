# card-deck-tester-ptcg

Pokémon TCG plugin for [card-deck-tester](https://github.com/bradsk88/card-deck-tester). Card data comes from [TCGdex](https://tcgdex.dev).

![A deck with its checks](docs/deck.jpg)

## Checks

- 60 cards, 4 copies per name, at least one Basic, one ACE SPEC, one Radiant
- Every Stage 1 and Stage 2 has what it evolves from, or Rare Candy and the Basic
- Energy for every attack cost
- Group cards ("Team Rocket's", "Iono's") have their group

Cards the defaults read wrongly get a fix in `card_deck_tester_ptcg/overrides.py`.

## Recommendations

What the deck needs first, then cards its Energy already pays for.

![Recommendations](docs/edit.jpg)

## Battles

Battles play each card's printed text. Anything not played yet is named in the log, with a link to report it.

![Card view](docs/card.jpg)

![Battle replay](docs/replay.jpg)

## Install

Clone into the core's `plugins/` folder, then build the core:

```sh
git clone https://github.com/bradsk88/card-deck-tester-ptcg plugins/card-deck-tester-ptcg
docker compose up -d --build
```

## Tests

```sh
pip install -e ../card-deck-tester -e . pytest
python -m pytest tests
```

Unofficial fan project. Not affiliated with or endorsed by Nintendo, The Pokémon Company, Creatures or GAME FREAK.
