# card-deck-tester-ptcg

Pokémon TCG plugin for [card-deck-tester](https://github.com/bradsk88/card-deck-tester). Card data
comes from [TCGdex](https://tcgdex.dev) (free, keyless: the same source card-hub's autofill uses, so
card-hub collection rows match by set name and number). It claims card-hub's `pokemon` rows.

## Rules

Default rules (`card_deck_tester_ptcg/rules.py`) read each card's TCGdex data:

- 60 cards, max 4 copies by name (Basic Energy exempt), at least one Basic, 1 ACE SPEC, 1 Radiant
- Evolution: every Stage 1/2 needs what it evolves from, or Rare Candy plus the Basic
- Group synergy for "X's Pokémon" cards (Team Rocket's, Ethan's, ...): cards that reference a group
  the deck lacks, "all your Pokémon must be X's" bonuses broken by other Pokémon, "N or more X's
  Pokémon in play"
- Energy coverage: attack costs and "Basic {G} Energy" searches with no Energy that provides them

Format legality (Standard/Expanded) is not checked.

Cards the defaults read wrongly get a fix in `card_deck_tester_ptcg/overrides.py`, keyed by card name.

## Install

Install card-deck-tester first, then this package (`pip install .`), or clone this repo into the
core's `plugins/` folder for its Docker image.

## Tests

```sh
pip install -e ../card-deck-tester -e . pytest
python -m pytest tests
```
