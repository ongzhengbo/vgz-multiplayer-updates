import clock
import datetime

import quests

SOFT_ERROR = 14  # not a reboot code
CARD = 1100
_cache = {}


def _m(name):
    return quests.master(name)


def _unit(card_id):
    if "units" not in _cache:
        _cache["units"] = {u["Id"]: u for u in _m("UnitRecord")}
    return _cache["units"].get(card_id)


def _inv(save, lst):
    return save.setdefault("inv", {}).setdefault(lst, {})


def _costs(rec, prefix_type="Type", prefix_id="ItemId", prefix_count="Count", n=5):
    out = []
    for i in range(1, n + 1):
        t, item, c = rec.get(f"{prefix_type}{i}"), rec.get(f"{prefix_id}{i}"), rec.get(f"{prefix_count}{i}")
        if t and c:
            out.append((t, item, c))
    return out


def craft(save, card_ids, craft_ids):
    crafts = {c["Id"]: c for c in _m("CraftRecord")}
    jobs = list(zip(card_ids or [], craft_ids or []))
    # check cost first so a failed craft spends nothing
    need = {}
    for card_id, craft_id in jobs:
        rec = crafts.get(craft_id)
        if not rec or not _unit(card_id):
            return {}, SOFT_ERROR
        for t, item, c in _costs(rec):
            need[(t, item)] = need.get((t, item), 0) + c
    for (t, item), c in need.items():
        lst = quests.INVENTORY_TYPES.get(t, (None,))[0]
        have = save["profile"].get(quests.CURRENCY_FIELDS[t], 0) if t in quests.CURRENCY_FIELDS else _inv(save, lst).get(str(item), 0)
        if have < c:
            return {}, 45
    trades = []
    for (t, item), c in need.items():
        if t in quests.CURRENCY_FIELDS:
            save["profile"][quests.CURRENCY_FIELDS[t]] -= c
        else:
            inv = _inv(save, quests.INVENTORY_TYPES[t][0])
            inv[str(item)] -= c
        trades.append({"TradeType": 2, "Type": t, "ObjectId": item, "Count": -c})
    for card_id, _ in jobs:
        quests.grant_item(save, CARD, card_id, 1, trades)
    quests.record_event(save, 41, len(jobs))
    return {"ItemTradeList": trades}, 0


def _yield(card_id):
    now = clock.now().strftime("%Y/%m/%d %H:%M:%S")
    for d in _m("LimitedMaterializeDataRecord"):
        if d["CardId"] == card_id and d["StartDate"].strip() <= now <= d["EndDate"].strip():
            return [(g["ItemType"], g["ItemId"], g["Count"]) for g in _m("LimitedMaterializeGroupRecord")
                    if g["MaterializeGroupId"] == d["MaterializeGroupId"]]
    u = _unit(card_id)
    if not u:
        return []
    sp = card_id % 10 == 2
    clan = 0 if u.get("SeriesId") == 1 else u["ClanId"]
    rec = next((r for r in _m("MaterializeRecord") if r["Clan"] == clan and r["Rarity"] == u["Rarity"] and r["Sp"] == sp), None)
    return _costs(rec, n=2) if rec else []


CARD_LIMIT = 4


def grant_card(save, item_type, card_id, trades):
    if _inv(save, "UserCardList").get(str(card_id), 0) >= CARD_LIMIT:
        for t, item, c in _yield(card_id):
            quests.grant_item(save, t, item, c, trades)
        return True
    quests.grant_item(save, item_type, card_id, 1, trades)
    return False


def materialize(save, card_ids):
    owned = _inv(save, "UserCardList")
    want = {}
    for cid in card_ids or []:
        want[cid] = want.get(cid, 0) + 1
    for cid, n in want.items():
        if owned.get(str(cid), 0) < n:
            return {}, 51
    trades = []
    for cid, n in want.items():
        owned[str(cid)] -= n
        if owned[str(cid)] <= 0:
            del owned[str(cid)]
        trades.append({"TradeType": 2, "Type": CARD, "ObjectId": cid, "Count": -n})
        for t, item, c in _yield(cid):
            quests.grant_item(save, t, item, c * n, trades)
    return {"ItemTradeList": trades}, 0
