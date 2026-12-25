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
    # the game's own "Reissued Skin" tab (old event skins for Vanguard Medals) follows the reissue price too
    price = quests.config().get("reissue_price", REISSUE_PRICE)
    live = [dict(x, RequiredCount=price) if x["CategoryId"] == REISSUED_SKIN_TAB and x["RequiredItemId"] == VANGUARD_MEDAL
            else x for x in live]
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
                    return t["categories"]
            return next(t["categories"] for t in tabs if t.get("nation") == "other")
        # NameId "" = unfinished placeholder units (show as "0" with no art)
        fvs = sorted(u["Id"] for u in units.values()
                     if u["Grade"] == 0 and u["TriggerId"] == 0 and u["SubType"] != 1 and u["NameId"])
        live_ids, live_groups = {x["Id"] for x in live}, {x["PrizeGroupId"] for x in live}
        cats = fv_categories()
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
            cat = next((c for c in tab_for(units[fid]["ClanId"]) if slots.get(c)), None)
            if cat is None:
                continue
            e = slots[cat].pop(0)
            prizes[e["PrizeGroupId"]] = [{"PrizeGroupId": e["PrizeGroupId"], "PrizeItemType": 1100,
                                          "PrizeItemId": fid, "PrizeCount": 1}]
            entries.append(dict(e, RequiredItemType=quests.GEM_FREE, RequiredItemId=101000000, RequiredCount=price,
                                StockCount=0, ReleaseCondition=0, PickUpFlag=0, fv_kind="sp" if fid % 10 == 2 else "base",
                                StartDate="2020/01/01 00:00:00", EndDate="3000/09/01 0:00:00"))
        entries += _fv_buy_all(entries)
        _cache["fv_shop"] = entries
    return _cache["fv_shop"]


def fv_categories():
    cfg = json.load(open(FV_TABS, encoding="utf-8"))
    cats = {c for t in cfg["tabs"] for c in t["categories"]}
    return cats | ({cfg["buy_all"]["category"]} if cfg.get("buy_all") else set())


def _fv_buy_all(fv_entries):
    """'Buy all' entries: one for every regular FV, one for every SP FV, one purchase each."""
    cfg = json.load(open(FV_TABS, encoding="utf-8")).get("buy_all")
    if not cfg:
        return []
    records = {e["Id"]: e for e in _m("PrizeExchangeRecord")}
    prizes = _cache.setdefault("prize_override", {})
    cards = [prizes[e["PrizeGroupId"]][0]["PrizeItemId"] for e in fv_entries]
    out = []
    for b in cfg["entries"]:
        e = records[b["exchange"]]
        picked = sorted(c for c in cards if (c % 10 == 2) == b["sp"])
        prizes[e["PrizeGroupId"]] = [{"PrizeGroupId": e["PrizeGroupId"], "PrizeItemType": 1100, "PrizeItemId": c,
                                      "PrizeCount": 1} for c in picked]
        out.append(dict(e, RequiredItemType=quests.GEM_FREE, RequiredItemId=101000000,
                        RequiredCount=cfg.get("price", 1), StockCount=1, ReleaseCondition=0, PickUpFlag=0,
                        fv_all="sp" if b["sp"] else "base",
                        StartDate="2020/01/01 00:00:00", EndDate="3000/09/01 0:00:00"))
    return out


VANGUARD_MEDAL, REISSUE_PRICE, REISSUED_SKIN_TAB = 500000101, 1, 76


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
        _cache["revived"] = [dict(x, RequiredItemType=quests.GEM_FREE, RequiredItemId=101000000,
                                  RequiredCount=quests.config().get("reissue_price", REISSUE_PRICE),
                                  StockCount=1, ReleaseCondition=0, StartDate="2020/01/01 00:00:00",
                                  EndDate="3000/09/01 0:00:00")
                             for x in {x["Id"]: x for _, x in best.values()}.values()]
    return _cache["revived"]


COLLECTIBLES = {300, 600, 610, 620, 630, 700, 710, 800, 1100, 1101}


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
    fv_cats = fv_categories()  # FV tabs hold FVs only (they're hidden once bought out)
    for x in _m("PrizeExchangeRecord"):
        if x["Id"] in taken or x["PrizeGroupId"] in taken_groups or x["CategoryId"] in fv_cats:
            continue
        group = _prizes(x["PrizeGroupId"])
        want = {(r["PrizeItemType"], r["PrizeItemId"]) for r in group if missing(r["PrizeItemType"], r["PrizeItemId"])}
        if want:
            cand[x["Id"]] = (x, want, len(group))
    left = set().union(*(w for _, w, _ in cand.values())) if cand else set()
    if os.path.exists(EVENT_TABS):
        _cache["reissued"] = _event_tabs(left, live)
        return _cache["reissued"]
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


EVENT_TABS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "event_tabs.json")


def event_categories():
    if not os.path.exists(EVENT_TABS):
        return set()
    return {c for g in json.load(open(EVENT_TABS, encoding="utf-8"))["groups"] for c in g["categories"]}


def _event_tabs(wanted, live):
    """Old event prizes grouped by kind into a few tabs (Event Cards 1.., Event Sleeves 1.., ...), one prize per entry.
    The client takes an entry's tab from its own record, so spare records in the chosen categories carry the prizes."""
    groups = json.load(open(EVENT_TABS, encoding="utf-8"))["groups"]
    taken = {x["Id"] for x in live}
    used = {x["PrizeGroupId"] for x in live}
    slots = {}
    for e in sorted(_m("PrizeExchangeRecord"), key=lambda e: e["Id"]):
        if e["Id"] not in taken and e["PrizeGroupId"] not in used and e["CategoryId"] in event_categories():
            used.add(e["PrizeGroupId"])
            slots.setdefault(e["CategoryId"], []).append(e)
    other = next(g for g in groups if not g.get("types"))
    by_group = {}
    for t, i in sorted(wanted, key=lambda k: (k[0], int(k[1]))):
        g = next((g for g in groups if t in g.get("types", [])), other)
        by_group.setdefault(id(g), []).append((t, i))
    price = quests.config().get("reissue_price", REISSUE_PRICE)
    prizes, out = _cache.setdefault("prize_override", {}), []
    for g in groups:
        items, cats = by_group.get(id(g), []), list(g["categories"])
        share, left = {}, len(items)                 # even split over the group's tabs, smallest tab first
        for n, c in enumerate(sorted(cats, key=lambda c: len(slots.get(c, [])))):
            share[c] = min(len(slots.get(c, [])), -(-left // (len(cats) - n)))
            left -= share[c]
        plan = [c for c in cats for _ in range(share[c])]
        if len(plan) < len(items):
            print(f"event tabs: no room for {len(items) - len(plan)} items in {g['label']}")
        for (t, i), cat in zip(items, plan):
            e = slots[cat].pop(0)
            prizes[e["PrizeGroupId"]] = [{"PrizeGroupId": e["PrizeGroupId"], "PrizeItemType": t, "PrizeItemId": i,
                                          "PrizeCount": 1}]
            cost = {"type": quests.GEM_FREE, "id": 101000000, "count": price}
            out.append(dict(e, RequiredItemType=cost["type"], RequiredItemId=cost["id"], RequiredCount=cost["count"],
                            ReleaseCondition=0, PickUpFlag=0, StockCount=4 if t in (1100, 1101) else 1,
                            event_item=(t, i), StartDate="2020/01/01 00:00:00", EndDate="3000/09/01 0:00:00"))
    return out


def _owned(save, item):
    """Titles, sleeves, emblems... are one-per-player: an event item you already own is sold out."""
    t, i = item
    if t not in quests.INVENTORY_TYPES or quests.INVENTORY_TYPES[t][2]:
        return False
    return str(i) in save.get("inv", {}).get(quests.INVENTORY_TYPES[t][0], {})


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


def _fv_bought_out(save):
    """'base' / 'sp' once that FV buy-all was bought: its single entries (and itself) leave the shop."""
    bought = _bought(save)
    return {x["fv_all"] for x in _live() if x.get("fv_all") and bought.get(str(x["Id"]), 0)}


def _available(save, x):
    rc = x.get("ReleaseCondition")
    return not rc or _bought(save).get(str(rc), 0) > 0


def exchange_list(save):
    bought = _bought(save)
    entries, groups = [], {}
    done = _fv_bought_out(save)
    for x in _live():
        if not _available(save, x) or x.get("fv_kind") in done or x.get("fv_all") in done:
            continue
        n = bought.get(str(x["Id"]), 0)
        if x.get("event_item") and _owned(save, x["event_item"]):
            n = x["StockCount"]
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
    if not x or not _available(save, x) or (x.get("event_item") and _owned(save, x["event_item"])):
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
