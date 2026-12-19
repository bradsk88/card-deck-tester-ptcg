"""Card-specific fixes for cards the default rules in `rules.py` read wrongly.

Both maps are keyed by card name (every printing shares it). A `CARDS` fix receives the
TCGdex card JSON and the `Card` and changes the `Card` in place (tags, attrs, section); a
`RULES` fix receives the JSON, the `Card` and the `CardRules` and changes the rules. Example:

    def _my_card(raw, card, rules):
        rules.wants.clear()

    RULES = {"My Card": _my_card}
"""

CARDS = {}
RULES = {}


def fix_card(raw, card, fixes=None):
    fix = (CARDS if fixes is None else fixes).get(card.name)
    if fix:
        fix(raw, card)
    return card


def fix_rules(raw, card, rules, fixes=None):
    fix = (RULES if fixes is None else fixes).get(card.name)
    if fix:
        fix(raw, card, rules)
    return rules
