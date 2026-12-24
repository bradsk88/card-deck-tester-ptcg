"""TCGdex client. TCGdex is free and keyless - the same source card-hub's autofill uses, so
card-hub's set_name/card_number fields line up with it. Raw card JSON is kept in the core's
plugin cache."""

import asyncio
import re

import httpx

BASE = "https://api.tcgdex.net/v2/en"
FR = "https://api.tcgdex.net/v2/fr"     # its texts keep the Energy symbols some English ones lost (see typed_costs)
# An attack's Energy discard cost with no type in its English text: Wizards-era cards lost the symbol ("Discard 1 Energy
# card attached to Charmander", base1-46 Ember: the card says {R}; ptcg 2026-12-24 shot)
UNTYPED_COST = re.compile(r"\b(Discard (?:an|a|\d+|all)) (Energy cards?) (?=attached to|from)")
SYMBOL = re.compile(r"\{([A-Z])\}")
HEADERS = {"User-Agent": "card-deck-tester-ptcg/0.1 (self-hosted)", "Accept": "application/json"}
# Fields we never use and that bloat the cache (pricing changes daily anyway)
DROP_FIELDS = ("pricing", "variants_detailed", "boosters")


def is_pocket(card_id):
    """TCG Pocket (the phone game) cards share TCGdex with the paper game; their set ids are capitalised (A2b-027,
    B2a-039, P-A-001) where paper ones are lowercase (sv01-075), and many have no image."""
    return card_id[:1].isupper()


class TcgdexClient:
    def __init__(self, cache):
        self.cache = cache
        self._http = None
        self._limit = asyncio.Semaphore(8)

    def http(self):
        if self._http is None:
            self._http = httpx.AsyncClient(base_url=BASE, headers=HEADERS, timeout=20)
        return self._http

    async def _get(self, path, params=None):
        async with self._limit:
            res = await self.http().get(path, params=params)
        if res.status_code == 404:
            return None
        res.raise_for_status()
        return res.json()

    async def card(self, card_id):
        raw = await self._raw(card_id)
        if raw and raw.get("category") == "Pokemon" and not raw.get("evolveFrom"):
            # New sets come with no evolveFrom at all, and some list evolved Pokémon as Basic
            # (me06's Mega Malamar ex): take the line from another printing.
            evo = await self.evolution(raw.get("name", ""))
            if evo:
                raw = {**raw, "stage": evo[0], "evolveFrom": evo[1]}
        if raw and raw.get("category") == "Trainer" and not raw.get("trainerType"):
            # Wizards-era Trainers come with no trainerType (221 of 3,086, e.g. Gust of Wind base1-93): battles never
            # offered them; the card's own rule text says which kind it is, else it plays as an Item
            raw = {**raw, "trainerType": trainer_kind(raw.get("effect"))}
        if raw and raw.get("category") == "Pokemon" and any(UNTYPED_COST.search(a.get("effect") or "") for a in raw.get("attacks") or []):
            raw = {**raw, "attacks": await self.typed_costs(raw)}
        if raw and raw.get("category") == "Energy" and not raw.get("image"):
            # The newest basic Energy (sve-004 Lightning Energy, mee-004) come with no picture: an Energy plays the
            # same in every printing, so it shows the newest one that has one
            image = await self.energy_image(raw.get("name", ""))
            if image:
                raw = {**raw, "image": image}
        return raw

    async def typed_costs(self, raw):
        """`raw`'s attacks, an untyped Energy discard cost given the one type symbol the French text of that attack
        names ("Défaussez 1 carte Énergie {R} ...") as "Discard 1 {R} Energy card ...", so only that type is offered."""
        key = f"card-fr-attacks:{raw['id']}"
        fr = self.cache.get(key)
        if fr is None:
            got = await self._get(f"{FR}/cards/{raw['id']}")
            fr = [a.get("effect") or "" for a in (got or {}).get("attacks") or []]
            self.cache.set(key, fr)
        out = []
        for i, a in enumerate(raw.get("attacks") or []):
            syms = set(SYMBOL.findall(fr[i])) if i < len(fr) else set()
            if len(syms) == 1 and UNTYPED_COST.search(a.get("effect") or ""):
                a = {**a, "effect": UNTYPED_COST.sub(lambda m: f"{m.group(1)} {{{next(iter(syms))}}} {m.group(2)} ", a["effect"], count=1)}
            out.append(a)
        return out

    async def energy_image(self, name):
        key = f"energy-image:{name}"
        cached = self.cache.get(key)
        if cached is not None:
            return cached or None
        found = next((r["image"] for r in reversed(await self.named(name)) if r.get("image") and not is_pocket(r["id"])), "")
        self.cache.set(key, found)
        return found or None

    async def _raw(self, card_id):
        key = f"card:{card_id}"
        cached = self.cache.get(key)
        if cached:
            return cached
        raw = await self._get(f"/cards/{card_id}")
        if not raw:
            return None
        for k in DROP_FIELDS:
            raw.pop(k, None)
        if isinstance(raw.get("set"), dict):
            raw["set"] = {k: raw["set"].get(k) for k in ("id", "name")}
        self.cache.set(key, raw)
        return raw

    async def evolution(self, name):
        """(stage, evolveFrom) from any printing of `name` that has it. "Mega X ex" takes X's
        line. None if no printing says it evolves."""
        key = f"evolution:{name}"
        cached = self.cache.get(key)
        if cached is not None:
            return tuple(cached) if cached else None
        found = None
        for r in (await self.named(name))[:8]:
            raw = await self._raw(r["id"])
            if raw and raw.get("category") == "Pokemon" and raw.get("evolveFrom"):
                found = (raw.get("stage"), raw["evolveFrom"])
                break
        m = re.fullmatch(r"Mega (.+?) ex", name)
        if not found and m:
            found = await self.evolution(m.group(1))
        self.cache.set(key, list(found) if found else [])
        return found

    async def search(self, query, limit=40):
        """Name search -> brief rows (id, localId, name, image)."""
        rows = await self._get("/cards", {"name": query, "pagination:itemsPerPage": limit}) or []
        return [r for r in rows if not is_pocket(r["id"])]

    async def named(self, name):
        return await self._get("/cards", {"name": f"eq:{name}"}) or []

    async def sets(self):
        cached = self.cache.get("sets")
        if cached:
            return cached
        data = await self._get("/sets") or []
        sets = [{"id": s["id"], "name": s["name"]} for s in data]
        self.cache.set("sets", sets)
        return sets

    async def resolve(self, name, set_name, number):
        """Find the card id for a collection row. Tries set + number first (how card-hub's
        TCGdex autofill stores cards), then falls back to an exact-name search."""
        set_ids = []
        if set_name:
            target = _norm(set_name)
            set_ids = [s["id"] for s in await self.sets() if _norm(s["name"]) == target or _norm(s["id"]) == target]
        for set_id in set_ids:
            for n in _number_variants(number):
                raw = await self.card(f"{set_id}-{n}")
                if raw and (not name or _norm(name) in _norm(raw["name"]) or _norm(raw["name"]) in _norm(name)):
                    return raw["id"]
        if name:
            rows = await self.named(name)
            numbers = set(_number_variants(number))
            matches = [r for r in rows if not numbers or r["localId"] in numbers]
            if len(matches) == 1:
                return matches[0]["id"]
            for r in matches:
                if any(r["id"].startswith(f"{s}-") for s in set_ids):
                    return r["id"]
        return None

    async def evolves_into(self, name):
        """Names of every card whose TCGdex evolveFrom is `name` (any set, owned or not). New sets missing
        evolveFrom aren't found this way."""
        key = f"evolves-into:{name}"
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        names = sorted({r["name"] for r in await self._get("/cards", {"evolveFrom": f"eq:{name}"}) or [] if not is_pocket(r["id"])})
        self.cache.set(key, names)
        return names

    async def evolves_from(self, name):
        """What a card named `name` evolves from, using any printing (None if it doesn't)."""
        key = f"evolves:{name}"
        cached = self.cache.get(key)
        if cached is not None:
            return cached or None
        prev = ""
        for r in (await self.named(name))[:3]:
            raw = await self.card(r["id"])
            if raw and raw.get("category") == "Pokemon":
                prev = raw.get("evolveFrom") or ""
                break
        self.cache.set(key, prev)
        return prev or None


def trainer_kind(effect):
    """The kind of an old Trainer with no trainerType, from its rule text: "This card stays in play when you play it"
    is a Stadium, "...doesn't have a Pokémon Tool attached to it" a Tool, any other an Item."""
    effect = effect or ""
    if "Supporter card each turn" in effect:
        return "Supporter"
    if "stays in play when you play it" in effect or "another Stadium card comes into play" in effect:
        return "Stadium"
    if "Pokémon Tool" in effect:
        return "Tool"
    return "Item"


def _number_variants(number):
    n = (number or "").strip().lstrip("#")
    n = n.split("/")[0].strip()          # "81/182" -> "81"
    if not n:
        return []
    variants = [n]
    if n.isdigit():
        variants += [n.zfill(3), str(int(n))]
    return list(dict.fromkeys(variants))


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower().replace("é", "e"))
