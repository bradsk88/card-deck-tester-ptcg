"""Test battles: two decks played against each other by a simple AI, on the core's battle table.
Pure (no I/O): works on TCGdex card JSON.

Played: setup (7 cards, mulligans, Active and Bench, 6 Prize cards, a coin flip for who goes first), drawing,
benching Basic Pokémon, evolving, one Energy attachment a turn, retreating, attacking with Weakness and
Resistance, Knock Outs, Prize cards, and the three ways to win. Attack effects played: coin-flip damage,
"can't attack during your next turn", and discarding Energy from the attacker.
Trainers (see trainers.py): Items and one Supporter a turn whose whole text is understood, and Tools that add HP or
damage, and Stadiums including Academy at Night, which the AI uses to avoid losing on its next draw.
Not played yet: other Trainers, Abilities, other attack effects, Special Conditions.

The AI is greedy: it attacks for a Knock Out if it can, otherwise for the most damage; it puts Energy where it
gets an attack ready soonest (the Active Pokémon first); it retreats when the Active Pokémon can't attack but
one on the Bench can. It plays a Trainer when it's worth something now (drawing with a small hand, searching for
what it needs, switching in a Pokémon its Active Pokémon can Knock Out)."""

import re
from urllib.parse import quote, urlencode

from card_deck_tester.battle import BattleZone

from . import trainers
from .rules import SYMBOL_TYPE, TYPE_SYMBOL, energy_provides, has_paradox_trait, is_basic_energy
from .turns import can_pay

ZONES = [BattleZone("deck", "Deck", "pile", hidden=True, area="right", line=0),
         BattleZone("discard", "Discard pile", "pile", area="right", line=1),
         BattleZone("prizes", "Prize cards", "spread", hidden=True, area="left", line=0),
         BattleZone("active", "Active", "slot", tall=True, main=True),     # big, beside the Bench and hand
         BattleZone("bench", "Bench", "row", line=0, size=5),
         BattleZone("hand", "Hand", "hand", line=1),
         BattleZone("stadium", "Stadium", "pile", area="left", line=1)]   # one Stadium in play in all: on the side that played it
# Why a clicked card has no move at setup: the rule, true for every card (one already in play too, pic13)
UNLISTED_ACTIVE = "Only a Basic Pokémon from your hand can start in the Active Spot"
UNLISTED_BENCH = "Only a Basic Pokémon from your hand can go on your Bench"
BENCH_SIZE = 5
PRIZES = 6
ALL_TYPES = set(TYPE_SYMBOL.values())
# A solo game's opponent (Game.solo_opponent): a target that is never Knocked Out and its Prize cards
TARGET, PRIZE = "solo-target", "solo-prize"
SOLO_RAWS = {TARGET: {"name": "Practice target", "category": "Pokemon", "stage": "Basic", "hp": 100000},
             PRIZE: {"name": "Prize card", "category": "Trainer"}}
NUM = r"(\d+|a)"
# "If <condition>, this attack does nothing." conditions the game state can answer (see Match.does_nothing)
PRIZE_IF = re.compile(r"If (your opponent|you) (doesn't have|don't have|has|have) (exactly )?(\d+)(?: or (\d+))?( or more| or fewer| or less)? Prize cards? "
                      r"remaining, this attack does nothing\.")
NOT_EX_IF = re.compile(r"If your opponent's Active Pokémon isn't a Pokémon-EX, this attack does nothing\.")
NOT_CONFUSED_IF = re.compile(r"If this Pokémon isn't Confused, this attack does nothing\.")
# "can't use attacks" is every attack (Boundless Power, Stonjourner me01-081: ptcg#25 follow-up); "If tails, ..." uses the
# attack's own coin if it flipped one, else its own; group "name": the one attack it can't use (None: any)
LOCK = re.compile(r"(?:(?:Flip a coin\. )?(?P<flip>If tails, ))?(?:(?<!If you do, )[Dd]uring your next turn, this Pokémon can't (?:attack|use attacks|use "
                  r"(?P<name>[\w'’ -]+))|this Pokémon can't attack during your next turn)\.")
# "Discard an Energy from this Pokémon", "Discard 1 Energy card attached to Charmander in order to use this attack" (older
# wordings name the attacker; a name holds no "."), "Discard a {R} Energy ... or this attack does nothing"
DISCARD = re.compile(r"Discard (an|a|\d+|all) (?:(\w+|\{\w\}) )?Energy(?: cards?)? (?:from|attached to) (?:this Pokémon|[A-Z][^.{}]*?)"
                     r"(?: in order (?:to )?use this attack| or this attack does nothing)?\.")
# "Put 2 Energy attached to this Pokémon into your hand." (Spiral Shot, Quaquaval ex sv02-052, ptcg#63) and its siblings,
# older ones naming the attacker ("Return 2 Water Energy attached to Kyogre EX to your hand"); "You may put ..." is a choice, not this
TO_HAND = re.compile(r"(?:Put|Return) (an|a|\d+|all) (?:(\w+|\{\w\}) )?Energy(?: cards?)? (?:from|attached to) (?:this Pokémon|[A-Z][^.{}]*?) "
                     r"(?:in)?to your hand\.")
# "Discard a Basic {G} Energy card from your hand. If you can't, this attack does nothing." (Power Shot, Decidueye
# sv06.5-005, ptcg#51) and its siblings, some with no "does nothing" (Hidden Power: "Discard a card from your hand."):
# group 1 how many, "kind" what (see trainers.kind_test; "card": any), "nothing" set when too few means no attack, "draw"
# how many cards it then draws if it discarded (Cycle Draw: "If you do, draw 3 cards.")
HAND_COST = re.compile(r"(?:^|(?<=\. ))Discard (a|an|\d+) (?P<kind>[^.]+?) from your hand(?:(?P<nothing>\. If you can['’]t(?: discard (?:a card|\d+ cards)"
                       r"(?: in this way)?)?, this attack does nothing\.| or this attack does nothing\.|\. \(If you can['’]t discard (?:a card|\d+ cards)"
                       r"(?: from your hand)?, this attack does nothing\.\)|\. If you don['’]t, this attack does nothing\.)|\.(?: If you do, draw "
                       r"(?P<draw>a|\d+) cards?\.)?)")
# Effects on the attacker, the defender or the hands that need no choice (see Match.effects and Match.damage)
SELF_DAMAGE = re.compile(r"This Pokémon also does (\d+) damage to itself( for each damage counter on it)?\.")
DRAIN = re.compile(r"Heal from this Pokémon the same amount of damage you did to your opponent['’]s Active Pokémon\.")
HEAL_SELF = re.compile(r"Heal (\d+) damage from this Pokémon\.")
# Fresh-Picked Fruit (Tropius sv01-007) and its siblings: heal 1 of your (Benched) Pokémon, a person picks, or each of them;
# older cards "Remove N damage counters"
HEAL_OTHERS = re.compile(
    r"(?:Heal (\d+|all) damage|Remove (\d+) damage counters?) from (1|each) of your (Benched )?"
    rf"(?P<kind>(?:(?:Ancient|Future|\{{[{trainers.SYMBOLS}]\}}) )?Pokémon)\.")
SOLIDARITY = re.compile(r"If you have (.+?, and [^,]+) in play, ignore all Colorless Energy in the costs of attacks used by this Pokémon\.")
DISCARD_COST = re.compile(r'If your opponent has any cards in their discard pile that have "([^"]+)" in the name, '
                          r'this Pokémon can use the (.+?) attack for (\{C\}(?:\{C\})*)\.')
DISCARD_STADIUM = re.compile(r"(?:^|(?<=\. ))(?:(You may )discard|Discard) a Stadium in play\.(?: If you do, this attack does (\d+) more damage\.)?")
SHUFFLE_ACTIVE = re.compile(
    r"If you discarded any Energy in this way, your opponent shuffles their Active Pokémon and all attached cards into their deck\.")
RETURN_SELF = re.compile(r"(?:(You may )put|Put) this Pokémon and all attached cards into your hand\.")
PEEK_SHUFFLE = re.compile(r"Look at the top card of your opponent['’]s deck\. You may have your opponent shuffle their deck\.")
ATTACK_CHECK = re.compile(r"During your opponent['’]s next turn, if the Defending Pokémon tries to (?:use an attack|attack), "
                          r"your opponent flips (?:a coin\. If tails|(?P<two>2 coins)\. If either of them is tails), "
                          r"that attack doesn['’]t happen\.")
CHECK_TAG = "Flip before attacking"
DAMAGED_BENCH = re.compile(r"If your Benched Pokémon have any damage counters on them, this attack does (\d+) more damage\.")
NO_REPEAT = re.compile(r"If 1 of your Pokémon used (.+?) during your last turn, this attack can['’]t be used\.")
DAMAGE_GUARD = re.compile(r"During your opponent['’]s next turn, prevent all damage from attacks done to this Pokémon\.")
MILL_DAMAGE = re.compile(
    r"Discard the top (?:(?P<count>\d+) )?cards? of (your|each player's) deck(?:, and this|\. This) attack does "
    r"(\d+) (more )?damage for each (.+?) (?:that )?(?:you )?discarded in this way\.")
SELF_MILL = re.compile(r"(?:^|(?<=\. ))Discard the top (?:(?P<count>\d+) )?cards? of your deck\.")
ACE_LOCK = re.compile(r"If this Pokémon has a Pokémon Tool attached, your opponent can't play any ACE SPEC cards from their hand\.")
COPY_ATTACK = re.compile(
    r"^(?:(?P<flip>Flip a coin\. If heads, )|(?P<empty>If you have no cards in your hand, ))?[Cc]hoose "
    r"(?:an attack from 1 of your opponent['’]s Pokémon in play|1 of your opponent['’]s (?P<active>Active) Pokémon['’]s attacks|"
    r"1 of your Benched (?P<owner>[A-Z][\w-]*['’]s) Pokémon['’]s attacks) and use it as this attack\.$")
BENCH_ENERGY = re.compile(r"For each of your Benched (?P<who>Pokémon|[A-Z][\w-]*), search your deck for a Basic "
                          r"\{(?P<type>[GRWLPFDMY])\} Energy card and attach it to that (?P=who)\. Then, shuffle your deck\.")
OWN_BENCH_DAMAGE = re.compile(r"(?:^|(?<=\. ))This attack (?:also )?does (\d+) damage to (each|\d+) of your Benched Pokémon\."
                              r"(?: (?:<em>)?\(Don['’]t apply Weakness and Resistance for Benched Pokémon\.\)(?:</em>)?)?")
OWN_STADIUM = re.compile(r"If you have a Stadium in play, this attack does (\d+) more damage\.")
EXTRA_SNIPE = re.compile(r"If this Pokémon has at least (\d+) extra Energy attached \(in addition to this attack['’]s cost\), "
                         r"this attack also does (\d+) damage to 1 of your opponent['’]s Benched Pokémon\. "
                         r"\(Don['’]t apply Weakness and Resistance for Benched Pokémon\.\)")
SHARED_ATTACH = re.compile(r"Each player may attach up to (\d+) Basic Energy cards from their hand to their Pokémon in any way "
                           r"they like\. Your opponent does this first\.")
KO_GUARD = re.compile(r"If your opponent['’]s Pokémon is Knocked Out by damage from this attack, during your opponent['’]s next "
                      r"turn, prevent all damage from and effects of attacks done to this Pokémon\.")
OPTIONAL_LOCK = re.compile(r"You may do (\d+) more damage\. If you do, during your next turn, this Pokémon can['’]t attack\.")
STADIUM_BLOCK = re.compile(r"As long as this Pokémon is in the Active Spot, your opponent can't play any Stadium cards from their hand\.")
ATTACK_LOCK = "Attack restriction"
OPPONENT_TYPE = re.compile(r"If your opponent has any \{([GRWLPFDMY])\} Pokémon in play, this attack does (\d+) more damage\.")
COLORFUL_CATCH = re.compile(r"Search your deck for up to (\d+) Basic Energy cards of different types, reveal them, and put them "
                            r"into your hand\. Then, shuffle your deck\.")
RECOVER_DUSKULL = re.compile(r"Put up to (\d+) Duskull from your discard pile onto your Bench\.")
NEXT_ATTACK_BOOST = re.compile(r"During your next turn, attacks used by this Pokémon do (\d+) more damage to your opponent['’]s "
                               r"Active Pokémon \(before applying Weakness and Resistance\)\.")
BOOSTED = "Attack damage bonus"
IGNORE_TYPES = re.compile(r"This attack['’]s damage isn['’]t affected by (?P<weak>Weakness or )?Resistance"
                          r"(?P<pierce>, or by any effects on (?:your opponent['’]s Active Pokémon|that Pokémon|those Pokémon))?\.")
TARGET_DAMAGE = re.compile(
    r"^(?:Discard (?P<cost>(?:all|an?|\d+) (?:\{[GRWLPFDMY]\} )?Energy) from this Pokémon(?:\. |, and ))?"
    r"[Tt]his attack does (?P<damage>\d+) damage to (?P<count>\d+) of your opponent['’]s Pokémon\. "
    r"(?:(?:<em>)?\(Don['’]t apply Weakness and Resistance for Benched Pokémon\.\)(?:</em>)?|" + IGNORE_TYPES.pattern + r")$")
ACTIVE_ENERGY = re.compile(r"(?:^|(?<=\. ))This attack does (\d+) (?:(more|less) )?damage for each Energy attached to "
                           r"your opponent['’]s Active Pokémon\.")
MILL = re.compile(r"(?:^|(?<=\. ))(?:Discard|Flip (?:(?P<until>a coin until you get tails)\. For each heads|"
                  r"(?P<flips>\d+) coins\. For each heads|(?P<once>a coin)\. If heads), discard) the top "
                  r"(?:(?P<count>\d+) )?cards? of your opponent['’]s deck\.")
MOVE_ENERGY = re.compile(r"(?:^|(?<=\. ))Move (an?|all|\d+) (?:(Basic|Special|\{[GRWLPFDMY]\}) )?Energy from this Pokémon "
                         r"to (?:1 of your Benched Pokémon|(?P<split>your Benched Pokémon in any way you like))\.")
CURSED_WORDS = re.compile(r"Your opponent chooses (\d+) cards from their hand and shuffles those cards into their deck\.")
BECKON = re.compile(r"Put a Supporter card from your discard pile into your hand\.")
BASIC_GUARD = re.compile(r"During your opponent['’]s next turn, prevent all damage done to this Pokémon by attacks from Basic Pokémon\.")
BASIC_SHIELD = "No damage from Basic Pokémon"
RETALIATE = re.compile(r"If any of your Pokémon were Knocked Out by damage from an attack during your opponent['’]s last turn, "
                       r"this attack does (\d+) more damage\.")
VICTORY = re.compile(r"If you use this attack when you have exactly (\d+) Prize cards? remaining, you win this game\.")
BENCH_PAIR = re.compile(r"If ([\w.'’ -]+) and ([\w.'’ -]+) are on your Bench, this attack does (\d+) more damage\.")
CURSED_EDGE = re.compile(r"Discard all (Pokémon Tools and )?Special Energy from all of your opponent['’]s Pokémon\.")
CHARM = re.compile(r"During your opponent['’]s next turn, attacks used by the Defending Pokémon do (\d+) less damage "
                   r"\(before applying Weakness and Resistance\)\.")
JAMMER = re.compile(r"During your opponent['’]s next turn, they can['’]t play any Pokémon from their hand to evolve their Pokémon\.")
CHARMED = "Reduced attack damage"
GUARD = re.compile(r"During your opponent's next turn, this Pokémon takes (\d+) less damage from attacks \(after applying Weakness and "
                   r"Resistance\)\.")
# Fly (Squawkabilly sv01-162) and its siblings: no damage (and, with "effects of", no effects) from attacks on this
# Pokémon during the other side's next turn, some only on heads
NEXT_TURN = r"(?:[Dd]uring your opponent['’]s next turn)"
PROTECT = re.compile(rf"(?:^|(?<=\. ))(?:Flip a coin\. )?(?P<flip>If heads, )?(?:{NEXT_TURN}, )?[Pp]revent all (?:(?P<fx>damage from(?: and |—and )"
                     r"effects of(?: |—)attacks done to this Pokémon|effects of attacks, including damage, done to this Pokémon)|damage done "
                     rf"to this Pokémon by attacks)(?: {NEXT_TURN.lower()})?\.")
# Beset (Sneasel sv06.5-013) and its siblings (361 TCGdex attack sentences): the Defending Pokémon can't retreat during
# the other side's next turn, some only on heads (or tails)
PIN = re.compile(rf"(?:^\s*|(?<=\. ))(?:Flip a coin\. )?(?:If (?P<coin>heads|tails), )?(?:{NEXT_TURN}, (?:the Defending|that) Pokémon can['’]t retreat|"
                 r"(?:[Tt]he Defending|[Tt]hat) Pokémon can['’]t retreat (?:during|until the end of) your opponent['’]s next turn)\.")
# Crystal Beam (Misty's Tentacool gym1-57, ptcg#45): on heads, no Energy may be attached to the Defending Pokémon during
# the other side's next turn
NO_ATTACH = re.compile(r"(?:^\s*|(?<=\. ))(?:Flip a coin\. )?(?:If (?P<coin>heads|tails), )?[Yy]our opponent can['’]t attach (?:any )?Energy cards? "
                       r"(?:from (?:his or her|their) hand )?to the Defending Pokémon during (?:his or her|their|your opponent['’]s) next turn\.")
# Invite and Strike (Mawile sv05-112) and its siblings: the attack first brings 1 of the other side's Benched Pokémon
# into the Active Spot (the attacker's side picks), some then doing N damage to it (group 1; nothing with no Bench)
GUST_ATTACK = re.compile(r"(?:^\s*|(?<=\. ))Switch (?:in 1 of your opponent's Benched Pokémon to the Active Spot|1 of your opponent's Benched "
                         r"Pokémon with (?:their|his or her|your opponent's) Active Pokémon|1 of your opponent's Benched Pokémon with the "
                         r"Defending Pokémon)\.(?: This attack does (\d+) damage to the new Active Pokémon\.)?")
TAILS_NOTHING = re.compile(r"Flip a coin\. If tails, this attack does nothing\.")
# "If this Pokémon evolved during this turn, this attack does nothing." (Overspin, Donphan; Laid-Back Tackle, Slowbro)
EVOLVED_NOTHING = re.compile(r"If this Pokémon evolved during this turn, this attack does nothing\.")
# Cards from the opponent's hand, picked at random (or "without looking"): discarded (KNOCK_OFF) or shuffled into
# their deck (PILFER), some only on heads; group 1 the coin, group 2 how many ("a", "1", "2")
THEIR = r"(?:their|his or her)"
# Touring (Cyclizar sv01-164) and its siblings: the attacker's side draws (a card, N, up to N, up to a hand of N, as many
# as the other side holds); see Match.draw_count
DRAW = re.compile(rf"(?:^|(?<=\. ))Draw (?:(a card)|(?:up to )?(\d+) cards|cards until you have (\d+) cards in your hand|cards until you "
                  rf"have the same number of cards in your hand as your opponent(?: has in {THEIR} hand)?)(?:\.|$)")
FLIP_IF = r"(?:^|(?<=\. ))(Flip a coin\. If heads, )?"     # a sentence of its own, not "For each heads, discard ..."
KNOCK_OFF = re.compile(FLIP_IF + r"(?:[Dd]iscard a random card from your opponent's hand|[Cc]hoose (a|\d+) cards? from your opponent's "
                       r"hand without looking and discard (?:it|them))\.")
PILFER = re.compile(FLIP_IF + r"(?:[Cc]hoose (a|\d+) random cards? from your opponent's hand\. Your opponent reveals (?:that card|those "
                    rf"cards) and shuffles (?:it|them) into {THEIR} deck|[Cc]hoose (a|\d+) cards? from your opponent's hand without "
                    rf"looking\. Look at (?:the|that) cards? you chose, then have your opponent shuffle (?:that card|those cards) into "
                    rf"{THEIR} deck)\.")
# Roar (Growlithe me06-018, ptcg#58) and its siblings (~160 attacks: Wing Flick, Kick Away, Whirlwind): after the damage the
# opponent switches their Active Pokémon with 1 of their Benched Pokémon, their own pick (trainers.do_switch_out); group 1 the coin,
# "may" the attacker's side chooses whether to (the AI always does)
SWITCH_OUT = re.compile(r"(?:(?<=with 1 of your Benched Pokémon\. )If you do, |" + FLIP_IF + ")"
                         + rf"(?:[Ss]witch out your opponent's Active Pokémon to the Bench\.(?: (?:<em>)?\(Your opponent chooses the new "
                        rf"Active Pokémon\.\)(?:</em>)?)?|(?:Then, y|[Yy])our opponent switches (?:the Defending Pokémon|{THEIR} Active Pokémon) with 1 "
                        rf"of {THEIR} Benched Pokémon(?:, if any)?\.(?: \(Do the damage before switching the Pokémon\.\))?|"
                        rf"(?P<may>You may have your opponent switch) (?:the Defending Pokémon|{THEIR} Active Pokémon) with 1 "
                        rf"of {THEIR} Benched Pokémon(?:, if any)?\.(?: \(Do the damage before switching the Pokémon\.\))?)")
# Exciting Dance (Quaquaval ex sv02-052, ptcg#67) and its siblings (Bounce, ~130 attacks): the attacker switches with 1 of your
# Benched Pokémon, your pick; "You may" a person may decline
SELF_SWITCH = re.compile(r"(?:(?P<may>You may s)|S)witch (?:this Pokémon|[A-Z][\w'’ -]*?) with 1 of your Benched Pokémon\.")
# Expert Nurturer (Indeedee sv01-153, ptcg#64) and Ascension (Dwebble sv10-011, "from this Pokémon": the attacker only): a card
# from the deck evolves 1 of your Pokémon, as trainers.EVOLVE_SEARCH does, with no "no Abilities" and no rule against a
# Pokémon put down this turn, as an attack prints neither
EVOLVE_ATTACK = re.compile(r"Search your deck for a card that evolves from (?:1 of your Pokémon|(?P<self>this Pokémon)) and "
                           r"put it onto (?:that|this) Pokémon(?: to evolve it\.|\. \(This counts as evolving this Pokémon\.\)) "
                           r"(?:Then, shuffle your deck|Shuffle your deck afterward)\.")
# Destructive Flame (Heatmor me06-024, ptcg#59) and its siblings (~300 attacks: Hyper Beam, Pouty Slap, Mach Cut): an Energy
# off the opponent's Active Pokémon, the attacker's side picking; group 1 the coin, "random" picked at random, "special" only Special
RETURN_THEIRS = re.compile(
    r"(?:(You may )put|Put) (an|a|\d+) Energy(?: cards?)? attached to your opponent['’]s Active "
    r"(?:(Stage [12]) )?Pokémon into their hand\.")
DISCARD_THEIRS = re.compile(FLIP_IF + r"[Dd]iscard (?:an|(?P<random>a random)|(?P<special>a Special)) Energy(?: card)? (?:from|attached to) "
                            r"(?:your opponent['’]s Active Pokémon|the Defending Pokémon)\.")
# "Your opponent discards 2 cards from their hand." (Menacing Fangs; Hacking, Team Rocket's Porygon sv10-153, ptcg#60, after its
# HAND_COST: "If you do, ..."): their pick; "if_you_do" only once the attacker discarded, group 2 how many
THEY_DISCARD = re.compile(rf"(?:^\s*|(?<=\. ))(?:(?P<if_you_do>If you do, y)|Y)our opponent discards (a|\d+) cards? from {THEIR} hand\.")
# random cards discarded until the opponent has N in hand: group 1 the N
HAND_DOWN_TO = re.compile(rf"(?:^|(?<=\. ))(?:Discard random cards from your opponent's hand until they have (\d+) cards in their hand|If your "
                          rf"opponent has \d+ or more cards in {THEIR} hand, discard a number of cards without looking until your "
                          rf"opponent has (\d+) cards left in {THEIR} hand)\.")
REVEAL_HAND = re.compile(rf"(?:Your opponent reveals {THEIR} hand|Look at your opponent's hand)\.")
# damage that counts the opponent's hand
PER_HAND_CARD = re.compile(r"(?:This attack does|Does) (\d+) (more )?damage (?:for each card|times the number of cards) in your "
                           r"opponent's hand\.")
PER_HAND_KIND = re.compile(r"This attack does (\d+) damage for each (Trainer|Supporter|Energy) card you find there\.")
IF_HAND_ENERGY = re.compile(r"If you find any Energy cards there, this attack does (\d+) more damage\.")
IF_FEW_IN_HAND = re.compile(rf"If your opponent has (\d+) or fewer cards in {THEIR} hand, this attack does (\d+) more damage\.")
# like the Trainers that do it (trainers.do_bench): "a", "up to 2" or "2" Basic Pokémon from the deck onto the Bench
BENCH_SEARCH = re.compile(r"(?:(You may )search|Search) your deck for (?:up to (\d+)|(any number of|an?|\d+)) (Basic Pokémon|Basic [\w.'-]+'s Pokémon) and put (?:it|them) "
                          r"onto your Bench\. (?:Then, shuffle your deck|Shuffle your deck afterward)\.")
# Energy from the discard pile onto your Pokémon, in every wording but those naming one Pokémon or group (214 attacks in TCGdex):
# group 2/3 the count (up to / exactly; neither: 1), 5/6 its type ({R} or Fire: a basic one), 7 where it goes
# Where an attack's Energy goes, besides this Pokémon (DISCARD_ATTACH, DECK_ATTACH): a person picks each Pokémon
_ONTO = (r"1 of your Benched Pokémon|1 of your Pokémon|your Benched Pokémon in any way you like|your Pokémon in any way you like|"
         r"any of your Pokémon in any way you like|your Pokémon V in any way you like|your Future Pokémon in any way you like")
COIN_RECOVERY = re.compile(
    rf"Flip (?P<flips>\d+) coins\. (?:Attach (?:a number|an amount) of (?P<kind>Basic (?:\{{(?P<symbol>[{trainers.SYMBOLS}])\}} )?Energy)"
    r"(?: cards)? up to the number of heads from your discard pile to your Benched Pokémon in any way you like|"
    r"Put a number of cards up to the number of heads from your discard pile into your hand)\.")
DISCARD_ATTACH = re.compile(r"(?:^|(?<=\. ))Attach (a|an|up to (\d+)|(\d+)) ((?:[Bb]asic )?(?:\{([A-Z])\} |(Grass|Fire|Water|Lightning|Psychic|"
                            r"Fighting|Darkness|Metal|Fairy|Dragon|Colorless) )?Energy) cards? from your discard pile to (this Pokémon|" + _ONTO + r"|each of your Benched Pokémon)\.")
# Damage to the other side's Bench (~420 attacks in TCGdex): group 1 how much, 2 to how many (or each), 3 only those already
# damaged, 4 that much for each damage counter on it (Strike the Sleeper); BENCH_COUNTERS: group 1 counters, 2 how many
SNIPE = re.compile(r"(?:^|(?<=\. ))(?:This attack (?:also )?does|Does) (\d+) damage to (1|2|3|each) of your opponent's Benched Pokémon"
                   r"( that has any damage counters on it)?( for each damage counter on that Pokémon)?\."
                   r"(?: (?:<em>)?\(Don't apply Weakness and Resistance for Benched Pokémon\.\)(?:</em>)?)?")
BENCH_COUNTERS = re.compile(r"(?:^|(?<=\. ))Put (\d+) damage counters? on (1|2|3|each) of your opponent's Benched Pokémon\.")
# An Ability played as the Pokémon is benched from the hand (Flying Entry, Hawlucha sv01-118; Galarian Zigzagoon
# swsh1-117): groups 1-2 N of the Benched Pokémon, a counter each; 3-4 N counters on N of any of their Pokémon
ENTRY_COUNTERS = re.compile(r"When you play this Pokémon from your hand onto your Bench during your turn, you may (?:choose (\d+) of your "
                            r"opponent's Benched Pokémon and put (\d+) damage counters? on each of them|put (\d+) damage counters? on (\d+) "
                            r"of your opponent's Pokémon)\.")
# Abilities that take away a Pokémon's Retreat Cost while they hold (Voltaic Float, Zapdos ex sv03.5-145): (wording, whose:
# "self" this Pokémon, "all"/"basic" each of yours in play, test(match, Match, the Pokémon retreating)). Match.free_retreat
_TYPE = r"(?:\{(\w)\}|([A-Z][a-z]+))"
_kind = lambda m: m.group(1) or TYPE_SYMBOL.get(m.group(2) or "", "?") if m.re.groups else None
_has = lambda m, mt, x: any(_kind(m) in e for e in mt.energies(x)) if m.lastindex else bool(mt.energies(x))
FREE_RETREAT = [(re.compile(pat), whose, test) for pat, whose, test in [
    (rf"If this Pokémon has any(?: {_TYPE})? Energy attached(?: to it)?, it has no Retreat Cost\.", "self", _has),
    (r"If this Pokémon has no Energy attached(?: to it)?, it has no Retreat Cost\.", "self", lambda m, mt, x: not mt.energies(x)),
    (r"If this Pokémon has (\d+) or fewer Energy attached(?: to it)?, it has no Retreat Cost\.", "self",
     lambda m, mt, x: len(mt.energies(x)) <= int(m.group(1))),
    (r"If this Pokémon has any damage counters on it, it has no Retreat Cost\.", "self", lambda m, mt, x: x.marks > 0),
    (r"If (?:a Stadium is|there is any Stadium card) in play, this Pokémon has no Retreat Cost\.", "self", lambda m, mt, x: mt.stadium() is not None),
    (rf"(?:Each of your Pokémon that has|All of your Pokémon that have) any {_TYPE} Energy attached(?: to (?:it|them))? (?:has|have) no Retreat Cost\.", "all", _has),
    (rf"All of your Pokémon that have {_TYPE} Energy attached have no Retreat Cost\.", "all", _has),
    (r"Your Pokémon in play have no Retreat Cost\.", "all", lambda m, mt, x: True),
    (r"Your Basic Pokémon in play have no Retreat Cost\.", "all", lambda m, mt, x: mt.is_basic(x)),
]]
STRIKE_DOWN = re.compile(r"If your opponent's Active Pokémon has (\d+) or more damage counters on it, that Pokémon is Knocked Out\.")
# "... for each damage counter on this Pokémon / on <its own name>" (Rage) or "on your opponent's Active Pokémon / the
# Defending Pokémon" (Mad Bite, Bloodmoon Ursaluna sv06.5-025; Brutal Edge's "Does 10 damage plus 10 more ...")
THEIR_ACTIVE = ("your opponent's Active Pokémon", "your opponent’s Active Pokémon", "the Defending Pokémon")
PER_OWN_COUNTER = re.compile(r"(?:This attack does|Does)(?: \d+ damage plus)? (\d+) (?:(more|less) )?damage for each damage counter on "
                             r"(this Pokémon|your opponent['’]s Active Pokémon|the Defending Pokémon|[A-Z][\w'’. -]*?)\.")
IF_DAMAGED = re.compile(r"If your opponent's Active Pokémon already has any damage counters on it, this attack does (\d+) more damage\.")
# "If this Pokémon evolved from Wattrel during this turn, this attack does 90 more damage." (Raid, Kilowattrel me06-041, ptcg#75;
# Strike It Rich, Assaulting Kick: 17 attacks) and "If this Pokémon evolved during this turn, ..." (Beginning Bolt, Jolteon:
# 4 attacks): group "evolved_from" the Pokémon it must have evolved from (None: any), "more" how much more
IF_EVOLVED = re.compile(r"If this Pokémon evolved (?:from (?P<evolved_from>[A-Z][\w'’. -]*?) )?during this turn, this attack does "
                        r"(?P<more>\d+) more damage\.")
# "If your opponent's Active Pokémon is an Evolution Pokémon, this attack does 50 more damage." (Cross-Cut): a kind the card
# says (stage, ex/V/EX/GX/VMAX by name, a type), or two with "or"; group 1 the kind, group 2 how much more (see Match.active_is)
CONDITIONS = ("Asleep", "Burned", "Confused", "Paralyzed", "Poisoned")
# how a tag makes the card look on the table: turned as the rules turn the card, a colour for the markers, a shield
LOOKS = {"Asleep": "left", "Paralyzed": "right", "Confused": "upside-down", "Poisoned": "#a64dff", "Burned": "#ff7a1a",
         "Invincible": "shield", "No damage": "shield"}
TURNED = ("Asleep", "Confused", "Paralyzed")        # a Pokémon has one of these at a time (a new one replaces the old)
PINNED = "Can't retreat"                           # tag on a Pokémon an attack stops retreating next turn (PIN)
NO_ENERGY = "No Energy"                             # tag on a Pokémon no Energy may be attached to next turn (NO_ATTACH)
_COND = "(Asleep|Burned|Confused|Paralyzed|Poisoned)"
# "Your opponent's Active Pokémon is now Poisoned." (Poison Sting, Spinarak me06-058) and the older "(The) Defending Pokémon
# is now ..." (Base Set's has no "The": Weedle base1-69, ptcg#42), "This Pokémon is now Asleep.", after a heads or not, one to three of them;
# some only if the attacker evolved this turn from the Pokémon in group "evolved_from" (None: no such condition) (Sudden Grip,
# Cloyster; Numb, Pikachu); the last three groups the conditions (None past the first), read as m.groups()[-3:]
INFLICT = re.compile(r"(?:^|(?<=\. ))(?:Flip a coin\. )?(?P<flip>If heads, )?"
                     r"(?:If (?:this Pokémon|[A-Z][\w'’. -]*?) evolved from (?P<evolved_from>[A-Z][\w'’. -]*?) during this turn, )?"
                     r"(?P<who>(?:[Tt]he )?Defending Pokémon|[Tt]he new Active Pokémon|[Yy]our opponent['’]s Active "
                     rf"Pokémon|[Tt]his Pokémon) is now {_COND}(?:(?:,| and)(?: is now)? {_COND})?(?:,? and(?: is now)? {_COND})?\.")
# A stronger Poison, after the sentence that inflicts it (Tormenting Poison, Ariados me06-059; Poison Fang, Toxic, Triple Poison):
# N damage counters at each Pokémon Checkup instead of 1; groups 1, 2, 4 the counters, 3 the damage (N0)
STRONG_POISON = re.compile(r"(?:During Pokémon Checkup, (?:put|place) (\d+) damage counters on (?:that|the Defending) Pokémon instead of 1|"
                           r"Put (\d+) damage counters instead of 1 on (?:that|the Defending) Pokémon (?:between turns|during Pokémon Checkup)|"
                           r"It now takes (\d+) Poison damage instead of 10 after each player['’]s turn \(even if it was already Poisoned\)|"
                           r"Your opponent now puts (\d+) damage counters instead of 1 after each player['’]s turn \(even if it was already "
                           r"Poisoned\))\.")


def poison_counters(text):
    """The damage counters a Poison the text inflicts puts on at each Checkup (1 unless STRONG_POISON says more)."""
    m = STRONG_POISON.search(text)
    return 1 if not m else int(m.group(1) or m.group(2) or m.group(4) or int(m.group(3)) // 10)


ONE_KIND = (r"(?:Evolution|Basic|Stage [12]) Pokémon|Asleep|Burned|Confused|Paralyzed|Poisoned|Pokémon(?: (?:ex|<em>ex</em>|\{ex\}|V|VMAX)|-EX|-GX)|"
            r"(?:\{[GRWLPFDMNC]\}|Grass|Fire|Water|Lightning|Psychic|Fighting|Darkness|Metal|Dragon|Colorless)(?: or (?:Grass|Fire|Water|"
            r"Lightning|Psychic|Fighting|Darkness|Metal|Dragon|Colorless))? Pokémon")
IF_ACTIVE_IS = re.compile(rf"If your opponent['’]s Active Pokémon is (?:an? )?((?:{ONE_KIND})(?: or (?:{ONE_KIND}))?), this attack does (\d+) more "
                          r"damage\.")
# Cards from your deck into your hand (Lead, Zubat sv06.5-027), the way the Trainers that do it are played (trainers.do_hand):
# group 1 how many (None: 1), group 2 the kind, one trainers.kind_test knows
_TYPES = "|".join(SYMBOL_TYPE.values())

# --- Always-on Abilities that change damage taken or HP: (pattern, scope, when) -------------------------------------
# scope "self": the Pokémon with the Ability; "all": each Pokémon on its side. when: "after"/"before" Weakness and
# Resistance; a condition named in the text is a group: full (full HP), a/b (the attacker's types), active (the
# Ability's Pokémon must be in the Active Spot).
_T2 = r"(?:\{(?P<a>\w)\}|(?P<at>[A-Z][a-z]+)) or (?:\{(?P<b>\w)\}|(?P<bt>[A-Z][a-z]+))"
_AFTER = r"(?: \(after applying Weakness and Resistance\))?"
LESS_DAMAGE = [(re.compile(pat), scope, when) for pat, scope, when in [
    (rf"If this Pokémon has (?P<energy>any Energy) attached(?: to it)?, it takes (?P<n>\d+) less damage from attacks{_AFTER}\.", "self", "after"),
    (rf"(?:(?P<full>If this Pokémon has full HP, it)|This Pokémon) takes (?:(?P<n>\d+) less|[−-](?P<m>\d+)) damage from "
     rf"(?:your opponent's )?attacks(?: from (?:your opponent's )?(?:{_T2} )?Pokémon)?{_AFTER}\.", "self", "after"),
    (rf"Any damage done to this Pokémon by attacks(?: from your opponent's {_T2} Pokémon)? is reduced by (?P<n>\d+){_AFTER}\.", "self", "after"),
    (rf"All of your Pokémon take (?P<n>\d+) less damage from attacks from your opponent's Pokémon{_AFTER}\.", "all", "after"),
    (rf"As long as this Pokémon is (?P<active>your Active Pokémon|in the Active Spot), all of your Pokémon take (?P<n>\d+) less damage "
     rf"from your opponent's attacks{_AFTER}\.", "all", "after"),
    (r"As long as this Pokémon is (?P<active>your Active Pokémon|in the Active Spot), (?:attacks used by your opponent's Active Pokémon do|"
     r"your opponent's Active Pokémon's attacks do) (?P<n>\d+) less damage \(before applying Weakness and Resistance\)\.", "all", "before"),
]]
MORE_HP = [(re.compile(pat), scope) for pat, scope in [
    (r"If this Pokémon has a (?P<tool>Burning Scarf) attached, it gets \+(?P<n>\d+) HP\.", "self"),
    (r"If this Pokémon has any Special Energy attached(?: to it)?, it gets \+(?P<n>\d+) HP\.", "self"),
    (rf"This Pokémon gets \+(?P<n>\d+) HP for each {_TYPE} Energy attached to it\.", "self"),
    (rf"If this Pokémon has (?P<k>\d+) or more {_TYPE} Energy attached(?: to it)?, it gets \+(?P<n>\d+) HP\.", "self"),
    (rf"Each of your {_TYPE} Pokémon gets \+(?P<n>\d+) HP\.", "all"),
]]


def always_on(raw, i):
    """Whether the ability applies continuously in play."""
    eff = ability_text((raw.get("abilities") or [])[i])
    return (any(pat.fullmatch(eff) for pat in (STADIUM_BLOCK, ACE_LOCK, SOLIDARITY, DISCARD_COST, trainers.TRAINER_SHIELD))
            or any(pat.fullmatch(eff) for pat, *_ in LESS_DAMAGE + MORE_HP))


def ability_text(ab):
    return re.sub(r"’", "'", (ab.get("effect") or "").strip())
SEARCH_KIND = (rf"(?:Pokémon|Evolution Pokémon|Basic Pokémon|[Bb]asic Energy|Energy|Supporter|Item|Stadium|Pokémon Tool|Trainer|"
               rf"(?:\{{[GRWLPFDMNC]\}}|{_TYPES}) Pokémon|(?:[Bb]asic )?(?:\{{[GRWLPFDMNC]\}}|{_TYPES}) Energy)(?: cards?)?")
HAND_SEARCH = re.compile(rf"Search your deck for (?:up to (\d+)|a|an) ({SEARCH_KIND}), reveal (?:it|them), and put (?:it|them) into your hand\. "
                         r"Then,? shuffle your deck\.")
# Energy from your deck onto 1 of your Pokémon, or onto yours in any way you like (Grass Kagura, Teal Mask Ogerpon sv10-026,
# ptcg#34; Synthesis, Recharge, Trinity Nova): DISCARD_ATTACH's groups, played by its plan from the deck; onto this Pokémon is ATTACH_SEARCH
DECK_ATTACH = re.compile(r"Search your deck for (a|an|up to (\d+)|(\d+)) ((?:[Bb]asic )?(?:\{([A-Z])\} |(Grass|Fire|Water|Lightning|Psychic|"
                         r"Fighting|Darkness|Metal|Fairy|Dragon|Colorless) )?Energy) cards? and attach (?:it|them) to (" + _ONTO + r")\. "
                         r"(?:Then,? shuffle your deck|Shuffle your deck afterward)\.")
# Cards from your deck attached to the attacker (Power Charger, Bewear sv06.5-079, ptcg#33), the way the Ability that does it is
# played (trainers.do_attach_self): group 1 how many (None: 1), group 2 the kind
ATTACH_SEARCH = re.compile(rf"Search your deck for (?:up to (\d+)|a|an) ({SEARCH_KIND}) and attach (?:it|them) to this Pokémon\. "
                           r"(?:Then,? shuffle your deck|Shuffle your deck afterward)\.")
# "If you have at least 3 {D} Energy in play, this attack does 50 more damage." (Darkfall, Absol sv06.5-030): Energy cards of
# that type (any, for "Energy") attached to your Pokémon in play; group 1 how many, group 2 the type, group 3 how much more
IF_ENERGY_IN_PLAY = re.compile(rf"If you have (?:at least )?(\d+) (?:\{{([GRWLPFDMNC])\}} |({_TYPES}) )?Energy in play, this attack does (\d+) "
                               r"more damage\.")
# "This attack does 20 more damage for each {L} Energy attached to all of your Iono's Pokémon." (Voltaic Chain, Iono's Voltorb
# sv09-047; 61 attacks): group 1 how much, 2 "more " (added to the printed damage), 3-4 the type ({L} or a word; none: any),
# 5 whose ("opponent's " or none), 6 a name the Pokémon's starts with ("Iono's")
PER_ENERGY_ALL = re.compile(rf"This attack does (\d+) (more )?damage for each (?:\{{([GRWLPFDMNC])\}} |({_TYPES}) )?Energy attached to all of "
                            r"your (opponent's )?(?:(\w+'s) )?Pokémon\.")
PER_THEIR_BENCH = re.compile(r"This attack does (\d+) (more )?damage for each of your opponent's Benched Pokémon\.")
# "This attack does 30 damage for each of your Ancient Pokémon in play." (Primordial Beatdown, Koraidon sv05-119, ptcg#57; 64
# attacks: "Pokémon", "{D} Pokémon", "Team Rocket's Pokémon", "Maushold"):
# group 1 "plus" / 3 "more " (added to the printed damage), 2 how much for each, 4 "opponent's " (their side), "kind" what it
# counts (see discard_kind), in the Active Spot and on the Bench
PER_IN_PLAY = re.compile(r"(?:This attack does|Does) (?:\d+ damage (plus) )?(\d+) (more )?damage for each of your (opponent['’]s )?"
                         r"(?P<kind>.+?) in play\.")
# "This attack does 20 damage for each Pokémon in your discard pile that has the United Wings attack." (Dartrix sv06.5-004,
# ptcg#50) and the other counts of a discard pile (~110 attacks: Mad Party, Bee Revenge, "{P} Pokémon", "Supporter card",
# "Tatsugiri"): group 1 how much, 2 "more " (or the older "Does 10 damage plus"), "kind" what it counts (see discard_kind),
# 4 "opponent's " (their pile), "atk" the attack the counted Pokémon have, "cap" the most it adds
PER_DISCARD = re.compile(r"(?:This attack does|Does) (?:\d+ damage plus )?(\d+) (more )?damage for each (?P<kind>.+?) in your (opponent['’]s )?"
                         r"discard pile(?: that has? the (?P<atk>[\w'’ -]+?) attack)?\.(?: You can['’]t add more than (?P<cap>\d+) damage in this way\.)?")
class _Probe:
    """A stand-in Match for asking trainers.kind_test only whether it understands a kind."""
    def __getattr__(self, name):
        return lambda *args: None


def known_kind(kind):
    return trainers.kind_test(_Probe(), kind) is not None


# "Reveal any number of Honedge, Doublade, and Aegislash from your hand, and this attack does 60 damage for each card you
# revealed in this way." (Weaponized Swords, Doublade me03-057, ptcg#55) and its siblings (10 attacks: Live Painting,
# Colorful Whip, Honey Rush): "kind" what may be revealed (see discard_kind), group 2 how much, 3 "more ", "per" what counts
REVEAL_COUNT = re.compile(r"Reveal any number of (?P<kind>.+?) from your hand(?:, and this attack|\. This attack) does (\d+) (more )?damage for each "
                          r"(?P<per>card|type of basic Energy|different type of Pokémon) you revealed in this way\.")


def counted_names(text):
    """(where, [names], attack, whole) for each count of named cards that an attack's damage is: REVEAL_COUNT in your
    hand, PER_DISCARD in your discard pile, by card name or (`attack`, names []) Pokémon with that attack (Mad Party);
    `whole`: the damage is all count (none without them). For the deck checks."""
    out = []
    for pat, where, more in ((REVEAL_COUNT, "hand", 3), (PER_DISCARD, "discard pile", 2)):
        for m in pat.finditer(text):
            kind, whole = m.group("kind"), not m.group(more)
            if pat is PER_DISCARD and m.group(4):
                continue                       # the opponent's pile
            if pat is PER_DISCARD and m.group("atk") and kind == "Pokémon":
                out.append((where, [], m.group("atk"), whole))
                continue
            if known_kind(kind) or discard_kind(kind) in (None, "type"):
                continue                       # a kind of card, not names
            names = [n for n in re.split(r",? and |, ", re.sub(r" cards?$", "", kind)) if n]
            if any("Pokémon" in n or n.startswith("each ") for n in names):
                continue                       # "Basic Pokémon and each Evolution card": kinds too
            out.append((where, names, None, whole))
    return out


def hand_card_word(m):
    """'Basic {G} Energy card' for a HAND_COST match's kind ('card' for any)."""
    return (re.sub(r"\s*\bcards?$", "", m.group("kind")) + " card").strip()


# trait words printed on the card, never card names (Ancient and Future are counted by rules.has_paradox_trait)
TRAITS = frozenset({"Ancient", "Future", "Team Plasma", "Prism Star", "Rapid Strike", "Single Strike", "Fusion Strike",
                    "Ultra Beast", "Ultra Beasts"})


def discard_kind(kind):
    """A test (mt, card) for the cards a PER_DISCARD count names ("type": each type of basic Energy counts once), or
    None if not understood: a kind trainers.kind_test knows, or card names ("Magikarp and Gyarados", "Leon card")."""
    kind = {"Basic Pokémon and each Evolution card": "Pokémon"}.get(kind, kind)
    if kind == "type of basic Energy card":
        return "type"
    if known_kind(kind):
        return lambda mt, x: trainers.kind_test(mt, kind)(x)
    names = [n for n in re.split(r",? and |, ", re.sub(r" cards?$", "", re.sub(r"</?em>", "", kind))) if n]
    word = r"(?:[A-Z][\w'’.-]*|ex|of|the)"
    # "Pokémon-GX and Pokémon-EX", "Pokémon V": kinds of card, not names
    if names and all(re.fullmatch(rf"[A-Z][\w'’.-]*(?: {word})*", n) and not re.search(r"\bPokémon\b", n) for n in names) and not TRAITS & set(names):
        return lambda mt, x: mt.name(x) in names
    return None
# "This attack does 30 more damage for each {C} in your opponent's Active Pokémon's Retreat Cost." (Superpowered Throw,
# Heracross sv01-002; ~65 attacks, older "Defending Pokémon" wordings too): "n"/"tn" how much for each, "how" more/less,
# "minus" (printed damage minus); the count is the Retreat Cost now (0 when an Ability takes it away)
PER_THEIR_RETREAT = re.compile(
    r"(?:This attack does|Does) (?:\d+ damage (?:plus |(?P<minus>minus) ))?(?:(?P<n>\d+) (?P<how>more |less )?damage for each|"
    r"(?P<tn>\d+) damage times the number of) (?:\{C\}|Colorless|Energy)(?: Energy)? in (?:your opponent['’]s Active Pokémon['’]s|"
    r"the Defending Pokémon's) Retreat Cost(?: \(after applying effects to the Retreat Cost\))?\.(?:\x22| Damage is calculated using the "
    r"Defending Pokémon's Retreat Cost after applying effects to the Retreat Cost\.)?")
# "If your opponent's Active Pokémon has no Retreat Cost, this attack does 80 more damage." (and "If the Defending Pokémon ...")
NO_RETREAT_IF = re.compile(r"If (?:your opponent's Active Pokémon|the Defending Pokémon) has no Retreat Cost, this attack does (\d+) more damage\.")
# Fury Cutter (Bisharp sv03-149, ptcg#56) and its siblings: N coins, and damage by how many come up heads ("If 1 of them
# is heads, this attack does 20 more damage. If 2 ... If all of them ..."); group 1 the coins, 2 the clauses (TIER each:
# how many heads, "plus"/"more" add to the printed damage, else the damage is that much)
TIER = re.compile(r"If (?:(\d+|all|both) of them (?:is|are)|(both) are) heads, this attack does (\d+ damage plus )?(\d+) (more )?damage\.")
TIERS = re.compile(r"Flip (\d+) coins\.((?: " + TIER.pattern + r")+)")
# "This attack's damage isn't affected by any effects on your opponent's Active Pokémon." (Shred, Koraidon sv05-119, ptcg#57;
# 124 printings, and 10 more on "the Defending Pokémon"): damage cuts and guards on it don't apply; Weakness and Resistance do
SHRED = re.compile(r"This attack[’']s damage isn[’']t affected by any effects on (?:your opponent[’']s Active Pokémon|the Defending Pokémon)\.")

PLAYED = [re.compile(x) for x in (
    r"Flip a coin until you get tails\. This attack does \d+ (?:more damage for each heads|damage for each heads|(?:damage )?times the number of heads)\.",
    r"Flip a coin for each Energy attached to this Pokémon\. This attack does \d+ (?:damage for each heads|(?:damage )?times the number of heads)\.",
    r"Flip (?:\d+|a) coins?\. This attack does \d+ (?:more damage for each heads|damage for each heads|(?:damage )?times the number of heads)\.",
    r"Flip (?:a coin|\d+ coins)\. If (?:heads|both of them are heads|all of them are heads), this attack does \d+ more damage\.")] \
    + [SHUFFLE_ACTIVE, RETURN_SELF, DISCARD_STADIUM, PEEK_SHUFFLE, ATTACK_CHECK, DAMAGED_BENCH, NO_REPEAT, DAMAGE_GUARD, SELF_MILL, COPY_ATTACK, BENCH_ENERGY, OWN_BENCH_DAMAGE, OWN_STADIUM, EXTRA_SNIPE, SHARED_ATTACH, KO_GUARD, OPTIONAL_LOCK,
       OPPONENT_TYPE, COLORFUL_CATCH, RECOVER_DUSKULL, NEXT_ATTACK_BOOST,
       TARGET_DAMAGE, IGNORE_TYPES, ACTIVE_ENERGY, MILL, MOVE_ENERGY, VICTORY, BENCH_PAIR, CURSED_WORDS, BECKON, BASIC_GUARD, RETALIATE, CURSED_EDGE, CHARM, JAMMER, TIERS, LOCK, DISCARD, TO_HAND, PRIZE_IF, NOT_EX_IF, NOT_CONFUSED_IF,
                                                            SELF_DAMAGE, DRAIN, COIN_RECOVERY, HEAL_SELF, HEAL_OTHERS, GUARD, PROTECT, DRAW, PILFER, KNOCK_OFF, HAND_DOWN_TO, BENCH_SEARCH, DISCARD_ATTACH, SNIPE, BENCH_COUNTERS, STRIKE_DOWN, PER_OWN_COUNTER,
                                                            IF_DAMAGED, IF_EVOLVED, IF_ACTIVE_IS, IF_ENERGY_IN_PLAY, PER_ENERGY_ALL, INFLICT, STRONG_POISON, HAND_SEARCH, ATTACH_SEARCH, DECK_ATTACH, PER_THEIR_BENCH, PER_THEIR_RETREAT, NO_RETREAT_IF, REVEAL_HAND,
                                                            PER_HAND_CARD, PER_HAND_KIND, IF_HAND_ENERGY, IF_FEW_IN_HAND, PIN, NO_ATTACH, GUST_ATTACK,
                                                            SHRED, SWITCH_OUT, SELF_SWITCH, EVOLVE_ATTACK, RETURN_THEIRS, DISCARD_THEIRS, THEY_DISCARD, EVOLVED_NOTHING, TAILS_NOTHING]     # last: what follows it keeps its ". "


def switch_out_needs_self_switch(text, s):
    """Whether the opponent's switch-out follows the SELF_SWITCH match `s` with "If you do,", so it happens only if that switched."""
    return bool(s) and text[s.end():].startswith(" If you do,")


def coins(s):
    return 1 if s == "a" else int(s)


def attack_damage(attack, energy_count, flip):
    """Damage before Weakness and Resistance, flipping coins with `flip()` (True = heads)."""
    m = re.match(r"\d+", str(attack.get("damage") or ""))
    text = attack.get("effect") or ""
    base = int(m.group()) if m else int(g.group(1)) if (g := GUST_ATTACK.search(text)) and g.group(1) else 0
    if shot := TARGET_DAMAGE.fullmatch(text):
        return int(shot["damage"])
    if m2 := TIERS.search(text):
        n = int(m2.group(1))
        heads, out = sum(flip() for _ in range(n)), base
        for k, k2, plus, amount, more in TIER.findall(m2.group(2)):
            if (n if (k or k2) in ("all", "both") else int(k)) == heads:
                out = base + int(amount) if plus or more else int(amount)
        return out
    if m2 := re.search(r"Flip a coin until you get tails\. This attack does (\d+) (?:(more )?damage for each heads|(?:damage )?times the number of heads)", text):
        heads = 0
        while heads < 20 and flip():
            heads += 1
        return (base if m2.group(2) else 0) + heads * int(m2.group(1))
    if m2 := re.search(r"Flip a coin for each Energy attached to this Pokémon\. This attack does (\d+) (?:damage for each heads|(?:damage )?times the number of heads)", text):
        return int(m2.group(1)) * sum(flip() for _ in range(energy_count))
    if m2 := re.search(rf"Flip {NUM} coins?\. This attack does (\d+) (?:damage for each heads|(?:damage )?times the number of heads)", text):     # "times the number of heads": Wizards-era (Fury Attack gym1-85, ptcg#44)
        return int(m2.group(2)) * sum(flip() for _ in range(coins(m2.group(1))))
    if m2 := re.search(rf"Flip {NUM} coins?\. This attack does (\d+) more damage for each heads", text):
        return base + int(m2.group(2)) * sum(flip() for _ in range(coins(m2.group(1))))
    if m2 := re.search(r"Flip (a coin|(\d+) coins)\. If (?:heads|both of them are heads|all of them are heads), this attack does (\d+) more damage", text):
        n = int(m2.group(2)) if m2.group(2) else 1
        return base + (int(m2.group(3)) if all([flip() for _ in range(n)]) else 0)
    if re.search(r"Flip a coin\. If tails, this attack does nothing", text):
        return base if flip() else 0
    return base


CANT_PLAY = "This app can't play this card yet"
ABILITY_OFF = "This app can't play {name} yet"      # the one Ability (Battle-Hardened), not all of them
REPORT = "https://github.com/bradsk88/card-deck-tester-ptcg/issues/new"


def report_url(raw, what, text, chosen=None, ability=False, wrong=False, odd=False):
    """A new issue on this plugin, filled in with the card and the text battles can't play yet; with `chosen` (what a
    played card still chooses for the person), asking for that choice to be theirs; `ability`: `what` is an Ability;
    `wrong`: a played card that didn't do what it says; `odd`: any card that did something unexpected (the page adds
    the battle's seed and step)."""
    name = f"{raw.get('name')} ({raw.get('id')})"
    full = name if what == raw.get("name") else f"{what} ({name})"     # a Trainer's move is the card itself
    if odd:
        body = f"Card: {name}\nIts text:\n> {text or '(no text)'}\nWhat happened instead:\n\n"
        title = f"Battles: {full} did something unexpected"
    elif wrong:
        body = f"Card: {name}\nIts text:\n> {text or '(no text)'}\nWhat happened instead:\n\n"
        title = f"Battles: {full} didn't do what it says"
    elif ability:
        body = f"Card: {name}\nAbility: {what}\nText battles don't play yet:\n> {text or '(no text)'}\n"
        title = f"Battles: play the Ability {full}"
    elif chosen:
        body = f"Card: {name}\nWhat: {what}\n{chosen}, instead of being asked:\n> {text or '(no text)'}\n"
        title = f"Battles: let me choose in {full}"
    else:
        body = f"Card: {name}\nWhat: {what}\nText battles can't play yet:\n> {text or '(no text)'}\n"
        title = f"Battles: play {full}"
    return f"{REPORT}?{urlencode({'title': title, 'body': body}, quote_via=quote)}"


def ability_played(raw, i):
    """Whether battles play the `i`th Ability on Pokémon `raw`: once a turn, as it is played from the hand, or always on
    (a Retreat Cost it takes away)."""
    eff = ((raw.get("abilities") or [])[i].get("effect") or "").strip()
    return bool(ENTRY_COUNTERS.search(eff) or any(pat.fullmatch(eff) for pat, _, _ in FREE_RETREAT) or always_on(raw, i)
                or trainers.trigger_plan(raw, i) or trainers.ability_plan(raw, i))


def battle_gaps(raw):
    """What of card `raw` test battles don't play yet (Game.battle_gaps), each with a link to report it."""
    gaps = []
    for i, ab in enumerate(raw.get("abilities") or []):
        if not ability_played(raw, i):
            gaps.append({"text": f"Ability {ab.get('name')}: not played in test battles",
                         "report": report_url(raw, ab.get("name"), ab.get("effect"), ability=True), "report_label": "Report missing ability"})
    for atk in raw.get("attacks") or []:
        if not effect_played(atk):
            gaps.append({"text": f"{atk.get('name')}: only its damage is played in test battles",
                         "report": report_url(raw, atk.get("name"), atk.get("effect"))})
    kind = raw.get("trainerType")
    played = trainers.ai_plays_stadium(raw) if kind == "Stadium" else trainers.plan(raw)
    if kind and not played:
        gaps.append({"text": "Not played in test battles",
                     "report": report_url(raw, raw.get("name"), raw.get("effect"))})
    return gaps


def effect_played(attack):
    """Whether all of the attack's text is played (see PLAYED; PER_DISCARD and HAND_COST only for kinds of cards known)."""
    text = attack.get("effect") or ""
    text = PER_DISCARD.sub(lambda m: "" if discard_kind(m.group("kind")) else m.group(), text)
    text = PER_IN_PLAY.sub(lambda m: "" if discard_kind(m.group("kind")) not in (None, "type") else m.group(), text)
    text = HAND_COST.sub(lambda m: "" if known_kind(m.group("kind")) else m.group(), text)
    if (mill := MILL_DAMAGE.fullmatch(text)) and known_kind(mill[5]):
        return True
    text = REVEAL_COUNT.sub(lambda m: "" if discard_kind(m.group("kind")) not in (None, "type") else m.group(), text)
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


# How far from perfect the AI plays: each move it weighs is scored up to this share higher or lower at random (from
# the table's seeded random numbers, so a game replays the same), and this is also the chance it misses a threat
FUZZ = 0.15


def run(table, raws):
    """One test battle on `table` from the cards' TCGdex entries {id: raw} (Game.run_battle: also in a worker process)."""
    Match(table, raws).play()


class Match:
    def __init__(self, table, raws):
        self.t, self.raws = table, raws
        table.limit, table.limit_label = self.hp, "HP"     # shown beside the Active's damage, Tools included
        table.limit_base = lambda pk: int(self.raw(pk).get("hp") or 0)     # what the card says: "110 + 50 HP"
        table.looks = dict(LOOKS)                          # guard_tag adds "−N damage"
        table.card_report = self.played_report             # a Trainer in the discard: say it didn't do what it says
        self.supporter_turn = None
        self.stadium_turn = {}      # player: the turn they last played a Stadium (one a turn)
        self.topdeck_turn = {}      # player: the turn they last used a Stadium's put-a-card-back (once a turn)
        self.attack_turn = {}
        self.last_attack_ko = {}
        self.hand_evolution_block = {}
        self.knocked_out_on = {}    # player: the turns any of their Pokémon were Knocked Out ("during your opponent's last turn")
        self.stadium_use = {}       # player: the turn they last used the Stadium in play (trainers.stadium_plan; once a turn)
        self.fuzz = FUZZ

    def stadium(self):
        """The Stadium in play (on either side), or None."""
        return next((x for q in (0, 1) for x in self.t.zone(q, "stadium")), None)

    def ace_block(self, p, x):
        if "ACE SPEC" not in (self.raw(x).get("rarity") or ""):
            return None
        for pk in self.t.zone(1 - p, "active") + self.t.zone(1 - p, "bench"):
            if any(self.raw(e).get("trainerType") == "Tool" for e in pk.attached):
                for ab in self.raw(pk).get("abilities") or []:
                    if ACE_LOCK.fullmatch(ability_text(ab)):
                        return f"{self.name(pk)} prevents playing ACE SPEC cards ({ab.get('name')})"
        return None

    def stadium_block(self, p, x):
        if blocked := self.ace_block(p, x):
            return blocked
        here = self.stadium()
        kind = trainers.stadium_kind(self.raw(x))
        if not kind:
            return CANT_PLAY
        for active in self.t.zone(1 - p, "active"):
            for ab in self.raw(active).get("abilities") or []:
                if STADIUM_BLOCK.fullmatch(ability_text(ab)):
                    return f"{self.name(active)} prevents playing Stadiums ({ab.get('name')})"
        if kind == "trench" and not self.trench_partner(p, x):
            return "Requires both different halves of Legendary Trench in hand"
        if kind == "ange":
            return None if here and self.name(here) == "Prism Tower" else "Requires Prism Tower in play"
        if self.stadium_turn.get(p) == self.t.turn:
            return "You already played a Stadium this turn"
        if here and self.name(here) == self.name(x):
            return f"{self.name(x)} is already in play"
        return None

    def trench_partner(self, p, x):
        other = trainers.TRENCH_PAIRS.get(self.raw(x).get("id"))
        return next((c for c in self.t.zone(p, "hand") if other and self.raw(c).get("id") == other), None)

    def play_stadium(self, p, x):
        """`x` goes into play; the Stadium there before goes to its owner's discard pile."""
        t, old = self.t, self.stadium()
        partner = self.trench_partner(p, x)
        if trainers.stadium_kind(self.raw(x)) == "trench" and not partner:
            return
        gone = f" {self.name(old)} goes to the discard pile." if old else ""
        with t.step(f"{t.names[p]} plays {self.name(x)}.{gone}", p):
            if old:
                t.move(old, "discard", spill=True)
            t.move(x, "stadium")
            if partner:
                t.attach(partner, x)
                t.played(partner)
                t.reveal(partner)
            t.played(x)
            t.reveal(x)
        self.stadium_turn[p] = t.turn
        self.stadium_left(p, old)

    def stadium_left(self, p, old, attacking=False):
        t = self.t
        if old and trainers.stadium_kind(self.raw(old)) == "ange":
            for side in (p, 1 - p):
                for pk in t.zone(side, "bench") + ([] if attacking else t.zone(side, "active")):
                    if self.name(pk) == "Mega Floette ex" and pk.marks >= self.hp(pk) and self.knock_out(1 - side, pk):
                        return

    def discard_stadium(self, p, attacking=False):
        old = self.stadium()
        if old:
            with self.t.step(f"{self.name(old)} goes to the discard pile.", p):
                self.t.move(old, "discard", spill=True)
            self.stadium_left(p, old, attacking)

    def healing(self, amount):
        here = self.stadium()
        return amount * 2 if here and trainers.stadium_kind(self.raw(here)) == "trench" else amount

    def use_stadium(self, p):
        """`p` uses the Stadium in play (trainers.stadium_plan) for this turn."""
        t, here = self.t, self.stadium()
        with t.step(f"{t.names[p]} uses {self.name(here)}.", p):
            self.stadium_use[p] = t.turn
        for (_, _, do, _), m in trainers.stadium_plan(self.raw(here)):
            do(self, p, m, here)

    def stadium_worth(self, p, x):
        """What using Stadium `x` this turn is worth to `p` (0 for one with neither a plan nor a bench toll, or when it
        can't be used now)."""
        pl = trainers.stadium_plan(self.raw(x))
        if pl:
            return trainers.worth(self, p, x, pl) or 0
        if trainers.stadium_kind(self.raw(x)) == "trench":
            side = self.t.zone(p, "active") + self.t.zone(p, "bench")
            return 1 if any(pk.marks for pk in side) else 0.25
        if trainers.stadium_kind(self.raw(x)) == "retreat":
            active = self.t.zone(p, "active")
            if not active or not self.t.zone(p, "bench") or self.free_retreat(active[0]):
                return 0
            raw = self.raw(active[0])
            change = trainers.stadium_retreat(self.raw(x), raw)
            cost = int(raw.get("retreat") or 0)
            new_cost = 0 if change == "none" else max(0, cost + (change or 0))
            return max(0, cost - new_cost)
        if trainers.stadium_kind(self.raw(x)) == "bench-toll":
            return self.bench_toll_worth(p, x)
        return 0

    def bench_toll_worth(self, p, x):
        """Bench-toll Stadium `x` is worth a little to `p` while no Basic Pokémon in `p`'s hand would be hurt by it."""
        hand = self.t.zone(p, "hand")
        hurt = any(self.is_basic(y) and trainers.bench_toll(self.raw(x), self.raw(y), from_hand=True) for y in hand)
        return 0 if hurt else 0.5

    def ai_ange_floette(self, p):
        """Replace Prism Tower when the HP bonus helps more of our Pokémon than theirs."""
        t = self.t
        hand = t.zone(p, "hand")
        ange = next((x for x in hand if self.name(x) == "Ange Floette" and trainers.stadium_kind(self.raw(x)) == "ange"), None)
        if not ange:
            return False

        def beneficiaries(side):
            return sum(self.name(x) == "Mega Floette ex" for x in t.zone(side, "active") + t.zone(side, "bench"))

        if beneficiaries(p) <= beneficiaries(1 - p):
            return False
        if self.stadium_block(p, ange):
            tower = next((x for x in hand if self.name(x) == "Prism Tower" and not self.stadium_block(p, x)), None)
            if not tower:
                return False
            self.play_stadium(p, tower)
        self.play_stadium(p, ange)
        return True

    def ai_stadium(self, p):
        """The AI plays the Stadium in its hand worth the most to use now, if that beats the one in play (never one of
        the same name), then uses the Stadium in play when that is worth something."""
        t, here = self.t, self.stadium()
        if self.ai_ange_floette(p):
            return
        if self.stadium_turn.get(p) != t.turn:
            now = self.stadium_worth(p, here) if here and self.stadium_use.get(p) != t.turn else 0
            best = max(((self.stadium_worth(p, x), x) for x in t.zone(p, "hand") if self.raw(x).get("trainerType") == "Stadium"
                        and not self.stadium_block(p, x)),
                       key=lambda vx: vx[0], default=(0, None))
            if best[1] and best[0] > max(now, 0):
                self.play_stadium(p, best[1])
                if t.winner is not None:
                    return
        here = self.stadium()
        if here and trainers.stadium_plan(self.raw(here)) and self.stadium_use.get(p) != t.turn and self.stadium_worth(p, here) > 0:
            self.use_stadium(p)

    def prevent_deck_out(self, p):
        """Before attacking, save a hand card for the next draw if the deck is empty."""
        t = self.t
        if t.zone(p, "deck") or self.topdeck_turn.get(p) == t.turn:
            return
        hand = t.zone(p, "hand")
        if not hand:
            return
        here = self.stadium()
        if not here or trainers.stadium_kind(self.raw(here)) != "topdeck":
            if len(hand) < 2 or self.stadium_turn.get(p) == t.turn:
                return
            stadium = next((x for x in hand if self.raw(x).get("trainerType") == "Stadium"
                            and trainers.stadium_kind(self.raw(x)) == "topdeck"), None)
            if not stadium or self.stadium_block(p, stadium):
                return
            self.play_stadium(p, stadium)
            if t.winner is not None:
                return
        self.do_topdeck(p)

    def do_topdeck(self, p):
        """A Stadium's 'put a card from your hand on top of your deck': the AI puts back its least needed card."""
        t = self.t
        hand = t.zone(p, "hand")
        ai = [min(hand, key=lambda x: trainers.need(self, p, x))] if hand and p not in t.humans else []
        got = trainers.choose_cards(self, p, hand, 1, "Choose a card to put on top of your deck", ai=ai)
        if got:
            self.topdeck_turn[p] = t.turn
            with t.step(f"{t.names[p]} puts a card from their hand on top of their deck ({self.name(self.stadium())}).", p):
                t.move(got[0], "deck", top=True)

    def fuzzed(self, score):
        return score * (1 + self.t.rng.uniform(-self.fuzz, self.fuzz)) if self.fuzz else score

    def slips(self):
        """Whether the AI misses something this time (see FUZZ)."""
        return bool(self.fuzz) and self.t.rng.random() < self.fuzz

    # --- Card facts ---------------------------------------------------------------------

    def played_report(self, card):
        """Every card: `odd`, a link to say it did something unexpected (the corner of its popup); a Trainer also
        `report`, said from the discard: it didn't do what it says."""
        raw = self.raws.get(card.id) or {}
        text = [raw.get("effect") or ""] + [f"{a.get('name')}: {a.get('effect') or a.get('damage') or ''}"
                                            for a in (raw.get("abilities") or []) + (raw.get("attacks") or [])]
        out = {"odd": report_url(raw, raw.get("name"), "\n> ".join(t for t in text if t), odd=True)}
        if raw.get("category") == "Trainer":
            out.update(report=report_url(raw, raw.get("name"), raw.get("effect"), wrong=True), report_label="Report a wrong effect")
        return out

    def raw(self, piece):
        return self.raws.get(piece.card.id) or {}

    def name(self, piece):
        return self.raw(piece).get("name") or piece.card.name

    def is_pokemon(self, piece):
        return self.raw(piece).get("category") == "Pokemon"

    @staticmethod
    def _search(m):
        """A HAND_SEARCH match in trainers' terms: group 2 the count (None: 1), group 3 the kind."""
        return type("M", (), {"group": lambda _, i: {2: m.group(1), 3: m.group(2)}[i]})()

    def active_is(self, piece, kinds):
        """Whether a Pokémon is one of the kinds an attack names (IF_ACTIVE_IS): "Evolution Pokémon", "Pokémon ex",
        "{G} Pokémon", "Grass or Metal Pokémon", "Pokémon V or Pokémon-GX"."""
        raw, name = self.raw(piece), self.name(piece)
        types = set(raw.get("types") or [])
        for kind in re.split(r" or (?=Pokémon|\{|Evolution|Basic|Stage)", kinds):
            kind = kind.removesuffix(" Pokémon").replace("<em>ex</em>", "ex").replace("{ex}", "ex")
            if kind in CONDITIONS and kind in piece.tags:
                return True
            if kind == "Evolution" and raw.get("stage") not in (None, "Basic"):
                return True
            if kind in ("Basic", "Stage 1", "Stage 2") and raw.get("stage") == kind.replace(" ", ""):
                return True
            if kind.startswith("Pokémon"):
                tag = kind.removeprefix("Pokémon").lstrip(" -")
                if re.search(rf"[- ]{tag}$" if tag in ("EX", "GX") else rf" {tag}$", name):
                    return True
            elif re.fullmatch(r"\{\w\}", kind):
                if SYMBOL_TYPE.get(kind[1]) in types:
                    return True
            elif any(t in types for t in kind.split(" or ")):
                return True
        return False

    def is_basic(self, piece):
        return self.is_pokemon(piece) and self.raw(piece).get("stage") == "Basic"

    def hp(self, piece):
        hp = int(self.raw(piece).get("hp") or 0) + trainers.tool_hp(self, piece) + self.ability_hp(piece)
        if self.name(piece) == "Mega Floette ex" and piece.zone in ("active", "bench"):
            here = self.stadium()
            if here and trainers.stadium_kind(self.raw(here)) == "ange":
                hp += 150
        return hp

    def side_abilities(self, piece):
        """(Pokémon, Ability text) for each Ability on `piece`'s side in play that could reach it (its own and its side's)."""
        side = next((q for q in (0, 1) if piece in self.t.zone(q, "active") + self.t.zone(q, "bench")), None)
        mons = self.t.zone(side, "active") + self.t.zone(side, "bench") if side is not None else [piece]
        for x in mons:
            for ab in self.raw(x).get("abilities") or []:
                yield x, ability_text(ab)

    def has_type(self, piece, sym):
        return sym in {TYPE_SYMBOL.get(y) for y in self.raw(piece).get("types") or []}

    def ability_hp(self, piece):
        """HP the always-on Abilities in play give `piece` (MORE_HP)."""
        more = 0
        for x, eff in self.side_abilities(piece):
            for pat, scope in MORE_HP:
                if not (m := pat.fullmatch(eff)) or scope == "self" and x is not piece:
                    continue
                n, typed = int(m.group("n")), [m.group(k) for k in range(1, m.re.groups + 1) if k not in m.re.groupindex.values()]
                sym = typed and (typed[0] or TYPE_SYMBOL.get(typed[1] or "", "?"))
                if tool := m.groupdict().get("tool"):
                    more += n if any(self.name(e) == tool for e in piece.attached) else 0
                elif "Special" in pat.pattern:
                    more += n if any(self.raw(e).get("category") == "Energy" and not trainers.is_basic_energy(self.raw(e))
                                     for e in piece.attached) else 0
                elif "for each" in pat.pattern:
                    more += n * sum(sym in e for e in self.energies(piece))
                elif "or more" in pat.pattern:
                    more += n if sum(sym in e for e in self.energies(piece)) >= int(m.group("k")) else 0
                elif self.has_type(piece, sym):
                    more += n
        return more

    def less_damage(self, attacker, defender, when):
        """How much less damage `defender` takes from `attacker`'s attack (LESS_DAMAGE), `when` 'before' or 'after'
        Weakness and Resistance."""
        less = 0
        for x, eff in self.side_abilities(defender):
            for pat, scope, at in LESS_DAMAGE:
                if at != when or not (m := pat.fullmatch(eff)) or scope == "self" and x is not defender:
                    continue
                g = m.groupdict()
                if g.get("full") and defender.marks or g.get("active") and x.zone != "active":
                    continue
                if g.get("energy") and not self.energies(defender):
                    continue
                if "a" in g and (g["a"] or g["at"]):
                    syms = {g["a"] or TYPE_SYMBOL.get(g["at"], "?"), g["b"] or TYPE_SYMBOL.get(g["bt"], "?")}
                    if not any(self.has_type(attacker, y) for y in syms):
                        continue
                if when == "before" and attacker.zone != "active":
                    continue
                less += int(g.get("n") or g.get("m"))
        return less

    def free_retreat(self, piece):
        """The name of an Ability (FREE_RETREAT) that takes away `piece`'s Retreat Cost now, or None."""
        mine = self.t.zone(piece.owner, "active") + self.t.zone(piece.owner, "bench")
        for x in [piece] + [y for y in mine if y is not piece]:
            for ab in self.raw(x).get("abilities") or []:
                for pat, whose, test in FREE_RETREAT:
                    if (m := pat.fullmatch((ab.get("effect") or "").strip())) and (whose != "self" or x is piece) and test(m, self, piece):
                        return ab.get("name")
        return None

    def retreat_cost(self, piece):
        """`piece`'s Retreat Cost now: its printed one, changed by the Stadium in play (Beach Court: Basic Pokémon {C} less)."""
        if self.free_retreat(piece):
            return 0
        cost, here = int(self.raw(piece).get("retreat") or 0), self.stadium()
        change = here is not None and trainers.stadium_retreat(self.raw(here), self.raw(piece))
        return 0 if change == "none" else max(0, cost + (change or 0))

    def energies(self, piece):
        return [energy_provides(self.raw(e)) for e in piece.attached if self.raw(e).get("category") == "Energy"]

    def attacks(self, piece):
        attacks = self.raw(piece).get("attacks") or []
        reduction = sum(m["cost"].count("{C}") for m in trainers.choice_bands(self, piece))
        alternate = {}
        for ab in self.raw(piece).get("abilities") or []:
            text = ability_text(ab)
            if m := SOLIDARITY.fullmatch(text):
                names = set(m[1].replace(", and ", ", ").split(", "))
                side = self.t.zone(piece.owner, "active") + self.t.zone(piece.owner, "bench")
                if names <= {self.name(pk) for pk in side}:
                    reduction = max((len(atk.get("cost") or []) for atk in attacks), default=0)
            if m := DISCARD_COST.fullmatch(text):
                if any(m[1] in self.name(x) for x in self.t.zone(1 - piece.owner, "discard")):
                    alternate[m[2]] = ["Colorless"] * m[3].count("{C}")
        if not reduction and not alternate:
            return attacks
        adjusted = []
        for atk in attacks:
            cost = list(alternate.get(atk.get("name"), atk.get("cost") or []))
            for _ in range(min(reduction, cost.count("Colorless"))):
                cost.remove("Colorless")
            adjusted.append({**atk, "cost": cost})
        return adjusted

    def repeat_blocked(self, p, atk):
        match = NO_REPEAT.search(atk.get("effect") or "")
        return bool(match and self.attack_turn.get((p, match[1])) == self.t.turn - 2)

    def payable(self, piece):
        if ATTACK_LOCK in piece.tags and piece.state.get("lariat_lock") == self.t.turn:
            return []
        e = self.energies(piece)
        locked = piece.state.get("locked")       # (turn, attack name or None for every attack)
        return [a for a in self.attacks(piece) if can_pay(a.get("cost") or [], e)
                and not self.repeat_blocked(piece.owner, a) and not (locked and locked[0] == self.t.turn and locked[1] in (None, a.get("name")))]

    def ready_damage(self, piece):
        """The best expected damage it can do now (0 if no attack is paid for)."""
        n = len(self.energies(piece))
        return max((expected_damage(a, n) for a in self.payable(piece) if not self.does_nothing(piece, a)), default=0)

    def does_nothing(self, a, atk):
        """Why `a`'s attack `atk` does nothing now, by its own text (e.g. a Prize card count), or None."""
        t, text, p = self.t, atk.get("effect") or "", a.owner
        if m := PRIZE_IF.search(text):
            who = 1 - p if m.group(1) == "your opponent" else p
            n, wanted = len(t.zone(who, "prizes")), {int(m.group(4))} | ({int(m.group(5))} if m.group(5) else set())
            more, fewer = m.group(6) == " or more", m.group(6) in (" or fewer", " or less")
            holds = (n >= min(wanted)) if more else (n <= max(wanted)) if fewer else n in wanted
            if holds != m.group(2).endswith("t have"):   # the "If ..." part is true
                whose = "your opponent has" if who != p else "you have"
                return f"{whose} {self.plural(n, 'Prize card')} left"
        if EVOLVED_NOTHING.search(text) and self.evolved_this_turn(a, None):
            return "it evolved this turn"
        if NOT_EX_IF.search(text):
            d = t.zone(1 - p, "active")
            if not d or not re.search(r"[- ]EX$", self.name(d[0])):
                return "the opponent's Active Pokémon isn't a Pokémon-EX"
        if NOT_CONFUSED_IF.search(text) and "Confused" not in a.tags:
            return "it isn't Confused"
        if (m := HAND_COST.search(text)) and m.group("nothing"):
            n, cards = self.hand_cost(p, m)
            if cards is not None and len(cards) < n:
                word = hand_card_word(m)
                return (f"{t.names[p]} has no {word} in hand to discard" if not cards else
                        f"{t.names[p]} has only {len(cards)} {word}{'' if len(cards) == 1 else 's'} in hand, not {n}")
        return None

    def best_attack_need(self, piece, extra=()):
        """(Energy still needed for its strongest attack, that attack's damage), with `extra` attached too."""
        e = self.energies(piece) + list(extra)
        best = None
        for a in self.attacks(piece):
            d = expected_damage(a, len(e))
            if d and (best is None or d > best[1]):
                best = (missing(a.get("cost") or [], e), d)
        return best or (99, 0)

    def adjusted(self, damage, attacker, defender, atk=None):
        """`damage` after reductions, Weakness, Resistance and guards; `self.why` says what changed it and `self.calc`
        writes it as a sum for the attack's spotlight ("50×2", "40−10", "(50−10)×2"), None when nothing did. An attack
        `atk` that SHRED says isn't affected by effects on the defender skips its reductions and guards."""
        text = (atk or {}).get("effect") or ""
        ignore = IGNORE_TYPES.search(text)
        pierce = SHRED.search(text) or (ignore and ignore["pierce"])
        types = set(self.raw(attacker).get("types") or [])
        self.why, calc, ops = [], str(damage or 0), 0     # "Weakness ×2", "Resistance −30": said after the attack's damage
        def less(n):
            nonlocal calc, ops
            if n:
                calc, ops = f"{calc}−{n}", ops + 1
        before = self.less_damage(attacker, defender, "before") if damage and not pierce else 0
        if damage:
            before += self.charm_reduction(attacker)
        out = max(0, damage - before) if damage else damage
        less(before)
        apply_types = damage and not (defender.zone == "bench" and TARGET_DAMAGE.fullmatch(text))
        for w in (self.raw(defender).get("weaknesses") or []) if apply_types and not (ignore and ignore["weak"]) else []:
            if w.get("type") in types:
                v = str(w.get("value") or "×2")
                if v.startswith("+"):
                    out, calc = out + int(v.strip("+")), f"{calc}+{int(v.strip('+'))}"
                else:
                    out, calc = out * 2, f"({calc})×2" if ops else f"{calc}×2"
                ops += 1
                self.why.append(f"{w['type']} Weakness {v.replace('x', '×')}")
                break
        for r in (self.raw(defender).get("resistances") or []) if apply_types and not ignore else []:
            if r.get("type") in types:
                v = abs(int(str(r.get("value") or "-30").replace("−", "-")))
                out = max(0, out - v)
                less(v)
                self.why.append(f"{r['type']} Resistance −{v}")
                break
        if out and not pierce and self.ex_shielded(defender, attacker):
            self.why.append(f"{self.name(defender)} is protected from Pokémon ex")
            self.calc = None
            return 0
        if (out and not pierce and BASIC_SHIELD in defender.tags
                and defender.state.get("basic_guard") == self.t.turn and self.is_basic(attacker)):
            self.why.append(f"{self.name(defender)} is protected from Basic Pokémon")
            self.calc = None
            return 0
        guard = self.current_guard(defender)      # (the turn it lasts for, how much less (None: all), effects too)
        if out and guard and not pierce:
            out = 0 if guard[1] is None else max(0, out - guard[1])
            if guard[1] is None:
                ops = 0                          # no damage at all: no sum to show
            else:
                less(guard[1])
            self.why.append(f"{self.name(defender)}'s {defender.state.get('guard_by', 'last attack')}: "
                            + ("no damage" if guard[1] is None else f"−{guard[1]}"))
        if out and not pierce:
            after = self.less_damage(attacker, defender, "after")
            out = max(0, out - after)
            less(after)
        self.calc = calc if ops else None
        return out

    def draw_count(self, p, m):
        """How many cards a DRAW match has seat `p` draw now."""
        hand = len(self.t.zone(p, "hand"))
        if m.group(1) or m.group(2):
            return int(m.group(2) or 1)
        return max(0, (int(m.group(3)) if m.group(3) else len(self.t.zone(1 - p, "hand"))) - hand)

    def ex_shielded(self, piece, attacker):
        return (piece.state.get("ex_shield") == self.t.turn and trainers.EX_SHIELD in piece.tags
                and attacker.owner != piece.owner and self.active_is(attacker, "Pokémon ex"))

    def current_guard(self, piece):
        """Switching out clears the visible tag and ends protection immediately."""
        guard = piece.state.get("guard")
        tag = piece.state.get("guard_tag")
        if guard and guard[0] == self.t.turn and (not tag or tag in piece.tags):
            return guard
        return None

    def shielded(self, piece, attacker=None):
        """Whether the effects of attacks done to `piece` are prevented this turn (PROTECT)."""
        guard = self.current_guard(piece)
        return bool(guard and guard[2]) or (
            attacker is not None and self.ex_shielded(piece, attacker))

    def knocks_out(self, a, d):
        """Whether `a` can Knock Out `d` now, even with every coin tails."""
        n = len(self.energies(a))
        return any(self.adjusted(self.damage(a, d, atk, n, lambda: False), a, d, atk) >= self.hp(d) - d.marks for atk in self.payable(a))

    def damage(self, a, d, atk, n, flip):
        """Damage before Weakness and Resistance, with the attacker's Tools."""
        if self.does_nothing(a, atk):
            return 0
        base = attack_damage(atk, n, flip)
        text = atk.get("effect") or ""
        if m := MILL_DAMAGE.fullmatch(text):
            hits = atk.get("mill_hits")
            if hits is None:
                hits = self.expected_mill_hits(a.owner, m)
            base = (base if m[4] else 0) + round(int(m[3]) * hits)
        if m := PER_THEIR_BENCH.search(text):
            per = int(m.group(1)) * len(self.t.zone(d.owner, "bench"))
            base = base + per if m.group(2) else per
        if m := PER_DISCARD.search(text):
            per = min(int(m.group(1)) * self.discard_count(d.owner if m.group(4) else a.owner, m), int(m.group("cap") or 10**6))
            base = base + per if m.group(2) else per
        if (m := PER_IN_PLAY.search(text)) and (test := discard_kind(m.group("kind"))) not in (None, "type"):
            side = 1 - a.owner if m.group(4) else a.owner
            per = int(m.group(2)) * self.in_play_count(side, test)
            base = base + per if m.group(1) or m.group(3) else per
        if m := REVEAL_COUNT.search(text):
            per = int(m.group(2)) * self.reveal_count(a.owner, m)
            base = base + per if m.group(3) else per
        if (m := PER_THEIR_RETREAT.search(text)) and d is not None:
            per = int(m.group("n") or m.group("tn")) * self.retreat_cost(d)
            base = max(0, base - per) if m.group("minus") or m.group("how") == "less " else base + per if m.group("how") else per
        if (m := NO_RETREAT_IF.search(text)) and d is not None and not self.retreat_cost(d):
            base += int(m.group(1))
        if m := PER_OWN_COUNTER.search(text):
            own = m[3] == "this Pokémon" or self.name(a).endswith(m[3])
            whose = a if own else d if m[3] in THEIR_ACTIVE else None
            if whose is not None:
                amount = int(m[1]) * (whose.marks // 10)
                if m[2] == "less":
                    base = max(0, base - amount)
                else:
                    base = base + amount if m[2] else amount
        if m := BENCH_PAIR.search(text):
            names = [self.name(pk) for pk in self.t.zone(a.owner, "bench")]
            if m[1] in names:
                names.remove(m[1])
                if m[2] in names:
                    base += int(m[3])
        if (m := RETALIATE.search(text)) and self.last_attack_ko.get(a.owner) == self.t.turn - 1:
            base += int(m.group(1))
        if (m := IF_DAMAGED.search(text)) and d.marks:
            base += int(m.group(1))
        if (m := IF_EVOLVED.search(text)) and self.evolved_this_turn(a, m.group("evolved_from")):
            base += int(m.group("more"))
        if (m := DISCARD_STADIUM.search(text)) and m[2] and self.stadium() and atk.get("discard_stadium", True):
            base += int(m[2])
        if (m := OWN_STADIUM.search(text)) and self.t.zone(a.owner, "stadium"):
            base += int(m[1])
        if (m := DAMAGED_BENCH.search(text)) and any(x.marks for x in self.t.zone(a.owner, "bench")):
            base += int(m[1])
        if m := OPPONENT_TYPE.search(text):
            if any(self.has_type(x, m[1]) for x in self.t.zone(d.owner, "active") + self.t.zone(d.owner, "bench")):
                base += int(m[2])
        if (m := IF_ACTIVE_IS.search(text)) and self.active_is(d, m.group(1)):
            base += int(m.group(2))
        if m := IF_ENERGY_IN_PLAY.search(text):
            sym = m.group(2) or (TYPE_SYMBOL[m.group(3)] if m.group(3) else None)
            mine = [x for z in ("active", "bench") for x in self.t.zone(a.owner, z)]
            if sum(sym is None or sym in e for x in mine for e in self.energies(x)) >= int(m.group(1)):
                base += int(m.group(4))
        if m := ACTIVE_ENERGY.search(text):
            amount = int(m[1]) * len(self.energies(d))
            if m[2] == "more":
                base += amount
            elif m[2] == "less":
                base = max(0, base - amount)
            else:
                base = amount
        if m := PER_ENERGY_ALL.search(text):
            sym = m.group(3) or (TYPE_SYMBOL[m.group(4)] if m.group(4) else None)
            side = d.owner if m.group(5) else a.owner
            pks = [x for z in ("active", "bench") for x in self.t.zone(side, z) if not m.group(6) or self.name(x).startswith(m.group(6) + " ")]
            per = int(m.group(1)) * sum(sym is None or sym in e for x in pks for e in self.energies(x))
            base = base + per if m.group(2) else per
        hand = self.t.zone(d.owner, "hand")
        if m := PER_HAND_CARD.search(text):
            per = int(m.group(1)) * len(hand)
            base = base + per if m.group(2) else per
        if m := PER_HAND_KIND.search(text):
            base = int(m.group(1)) * sum(map(self.kind_of(m.group(2)), hand))     # "30×": the count times 30, not plus
        if (m := IF_HAND_ENERGY.search(text)) and any(map(self.kind_of("Energy"), hand)):
            base += int(m.group(1))
        if (m := IF_FEW_IN_HAND.search(text)) and len(hand) <= int(m.group(1)):
            base += int(m.group(2))
        if d.zone == "bench" and TARGET_DAMAGE.fullmatch(text):
            return base
        boost = a.state.get("attack_boost")
        if base and d.zone == "active" and BOOSTED in a.tags and boost and boost[0] == self.t.turn:
            base += boost[1]
        return base + trainers.tool_damage(self, a, d) if base else base

    def discard_count(self, p, m):
        """How many cards in `p`'s discard pile a PER_DISCARD match counts (0 for a kind not understood)."""
        test, pile = discard_kind(m.group("kind")), self.t.zone(p, "discard")
        if test == "type":
            return len({t for x in pile if is_basic_energy(self.raw(x)) for t in energy_provides(self.raw(x))})
        if test is None:
            return 0
        atk = m.group("atk")
        return sum(1 for x in pile if test(self, x) and (not atk or any(y and y.get("name") == atk for y in self.attacks(x))))

    def revealable(self, p, m):
        """The cards in `p`'s hand a REVEAL_COUNT match may reveal ([] for a kind not understood)."""
        test = discard_kind(m.group("kind"))
        return [x for x in self.t.zone(p, "hand") if test not in (None, "type") and test(self, x)]

    def in_play_count(self, p, test):
        """How many of `p`'s Pokémon in the Active Spot and on the Bench pass `test` (PER_IN_PLAY)."""
        return sum(1 for z in ("active", "bench") for x in self.t.zone(p, z) if test(self, x))

    def reveal_count(self, p, m):
        """What a REVEAL_COUNT match counts: the cards revealed (the person's picks this attack, else all it may reveal),
        or their different types."""
        shown = self.revealed if getattr(self, "revealed", None) is not None else self.revealable(p, m)
        if m.group("per") == "card":
            return len(shown)
        if m.group("per") == "type of basic Energy":
            return len({t for x in shown for t in energy_provides(self.raw(x))})
        return len({t for x in shown for t in self.raw(x).get("types") or []})

    def reveal_for(self, a, atk):
        """`a`'s attack's reveal from the hand (REVEAL_COUNT), before its damage: a person picks the cards (or none), the
        AI shows all it may (showing costs nothing); the cards stay in the hand."""
        t, p = self.t, a.owner
        self.revealed = None
        if not (m := REVEAL_COUNT.search(atk.get("effect") or "")) or not (cards := self.revealable(p, m)):
            return
        got = trainers.choose_cards(self, p, cards, len(cards), f"Choose the cards to reveal for {atk.get('name')}", ai=cards, place="your hand")
        self.revealed = got
        if got:
            with t.step(f"{t.names[p]} reveals {', '.join(self.name(x) for x in got)} from their hand.", p):
                pass

    def hand_cost(self, p, m):
        """(how many, the cards in `p`'s hand that may pay) for a HAND_COST match; the cards are None for a kind not understood."""
        n = trainers.count(m.group(1)) if m.group(1) in ("a", "an") else int(m.group(1))
        test = trainers.kind_test(self, m.group("kind"))
        return n, test and [x for x in self.t.zone(p, "hand") if test(x)]

    def pay_hand_cost(self, a, atk):
        """`a`'s attack's cost of cards from the hand (HAND_COST): a person picks them, the AI those it needs least.
        Whether any were discarded, for "If you do, your opponent discards ..." (THEY_DISCARD)."""
        t, p = self.t, a.owner
        if not (m := HAND_COST.search(atk.get("effect") or "")):
            return False
        n, cards = self.hand_cost(p, m)
        if not cards:
            return False
        n = min(n, len(cards))
        got = trainers.choose_cards(self, p, cards, n, f"Choose {'a' if n == 1 else n} {hand_card_word(m)}{'' if n == 1 else 's'} to discard for {atk.get('name')}",
                                    ai=sorted(cards, key=lambda x: trainers.need(self, p, x))[:n], exact=True)
        with t.step(f"{t.names[p]} discards {', '.join(self.name(x) for x in got)} from their hand.", p):
            for x in got:
                t.move(x, "discard")
        if got and (k := m.group("draw")):
            k = trainers.count(k) if k == "a" else int(k)
            with t.step(f"{t.names[p]} draws {self.plural(k, 'card')}.", p):
                t.draw(p, k)
        return bool(got)

    def kind_of(self, kind):
        """A test for a card kind an attack counts: Trainer, Supporter or Energy."""
        if kind == "Supporter":
            return lambda x: self.raw(x).get("trainerType") == "Supporter"
        return lambda x: self.raw(x).get("category") == kind

    def plural(self, n, word):
        return f"{n} {word}{'' if n == 1 else 's'}"

    # --- The game ----------------------------------------------------------------------

    def play(self):
        t = self.t
        solo = t.solo_turns is not None      # player 1 is the practice target: it never acts
        players = (0,) if solo else (0, 1)
        for p in players:
            if not t.stacked:
                t.shuffle(p)
        if solo:
            first = 0
            with t.step(f"{t.names[1]}: {t.names[0]} goes first, and it never attacks or plays cards.", 1):
                target, *prizes = t.zone(1, "deck")
                t.move(target, "active")
                for x in prizes:
                    t.move(x, "prizes")
        else:
            with t.step(f"Coin flip: heads, {t.names[0]} goes first; tails, {t.names[1]} does."):
                first = 0 if t.flip("Who goes first") else 1
        mulligans = [0, 0]
        for p in players:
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
        for p in players:
            if mulligans[1 - p]:
                with t.step(f"{t.names[p]} draws {self.plural(mulligans[1 - p], 'card')} for {t.names[1 - p]}'s mulligans.", p):
                    t.draw(p, mulligans[1 - p])
        for p in players:
            basics = sorted((x for x in t.zone(p, "hand") if self.is_basic(x)), key=self.setup_rank)
            pick = len(basics) > 1 and t.choose(p, "Choose your Active Pokémon", [     # one Basic: it goes Active unasked
                {"id": f"active:{x.uid}", "label": f"{self.name(x)} to the Active Spot", "short": "Make Active", "uids": [x.uid]} for x in basics],
                unlisted=UNLISTED_ACTIVE)
            first_up = t.pieces[int(pick.split(":")[1])] if pick else basics[0]
            why = " (the only Basic Pokémon in their hand)" if p in t.humans and len(basics) == 1 else ""     # so no one asked
            with t.step(f"{t.names[p]} puts {self.name(first_up)} in the Active Spot{why}.", p):
                t.move(first_up, "active")
                t.played(first_up)
                first_up.state["in"] = 0
            rest = [x for x in basics if x is not first_up]
            if p in t.humans:
                if rest:     # none left: no Bench to ask about
                    self.setup_bench(p, rest)
            else:
                self.bench_basics(p, rest)
            with t.step(f"{t.names[p]} sets aside {PRIZES} Prize cards.", p):
                t.draw(p, PRIZES, dst="prizes")
        p = first
        while True:
            self.unguard()
            t.next_turn(p)
            if solo and p == 1:
                p = 0
                continue
            if not t.zone(p, "deck"):
                return t.end(1 - p, f"{t.names[p]} can't draw a card, so {t.names[1 - p]} wins.")
            with t.step(f"{t.names[p]} draws a card.", p):
                t.draw(p)
            if p in t.humans:
                if self.human_turn(p) or self.checkup(p):
                    return
                p = 1 - p
                continue
            self.play_trainers(p, late=False)
            if t.winner is not None or self.bench_basics(p, [x for x in t.zone(p, "hand") if self.is_basic(x)]):
                return
            self.ai_stadium(p)
            if t.winner is not None:
                return
            self.use_abilities(p)
            if t.winner is not None:
                return
            if t.turn > 2:
                self.evolve(p)
            self.attach_energy(p)
            self.attach_tools(p)
            self.retreat(p)
            self.play_trainers(p, late=True)
            self.prevent_deck_out(p)
            if t.winner is not None:
                return
            if t.turn > 1 and self.attack(p) or self.checkup(p):
                return
            if solo and len(t.own_turns(0)) >= t.solo_turns:
                return t.end(None, f"{t.names[0]} played {self.plural(t.solo_turns, 'turn')}.")
            p = 1 - p

    def play_trainers(self, p, late):
        """Play Items and a Supporter while one is worth something; `late`: the ones played just before attacking
        (switching). A Supporter is kept for later when a later one is worth more now."""
        t = self.t
        for _ in range(20):
            options, held = [], 0.0
            for x in t.zone(p, "hand"):
                raw = self.raw(x)
                kind = raw.get("trainerType")
                if kind not in ("Item", "Supporter") or self.ace_block(p, x) or not trainers.plan(raw):
                    continue
                if kind == "Supporter" and (self.supporter_turn == t.turn or t.turn == 1):
                    continue
                v = trainers.worth(self, p, x)
                if v is None or v <= 0:
                    continue
                if trainers.is_late(raw) == late:
                    options.append((v, kind, x))
                elif kind == "Supporter":
                    held = max(held, v)
            options = [o for o in options if o[1] != "Supporter" or o[0] >= held]
            if not options:
                return
            v, kind, x = max(options, key=lambda o: o[0])
            if kind == "Supporter":
                self.supporter_turn = t.turn
            trainers.play(self, p, x)
            if not late and self.bench_basics(p, [y for y in t.zone(p, "hand") if self.is_basic(y)]):
                return

    def attach_tools(self, p):
        """Each Tool that is played goes on a Pokémon without one: the Active Pokémon if it gains from it, else the
        Benched Pokémon with the strongest attack."""
        t = self.t
        for tool in [x for x in t.zone(p, "hand") if self.raw(x).get("trainerType") == "Tool" and trainers.plan(self.raw(x))]:
            if self.ace_block(p, tool):
                continue
            free = [pk for pk in t.zone(p, "active") + t.zone(p, "bench") if not trainers.tool_why_not(self, tool, pk)]
            for (_, kind), match in trainers.plan(self.raw(tool)):
                if kind == "choice band":
                    free = [pk for pk in free if trainers.band_fits(self, pk, match)]
            if not free:
                continue
            if self.name(tool) == "Burning Scarf":
                fire = [x for x in free if self.has_type(x, "R")]
                if not fire:
                    continue
                free = [x for x in fire if any("Burning Scarf" in ability_text(ab) for ab in self.raw(x).get("abilities") or [])] or fire
            pk = max(free, key=lambda x: (x.zone == "active", self.best_attack_need(x)[1]))
            self.attach_tool(p, tool, pk)

    def attach_card(self, p, card, pk):
        """`p` attaches `card` (an Energy or a Tool) from the hand to `pk`."""
        t = self.t
        with t.step(f"{t.names[p]} attaches {self.name(card)} to {self.name(pk)}.", p):
            t.attach(card, pk)
            t.played(card)

    def attach_tool(self, p, tool, pk):
        """Attaches `tool` to `pk`; a Tool that keeps Special Conditions off (trainers.tool_immune) also removes any `pk`
        already has."""
        self.attach_card(p, tool, pk)
        if trainers.tool_immune(self, pk) and any(c in CONDITIONS for c in pk.tags):
            self.t.tag(pk, [c for c in pk.tags if c not in CONDITIONS])

    def after_effects(self, a, atk, coin=None):
        """The attacker's own effects: discarding Energy from it, not attacking next turn. `coin`: the attack's coin
        (True heads) if it already flipped one, for an "If tails" of its own."""
        t, text = self.t, atk.get("effect") or ""
        if shot := TARGET_DAMAGE.fullmatch(text):
            text = f"Discard {shot['cost']} from this Pokémon." if shot["cost"] else ""
        for pattern, zone in ((DISCARD, "discard"), (TO_HAND, "hand")):
            if m := pattern.search(text):
                self.energy_off(a, atk, m, zone)
        if (m := LOCK.search(text)) and (not m.group("flip") or not (coin if coin is not None else t.flip(atk.get("name", "")))):
            a.state["locked"] = (t.turn + 2, m.group("name"))

    def attached_energy(self, a, kind):
        sym = kind[1] if kind and kind[0] == "{" else TYPE_SYMBOL.get(kind, "?")
        return [x for x in a.attached if self.raw(x).get("category") == "Energy"
                and (not kind or kind == "Basic" and is_basic_energy(self.raw(x)) or kind == "Special" and not is_basic_energy(self.raw(x))
                     or sym in energy_provides(self.raw(x)))]

    def energy_off(self, a, atk, m, zone):
        """Takes the Energy a DISCARD or TO_HAND match names off `a`, into its owner's `zone` ("discard" or "hand"). Which
        ones is a choice when they differ: the AI keeps what pays this attack."""
        t, kind = self.t, m.group(2)
        pool = self.attached_energy(a, kind)
        n = len(pool) if m.group(1) == "all" else coins(m.group(1)) if m.group(1) != "an" else 1
        got = pool[:n]
        if n < len(pool) and len({self.name(x) for x in pool}) > 1:
            keeps = lambda x: can_pay(atk.get("cost") or [], [energy_provides(self.raw(e)) for e in pool if e is not x])
            verb = "discard" if zone == "discard" else "put into your hand"
            got = trainers.choose_cards(self, a.owner, pool, n, f"Choose an Energy to {verb} from {self.name(a)}",
                                        ai=sorted(pool, key=lambda x: not keeps(x))[:n], exact=True)
        if got:
            names = ", ".join(self.name(x) for x in got)
            said = f"discards {names}" if zone == "discard" else f"puts {names} into {t.names[a.owner]}'s hand"
            with t.step(f"{self.name(a)} {said}.", a.owner):
                for x in got:
                    t.move(x, zone)

    def setup_rank(self, piece):
        """Best Active to start with first: the cheapest attack, then the most HP."""
        cheapest = min((len(a.get("cost") or []) for a in self.attacks(piece)), default=9)
        return (cheapest, -self.hp(piece))

    def bench_basics(self, p, basics, from_hand=True):
        """-> True if the game ended as they came down: the Stadium in play's bench toll (apply_bench_toll) or an Ability
        played as one comes down (ENTRY_COUNTERS) Knocked Out a Pokémon."""
        t = self.t
        room = BENCH_SIZE - len(t.zone(p, "bench"))
        basics = basics[:max(0, room)]
        if not basics:
            return False
        with t.step(f"{t.names[p]} benches {', '.join(self.name(x) for x in basics)}.", p):
            for x in basics:
                t.move(x, "bench")
                t.played(x)
                x.state["in"] = t.turn
                if t.turn:     # not at setup, where both sides' cards go down unseen
                    t.reveal(x)
        if not t.turn:
            return False
        if self.apply_bench_toll(basics, from_hand):
            return True
        if not from_hand:
            return False
        for x in basics:
            if x.zone == "bench" and (self.entry_counters(p, x) or self.on_play(p, x, "bench")):
                return True
        return False

    def apply_bench_toll(self, benched, from_hand):
        """The Stadium in play's damage counters on Pokémon just put onto a Bench (trainers.bench_toll; none at setup).
        -> True if a Knock Out ended the game."""
        t, here = self.t, self.stadium()
        if not here or not t.turn:
            return False
        hit = [(x, n) for x in benched if (n := trainers.bench_toll(self.raw(here), self.raw(x), from_hand))]
        if not hit:
            return False
        with t.step(f"{self.name(here)}: " + ", ".join(f"{self.plural(n, 'damage counter')} on {self.name(x)}" for x, n in hit) + ".",
                    hit[0][0].owner):
            for x, n in hit:
                t.mark(x, x.marks + 10 * n, source=here)
        for x, _ in hit:
            if x.zone == "bench" and x.marks >= self.hp(x) and self.knock_out(1 - x.owner, x):
                return True
        return False

    def on_play(self, p, x, how):
        """`x`'s Abilities that fire as it is played from the hand `how` ('evolve', 'bench': trainers.trigger_plan): a person
        is asked to use each or not, the AI uses one worth something; none when the rule says it can't now (no Benched
        Pokémon to switch in). -> True if the game ended."""
        t = self.t
        for i, ab in enumerate(self.raw(x).get("abilities") or []):
            got = trainers.trigger_plan(self.raw(x), i)
            if not got or got[0] != how or trainers.why_not(self, p, x, got[1]):
                continue
            if p in t.humans:
                c = t.choose(p, f"{self.name(x)}'s {ab.get('name')}: use it?", [
                    {"id": "use", "label": f"Use {ab.get('name')}", "uids": [x.uid]}, {"id": "skip", "label": "Don't use it", "uids": []}])
                if c != "use":
                    continue
            elif (trainers.worth(self, p, x, got[1]) or 0) <= 0:
                continue
            with t.step(f"{self.name(x)} uses {ab.get('name')}.", p):
                pass
            trainers.note_ability(self, p, ab.get("name"))
            for (_, _, do, _), m in got[1]:
                do(self, p, m, x)
            if t.winner is not None:
                return True
        return False

    def use_abilities(self, p):
        """The AI uses each once-a-turn Ability (trainers.ability_plan) of its Pokémon in play that is worth something."""
        t = self.t
        for x in t.zone(p, "active") + t.zone(p, "bench"):
            for i, _ in enumerate(self.raw(x).get("abilities") or []):
                pl = trainers.ability_plan(self.raw(x), i)
                if pl and x.state.get(f"ability{i}") != t.turn and x.zone in ("active", "bench") and \
                        (trainers.worth(self, p, x, pl) or 0) > 0:
                    trainers.use_ability(self, p, x, i)
                    if t.winner is not None:
                        return

    def entry_counters(self, p, x):
        """`x`'s Ability as it is benched from the hand (ENTRY_COUNTERS): damage counters on the other side's Pokémon, as
        many as it says; a person picks them one by one (or not to use it), the AI those it Knocks Out first, then the
        nearest a Knock Out. -> True if a Knock Out ended the game."""
        t, o = self.t, 1 - p
        for ab in self.raw(x).get("abilities") or []:
            m = ENTRY_COUNTERS.search(ab.get("effect") or "")
            if not m:
                continue
            many, per = (int(m.group(1)), int(m.group(2))) if m.group(1) else (int(m.group(4)), int(m.group(3)))
            pool = list(t.zone(o, "bench") if m.group(1) else t.zone(o, "active") + t.zone(o, "bench"))
            picks = trainers.rank_counter_targets(self, pool, per)[:many]
            if p in t.humans and pool:
                picks = []
                while len(picks) < min(many, len(pool)):
                    n = len(picks) + 1
                    c = t.choose(p, f"{ab.get('name')}: choose a Pokémon to put {self.plural(per, 'damage counter')} on ({n} of {many})", [
                        *({"id": f"counter:{y.uid}", "label": f"{self.name(y)}", "short": "Put it here", "uids": [y.uid], "pick": True}
                          for y in pool if y not in picks),
                        {"id": "skip", "label": "Don't use it" if not picks else "Done", "uids": []}])
                    if not c or c == "skip":
                        break
                    picks.append(t.pieces[int(c.split(":")[1])])
            if not picks:
                continue
            with t.step(f"{self.name(x)}'s {ab.get('name')}: {self.plural(per, 'damage counter')} on "
                        f"{', '.join(self.name(y) for y in picks)}.", p):
                for y in picks:
                    t.mark(y, y.marks + 10 * per, source=x)    # flies from the Pokémon whose Ability it is
            if trainers.knock_out_marked(self, p, picks):
                return True
        return False

    def evolved_this_turn(self, piece, evolved_from):
        """Whether `piece` evolved during this turn (a card under it, put down this turn), from a Pokémon named
        `evolved_from` unless it is None."""
        return (bool(piece.under) and piece.state.get("in", 0) == self.t.turn
                and (evolved_from is None or self.name(piece.under[-1]) == evolved_from))

    def evolved_as_needed(self, attacker, m):
        """Whether `attacker` meets the "evolved from X during this turn" condition of an INFLICT match `m` (met when
        it has none)."""
        return not m.group("evolved_from") or self.evolved_this_turn(attacker, m.group("evolved_from"))

    def evolve_from_hand(self, p, pk, evo, counters=0):
        t = self.t
        with t.step(f"{t.names[p]} evolves {self.name(pk)} into {self.name(evo)}.", p):
            t.stack(evo, pk)
            t.played(evo)
            evo.state["in"] = t.turn
            t.reveal(evo)
        if counters:
            with t.step(f"{self.name(evo)} takes {self.plural(counters, 'damage counter')}.", p):
                t.mark(evo, evo.marks + 10 * counters)
        if evo.marks >= self.hp(evo):
            return self.knock_out(1 - p, evo)
        return self.on_play(p, evo, "evolve")

    def evolve(self, p):
        if self.hand_evolution_block.get(p) == self.t.turn:
            return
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
                    if self.evolve_from_hand(p, pk, evo):
                        return True
                    changed = True
                    break

    def attach_energy(self, p):
        t = self.t
        cards = [x for x in t.zone(p, "hand") if self.raw(x).get("category") == "Energy" and not self.ace_block(p, x)]
        targets = [pk for pk in t.zone(p, "active") + t.zone(p, "bench") if not self.no_attach(pk)]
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
        self.attach_card(p, e, pk)

    def retreat(self, p):
        t = self.t
        active, bench = t.zone(p, "active"), t.zone(p, "bench")
        if not active or not bench:
            return
        a = active[0]
        cost = self.retreat_cost(a)
        if len(self.energies(a)) < cost or self.stuck(a) or self.pinned(a):
            return
        if not self.ready_damage(a):      # it can't attack: send out one that can
            ready = max(bench, key=lambda x: (self.ready_damage(x), self.hp(x) - x.marks))
            if self.ready_damage(ready):
                self.do_retreat(p, a, ready)
            return
        # it can attack, but the other side's Active Knocks it Out next turn and it can't do that first: send out one
        # that survives that and can attack (the more Prize cards it would give up, the more it's worth saving)
        o = t.zone(1 - p, "active")
        if not o or self.knocks_out(a, o[0]) or not self.knocks_out(o[0], a) or self.slips():
            return
        safe = [x for x in bench if self.ready_damage(x) and not self.knocks_out(o[0], x)]
        if safe and (prize_value(self.raw(a)) > 1 or cost <= 1):
            self.do_retreat(p, a, max(safe, key=lambda x: (self.ready_damage(x), self.hp(x) - x.marks)))

    def do_retreat(self, p, a, ready):
        t = self.t
        cost, free = self.retreat_cost(a), self.free_retreat(a)
        paid = f" (discarding {self.plural(cost, 'Energy')})" if cost else f" (free: {free})" if free else ""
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
        if self.stuck(a):
            return False
        # any attack that does damage or is worth something beats passing, however much its costs take off
        choices = [(self.fuzzed(w), atk) for atk in self.payable(a) if (w := self.attack_worth(a, d, atk)) > 0 or self.ready_damage_of(a, atk)]
        if not t.zone(p, "bench"):
            choices = [(w, atk) for w, atk in choices if not (m := RETURN_SELF.fullmatch(atk.get("effect") or ""))
                       or m[1] or self.target_value(a, d, atk) > self.hp(d) - d.marks
                       and (not t.zone(o, "bench") or len(t.zone(p, "prizes")) <= prize_value(self.raw(d)))]
        if not choices:
            return False
        return self.strike(p, max(choices, key=lambda c: c[0])[1])

    def ready_damage_of(self, a, atk):
        return not self.does_nothing(a, atk) and expected_damage(atk, len(self.energies(a))) > 0

    def target_value(self, a, target, atk):
        base = self.damage(a, target, atk, len(self.energies(a)), lambda: False)
        damage = self.adjusted(base, a, target, atk)
        left = self.hp(target) - target.marks
        return min(damage, left) + (100 * prize_value(self.raw(target)) if damage >= left else 0)

    def damage_targets(self, a, atk, count):
        """Choose distinct opponents, ranking the AI's options by useful damage and prizes."""
        t, side = self.t, 1 - a.owner
        targets = t.zone(side, "active") + t.zone(side, "bench")
        if a.owner not in t.humans or count >= len(targets):
            return sorted(targets, key=lambda x: self.target_value(a, x, atk), reverse=True)[:count]
        chosen = []
        for _ in range(count):
            x = trainers.pick_in_play(self, a.owner, targets, "Choose a Pokémon to damage", "Hit", targets[0])
            targets.remove(x)
            chosen.append(x)
        return chosen

    def hit_additional_targets(self, a, atk, targets):
        t = self.t
        for x in targets:
            base = self.damage(a, x, atk, len(self.energies(a)), lambda: False)
            damage = self.adjusted(base, a, x, atk)
            with t.step(f"{self.name(a)} does {damage} damage to {self.name(x)} on the Bench.", a.owner):
                t.hit(a, x)
                if damage:
                    t.mark(x, x.marks + damage)
                    t.score(damage)

    def lariat_choice(self, a, d, atk, bonus, ask=False):
        """Take the lock if the extra damage secures a knockout or is worth the lost attack."""
        boosted = {**atk, "damage": attack_damage(atk, 0, lambda: False) + bonus}
        if ask and a.owner in self.t.humans:
            choice = self.t.choose(a.owner, f"Do {bonus} more damage?", [
                {"id": "boost", "label": f"+{bonus} damage, can't attack next turn"},
                {"id": "normal", "label": "Normal damage"}])
            return boosted if choice == "boost" else atk
        left = self.hp(d) - d.marks

        def dealt(move):
            base = self.damage(a, d, move, len(self.energies(a)), lambda: False)
            return self.adjusted(base, a, d, move)

        normal, extra = dealt(atk), dealt(boosted)
        if normal < left and (extra >= left or extra > normal and self.knocks_out(d, a)):
            return boosted
        return atk

    def copy_options(self, a, match):
        """The copied attack uses the attacker's own board and skips the source's Energy cost."""
        t, p = self.t, a.owner
        if match["empty"] and t.zone(p, "hand"):
            return []
        if match["owner"]:
            owner = match["owner"].replace("’", "'") + " "
            sources = [x for x in t.zone(p, "bench") if self.name(x).replace("’", "'").startswith(owner)]
        else:
            sources = list(t.zone(1 - p, "active"))
            if not match["active"]:
                sources.extend(t.zone(1 - p, "bench"))
        return [(x, move) for x in sources for move in self.attacks(x)
                if not COPY_ATTACK.fullmatch(move.get("effect") or "") and not self.repeat_blocked(p, move)]

    def choose_copy(self, a, d, atk, match):
        t, p = self.t, a.owner
        with t.step(f"{self.name(a)} uses {atk['name']}.", p):
            t.reveal(a, atk["name"])
            if match["flip"] and not t.flip(atk["name"]):
                with t.step("Tails. The attack does nothing."):
                    return None
            options = self.copy_options(a, match)
            if not options:
                with t.step("No attack can be copied."):
                    return None
            choice = t.choose(p, "Choose an attack to copy", [
                {"id": f"copy:{i}", "label": f"{self.name(x)} — {move['name']}", "uids": [x.uid],
                 **({} if effect_played(move) else {"note": "Only the supported parts of this attack will be played"})}
                for i, (x, move) in enumerate(options)])
            if choice:
                return options[int(choice.split(":")[1])][1]
            return max(options, key=lambda pair: self.attack_worth(a, d, pair[1]))[1]

    def bench_search(self, match):
        count = match[2] or match[3]
        n = BENCH_SIZE if count == "any number of" else trainers.count(count)
        return type("BenchSearch", (), {"group": lambda _, i: {2: n, 3: match[4]}[i]})()

    def attack_worth(self, a, d, atk):
        """What `a` using `atk` on `d` is worth to the AI, in about points of damage: its damage, a Knock Out (even
        with every coin tails) by the Prize cards it takes, and what its effects do for or cost it."""
        t, text, p = self.t, atk.get("effect") or "", a.owner
        n = len(self.energies(a))
        if m := COPY_ATTACK.fullmatch(text):
            values = (self.attack_worth(a, d, move) for _, move in self.copy_options(a, m))
            return max(values, default=0) * (0.5 if m["flip"] else 1)
        if m := OPTIONAL_LOCK.fullmatch(text):
            atk = self.lariat_choice(a, d, atk, int(m[1]))
        if shot := TARGET_DAMAGE.fullmatch(text):
            targets = self.damage_targets(a, atk, int(shot["count"]))
            worth = sum(self.target_value(a, x, atk) for x in targets)
            if shot["cost"]:
                amount = shot["cost"].split()[0]
                worth -= 15 * (n if amount == "all" else min(n, trainers.count(amount)))
            return worth
        low = self.adjusted(self.damage(a, d, atk, n, lambda: False), a, d, atk)
        avg = self.adjusted((self.damage(a, d, atk, n, lambda: True) + self.damage(a, d, atk, n, lambda: False)) / 2, a, d, atk)
        left = self.hp(d) - d.marks     # damage past what it has left is worth nothing
        worth = min(avg, left) + (100 * prize_value(self.raw(d)) if low >= left else 0)
        if (m := ATTACK_CHECK.search(text)) and not self.shielded(d, a):
            worth += self.ready_damage(d) * (0.75 if m["two"] else 0.5)
        if DAMAGE_GUARD.search(text):
            worth += self.ready_damage(d)
        if (m := MILL_DAMAGE.fullmatch(text) or SELF_MILL.search(text)) and len(t.zone(p, "deck")) <= int(m["count"] or 1) and low < left:
            worth -= 1000
        if m := MILL.search(text):
            size = len(t.zone(d.owner, "deck"))
            count = int(m["count"] or 1)
            chance = 0.5 if m["once"] or m["until"] else 1 - 0.5 ** int(m["flips"]) if m["flips"] else 1
            worth += chance * (1000 if 0 < size <= count else 10 * min(size, count))
        if (m := MOVE_ENERGY.search(text)) and self.attached_energy(a, m[2]) and t.zone(p, "bench"):
            worth += 10
        if KO_GUARD.search(text) and low >= left:
            worth += 50
        if m := SHARED_ATTACH.search(text):
            worth += 20 * min(int(m[1]), len(self.basic_energy_in_hand(p)))
        if (m := VICTORY.search(text)) and len(t.zone(p, "prizes")) == int(m[1]):
            return 10000
        if m := CURSED_EDGE.search(text):
            worth += 25 * len(self.attachment_targets(a, m))
        if (m := CHARM.search(text)) and not self.shielded(d, a):
            worth += min(int(m.group(1)), self.ready_damage(d))
        if m := BENCH_SEARCH.search(text):
            room = 5 - len(t.zone(p, "bench"))
            search = self.bench_search(m)
            test = trainers.kind_test(self, search.group(3))
            found = sum(1 for x in t.zone(p, "deck") if test(x))
            worth += 30 * min(search.group(2), room, found) * (1.5 if len(t.zone(p, "bench")) < 2 else 1)
        if PEEK_SHUFFLE.search(text) and t.zone(d.owner, "deck"):
            worth += 10
        if DISCARD_STADIUM.search(text) and self.stadium() and self.stadium().owner != p:
            worth += 15
        if m := COIN_RECOVERY.search(text):
            flips = int(m["flips"])
            available = len(self.discard_attach_plan(a, m, limit=flips)) if m["kind"] else len(t.zone(p, "discard"))
            worth += 12 * min(available, flips / 2)
        if m := DISCARD_ATTACH.search(text):
            worth += 12 * len(self.discard_attach_plan(a, m))
        if m := BENCH_ENERGY.search(text):
            cards, targets = self.bench_energy_options(a, m)
            worth += 12 * min(len(cards), len(targets))
        if m := DECK_ATTACH.search(text):
            worth += 12 * len(self.discard_attach_plan(a, m, zone="deck"))
        if m := COLORFUL_CATCH.search(text):
            worth += sum(trainers.need(self, p, x) for x in self.distinct_energy(p, int(m[1]))) * 3
        if m := RECOVER_DUSKULL.search(text):
            cards, count = self.recoverable_duskull(p, int(m[1]))
            worth += 30 * min(count, len(cards))
        if m := NEXT_ATTACK_BOOST.search(text):
            worth += int(m[1]) / 2
        if m := HAND_SEARCH.search(text):
            worth += 10 * (trainers.hand_worth(self, p, self._search(m), None) or 0)
        if (m := ATTACH_SEARCH.search(text)) and (test := trainers.kind_test(self, m.group(2))):
            worth += 12 * min(int(m.group(1) or 1), sum(1 for x in t.zone(p, "deck") if test(x)))
        if (m := DRAW.search(text)) and (n := self.draw_count(p, m)):
            v = trainers.draw_worth(self, p, n, len(t.zone(p, "hand")))
            worth += -40 if v is None else 8 * v
        for x, dmg in self.snipe_plan(a, atk):
            value = min(dmg, self.hp(x) - x.marks) + (100 * prize_value(self.raw(x)) if x.marks + dmg >= self.hp(x) else 0)
            worth += -value if x.owner == p else value
        hand = len(t.zone(d.owner, "hand"))
        if (m := KNOCK_OFF.search(text)) and hand:
            worth += 15 * (0.5 if m.group(1) else 1)
        if (m := PILFER.search(text)) and hand:
            worth += 10 * (0.5 if m.group(1) else 1)
        if (m := RETURN_THEIRS.search(text)) and not self.shielded(d, a):
            worth += 10 * self.return_energy_count(d, m)
        if (m := DISCARD_THEIRS.search(text)) and self.their_energy_cards(d, m):
            worth += 15 * (0.5 if m.group(1) else 1)
        if m := CURSED_WORDS.search(text):
            worth += 10 * min(hand, int(m.group(1)))
        if BECKON.search(text) and self.discarded_supporters(p):
            worth += 20
        if BASIC_GUARD.search(text) and self.is_basic(d):
            worth += min(50, self.ready_damage(d))
        if (m := THEY_DISCARD.search(text)) and hand:
            worth += 10 * min(hand, trainers.count(m.group(2)))
        if (m := HAND_DOWN_TO.search(text)) and hand > int(m.group(1) or m.group(2)):
            worth += 12 * (hand - int(m.group(1) or m.group(2)))
        if DRAIN.search(text):
            worth += min(a.marks, self.healing(avg)) * 0.6
        if m := HEAL_SELF.search(text):
            worth += min(a.marks, self.healing(int(m.group(1)))) * 0.6
        if m := HEAL_OTHERS.search(text):
            healed = [self.heal_amount(m, y) for y in self.heal_targets(a, m)]
            worth += (sum(healed) if m.group(3) == "each" else max(healed, default=0)) * 0.6
        if m := SELF_DAMAGE.search(text):
            hurt = self.recoil(a, m)
            worth -= 100 * prize_value(self.raw(a)) if a.marks + hurt >= self.hp(a) else hurt * 0.7
        for m in INFLICT.finditer(text):
            onto = a if m.group("who").lower().startswith("this") else d
            if trainers.tool_immune(self, onto) or (onto is d and self.shielded(d, a)):
                continue
            sign = -1 if onto is a else 1
            if not self.evolved_as_needed(a, m):
                continue
            for c in filter(None, m.groups()[-3:]):
                worth += (sign * {"Poisoned": 10 * poison_counters(text), "Burned": 15, "Asleep": 15, "Paralyzed": 25, "Confused": 10}[c]
                          * (0.5 if m.group("flip") else 1))
        if m := PROTECT.search(text):
            worth += 25 * (0.5 if m.group("flip") else 1)
        if m := LOCK.search(text):
            worth -= 20 * (0.5 if m.group("flip") else 1)
        if m := HAND_COST.search(text):
            n_cost, cards = self.hand_cost(p, m)
            worth -= 10 * n_cost
            if cards and (k := m.group("draw")):
                v = trainers.draw_worth(self, p, 1 if k == "a" else int(k), len(t.zone(p, "hand")) - n_cost)
                worth += -40 if v is None else 8 * v
        if SHUFFLE_ACTIVE.search(text) and self.energies(a) and not self.shielded(d, a):
            worth += 10000 if not t.zone(d.owner, "bench") else 50 + 20 * len(d.attached)
        if m := DISCARD.search(text):
            worth -= 15 * (len(self.energies(a)) if m.group(1) == "all" else trainers.count(m.group(1)) if m.group(1) in ("a", "an") else int(m.group(1)))
        return worth

    def strike(self, p, atk):
        """The Active Pokémon uses `atk` on the opponent's: damage, effects, a Knock Out, Prize cards, the next
        Active Pokémon. -> True if the game ended."""
        t = self.t
        o = 1 - p
        a, d = t.zone(p, "active")[0], t.zone(o, "active")[0]
        n = len(self.energies(a))
        if "Confused" in a.tags and not t.flip(f"{self.name(a)} is Confused"):
            with t.step(f"{self.name(a)} is Confused: tails, so instead of {atk.get('name')} it does 30 damage to itself.", p):
                t.mark(a, a.marks + 30, by="Confused")
            return a.marks >= self.hp(a) and self.knock_out(o, a)
        check = a.state.get("attack_check")
        if CHECK_TAG in a.tags and check and check[0] == t.turn:
            with t.step(f"{self.name(a)} tries to use {atk.get('name')} under {check[2]}.", p):
                flips = [t.flip(check[2]) for _ in range(check[1])]
            if not all(flips):
                with t.step("Tails. The attack fails.", p):
                    return False
        self.attack_turn[p, atk.get("name")] = t.turn
        if m := COPY_ATTACK.fullmatch(atk.get("effect") or ""):
            atk = self.choose_copy(a, d, atk, m)
            if atk is None:
                return False
            self.attack_turn[p, atk.get("name")] = t.turn
        if why := self.does_nothing(a, atk):
            with t.step(f"{self.name(a)} uses {atk.get('name')}, which does nothing: {why}.", p):
                t.reveal(a, atk.get("name", ""))
                t.hit(a, d)
                self.after_effects(a, atk)
            return False
        with t.step(f"{self.name(a)} uses {atk.get('name')}", p):
            if m := OPTIONAL_LOCK.fullmatch(atk.get("effect") or ""):
                chosen = self.lariat_choice(a, d, atk, int(m[1]), ask=True)
                if chosen is not atk:
                    a.state["lariat_lock"] = t.turn + 2
                    t.tag(a, a.tags + [ATTACK_LOCK])
                    atk = chosen
            stadium = self.stadium()
            if stadium and (m := DISCARD_STADIUM.search(atk.get("effect") or "")) and m[1]:
                discard = bool(m[2]) or stadium.owner != p
                if p in t.humans:
                    discard = t.choose(p, f"Discard {self.name(stadium)}?", [
                        {"id": "discard", "label": "Discard", "uids": [stadium.uid]},
                        {"id": "keep", "label": "Keep in play"}]) == "discard"
                atk = {**atk, "discard_stadium": discard}
            spot = t.reveal(a, atk.get("name", ""))
            hand_paid = self.pay_hand_cost(a, atk)      # first: "Discard a Basic {G} Energy card from your hand. If you can't, ..."
            self.reveal_for(a, atk)                     # "Reveal any number of ... from your hand": counted by its damage
            if g := GUST_ATTACK.search(atk.get("effect") or ""):
                if t.zone(o, "bench"):
                    target = self.attack_gust(p, a, atk, n)
                    if target is None:
                        atk = {**atk, "effect": ""}
                    else:
                        d = target
                else:                                   # no Bench: no new Active Pokémon to do the damage to, or Confuse
                    atk = {**atk, "effect": ""}
            additional = []
            if shot := TARGET_DAMAGE.fullmatch(atk.get("effect") or ""):
                targets = self.damage_targets(a, atk, int(shot["count"]))
                d, *additional = sorted(targets, key=lambda x: x.zone != "active")
            if m := MILL_DAMAGE.fullmatch(atk.get("effect") or ""):
                test = trainers.kind_test(self, m[5])
                if test:
                    cards = self.mill(p, m, atk["name"])
                    if m[2] == "each player's":
                        cards += self.mill(o, m, atk["name"])
                    atk = {**atk, "mill_hits": sum(1 for x in cards if test(x))}
            t.hit(a, d)
            if REVEAL_HAND.search(atk.get("effect") or ""):
                hand = t.zone(o, "hand")
                with t.step(f"(seeing {t.names[o]}'s hand: {', '.join(self.name(x) for x in hand) or 'no cards'})"):     # one line: "uses X (seeing ...) for 60 damage."
                    pass
            coin = []                                   # the coin of "Flip a coin. If tails, this attack does nothing."
            dmg = self.adjusted(self.damage(a, d, atk, n, lambda: coin.append(t.flip(atk.get("name", ""))) or coin[-1]), a, d, atk)
            self.revealed = None                        # the picks count for this attack only
            why = f" ({', '.join(self.why)})" if dmg is not None and self.why else ""
            heads = coin[0] if coin and TAILS_NOTHING.search(atk.get("effect") or "") else None
            if atk.get("damage") or shot:
                spot["n"] = dmg                         # after Weakness and Resistance, in a circle on its spotlight
                if self.calc:
                    spot["calc"] = self.calc            # shown as the sum first ("50×2"), then dmg
            note = "" if effect_played(atk) else " (only its damage: this app can't play the rest of this attack yet)"
            with t.step(f"for {dmg} damage{why}{note}."):
                if dmg:
                    t.mark(d, d.marks + dmg)
                    t.score(dmg)
            damage_ko = bool(dmg and d.marks >= self.hp(d))
            if dmg and d.zone == "active":
                counters = 2 * sum(self.name(e) == "Spiky Energy" for e in d.attached)
                if counters:
                    with t.step(f"Spiky Energy puts {self.plural(counters, 'damage counter')} on {self.name(a)}.", o):
                        t.mark(a, a.marks + 10 * counters)
            if dmg and d.zone == "active" and self.has_type(d, "R") and not trainers.tool_immune(self, a):
                if any(kind == "scarf" for kind, _ in trainers.tool_effects(self, d)):
                    with t.step(f"Burning Scarf burns {self.name(a)}.", d.owner):
                        self.inflict(a, ["Burned"])
            if heads is False:                          # tails: nor its effects or costs
                return False
            self.hit_additional_targets(a, atk, additional)
            energy_before = len(self.energies(a))
            self.after_effects(a, atk, coin[0] if coin else None)
            if (SHUFFLE_ACTIVE.search(atk.get("effect") or "") and len(self.energies(a)) < energy_before
                    and not self.shielded(d, a)):
                with t.step(f"{t.names[o]} shuffles {self.name(d)} and all attached cards into their deck.", o):
                    for piece in [d] + d.under + d.attached:
                        piece.state.clear()
                    t.move(d, "deck", spill=True)
                    t.shuffle(o)
                return self.promote(o)
            for x in additional:
                if x.marks >= self.hp(x) and self.knock_out(p, x, attack_damage=True):
                    return True
            if self.effects(a, d, atk, heads, hand_paid, damage_ko, dmg if d.zone == "active" else 0):
                return True
        if d.marks >= self.hp(d) and self.knock_out(p, d, attack_damage=damage_ko):
            return True
        if a.zone == "active" and a.marks >= self.hp(a):     # e.g. the damage it does to itself
            return self.knock_out(o, a)
        if m := RETURN_SELF.fullmatch(atk.get("effect") or ""):
            if m[1]:
                if p in t.humans:
                    take = t.choose(p, f"Return {self.name(a)} and all attached cards to your hand?", [
                        {"id": "take", "label": "Return to hand"}, {"id": "stay", "label": "Stay in play"}]) == "take"
                else:
                    take = a.marks and t.zone(p, "bench")
                if not take:
                    return False
            with t.step(f"{self.name(a)} and all attached cards return to hand.", p):
                for piece in [a] + a.under + a.attached:
                    piece.state.clear()
                t.move(a, "hand", spill=True)
            return self.promote(p)
        return False

    def attack_gust(self, p, a, atk, n):
        """`a`'s attack brings 1 of the other side's Benched Pokémon into their Active Spot (GUST_ATTACK): a person picks,
        the AI takes one the attack Knocks Out (most Prize cards first), else the one nearest a Knock Out. Returns None if protection prevents the switch."""
        t, o = self.t, 1 - p
        bench = t.zone(o, "bench")
        def left(x):
            return self.hp(x) - x.marks - self.adjusted(self.damage(a, x, atk, n, lambda: False), a, x, atk)
        available = [x for x in bench if not self.ex_shielded(x, a)]
        ai = min(available or bench, key=lambda x: (left(x) > 0, -prize_value(self.raw(x)) if left(x) <= 0 else left(x)))
        x = trainers.pick_in_play(self, p, bench, f"Choose the Pokémon to bring into {t.names[o]}'s Active Spot", "Bring in", ai)
        if self.ex_shielded(x, a):
            return None
        with t.step(f"(bringing {self.name(x)} into {t.names[o]}'s Active Spot)"):
            t.swap(t.zone(o, "active")[0], x)
        return x

    def recoil(self, a, m):
        return int(m[1]) * (a.marks // 10 if m[2] else 1)

    def heal_amount(self, m, target):
        if m[1] == "all":
            return target.marks
        amount = int(m[1]) if m[1] else 10 * int(m[2])
        return min(target.marks, self.healing(amount))

    def heal_targets(self, a, m):
        eligible = trainers.kind_test(self, m["kind"])
        zones = ("bench",) if m[4] else ("active", "bench")
        return [pk for zone in zones for pk in self.t.zone(a.owner, zone) if pk.marks and eligible(pk)]

    def charm_reduction(self, attacker):
        charm = attacker.state.get("charm")
        return charm[1] if charm and charm[0] == self.t.turn and CHARMED in attacker.tags else 0

    def attachment_targets(self, a, match):
        side = 1 - a.owner
        return [(pk, e) for pk in self.t.zone(side, "active") + self.t.zone(side, "bench")
                if not self.shielded(pk, a) for e in pk.attached
                if (self.raw(e).get("category") == "Energy" and not is_basic_energy(self.raw(e)))
                or (match[1] and self.raw(e).get("trainerType") == "Tool")]

    def self_mill_worth(self, p, count):
        """Only discard voluntarily when an attack can use the discard pile and the next draw is safe."""
        size = len(self.t.zone(p, "deck"))
        if not size:
            return None
        if size <= count + 2:
            return 0
        for pk in self.t.zone(p, "active") + self.t.zone(p, "bench"):
            for attack in self.attacks(pk):
                text = attack.get("effect") or ""
                if DISCARD_ATTACH.search(text) or BECKON.search(text) or RECOVER_DUSKULL.search(text):
                    return 0.5
                if (m := PER_DISCARD.search(text)) and not m.group(4):
                    return 0.5
        return 0

    def expected_mill_hits(self, p, m):
        """Estimate matches from deck composition without inspecting the order."""
        test = trainers.kind_test(self, m[5])
        if not test:
            return 0
        hits = 0
        for side in ([p, 1 - p] if m[2] == "each player's" else [p]):
            deck = self.t.zone(side, "deck")
            if deck:
                draws = min(len(deck), int(m["count"] or 1))
                hits += draws * sum(1 for x in deck if test(x)) / len(deck)
        return hits

    def mill(self, p, match, name):
        """Discard from the top, resolving any flips before taking the available cards."""
        t = self.t
        count = int(match["count"] or 1)
        flips = match.groupdict()
        if flips.get("until"):
            heads = 0
            while t.flip(name):
                heads += 1
            count *= heads
        elif flips.get("flips") or flips.get("once"):
            count *= sum(t.flip(name) for _ in range(int(match["flips"] or 1)))
        cards = t.zone(p, "deck")[:count]
        if cards:
            names = ", ".join(self.name(x) for x in cards)
            with t.step(f"{t.names[p]} discards {names} from the top of their deck.", p):
                for card in cards:
                    t.reveal(card)
                    t.move(card, "discard")
        return cards

    def move_energy_to_bench(self, a, match):
        t, p = self.t, a.owner
        targets = [x for x in t.zone(p, "bench") if not self.no_attach(x)]
        cards = self.attached_energy(a, match[2])
        if not cards or not targets:
            return
        count = len(cards) if match[1] == "all" else min(len(cards), trainers.count(match[1]))
        chosen = cards
        if count < len(cards):
            chosen = trainers.choose_cards(self, p, cards, count, "Choose Energy to move to the Bench", exact=True)
        if match["split"]:
            for card in chosen:
                pk = trainers.attach_target(self, p, card, targets, f"Move {self.name(card)} to which Benched Pokémon?")
                with t.step(f"{t.names[p]} moves {self.name(card)} from {self.name(a)} to {self.name(pk)}.", p):
                    t.attach(card, pk)
            return
        pk = trainers.attach_target(self, p, chosen[0], targets, "Choose a Benched Pokémon to receive the Energy")
        names = ", ".join(self.name(x) for x in chosen)
        with t.step(f"{t.names[p]} moves {names} from {self.name(a)} to {self.name(pk)}.", p):
            for card in chosen:
                t.attach(card, pk)

    def basic_energy_in_hand(self, p):
        return [x for x in self.t.zone(p, "hand") if is_basic_energy(self.raw(x))]

    def shared_attach(self, p, limit):
        t = self.t
        targets = [x for x in t.zone(p, "active") + t.zone(p, "bench") if not self.no_attach(x)]
        if not targets:
            return
        cards = trainers.choose_cards(self, p, self.basic_energy_in_hand(p), limit, "Choose Basic Energy to attach from your hand")
        for card in cards:
            target = trainers.attach_target(self, p, card, targets, f"Attach {self.name(card)} to which Pokémon?")
            self.attach_card(p, card, target)

    def peek_shuffle(self, p):
        t, other = self.t, 1 - p
        deck = t.zone(other, "deck")
        if not deck:
            return
        top = deck[0]
        if p in t.humans:
            shuffle = t.choose(p, f"Top card is {self.name(top)}. Shuffle the opponent's deck?", [
                {"id": "shuffle", "label": "Shuffle", "uids": [top.uid]},
                {"id": "keep", "label": "Leave on top"}]) == "shuffle"
        else:
            shuffle = trainers.need(self, other, top) >= 3
        with t.step(f"{t.names[p]} looks at the top card of {t.names[other]}'s deck and "
                    f"{'has it shuffled' if shuffle else 'leaves it there'}.", p):
            if shuffle:
                t.shuffle(other)

    def effects(self, a, d, atk, heads=None, hand_paid=False, damage_ko=False, active_damage=0):
        """What the attack does besides its damage and the attacker's own costs (after_effects). `heads`: the coin
        already flipped for "If tails, this attack does nothing", which a later "If heads," with no coin of its own
        reads; `hand_paid`: its HAND_COST was paid (pay_hand_cost). -> True if the game ended (a Benched Pokémon
        Knocked Out for the last Prize card)."""
        t, text = self.t, atk.get("effect") or ""
        won = lambda m: heads if heads is not None and not m.group(0).startswith("Flip") else t.flip(atk.get("name", ""))
        if (m := SELF_DAMAGE.search(text)) and (hurt := self.recoil(a, m)):
            with t.step(f"{self.name(a)} does {hurt} damage to itself.", a.owner):
                t.mark(a, a.marks + hurt)
        heal = HEAL_SELF.search(text)
        amount = int(heal[1]) if heal else active_damage if DRAIN.search(text) else 0
        if amount and a.marks:
            healed = min(a.marks, self.healing(amount))
            with t.step(f"{self.name(a)} heals {healed} damage.", a.owner):
                t.mark(a, a.marks - healed)
        if (m := HEAL_OTHERS.search(text)) and (ys := self.heal_targets(a, m)):
            if m.group(3) == "1":
                ys = [trainers.pick_in_play(self, a.owner, ys, "Choose your Pokémon to heal", "Heal",
                                            max(ys, key=lambda y: (self.heal_amount(m, y), y.zone == "active")))]
            for y in ys:
                amount = self.heal_amount(m, y)
                with t.step(f"{t.names[a.owner]} heals {amount} damage from {self.name(y)}.", a.owner):
                    t.mark(y, y.marks - amount)
        for m in INFLICT.finditer(text):
            onto = a if m.group("who").lower().startswith("this") else d
            if onto.zone != "active" or (onto is d and self.shielded(d, a)) or (m.group("flip") and not won(m)) \
                    or not self.evolved_as_needed(a, m):
                continue
            if trainers.tool_immune(self, onto):
                with t.step(f"{self.name(onto)} can't be affected by Special Conditions.", a.owner):
                    pass
                continue
            cs = [c for c in m.groups()[-3:] if c]
            n = poison_counters(text) if "Poisoned" in cs else 1
            with t.step(f"{self.name(onto)} is now {' and '.join(cs)}{f' ({n} damage counters at each Checkup)' if n > 1 else ''}.", a.owner):
                self.inflict(onto, cs, n)
        if m := GUARD.search(text):
            a.state["guard"] = (t.turn + 1, int(m.group(1)), False)
            a.state["guard_by"] = atk.get("name", "")
            self.guard_tag(a, f"−{m.group(1)} damage")
        if m := MOVE_ENERGY.search(text):
            self.move_energy_to_bench(a, m)
        if m := SHARED_ATTACH.search(text):
            self.shared_attach(d.owner, int(m[1]))
            self.shared_attach(a.owner, int(m[1]))
        guard = PROTECT.search(text)
        protected = damage_ko and KO_GUARD.search(text)
        if protected or DAMAGE_GUARD.search(text) or (guard and (not guard["flip"] or won(guard))):
            effects = bool(protected or guard and guard["fx"])
            a.state["guard"] = (t.turn + 1, None, effects)
            a.state["guard_by"] = atk.get("name", "")
            self.guard_tag(a, "Invincible" if effects else "No damage")
            start = "Heads: during" if guard and guard["flip"] else "During"
            with t.step(f"{start} {t.names[d.owner]}'s next turn, attacks do no damage{' or anything else' if effects else ''} to "
                        f"{self.name(a)}.", a.owner):
                pass
        if (m := ATTACK_CHECK.search(text)) and not self.shielded(d, a):
            count = 2 if m["two"] else 1
            d.state["attack_check"] = (t.turn + 1, count, atk.get("name"))
            requirement = "two heads" if count == 2 else "heads"
            with t.step(f"{self.name(d)} needs {requirement} to attack next turn.", a.owner):
                t.tag(d, [tag for tag in d.tags if tag != CHECK_TAG] + [CHECK_TAG])
        if BASIC_GUARD.search(text):
            a.state["basic_guard"] = t.turn + 1
            with t.step(f"Basic Pokémon do no attack damage to {self.name(a)} next turn.", a.owner):
                self.guard_tag(a, BASIC_SHIELD)
        if m := CURSED_WORDS.search(text):
            self.shuffle_opponent_hand(d.owner, int(m.group(1)))
        if BECKON.search(text):
            cards = self.discarded_supporters(a.owner)
            for card in trainers.choose_cards(self, a.owner, cards, 1, "Choose a Supporter to return to your hand", exact=True):
                with t.step(f"{t.names[a.owner]} returns {self.name(card)} from the discard pile to their hand.", a.owner):
                    t.move(card, "hand")
        if JAMMER.search(text):
            self.hand_evolution_block[d.owner] = t.turn + 1
            with t.step(f"{t.names[d.owner]} can't evolve Pokémon from their hand next turn.", a.owner):
                pass
        if (m := CHARM.search(text)) and d.zone == "active" and not self.shielded(d, a):
            d.state["charm"] = (t.turn + 1, int(m.group(1)))
            with t.step(f"{self.name(d)}'s attacks do {m.group(1)} less damage next turn.", a.owner):
                t.tag(d, [c for c in d.tags if c != CHARMED] + [CHARMED])
        if (m := VICTORY.search(text)) and len(t.zone(a.owner, "prizes")) == int(m[1]):
            t.end(a.owner, f"{t.names[a.owner]} wins with {atk['name']}.")
            return True
        if m := CURSED_EDGE.search(text):
            targets = self.attachment_targets(a, m)
            for pk, card in targets:
                with t.step(f"{t.names[a.owner]} discards {self.name(card)} from {self.name(pk)}.", a.owner):
                    t.move(card, "discard")
            for pk in list(t.zone(d.owner, "bench")):
                if any(x is pk for x, _ in targets) and pk.marks >= self.hp(pk) and self.knock_out(a.owner, pk):
                    return True
        if (m := PIN.search(text)) and d.zone == "active" and not self.shielded(d, a) and (not m.group("coin") or won(m) == (m.group("coin") == "heads")):
            d.state["pinned"] = (t.turn + 1, atk.get("name", ""))
            t.tag(d, [c for c in d.tags if c != PINNED] + [PINNED])
            with t.step(f"During {t.names[d.owner]}'s next turn, {self.name(d)} can't retreat.", a.owner):
                pass
        if (m := NO_ATTACH.search(text)) and d.zone == "active" and not self.shielded(d, a) and (not m.group("coin") or won(m) == (m.group("coin") == "heads")):
            d.state["no_attach"] = (t.turn + 1, atk.get("name", ""))
            t.tag(d, [c for c in d.tags if c != NO_ENERGY] + [NO_ENERGY])
            with t.step(f"During {t.names[d.owner]}'s next turn, no Energy can be attached to {self.name(d)}.", a.owner):
                pass
        if (m := DRAW.search(text)) and (n := self.draw_count(a.owner, m)) and t.zone(a.owner, "deck"):
            trainers.draw(self, a.owner, n)
        if (m := STRIKE_DOWN.search(text)) and not self.shielded(d, a) and d.marks // 10 >= int(m.group(1)) and d.marks < self.hp(d):
            with t.step(f"{self.name(d)} has {d.marks // 10} damage counters, so it is Knocked Out.", a.owner):
                t.mark(d, self.hp(d))
        if DISCARD_STADIUM.search(text) and atk.get("discard_stadium", True):
            self.discard_stadium(a.owner, attacking=True)
            if t.winner is not None:
                return True
        if PEEK_SHUFFLE.search(text):
            self.peek_shuffle(a.owner)
        if m := BENCH_SEARCH.search(text):
            if not m[1] or a.owner not in t.humans or t.choose(a.owner, "Search your deck for Basic Pokémon?", [
                    {"id": "search", "label": "Search"}, {"id": "skip", "label": "Skip"}]) == "search":
                trainers.do_bench(self, a.owner, self.bench_search(m), None)
                if t.winner is not None:
                    return True
        if m := COLORFUL_CATCH.search(text):
            self.colorful_catch(a.owner, int(m[1]))
        if m := RECOVER_DUSKULL.search(text):
            cards, count = self.recoverable_duskull(a.owner, int(m[1]))
            got = trainers.choose_cards(self, a.owner, cards, count, "Choose a Duskull to put on your Bench")
            if self.bench_basics(a.owner, got, from_hand=False):
                return True
        if m := NEXT_ATTACK_BOOST.search(text):
            a.state["attack_boost"] = (t.turn + 2, int(m[1]))
            with t.step(f"{self.name(a)}'s attacks do {m[1]} more damage to the opposing Active Pokémon next turn.", a.owner):
                t.tag(a, [tag for tag in a.tags if tag != BOOSTED] + [BOOSTED])
        if m := HAND_SEARCH.search(text):
            trainers.do_hand(self, a.owner, self._search(m), None)
        if m := ATTACH_SEARCH.search(text):
            trainers.do_attach_self(self, a.owner, self._search(m), a)
        if m := COIN_RECOVERY.search(text) or DISCARD_ATTACH.search(text):
            self.recover_from_discard(a, atk, m)
        if m := BENCH_ENERGY.search(text) or DECK_ATTACH.search(text):
            if m.re is BENCH_ENERGY:
                plan = self.bench_energy_plan(a, m)
            else:
                plan = self.discard_attach_plan(a, m, ask=True, zone="deck")
            with t.step(f"{t.names[a.owner]} searches their deck and attaches "
                        f"{', '.join(f'{self.name(e)} to {self.name(pk)}' for e, pk in plan) or 'nothing'}.", a.owner):
                for e, pk in plan:
                    t.attach(e, pk)
                t.shuffle(a.owner)
        if plan := self.snipe_plan(a, atk, ask=True):
            for x, dmg in plan:
                with t.step(f"{self.name(a)} does {dmg} damage to {self.name(x)} on the Bench.", a.owner):
                    t.hit(a, x)
                    t.mark(x, x.marks + dmg)
            for x, _ in plan:
                if x.zone == "bench" and x.marks >= self.hp(x) and self.knock_out(1 - x.owner, x, attack_damage=not BENCH_COUNTERS.search(text)):
                    return True
        for pattern, where in ((KNOCK_OFF, "discard"), (PILFER, "deck")):
            if (m := pattern.search(text)) and t.zone(d.owner, "hand") and (not m.group(1) or t.flip(atk.get("name", ""))):
                hand = t.zone(d.owner, "hand")
                n = next((trainers.count(g) for g in m.groups()[1:] if g), 1)
                self.take_from_hand(d.owner, t.rng.sample(hand, min(n, len(hand))), where)
        if "mill_hits" not in atk and (m := SELF_MILL.search(text)):
            self.mill(a.owner, m, atk.get("name", ""))
        if m := MILL.search(text):
            self.mill(d.owner, m, atk.get("name", ""))
        if (m := HAND_DOWN_TO.search(text)) and len(hand := t.zone(d.owner, "hand")) > int(m.group(1) or m.group(2)):
            self.take_from_hand(d.owner, t.rng.sample(hand, len(hand) - int(m.group(1) or m.group(2))), "discard")
        if (m := THEY_DISCARD.search(text)) and t.zone(d.owner, "hand") and (not m.group("if_you_do") or hand_paid):
            self.opponent_discards_from_hand(d.owner, m)
        if (m := RETURN_THEIRS.search(text)) and not self.shielded(d, a):
            self.return_their_energy(a.owner, d, m)
        if (m := DISCARD_THEIRS.search(text)) and d.zone == "active" and not self.shielded(d, a) and (not m.group(1) or won(m)):
            self.discard_their_energy(a.owner, d, m)
        if m := EVOLVE_ATTACK.search(text):
            trainers.evolve_from_deck(self, a.owner, only=a if m.group("self") else None)
        s = SELF_SWITCH.search(text)
        switched = bool(s) and a.zone == "active" and self.switch_self(a, atk, s)
        if (m := SWITCH_OUT.search(text)) and d.zone == "active" and not self.shielded(d, a) and (not m.group(1) or won(m)) and t.zone(d.owner, "bench") \
                and (switched or not switch_out_needs_self_switch(text, s)):
            self.switch_out_defender(a, d, atk, m)

    def recoverable_duskull(self, p, limit):
        cards = [x for x in self.t.zone(p, "discard") if self.name(x) == "Duskull" and self.is_basic(x)]
        return cards, min(limit, max(0, BENCH_SIZE - len(self.t.zone(p, "bench"))))

    def distinct_energy(self, p, limit):
        """The AI's preferred Basic Energy of each type, in order of need."""
        by_type = {}
        for x in self.t.zone(p, "deck"):
            raw = self.raw(x)
            if is_basic_energy(raw) and (types := energy_provides(raw)):
                by_type.setdefault(frozenset(types), x)
        return trainers.pick(self, p, by_type.values(), limit)

    def colorful_catch(self, p, limit):
        t = self.t
        deck = t.zone(p, "deck")
        if p in t.humans:
            pool = [x for x in deck if is_basic_energy(self.raw(x)) and energy_provides(self.raw(x))]
            got = []
            while len(got) < limit:
                choice = trainers.choose_cards(self, p, pool, 1, "Choose a Basic Energy of a different type",
                                               among=deck if not got else None, kind="Basic Energy")
                if not choice:
                    break
                got.extend(choice)
                chosen = energy_provides(self.raw(choice[0]))
                pool = [x for x in pool if chosen.isdisjoint(energy_provides(self.raw(x)))]
        else:
            got = self.distinct_energy(p, limit)
        names = ", ".join(self.name(x) for x in got) or "nothing"
        with t.step(f"{t.names[p]} takes {names} into their hand and shuffles their deck.", p):
            for x in got:
                t.reveal(x)
                t.move(x, "hand")
            t.shuffle(p)

    def discarded_supporters(self, p):
        return [x for x in self.t.zone(p, "discard") if self.raw(x).get("trainerType") == "Supporter"]

    def shuffle_opponent_hand(self, p, count):
        """The opponent chooses privately, returning their whole hand when there aren't enough cards."""
        t = self.t
        hand = t.zone(p, "hand")
        if not hand:
            return
        cards = list(hand)
        if len(hand) > count:
            cards = trainers.choose_cards(self, p, hand, count, "Choose cards to shuffle into your deck",
                                          ai=sorted(hand, key=lambda x: trainers.need(self, p, x))[:count], exact=True)
        with t.step(f"{t.names[p]} shuffles {self.plural(len(cards), 'card')} from their hand into their deck.", p):
            for x in cards:
                t.move(x, "deck")
            t.shuffle(p)

    def opponent_discards_from_hand(self, o, m):
        """THEY_DISCARD: `o` discards the cards of their pick from their hand (the AI: the ones it needs least)."""
        hand = self.t.zone(o, "hand")
        n = min(trainers.count(m.group(2)), len(hand))
        got = trainers.choose_cards(self, o, hand, n, f"Choose {'a card' if n == 1 else f'{n} cards'} to discard from your hand",
                                    ai=sorted(hand, key=lambda x: trainers.need(self, o, x))[:n], exact=True)
        self.take_from_hand(o, got, "discard")

    def switch_self(self, a, atk, m):
        """SELF_SWITCH: the attacker `a` switches with 1 of its owner's Benched Pokémon, their pick; for "You may", a person
        says whether to first (the AI always does). -> whether it switched."""
        t, p = self.t, a.owner
        if not t.zone(p, "bench"):
            return False
        asked = f"{atk.get('name')}: switch {self.name(a)} with 1 of your Benched Pokémon?"
        options = [{"id": "switch", "label": "Switch", "uids": [a.uid]}, {"id": "skip", "label": "Don't switch", "uids": []}]
        if m.group("may") and p in t.humans and t.choose(p, asked, options) != "switch":
            return False
        trainers.do_switch(self, p, m, None)
        return True

    def switch_out_defender(self, a, d, atk, m):
        """SWITCH_OUT: the opponent switches their Active `d` with 1 of their Benched Pokémon, their pick; for "You may have",
        a person attacking with `a` says whether to first (the AI always does)."""
        t = self.t
        if m.group("may") and a.owner in t.humans and t.choose(a.owner, f"{atk.get('name')}: have {t.names[d.owner]} switch {self.name(d)} out?", [
                {"id": "switch", "label": "Switch", "uids": [d.uid]}, {"id": "skip", "label": "Don't switch", "uids": []}]) != "switch":
            return
        trainers.do_switch_out(self, a.owner, m, None)

    def energy_removal_order(self, d, cards):
        def attacks_left(x):
            rest = [energy_provides(self.raw(e)) for e in d.attached if self.raw(e).get("category") == "Energy" and e is not x]
            return sum(can_pay(atk.get("cost") or [], rest) for atk in self.attacks(d) if atk)
        return sorted(cards, key=lambda x: (is_basic_energy(self.raw(x)), attacks_left(x)))

    def return_energy_count(self, d, m):
        if d.zone != "active" or (m[3] and self.raw(d).get("stage") != m[3].replace(" ", "")):
            return 0
        return min(trainers.count(m[2]), len(self.attached_energy(d, None)))

    def return_their_energy(self, p, d, m):
        t, n = self.t, self.return_energy_count(d, m)
        if not n:
            return
        if m[1]:
            if p in t.humans:
                pick = t.choose(p, f"Return {n} Energy from {self.name(d)} to {t.names[d.owner]}'s hand?", [
                    {"id": "return", "label": "Return Energy"}, {"id": "skip", "label": "Skip"}])
                if pick == "skip":
                    return
            elif d.marks >= self.hp(d):
                return
        cards = self.attached_energy(d, None)
        chosen = cards[:n]
        if n < len(cards) and len({self.name(x) for x in cards}) > 1:
            chosen = trainers.choose_cards(self, p, cards, n, f"Choose Energy to return from {self.name(d)}",
                                           ai=self.energy_removal_order(d, cards)[:n], exact=True)
        names = ", ".join(self.name(x) for x in chosen)
        with t.step(f"{t.names[p]} returns {names} from {self.name(d)} to {t.names[d.owner]}'s hand.", p):
            for energy in chosen:
                t.move(energy, "hand")

    def their_energy_cards(self, d, m):
        """The Energy on the opponent's Active `d` a DISCARD_THEIRS match may discard."""
        return [x for x in d.attached if self.raw(x).get("category") == "Energy" and not (m.group("special") and is_basic_energy(self.raw(x)))]

    def discard_their_energy(self, p, d, m):
        """DISCARD_THEIRS: `p`'s side discards an Energy from the opponent's Active `d`: a person picks, the AI takes a
        Special Energy first, else the one that leaves `d` the fewest attacks it can pay for ("a random": at random)."""
        t, cards = self.t, self.their_energy_cards(d, m)
        if not cards:
            return
        if m.group("random"):
            got = t.rng.choice(cards)
        else:
            ai = self.energy_removal_order(d, cards)[0]
            many = len({self.name(x) for x in cards}) > 1
            got = trainers.choose_cards(self, p, cards, 1, f"Choose an Energy to discard from {self.name(d)}", ai=[ai], exact=True)[0] if many else ai
        with t.step(f"{t.names[p]} discards {self.name(got)} from {self.name(d)}.", p):
            t.move(got, "discard")

    def snipe_plan(self, a, atk, ask=False):
        """[(Benched Pokémon, damage to it)] for Bench effects of `atk`: all of them for
        \"each\", else those it Knocks Out (most Prize cards first), then those it does most damage to. With `ask`, a
        person playing `a`'s side picks each of the 1, 2 or 3 (Stony Kick, Stonjourner me01-081: ptcg#25)."""
        t = self.t
        text = atk.get("effect") or ""
        extra = EXTRA_SNIPE.fullmatch(text)
        own = OWN_BENCH_DAMAGE.search(text)
        side = a.owner if own else 1 - a.owner
        if extra or own or (m := SNIPE.search(text)):
            if extra:
                if len(self.energies(a)) < len(atk.get("cost") or []) + int(extra[1]):
                    return []
                per, many, hurt_only, by_counter = int(extra[2]), "1", False, False
            elif own:
                per, many, hurt_only, by_counter = int(own[1]), own[2], False, False
            else:
                per, many, hurt_only, by_counter = int(m[1]), m[2], m[3], m[4]
            reduction = self.charm_reduction(a)
            dmg = lambda x: max(0, (per * (x.marks // 10) if by_counter else per) - reduction)
            what = f"do {per} damage{' for each damage counter on it' if by_counter else ''} to"
        elif m := BENCH_COUNTERS.search(text):
            many, hurt_only, dmg = m.group(2), None, lambda x, n=10 * int(m.group(1)): n
            what = f"put {self.plural(int(m.group(1)), 'damage counter')} on"
        else:
            return []
        bench = [x for x in t.zone(side, "bench") if (not hurt_only or x.marks) and dmg(x)
                 and (ask and a.owner in t.humans or not self.ex_shielded(x, a))]
        if many != "each":
            left = lambda x: self.hp(x) - x.marks
            bench = sorted(bench, key=lambda x: (dmg(x) >= left(x), prize_value(self.raw(x)) if dmg(x) >= left(x) else 0,
                                                 min(dmg(x), left(x)), -left(x)), reverse=not own)     # ties: the nearest a Knock Out
            k = min(int(many), len(bench))
            if ask and a.owner in t.humans:
                picked = []
                for i in range(k):
                    rest = [x for x in bench if x not in picked]
                    picked.append(trainers.pick_in_play(
                        self, a.owner, rest, f"Choose the Pokémon on {t.names[side]}'s Bench to {what}"
                        + (f" ({i + 1} of {k})" if k > 1 else ""), "Hit", rest[0]))
                bench = picked
            else:
                bench = bench[:k]
        return [(x, dmg(x)) for x in bench if not self.ex_shielded(x, a)]

    def bench_energy_options(self, a, match):
        t, p = self.t, a.owner
        targets = [x for x in t.zone(p, "bench") if not self.no_attach(x)
                   and (match["who"] == "Pokémon" or self.name(x) == match["who"])]
        deck = t.zone(p, "deck")
        cards = [x for x in deck if is_basic_energy(self.raw(x)) and match["type"] in energy_provides(self.raw(x))]
        return cards, targets

    def bench_energy_plan(self, a, match):
        """Choose at most one matching Basic Energy per eligible Benched Pokémon."""
        cards, targets = self.bench_energy_options(a, match)
        if not targets:
            return []
        chosen = trainers.choose_cards(self, a.owner, cards, len(targets), "Choose Basic Energy for your Bench",
                                       among=self.t.zone(a.owner, "deck"), kind=f"Basic {SYMBOL_TYPE[match['type']]} Energy")
        plan = []
        for card in chosen:
            target = trainers.attach_target(self, a.owner, card, targets, f"Attach {self.name(card)} to which Pokémon?")
            targets.remove(target)
            plan.append((card, target))
        return plan

    def recover_from_discard(self, a, atk, m):
        t, p = self.t, a.owner
        limit = None
        if m.re is COIN_RECOVERY:
            limit = sum(t.flip(atk["name"]) for _ in range(int(m["flips"])))
            if not limit:
                return
            if not m["kind"]:
                got = trainers.choose_cards(self, p, t.zone(p, "discard"), limit, "Choose a discarded card to put into your hand")
                if got:
                    names = ", ".join(self.name(x) for x in got)
                    with t.step(f"{t.names[p]} puts {names} from their discard pile into their hand.", p):
                        for x in got:
                            t.move(x, "hand")
                return
        plan = self.discard_attach_plan(a, m, ask=True, limit=limit)
        if plan:
            names = ", ".join(f"{self.name(e)} to {self.name(pk)}" for e, pk in plan)
            with t.step(f"{t.names[p]} attaches {names} from their discard pile.", p):
                for e, pk in plan:
                    t.attach(e, pk)

    def discard_attach_plan(self, a, m, ask=False, zone="discard", limit=None):
        """[(Energy card in the discard pile, Pokémon it goes onto)] for DISCARD_ATTACH match `m` (`zone` "deck": from the
        deck, for DECK_ATTACH; a person sees the whole deck and may take none), `a` attacking: each
        card where it brings an attack closest, one Pokémon only for \"1 of your\", one each for \"each of\". With `ask`,
        a person playing that side picks each Pokémon (the Energy is then the one that helps it most)."""
        t, p = self.t, a.owner
        if m.re is COIN_RECOVERY:
            kind, sym, where = m["kind"], m["symbol"], "your Benched Pokémon"
            optional, basic = True, True
        else:
            kind, sym, where = m[4], m[5] or TYPE_SYMBOL.get(m[6] or ""), m[7]
            basic = bool(sym or m[6]) or "asic" in kind
            optional = bool(m[2])
            limit = int(m[2] or m[3] or 1)
        place, among = ("your deck", list(t.zone(p, "deck"))) if zone == "deck" else ("your discard pile", list(t.zone(p, "discard")))
        pool = [x for x in t.zone(p, zone) if self.raw(x).get("category") == "Energy"
                and (not basic or trainers.is_basic_energy(self.raw(x))) and (not sym or sym in energy_provides(self.raw(x)))]
        bench = list(t.zone(p, "bench"))
        onto = [a] if where == "this Pokémon" else bench if "Benched" in where else t.zone(p, "active") + bench
        if "Pokémon V" in where:       # Trinity Nova: VMAX, VSTAR and V-UNION are Pokémon V too
            onto = [x for x in onto if re.search(r" V(?:MAX|STAR|-UNION)?$", self.name(x))]
        elif "Future Pokémon" in where:
            onto = [x for x in onto if has_paradox_trait(self.raw(x), "Future")]
        onto = [pk for pk in onto if not self.no_attach(pk)]
        extra = {}     # what the plan has put on each so far

        def gain(e, pk):
            have, add = extra.get(pk.uid, []), [energy_provides(self.raw(e))]
            before, after = self.best_attack_need(pk, have), self.best_attack_need(pk, have + add)
            return before[0] - after[0], after[1], pk is a

        plan = []
        each = where.startswith("each")
        person = ask and p in t.humans
        if person and not pool and onto:             # nothing to attach: still shown, the discard pile greyed, and an OK
            trainers.choose_cards(self, p, [], 1, "", among=among, kind=f"{kind} card", place=place)
        for i in range(len(bench) if each else limit):
            cands = [bench[i]] if each else onto
            if each and self.no_attach(bench[i]):
                continue
            if not pool or not cands:
                break
            e, pk = max(((e, pk) for e in pool for pk in cands), key=lambda c: gain(*c))
            if person:                                # a person picks the Energy card, then (of more than one) the Pokémon
                got = trainers.choose_cards(self, p, pool, 1, f"Choose {'an' if kind[:1] in 'AEIOU' else 'a'} {kind} card from "
                                            f"{place} to attach{f' to {self.name(cands[0])}' if len(cands) == 1 else ''}",
                                            exact=zone == "discard" and not optional, place=place,
                                            among=among if zone == "deck" else None, kind=f"{kind} card" if zone == "deck" else None)
                if not got:
                    break
                e = got[0]
                if len(cands) > 1 and (c := t.choose(p, f"Choose the Pokémon to attach {self.name(e)} to", [
                        {"id": f"onto:{x.uid}", "label": f"Attach to {self.name(x)}", "short": "Attach here", "uids": [x.uid]} for x in cands])):
                    pk = t.pieces[int(c.split(":")[1])]
                else:
                    pk = cands[0]
            plan.append((e, pk))
            pool.remove(e)
            extra.setdefault(pk.uid, []).append(energy_provides(self.raw(e)))
            if where.startswith("1 of"):
                onto = [pk]
        return plan

    def take_from_hand(self, p, cards, where):
        """`cards` from `p`'s hand, shown, to their discard pile or shuffled into their deck."""
        t = self.t
        names = ", ".join(self.name(x) for x in cards)
        what = "discards" if where == "discard" else "shuffles"
        with t.step(f"{t.names[p]} {what} {names} from their hand{'' if where == 'discard' else ' into their deck'}.", p):
            for x in cards:
                t.reveal(x)
                t.move(x, where)
            if where == "deck":
                t.shuffle(p)

    # --- Special Conditions (kept as the piece's tags, which come off when it leaves the Active Spot) --------------

    def stuck(self, piece):
        """The Special Condition that stops `piece` attacking and retreating (Asleep, Paralyzed), or None."""
        return next((c for c in ("Asleep", "Paralyzed") if c in piece.tags), None)

    def pinned(self, piece):
        """The attack that stops `piece` retreating this turn (Beset: PIN), or None."""
        g = piece.state.get("pinned")
        return g[1] or "an attack" if g and g[0] >= self.t.turn and PINNED in piece.tags else None

    def no_attach(self, piece):
        """The attack that stops Energy being attached to `piece` this turn (Crystal Beam: NO_ATTACH), or None."""
        g = piece.state.get("no_attach")
        return g[1] or "an attack" if g and g[0] >= self.t.turn and NO_ENERGY in piece.tags else None

    def inflict(self, piece, conds, poison=1):
        """`poison`: the damage counters a new Poison puts on at each Checkup (it replaces a stronger one). Does nothing to
        a Pokémon whose Tool keeps Special Conditions off (trainers.tool_immune)."""
        if trainers.tool_immune(self, piece):
            return
        if "Poisoned" in conds:
            piece.state["poison"] = poison
        keep = [c for c in piece.tags if c not in conds and not (c in TURNED and any(n in TURNED for n in conds))]
        if "Paralyzed" in conds:
            piece.state["paralyzed"] = self.t.turn
        self.t.tag(piece, sorted(keep + list(conds), key=lambda c: CONDITIONS.index(c) if c in CONDITIONS else len(CONDITIONS)))

    # --- Protection from attacks next turn, shown as a tag (Invincible, No damage, −N damage) until that turn ends ---

    def guard_tag(self, piece, tag):
        piece.state["guard_tag"] = tag
        self.t.looks.setdefault(tag, "shield")
        self.t.tag(piece, [c for c in piece.tags if not self.is_guard_tag(piece, c)] + [tag])

    @staticmethod
    def is_guard_tag(piece, c):
        return c in ("Invincible", "No damage") or (c.startswith("−") and c.endswith(" damage"))

    def unguard(self):
        """At a turn's end: the protection that lasted for it comes off its Pokémon."""
        t = self.t
        for x in t.pieces.values():
            if x.state.get("ex_shield", t.turn + 1) <= t.turn:
                del x.state["ex_shield"]
                if trainers.EX_SHIELD in x.tags:
                    t.tag(x, [c for c in x.tags if c != trainers.EX_SHIELD])
            g = x.state.get("guard")
            if g and g[0] <= t.turn and any(self.is_guard_tag(x, c) for c in x.tags):
                t.tag(x, [c for c in x.tags if not self.is_guard_tag(x, c)])
            if CHECK_TAG in x.tags and x.state["attack_check"][0] <= t.turn:
                self.cure(x, CHECK_TAG)
            if ATTACK_LOCK in x.tags and x.state["lariat_lock"] <= t.turn:
                self.cure(x, ATTACK_LOCK)
            if BOOSTED in x.tags and x.state["attack_boost"][0] <= t.turn:
                self.cure(x, BOOSTED)
            if BASIC_SHIELD in x.tags and x.state["basic_guard"] <= t.turn:
                self.cure(x, BASIC_SHIELD)
            if CHARMED in x.tags and x.state["charm"][0] <= t.turn:
                self.cure(x, CHARMED)
            g = x.state.get("pinned")
            if g and g[0] <= t.turn and PINNED in x.tags:
                t.tag(x, [c for c in x.tags if c != PINNED])
            g = x.state.get("no_attach")
            if g and g[0] <= t.turn and NO_ENERGY in x.tags:
                t.tag(x, [c for c in x.tags if c != NO_ENERGY])

    def cure(self, piece, cond):
        self.t.tag(piece, [c for c in piece.tags if c != cond])

    def checkup(self, p):
        """Between turns (`p`'s has just ended): Poisoned does 10, Burned 20 then a coin to get over it, Asleep a coin
        to wake, Paralyzed wears off after its owner's turn; then the Knock Outs. -> True if the game ended."""
        t = self.t
        for side in (p, 1 - p):
            for x in [y for y in t.zone(side, "active") if y.tags]:
                name = self.name(x)
                if "Poisoned" in x.tags:
                    hurt = 10 * x.state.get("poison", 1)
                    with t.step(f"{name} is Poisoned: {hurt} damage.", side):
                        t.mark(x, x.marks + hurt, by="Poisoned")
                if "Burned" in x.tags:
                    with t.step(f"{name} is Burned: 20 damage.", side):
                        t.mark(x, x.marks + 20, by="Burned")
                        heads = t.flip(f"{name} is Burned")
                        with t.step("Heads: it is no longer Burned." if heads else "Tails: it is still Burned."):
                            if heads:
                                self.cure(x, "Burned")
                if "Asleep" in x.tags:
                    with t.step(f"{name} is Asleep.", side):
                        heads = t.flip(f"{name} is Asleep")
                        with t.step("Heads: it wakes up." if heads else "Tails: it stays Asleep."):
                            if heads:
                                self.cure(x, "Asleep")
                if "Paralyzed" in x.tags and side == p and x.state.get("paralyzed", t.turn) < t.turn:
                    with t.step(f"{name} is no longer Paralyzed.", side):
                        self.cure(x, "Paralyzed")
        for side in (p, 1 - p):
            for x in list(t.zone(side, "active")):
                if x.marks >= self.hp(x) and self.knock_out(1 - side, x):
                    return True
        return False

    def knock_out(self, p, d, attack_damage=False):
        """`d` (the other side's) is Knocked Out: `p` takes Prize cards, the other side sends out a new Active
        Pokémon. -> True if the game ended."""
        t = self.t
        o = 1 - p
        prizes = prize_value(self.raw(d))
        was_active = d.zone == "active"
        with t.step(f"{self.name(d)} is Knocked Out.", o):
            t.move(d, "discard", spill=True)
        self.knocked_out_on.setdefault(o, set()).add(t.turn)
        if attack_damage:
            self.last_attack_ko[o] = t.turn
        with t.step(f"{t.names[p]} takes {self.plural(prizes, 'Prize card')}.", p):
            t.draw(p, prizes, src="prizes", dst="hand")
        if not t.zone(p, "prizes"):
            t.end(p, f"{t.names[p]} took all their Prize cards and wins.")
            return True
        if not was_active:     # a Benched one: the Active stays
            return False
        return self.promote(o)

    def promote(self, o):
        t, p = self.t, 1 - o
        bench = t.zone(o, "bench")
        if not bench:
            t.end(p, f"{t.names[o]} has no Pokémon left in play, so {t.names[p]} wins.")
            return True
        nxt = max(bench, key=lambda x: (self.ready_damage(x), self.hp(x) - x.marks))
        pick = t.choose(o, "Choose your new Active Pokémon", [
            {"id": f"active:{x.uid}", "label": f"{self.name(x)} to the Active Spot", "short": "Make Active", "uids": [x.uid]} for x in bench])
        if pick:
            nxt = t.pieces[int(pick.split(":")[1])]
        with t.step(f"{t.names[o]} sends out {self.name(nxt)}.", o):
            t.move(nxt, "active")
        return False

    # --- A person's turn (Table.choose) -------------------------------------------------

    def setup_bench(self, p, basics):
        """Before the game: the person puts Basic Pokémon from their hand on the Bench, one at a time, until Done."""
        t = self.t
        while True:
            room = BENCH_SIZE - len(t.zone(p, "bench"))
            opts = [{"id": f"bench:{x.uid}", "label": f"Bench {self.name(x)}", "short": "Bench", "uids": [x.uid],
                     **({"off": "Your Bench is full"} if room <= 0 else {})} for x in basics]
            pick = t.choose(p, "Put Basic Pokémon on your Bench", opts + [{"id": "done", "label": "Done", "uids": []}],
                            unlisted=UNLISTED_BENCH)
            if pick == "done":
                return
            x = t.pieces[int(pick.split(":")[1])]
            basics = [y for y in basics if y is not x]
            self.bench_basics(p, [x])

    def turn_options(self, p, energy_done, retreated):
        """Every move the person could make now, each with "off" (why not) when the rules don't allow it yet. A move onto
        another card (uids: [the card, its target]) has a "group": the page shows a group as the targets to pick from."""
        t = self.t
        hand = t.zone(p, "hand")
        active, bench = t.zone(p, "active"), t.zone(p, "bench")
        in_play = active + bench
        room = BENCH_SIZE - len(bench)
        opts = []

        def unsupported(yes, raw):     # a card this app can't play yet: a link to report it
            return {"report": report_url(raw, raw.get("name"), raw.get("effect"))} if yes else {}

        def add(id_, label, uids, off=None, **more):
            if uids and uids[0].zone == "hand" and not id_.startswith("ability:"):
                off = self.ace_block(p, uids[0]) or off
            opts.append({"id": id_, "label": label, "uids": [x.uid for x in uids], **({"off": off} if off else {}), **more})

        for x in hand:
            raw = self.raw(x)
            if self.is_basic(x):
                add(f"bench:{x.uid}", f"Bench {self.name(x)}", [x], None if room > 0 else "Your Bench is full", short="Bench")
            elif self.is_pokemon(x):
                for pk in in_play:
                    if raw.get("evolveFrom") != self.name(pk):
                        continue
                    off = ("An attack prevents evolving from your hand this turn" if self.hand_evolution_block.get(p) == t.turn else
                           "No evolving on either player's first turn" if t.turn <= 2 else
                           f"{self.name(pk)} came into play this turn" if pk.state.get("in", 0) >= t.turn else None)
                    add(f"evolve:{x.uid}:{pk.uid}", f"Evolve {self.name(pk)} into {self.name(x)}", [x, pk], off, group="Evolve",
                        short=f"Evolve {self.name(pk)}")
            elif raw.get("category") == "Energy":
                for pk in in_play:
                    add(f"energy:{x.uid}:{pk.uid}", f"Attach {self.name(x)} to {self.name(pk)}", [x, pk],
                        "You already attached Energy this turn" if energy_done else
                        f"{self.name(pk)} can't have Energy attached this turn ({self.no_attach(pk)})" if self.no_attach(pk) else None, group="Attach to", short=f"Attach to {self.name(pk)}",
                        plain=True)     # what it does is plain to see: most of the card in the hand does it
            elif raw.get("trainerType") == "Tool":
                known = trainers.plan(raw)
                for pk in in_play:
                    off = CANT_PLAY if not known else trainers.tool_why_not(self, x, pk)
                    add(f"tool:{x.uid}:{pk.uid}", f"Attach {self.name(x)} to {self.name(pk)}", [x, pk], off, group="Attach to",
                        short=f"Attach to {self.name(pk)}", **unsupported(not known, raw))
            elif raw.get("trainerType") in ("Item", "Supporter"):
                supporter = raw["trainerType"] == "Supporter"
                off = (CANT_PLAY if not trainers.plan(raw) else
                       "No Supporter on the first turn" if supporter and t.turn == 1 else
                       "You already played a Supporter this turn" if supporter and self.supporter_turn == t.turn else
                       trainers.why_not(self, p, x))
                note = trainers.auto_note(raw)
                gap = {"report": report_url(raw, raw.get("name"), raw.get("effect"), chosen=note)} if note else unsupported(not trainers.plan(raw), raw)
                add(f"trainer:{x.uid}", f"Play {self.name(x)}", [x], off, short="Play", preview=True, **({"note": note} if note else {}), **gap)
            elif raw.get("trainerType") == "Stadium":
                known = trainers.stadium_kind(raw)
                off = self.stadium_block(p, x)
                add(f"stadium:{x.uid}", f"Play {self.name(x)}", [x], off, short="Play", preview=True, **unsupported(not known, raw))
            elif raw.get("trainerType"):
                add(f"trainer:{x.uid}", f"Play {self.name(x)}", [x], CANT_PLAY, **unsupported(True, raw))
        for x in hand + in_play:     # Abilities aren't played yet: each shows greyed, with a link asking for it
            if not self.is_pokemon(x):
                continue
            for i, ab in enumerate(self.raw(x).get("abilities") or []):
                if ENTRY_COUNTERS.search(ab.get("effect") or "") or any(pat.fullmatch((ab.get("effect") or "").strip()) for pat, _, _ in FREE_RETREAT) \
                        or always_on(self.raw(x), i) or trainers.trigger_plan(self.raw(x), i):
                    continue                    # played as it is benched or evolves / always on (Retreat shows it)
                if pl := trainers.ability_plan(self.raw(x), i):         # used once a turn, in play
                    if x in in_play:
                        add(f"ability:{x.uid}:{i}", f"Use {ab.get('name')}", [x],
                            f"{self.name(x)} already used {ab.get('name')} this turn" if x.state.get(f"ability{i}") == t.turn else
                            trainers.why_not(self, p, x, pl), short=f"Use {ab.get('name')}")
                    continue
                add(f"ability:{x.uid}:{i}", f"{ab.get('type') or 'Ability'}: {ab.get('name')}", [x], ABILITY_OFF.format(name=ab.get("name") or "this Ability"), short=ab.get("name"),
                    report=report_url(self.raw(x), ab.get("name"), ab.get("effect"), ability=True), report_label="Report missing ability")
        here = self.stadium()
        if here and trainers.stadium_kind(self.raw(here)) == "topdeck" and hand:
            add("topdeck", "Put a card from your hand on top of your deck", [here],
                f"You already used {self.name(here)} this turn" if self.topdeck_turn.get(p) == t.turn else None, short="Put a card back")
        if here and (pl := trainers.stadium_plan(self.raw(here))):
            add("stadiumuse", f"Use {self.name(here)}", [here],
                f"You already used {self.name(here)} this turn" if self.stadium_use.get(p) == t.turn else
                trainers.why_not(self, p, here, pl), short=f"Use {self.name(here)}")
        if active:
            a = active[0]
            cost, free = self.retreat_cost(a), self.free_retreat(a)
            for pk in bench:
                off = ("You already retreated this turn" if retreated else
                       f"{self.name(a)} is {self.stuck(a)}" if self.stuck(a) else
                       f"{self.name(a)} can't retreat this turn ({self.pinned(a)})" if self.pinned(a) else
                       f"Retreating needs {self.plural(cost, 'Energy')}" if len(self.energies(a)) < cost else None)
                paid = f" (discard {self.plural(cost, 'Energy')})" if cost else f" (free: {free})" if free else ""
                add(f"retreat:{pk.uid}", f"Retreat {self.name(a)} for {self.name(pk)}{paid}", [a, pk], off, group=f"Retreat{paid}")
            payable = self.payable(a)
            for i, atk in enumerate(self.attacks(a)):
                dmg = atk.get("damage")
                off = ("The player going first can't attack on their first turn" if t.turn == 1 else
                       f"{self.name(a)} is {self.stuck(a)}" if self.stuck(a) else
                       "The opponent has no Active Pokémon" if not t.zone(1 - p, "active") else
                       "Your Pokémon used this attack last turn" if self.repeat_blocked(p, atk) else
                       None if atk in payable else
                       f"{self.name(a)} can't use it this turn" if can_pay(atk.get("cost") or [], self.energies(a)) else
                       "Needs more Energy")
                why = self.does_nothing(a, atk)
                gap = not why and not effect_played(atk)
                note = f"Does nothing now: {why}" if why else "Only its damage: this app can't play the rest of it yet" if gap else None
                add(f"attack:{i}", f"{atk.get('name')}{f' ({dmg})' if dmg else ''}", [a], off,
                    **({"end": True} if t.turn == 1 else {}),      # going first: the card's preview leads with End turn
                    **({"note": note} if note else {}),
                    **({"report": report_url(self.raw(a), atk.get("name"), atk.get("effect"))} if gap else {}))
        add("end", "End turn", [])
        return opts

    def human_turn(self, p):
        """The person's moves this turn, in any order, until an attack or End turn. -> True if the game ended."""
        t = self.t
        energy_done = retreated = False
        while True:
            pick = t.choose(p, "Your turn", self.turn_options(p, energy_done, retreated))
            kind, *ids = pick.split(":")
            if kind == "end":
                return False
            if kind == "attack":
                return self.strike(p, self.attacks(t.zone(p, "active")[0])[int(ids[0])])
            if kind == "topdeck":
                self.do_topdeck(p)
                continue
            if kind == "stadiumuse":
                self.use_stadium(p)
                if t.winner is not None:
                    return True
                continue
            x = t.pieces[int(ids[0])]
            pk = t.pieces[int(ids[1])] if len(ids) > 1 and kind != "ability" else None
            if kind == "bench":
                if self.bench_basics(p, [x]):
                    return True
            elif kind == "evolve":
                if self.evolve_from_hand(p, pk, x):
                    return True
            elif kind == "tool":
                self.attach_tool(p, x, pk)
            elif kind == "energy":
                self.attach_card(p, x, pk)
                energy_done = True
            elif kind == "stadium":
                self.play_stadium(p, x)
                if t.winner is not None:
                    return True
            elif kind == "ability":
                trainers.use_ability(self, p, x, int(ids[1]))
                if t.winner is not None:     # a Knock Out it made (Adrena-Brain) took the last Prize card
                    return True
            elif kind == "trainer":
                if self.raw(x).get("trainerType") == "Supporter":
                    self.supporter_turn = t.turn
                trainers.play(self, p, x)
            elif kind == "retreat":
                self.do_retreat(p, t.zone(p, "active")[0], x)
                retreated = True
