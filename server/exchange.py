import clock
import datetime, json, os

import gacha
import quests

SOFT_ERROR = 14
_cache = {}


def _m(name):
    return quests.master(name)


def _iso(s):
    k = quests._date_key(s)
    if k[:4] > "2099":
        k = "2099/12/31 23:59:59"
    return k.replace("/", "-").replace(" ", "T")


def _live():
    now = clock.now().strftime("%Y/%m/%d %H:%M:%S")
    live = [x for x in _m("PrizeExchangeRecord")
            if quests._date_key(x["StartDate"]) <= now <= quests._date_key(x["EndDate"])]
    if quests.config().get("revive_clan_skins", True):
        live += _revived_clan_skins(live)
    if quests.config().get("fv_shop", {}).get("enabled", True):
        live += _fv_shop(live)
    if quests.config().get("reissue_event_items", True):
        live += _reissued(live)
    return live


FV_TABS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fv_shop_tabs.json")


def _fv_shop(live):
    if "fv_shop" not in _cache:
        tabs = json.load(open(FV_TABS, encoding="utf-8"))["tabs"]
        nation = {c["Id"]: c["NationId"] for c in _m("ClanDataRecord")}
        units = {u["Id"]: u for u in _m("UnitRecord")}

        def tab_for(clan):
            for t in tabs:
                if clan in t.get("clans", []) or ("nation" in t and t["nation"] == nation.get(clan)):
                    return t["category"]
            return next(t["category"] for t in tabs if t.get("nation") == "other")
        fvs = sorted(u["Id"] for u in units.values() if u["Grade"] == 0 and u["TriggerId"] == 0 and u["SubType"] != 1)
        live_ids, live_groups = {x["Id"] for x in live}, {x["PrizeGroupId"] for x in live}
        cats = {t["category"] for t in tabs}
        packs = _pack_cards()

        def rare(e):  # holds a card you can't get elsewhere: use last, leave it for _reissued
            return any(r["PrizeItemType"] in (1100, 1101) and int(r["PrizeItemId"]) not in packs
                       and int(r["PrizeItemId"]) - 1 not in packs for r in _prizes(e["PrizeGroupId"]))
        slots = {}
        for e in sorted(_m("PrizeExchangeRecord"), key=lambda e: (rare(e), e["Id"])):
            if e["Id"] not in live_ids and e["PrizeGroupId"] not in live_groups and e["CategoryId"] in cats:
                slots.setdefault(e["CategoryId"], []).append(e)
        price = quests.config().get("fv_shop", {}).get("price", 1)
        entries, prizes = [], _cache.setdefault("prize_override", {})
        for fid in fvs:
            cat = tab_for(units[fid]["ClanId"])
            if not slots.get(cat):
                continue
            e = slots[cat].pop(0)
            prizes[e["PrizeGroupId"]] = [{"PrizeGroupId": e["PrizeGroupId"], "PrizeItemType": 1100,
                                          "PrizeItemId": fid, "PrizeCount": 1}]
            entries.append(dict(e, RequiredItemType=quests.GEM_FREE, RequiredItemId=101000000, RequiredCount=price,
                                StockCount=0, ReleaseCondition=0, PickUpFlag=0,
                                StartDate="2020/01/01 00:00:00", EndDate="3000/09/01 0:00:00"))
        _cache["fv_shop"] = entries
    return _cache["fv_shop"]


VANGUARD_MEDAL, REISSUE_PRICE = 500000101, 1


def _revived_clan_skins(live):
    if "revived" not in _cache:
        text = {t["Id"]: t["ja"] for t in _m("TextRecord") if t["Id"].startswith("SKIN_NAME_")}
        variants = {f["Id"] for f in _m("FightSkinRecord")
                    if text.get(f["NameId"], "").startswith("Fight Skin:")
                    and not text.get(f["NameId"], "").startswith("Fight Skin: [")}
        offered = {r["PrizeItemId"] for x in live for r in _prizes(x["PrizeGroupId"])}
        best = {}
        for x in _m("PrizeExchangeRecord"):
            group = _prizes(x["PrizeGroupId"])
            for r in group:
                skin = r["PrizeItemId"]
                if skin in variants and skin not in offered and (skin not in best or len(group) < best[skin][0]):
                    best[skin] = (len(group), x)
        _cache["revived"] = [dict(x, RequiredItemType=quests.GEM_FREE, RequiredItemId=101000000, RequiredCount=REISSUE_PRICE,
                                  StockCount=1, ReleaseCondition=0, StartDate="2020/01/01 00:00:00",
                                  EndDate="3000/09/01 0:00:00")
                             for x in {x["Id"]: x for _, x in best.values()}.values()]
    return _cache["revived"]


COLLECTIBLES = {300, 600, 610, 620, 700, 710, 800, 1100, 1101}


def _pack_cards():
    groups = {g["GachaGroupId"] for g in gacha.open_gachas()}
    lots = {r["LotteryGroupId"] for r in _m("GachaDataGroupRecord") if r["GachaGroupId"] in groups}
    rewards = {r["LotteryRewardGroupId"] for r in _m("LotteryGroupRecord") if r["LotteryGroupId"] in lots}
    return {int(r["UnitId"]) for r in _m("LotteryRewardGroupRecord")
            if r["LotteryRewardGroupId"] in rewards and str(r["UnitId"]).isdigit()}


# old event exchange prizes you can't get any other way, back for vanguard medals.
# real entries so the client still has their tab/icon; prefer tabs that are already open
def _reissued(live):
    if "reissued" in _cache:
        return _cache["reissued"]
    import myroom
    taken = {x["Id"] for x in live}
    taken_groups = {x["PrizeGroupId"] for x in live}
    offered = {(r["PrizeItemType"], r["PrizeItemId"]) for x in live for r in _prizes(x["PrizeGroupId"])}
    packs = _pack_cards()
    shop = {s["FurnitureId"] for s in myroom._live(_m("MyRoomShopRecord"))}

    def missing(t, i):
        if t not in COLLECTIBLES or (t, i) in offered:
            return False
        if t in (1100, 1101):
            i = int(i)
            return i not in packs and not (i % 10 == 2 and i - 1 in packs)  # sp twin comes from sp promotion
        return not (t in (700, 710) and i in shop)

    cand = {}
    for x in _m("PrizeExchangeRecord"):
        if x["Id"] in taken or x["PrizeGroupId"] in taken_groups:
            continue
        group = _prizes(x["PrizeGroupId"])
        want = {(r["PrizeItemType"], r["PrizeItemId"]) for r in group if missing(r["PrizeItemType"], r["PrizeItemId"])}
        if want:
            cand[x["Id"]] = (x, want, len(group))
    left = set().union(*(w for _, w, _ in cand.values())) if cand else set()
    tabs = {x["CategoryId"] for x in live}
    picked = []
    while left:
        x, want, _ = max(cand.values(), key=lambda c: (bool(c[1] & left), c[0]["CategoryId"] in tabs,
                                                         len(c[1] & left), -c[2], -c[0]["Id"]))
        picked.append(x)
        left -= want
        tabs.add(x["CategoryId"])
        del cand[x["Id"]]
    price = quests.config().get("reissue_price", REISSUE_PRICE)
    _cache["reissued"] = [
        dict(x, RequiredItemType=quests.GEM_FREE, RequiredItemId=101000000, RequiredCount=price, ReleaseCondition=0,
             StockCount=4 if any(r["PrizeItemType"] in (1100, 1101) for r in _prizes(x["PrizeGroupId"])) else 1,
             StartDate="2020/01/01 00:00:00", EndDate="3000/09/01 0:00:00")
        for x in picked]
    return _cache["reissued"]


def _prizes(group_id):
    if group_id in _cache.get("prize_override", {}):
        return _cache["prize_override"][group_id]
    if "prizes" not in _cache:
        d = {}
        for r in _m("PrizeGroupRecord"):
            d.setdefault(r["PrizeGroupId"], []).append(r)
        _cache["prizes"] = d
    return _cache["prizes"].get(group_id, [])


def _bought(save):
    return save.setdefault("exchange_bought", {})


def _available(save, x):
    rc = x.get("ReleaseCondition")
    return not rc or _bought(save).get(str(rc), 0) > 0


def exchange_list(save):
    bought = _bought(save)
    entries, groups = [], {}
    for x in _live():
        if not _available(save, x):
            continue
        n = bought.get(str(x["Id"]), 0)
        entries.append({"PrizeExchangeId": x["Id"], "PrizeGroupId": x["PrizeGroupId"],
                        "RequiredItemType": x["RequiredItemType"], "RequiredItemId": x["RequiredItemId"],
                        "RequiredCount": x["RequiredCount"], "EndDate": _iso(x["EndDate"]),
                        "IsStockLimited": x["StockCount"] > 0, "StockCount": max(0, x["StockCount"] - n),
                        "PickUpFlag": x["PickUpFlag"]})
        groups[x["PrizeGroupId"]] = True
    prize_list = [{"PrizeGroupId": g, "Type": r["PrizeItemType"], "ItemId": r["PrizeItemId"], "Count": r["PrizeCount"]}
                  for g in groups for r in _prizes(g)]
    return {"ExchangeList": entries, "PrizeGroupList": prize_list}


def exchange(save, exchange_id, count=1):
    x = next((e for e in _live() if e["Id"] == exchange_id), None)
    count = max(1, int(count or 1))
    if not x or not _available(save, x):
        return {}, SOFT_ERROR
    bought = _bought(save)
    if x["StockCount"] and bought.get(str(x["Id"]), 0) + count > x["StockCount"]:
        return {}, SOFT_ERROR
    trades = []
    cost = {"Type": x["RequiredItemType"], "ItemId": x["RequiredItemId"], "Count": x["RequiredCount"]}
    if not gacha._pay(save, cost, count, trades):
        return {}, 46
    bought[str(x["Id"])] = bought.get(str(x["Id"]), 0) + count
    for r in _prizes(x["PrizeGroupId"]):
        quests.grant_item(save, r["PrizeItemType"], r["PrizeItemId"], r["PrizeCount"] * count, trades)
    return {"ItemTradeList": trades}, 0
