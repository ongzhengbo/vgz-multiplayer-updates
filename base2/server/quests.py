import clock
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")

GEM_PAID, GEM_FREE, COIN, VP, STAMINA, EVENT_COIN, FIGHTERS_MEDAL, FP = 100, 101, 102, 103, 104, 105, 107, 108
ITEM = 500
CURRENCY_FIELDS = {GEM_PAID: "PaidGem", GEM_FREE: "FreeGem", COIN: "Coin", VP: "Vp", STAMINA: "Stamina",
                   EVENT_COIN: "EventCoin", FIGHTERS_MEDAL: "FightersMedal", FP: "Fp"}
INVENTORY_TYPES = {
    200: ("UserMaterialList", "MaterialId", True),
    300: ("UserTitleList", "TitleId", False),
    400: ("UserPackList", "PackId", True),
    500: ("UserItemList", "ItemId", True),
    510: ("UserStroyKeyList", "ItemId", True),
    600: ("UserFightBGList", "FightBGId", False),
    610: ("UserSleeveList", "SleeveId", False),
    620: ("UserFightSkinList", "FightSkinId", False),
    630: ("UserHomeSkinList", "HomeSkinId", False),
    640: ("UserHomeBgList", "HomeBgId", False),
    700: ("UserMyRoomCharacterList", "MyRoomCharacterId", False),
    710: ("UserFurnitureList", "FurnitureId", True),
    800: ("UserEmblemList", "EmblemId", False),
    1100: ("UserCardList", "CardId", True),
    1101: ("UserCardList", "CardId", True),
}

_cache = {}


def config():
    if os.path.exists(CONFIG_PATH):
        return json.load(open(CONFIG_PATH, encoding="utf-8"))
    return {}


def asset_exists(bundle):
    if not bundle:
        return True
    from vgz_server import catalog_names
    return bundle.split(",")[0] in catalog_names()


def master(name):
    if name not in _cache:
        _cache[name] = json.load(open(os.path.join(HERE, "master", name + ".json"), encoding="utf-8"))
        _cheap(name, _cache[name])
    return _cache[name]


_CHEAP_FIELDS = {  # table -> (currency type, currency id, price) fields
    "PrizeExchangeRecord": ("RequiredItemType", "RequiredItemId", "RequiredCount"),
    "GachaCostRecord": ("Type", "ItemId", "Count"),
    "BoxGachaCostRecord": ("Type", "ItemId", "Count"),
    "MyRoomShopRecord": ("ConsumptionItemType", "ConsumptionItemId", "ConsumptionCount"),
    "PackTicketExchangeRecord": (None, None, "RequiredCount"),  # trades tickets, not a shop
}


def _cheap(name, rows):
    if name == "CraftRecord":  # crafting: every material price becomes 1 (the APK patches the game's copy too)
        for r in rows:
            for i in range(1, 6):
                if r.get("Count%d" % i, 0) > 1:
                    r["Count%d" % i] = 1
        return
    fields = _CHEAP_FIELDS.get(name)
    if fields:
        kind, item, count = fields
        for r in rows:
            if kind and r.get(count, 0) > 0:
                r[kind], r[item] = GEM_FREE, 101000000  # every shop costs 1 free gem
            if r.get(count, 0) > 1:
                r[count] = 1


def quest_by_id():
    if "quest_by_id" not in _cache:
        _cache["quest_by_id"] = {q["Id"]: q for q in master("QuestRecord")}
    return _cache["quest_by_id"]


def grade_record(grade):
    return next((g for g in master("FightersGradeRecord") if g["Grade"] == grade), None)


CARD_LIMIT = 4


def grant_item(save, item_type, item_id, count, trades=None):
    p = save["profile"]
    if item_type in (1100, 1101) and count > 0:
        # copies past CARD_LIMIT turn into that card's materials (packs, decks, exchange, gifts, rewards alike)
        import crafting
        owned = save.setdefault("inv", {}).setdefault("UserCardList", {}).get(str(item_id), 0)
        extra = max(0, owned + count - CARD_LIMIT) if owned + count > CARD_LIMIT else 0
        extra = min(extra, count)
        for t, item, c in (crafting._yield(int(item_id)) if extra else []):
            grant_item(save, t, item, c * extra, trades)
        count -= extra
        if count <= 0:
            return
    if item_type in CURRENCY_FIELDS:
        field = CURRENCY_FIELDS[item_type]
        p[field] = p.get(field, 0) + count
        if item_type == VP:
            save.setdefault("counters", {})["vp_total"] = save.get("counters", {}).get("vp_total", 0) + count
    elif item_type in INVENTORY_TYPES:
        lst, _, counted = INVENTORY_TYPES[item_type]
        inv = save.setdefault("inv", {}).setdefault(lst, {})
        inv[str(item_id)] = (inv.get(str(item_id), 0) + count) if counted else 1
    else:
        save.setdefault("unhandled_items", []).append([item_type, item_id, count])
    if trades is not None:
        trades.append({"TradeType": 1, "Type": item_type, "ObjectId": item_id, "Count": count})


def qstate(save, qid):
    return save.setdefault("quests", {}).setdefault(str(qid), {"Count": 0, "IsClear": False, "IsReceived": False})


def active_fighters_quests(save):
    g = grade_record(save["profile"].get("Fg", 0) + 1)
    return [q for q in (g["QuestId"] if g else []) if q]


TYPE_FIGHTERS, TYPE_DAILY, TYPE_ACHIEVEMENT = 1, 2, 3
DAILY_RESET_HOUR = 5  # local time (original reset was 05:00 PDT)


def quest_type(qid):
    if "qtype" not in _cache:
        t = {}
        for q in master("QuestRecord"):
            if q["Id"] >= 5000000:
                t[q["Id"]] = TYPE_ACHIEVEMENT
        for d in master("DailyQuestRecord"):
            t[d["QuestId"]] = TYPE_DAILY
        for g in master("FightersGradeRecord"):
            for i in g["QuestId"]:
                if i:
                    t[i] = TYPE_FIGHTERS
        _cache["qtype"] = t
    return _cache["qtype"].get(int(qid))


def _now_str():
    import datetime
    return clock.now().strftime("%Y/%m/%d %H:%M:%S")


def game_day():
    import datetime
    return (clock.now() - datetime.timedelta(hours=DAILY_RESET_HOUR)).date().isoformat()


def _reset_dailies(save):
    if save.get("daily_day") != game_day():
        save["daily_day"] = game_day()
        for d in master("DailyQuestRecord"):
            save.setdefault("quests", {}).pop(str(d["QuestId"]), None)


def active_daily_quests(save):
    _reset_dailies(save)
    now = _now_str()
    out = []
    for d in sorted(master("DailyQuestRecord"), key=lambda d: d["DailyCategory"]):
        q = quest_by_id().get(d["QuestId"])
        if q and _date_key(q["StartDate"]) <= now <= _date_key(q["EndDate"]):
            out.append(d["QuestId"])
    return out


import functools as _functools


@_functools.lru_cache(maxsize=None)
def _date_key(s):
    import datetime
    try:
        return datetime.datetime.strptime(" ".join(s.split()), "%Y/%m/%d %H:%M:%S").strftime("%Y/%m/%d %H:%M:%S")
    except ValueError:
        return s.strip()


def active_achievements(save):
    now = _now_str()
    quests = save.get("quests", {})
    out = []
    for q in master("QuestRecord"):
        if q["Id"] < 5000000 or not (_date_key(q["StartDate"]) <= now <= _date_key(q["EndDate"])):
            continue
        oc = q["OpenCondition"]
        if oc in (0, -1) or quests.get(str(oc), {}).get("IsReceived"):
            if not quests.get(str(q["Id"]), {}).get("IsReceived"):
                out.append(q["Id"])
    return out


def all_active(save):
    return active_fighters_quests(save) + active_daily_quests(save) + active_achievements(save)


def _new_state(save, qid):
    q = quest_by_id().get(int(qid))
    st = qstate(save, qid)
    prev = quest_by_id().get(q["OpenCondition"]) if q else None
    if prev and prev["Condition"] == q["Condition"] and prev["SubCondition"] == q["SubCondition"]:
        st["Count"] = save.get("quests", {}).get(str(prev["Id"]), {}).get("Count", 0)
    return st


def _cleared_story_ids(save):
    return [int(k) for k, v in save.get("stories", {}).items() if v.get("IsClear")]


def _story_ride(story_id):
    rec = next((s for s in master("MainStoryDataRecord") if s["Id"] == story_id), None)
    return rec["Ride"] if rec else 0


def _unit_clan():
    if "unit_clan" not in _cache:
        _cache["unit_clan"] = {u["Id"]: u["ClanId"] for u in master("UnitRecord")}
    return _cache["unit_clan"]


def _distinct_cards(save, clan_id=0):
    owned = save.get("inv", {}).get("UserCardList", {})
    if clan_id in (0, -1):
        return len(owned)
    return sum(1 for cid in owned if _unit_clan().get(int(cid)) == clan_id)


def _inv_count(save, lst):
    return len(save.get("inv", {}).get(lst, {}))


def _max_cleared_chapter(save, series):
    best = 0
    cleared = set(_cleared_story_ids(save))
    for s in master("MainStoryDataRecord"):
        if s["Id"] in cleared and s["ChapterLast"] and (series in (0, -1) or s["Series"] == series):
            best = max(best, s["Chapter"])
    return best


def _chars_beaten_at(save, difficulty):
    import characters
    chars = set()
    for fid, st in save.get("char_fights", {}).items():
        f = characters.fights().get(int(fid))
        if f and st.get("ClearCount") and f["difficulty"] >= difficulty:
            chars.add(f["CharacterId"])
    return len(chars)


def _dailies_cleared(save):
    return sum(1 for d in master("DailyQuestRecord")
               if quest_by_id()[d["QuestId"]]["Condition"] != 40
               and save.get("quests", {}).get(str(d["QuestId"]), {}).get("IsClear"))


def _counter(save, key):
    return save.get("counters", {}).get(key, 0)


def _tutorial_or_chapter(s, q):
    if quest_type(q["Id"]) == TYPE_FIGHTERS:
        return 1 if (s["profile"].get("TutorialStep", 0) & 0xFFFF) >= 14 or 10100031 in _cleared_story_ids(s) else 0
    return _max_cleared_chapter(s, q["SubCondition"][0])


# TutorialStep: low bits = step, high bits = flags
STATE_CONDITIONS = {
    98: _tutorial_or_chapter,
    10: lambda s, q: max([_story_ride(i) for i in _cleared_story_ids(s)] or [0]),
    1: lambda s, q: _distinct_cards(s, q["SubCondition"][0]),
    3: lambda s, q: _inv_count(s, "UserSleeveList"),
    4: lambda s, q: _inv_count(s, "UserFightBGList"),
    5: lambda s, q: _inv_count(s, "UserTitleList"),
    96: lambda s, q: _inv_count(s, "UserFurnitureList"),
    9: lambda s, q: s["profile"].get("Fg", 0),
    1007: lambda s, q: s["profile"].get("GFg", 0),
    13: lambda s, q: _counter(s, "login_days"),
    17: lambda s, q: s.get("clans", {}).get(str(q["SubCondition"][0]), {}).get("ClanLv", 0),
    40: lambda s, q: _dailies_cleared(s),
    63: lambda s, q: _counter(s, "vp_total"),
    95: lambda s, q: _chars_beaten_at(s, q["SubCondition"][0]),
    21: lambda s, q: s["profile"].get("Rank", 0),
    30: lambda s, q: (s["profile"].get("RankPoint", 0) // 100 if s["profile"].get("Rank", 0) >= 17 else 0),
    19: lambda s, q: _counter(s, "rank_best_streak"),
    59: lambda s, q: _counter(s, "rank_best_streak"),
}


def refresh(save):
    auto = config().get("auto_complete_quests", False)
    for qid in all_active(save):
        q = quest_by_id().get(qid)
        if not q:
            continue
        st = save.get("quests", {}).get(str(qid)) or _new_state(save, qid)
        if st["IsClear"]:
            continue
        if q["Condition"] in STATE_CONDITIONS:
            st["Count"] = max(st["Count"], STATE_CONDITIONS[q["Condition"]](save, q))
        if auto:
            st["Count"] = max(st["Count"], q["Times"])
        st["Count"] = min(st["Count"], q["Times"])
        if st["Count"] >= q["Times"]:
            st["IsClear"] = True


def _sub_matches(cond, sub, ev):
    def any_(v):
        return v in (0, -1)
    if cond in (57, 56, 15):
        return any_(sub[1]) or ev.get("fight_type") == sub[1]
    if cond == 138:
        types = [t for t in sub if t > 0]
        return not types or ev.get("fight_type") in types
    if cond in (58, 20):
        return any_(sub[0]) or ev.get("opponent") == sub[0]
    if cond == 6:
        return any_(sub[0]) or ev.get("clan") == sub[0]
    if cond == 16:
        return (any_(sub[0]) or ev.get("clan") == sub[0]) and (any_(sub[1]) or ev.get("fight_type") == sub[1])
    if cond == 47:
        h, a, b = ev.get("hour", -1), sub[0], sub[1]
        return a <= h <= b if a <= b else (h >= a or h <= b)
    if cond == 62:
        return ev.get("damage", 99) <= (sub[1] if sub[1] > 0 else 99)
    if cond == 1008:
        return any_(sub[0]) or ev.get("box") == sub[0]
    if cond == 33:  # "attack {1} times in the same turn {0} times": sub[0] is the attacks per turn
        return ev.get("attacks") == sub[0]
    return True


# ResultFight "Times" (client CollectedData.get_Times, sent for rank/shop fights): slot -> quest condition
#  0-6 superior calls by source zone, 7 same-name superior call, 8 draw by trigger/ability, 9 stand by trigger/ability,
#  10 retire opp RG by ability, 11 + by attack, 12 bounce own RG to hand, 13 retire own RG, 14 return own RG to deck,
#  15 soul charge, 16 soul blast, 17 counter charge, 18 counter blast, 19 to damage zone by ability,
#  20 retire own RG in end phase, 21 lock, 22 bind opp unit, 23 paralyze, 24 sentinel, 25-30 turns with >= 2..7 attacks,
#  31 damage dealt, 32 time-outs, 33 strides
RANK_TIMES_CONDITIONS = {23: [8], 24: [9], 25: [10], 26: [12], 27: [13], 28: [15], 29: [14], 31: [19], 32: [20],
                         34: [7], 35: [16], 36: [21], 37: [22], 38: [23], 22: [0, 1, 2, 3, 4, 5, 6]}


def record_rank_fight_times(save, times):
    times = [int(t or 0) for t in (times or [])]
    if len(times) < 31:
        return
    for cond, slots in RANK_TIMES_CONDITIONS.items():
        n = sum(times[i] for i in slots)
        if n:
            record_event(save, cond, n)
    for attacks in range(2, 8):
        if times[25 + attacks - 2]:
            record_event(save, 33, times[25 + attacks - 2], attacks=attacks)


def record_event(save, cond, amount=1, **ev):
    gf_record_event(save, cond, amount, **ev)
    for qid in all_active(save):
        q = quest_by_id().get(qid)
        if not q or q["Condition"] != cond:
            continue
        st = save.get("quests", {}).get(str(qid)) or _new_state(save, qid)
        if st["IsClear"] or not _sub_matches(cond, q["SubCondition"], ev):
            continue
        st["Count"] = min(q["Times"], st["Count"] + amount)
        if st["Count"] >= q["Times"]:
            st["IsClear"] = True


def on_login(save):
    import datetime
    if save.get("last_login_day") != game_day():
        save["last_login_day"] = game_day()
        save.setdefault("counters", {})["login_days"] = _counter(save, "login_days") + 1
    record_event(save, 47, hour=clock.now().hour)


def user_quest_list(save):
    refresh(save)
    out = []
    for qid in all_active(save):
        st = save.get("quests", {}).get(str(qid)) or {"Count": 0, "IsClear": False, "IsReceived": False}
        out.append({"QuestId": qid, "QuestType": quest_type(qid), "Count": st["Count"],
                    "IsClear": st["IsClear"], "IsReceived": st["IsReceived"]})
    return out


def achieved_counts(save):
    active_fq = set(active_fighters_quests(save))
    fq = other = 0
    for qid, st in save.get("quests", {}).items():
        if st.get("IsClear") and not st.get("IsReceived"):
            t = quest_type(qid)
            if t == TYPE_FIGHTERS and int(qid) in active_fq:
                fq += 1
            elif t in (TYPE_DAILY, TYPE_ACHIEVEMENT):
                other += 1
    return fq, other


def receive_rewards(save, quest_ids):
    refresh(save)
    trades = []
    for qid in quest_ids:
        st = qstate(save, qid)
        q = quest_by_id().get(int(qid))
        if not q or not st["IsClear"] or st["IsReceived"]:
            continue
        st["IsReceived"] = True
        for it in master("QuestItemRecord"):
            if it["QuestItemGroupId"] == q["QuestItemGroupId"]:
                grant_item(save, it["Type"], it["ItemId"], it["Count"], trades)
    return trades


def can_upgrade_fg(save):
    g = grade_record(save["profile"].get("Fg", 0) + 1)
    if not g:
        return False
    return all(qstate(save, q)["IsClear"] for q in g["QuestId"] if q)


def upgrade_fg(save):
    refresh(save)
    if not can_upgrade_fg(save):
        return None, None
    p = save["profile"]
    g = grade_record(p.get("Fg", 0) + 1)
    trades = []
    for qid in g["QuestId"]:
        if qid and not qstate(save, qid)["IsReceived"]:
            trades += receive_rewards(save, [qid])
    p["Fg"] = g["Grade"]
    p["MaxStamina"] = max(p.get("MaxStamina", 0), g["MaxStamina"])
    p["Stamina"] = max(p.get("Stamina", 0), p["MaxStamina"])
    if g.get("Type"):
        grant_item(save, g["Type"], g["ItemId"], g["Count"], trades)
    refresh(save)
    return trades, g


import datetime as _dt
import random as _random

GF_UNUSED_GROUP = 1000
GF_FIGHT_TYPE = 81


def gf_define(key):
    return next(x["Value"] for x in master("GFightersQuestDefineRecord") if x["Key"] == key)


def _gf_groups():
    if "gf_groups" not in _cache:
        _cache["gf_groups"] = {g["Id"]: g for g in master("GFightersQuestGroupRecord")}
        _cache["gf_data"] = {d["Id"]: d for d in master("GFightersQuestDataRecord")}
    return _cache["gf_groups"]


def _gf_data(mst_id):
    _gf_groups()
    return _cache["gf_data"].get(mst_id)


def _gf_state(save):
    gf = save.setdefault("gf", {"quests": [], "next_id": 1, "day": "", "supplements_today": 0,
                                 "exchanges_today": 0, "fp_total": 0})
    today = clock.today().isoformat()
    if gf["day"] != today:
        gf.update(day=today, supplements_today=0, exchanges_today=0)
    return gf


def _gf_new_quest(gf, mst_id):
    q = {"GfQuestId": gf["next_id"], "MstGFQuestId": mst_id, "Count": 0, "IsCleared": False,
         "IsEnableReceiveReward": False, "StartDate": clock.now().strftime("%Y-%m-%dT%H:%M:%S")}
    gf["next_id"] += 1
    gf["quests"].append(q)
    return q


def _gf_draw(gf, lottery_group=2):
    rows = [r for r in master("LotteryGFightersQuestGroupRecord") if r["QuestLotteryGroupId"] == lottery_group and r["Rate"] > 0]
    group = _random.choices([r["QuestGroupId"] for r in rows], [r["Rate"] for r in rows])[0]
    held = {q["MstGFQuestId"] for q in gf["quests"]}
    pool = [g["Id"] for g in _gf_groups().values() if g["QuestGroupId"] == group and g["Id"] not in held]
    return _random.choice(pool) if pool else None


def gf_quest_list(save):
    gf = _gf_state(save)
    # group 1000 is unused, drop any handed out before
    gf["quests"] = [q for q in gf["quests"] if _gf_groups().get(q["MstGFQuestId"], {}).get("QuestGroupId") != GF_UNUSED_GROUP]
    today = clock.today().isoformat()
    if not gf["quests"] and not gf.get("initial_given"):
        for _ in range(gf_define("QUEST_SUPPLEMENT_COUNT")):
            mst = _gf_draw(gf)
            if mst:
                _gf_new_quest(gf, mst)
        gf["initial_given"] = True
        gf["auto_day"] = today
    if gf.get("auto_day") != today:
        # QUEST_SUPPLEMENT_AUTO_TIME: a free batch of quests each day, up to the board maximum
        gf["auto_day"] = today
        for _ in range(gf_define("QUEST_SUPPLEMENT_COUNT")):
            if len(gf["quests"]) >= gf_define("MAXIMUM_QUEST_SUPPLEMENT"):
                break
            mst = _gf_draw(gf)
            if mst:
                _gf_new_quest(gf, mst)
    if config().get("auto_complete_quests", False):
        for q in gf["quests"]:
            d = _gf_data(q["MstGFQuestId"]) or {}
            q["Count"] = max(q["Count"], d.get("Times", 1) or 1)
            q["IsCleared"] = q["IsEnableReceiveReward"] = True
    return gf["quests"]


def gf_add_quests(save):
    gf_quest_list(save)
    gf = _gf_state(save)
    p = save["profile"]
    cost = gf_define("QUEST_SUPPLEMENT_REQUIRED_STAMINA")
    if (gf["supplements_today"] >= gf_define("QUEST_SUPPLEMENT_DAILY_LIMIT")
            or len(gf["quests"]) >= gf_define("MAXIMUM_QUEST_SUPPLEMENT")):
        return False
    import stamina
    if not stamina.spend(p, cost):
        return False
    gf["supplements_today"] += 1
    for _ in range(gf_define("QUEST_SUPPLEMENT_COUNT")):
        if len(gf["quests"]) >= gf_define("MAXIMUM_QUEST_SUPPLEMENT"):
            break
        mst = _gf_draw(gf)
        if mst:
            _gf_new_quest(gf, mst)
    return True


def gf_exchange_quest(save, gf_quest_id):
    gf = _gf_state(save)
    p = save["profile"]
    old = _gf_find(gf, gf_quest_id)
    if not old:
        return False
    if gf["exchanges_today"] >= gf_define("QUEST_EXCHANGE_FREE_COUNT"):
        cost = gf_define("QUEST_EXCHANGE_REQUIRED_STAMINA")
        import stamina
        if not stamina.spend(p, cost):
            return False
    gf["exchanges_today"] += 1
    gf["quests"].remove(old)
    mst = _gf_draw(gf)
    if mst:
        _gf_new_quest(gf, mst)
    return True


def gf_record_event(save, cond, amount=1, **ev):
    gf = save.get("gf")
    if not gf:
        return
    for q in gf["quests"]:
        d = _gf_data(q["MstGFQuestId"])
        if not d or q["IsCleared"]:
            continue
        if cond == "gf_fight":
            if d["QuestCondition"] != 0 or ev.get("mst_id") not in (q["MstGFQuestId"], q["GfQuestId"]):
                continue
            times = 1
        else:
            if d["QuestCondition"] != cond or not _sub_matches(cond, d["SubCondition"], ev):
                continue
            times = d.get("Times") or 1
        q["Count"] = min(times, q["Count"] + amount)
        if q["Count"] >= times:
            q["IsCleared"] = q["IsEnableReceiveReward"] = True


def _gf_find(gf, quest_id):
    return (next((q for q in gf["quests"] if q["GfQuestId"] == quest_id), None)
            or next((q for q in gf["quests"] if q["MstGFQuestId"] == quest_id), None))


GF_DELIVERY = 2  # GFightersQuestGroupRecord.QuestType: hand over SubCondition [type, id] x Times


def _item_count(save, item_type, item_id):
    if item_type in CURRENCY_FIELDS:
        return save["profile"].get(CURRENCY_FIELDS[item_type], 0)
    if item_type in INVENTORY_TYPES:
        return save.get("inv", {}).get(INVENTORY_TYPES[item_type][0], {}).get(str(item_id), 0)
    return 0


def _take_item(save, item_type, item_id, count, trades):
    if _item_count(save, item_type, item_id) < count:
        return False
    if item_type in CURRENCY_FIELDS:
        save["profile"][CURRENCY_FIELDS[item_type]] -= count
    else:
        save["inv"][INVENTORY_TYPES[item_type][0]][str(item_id)] -= count
    trades.append({"TradeType": 2, "Type": item_type, "ObjectId": item_id, "Count": -count})
    return True


def gf_receive(save, gf_quest_id):
    gf = _gf_state(save)
    q = _gf_find(gf, gf_quest_id)
    if not q:
        return [], False
    grp = _gf_groups().get(q["MstGFQuestId"], {})
    trades = []
    if not q["IsCleared"] and grp.get("QuestType") == GF_DELIVERY:
        d = _gf_data(q["MstGFQuestId"]) or {}
        sub = d.get("SubCondition") or [0, 0]
        need = d.get("Times") or 1
        if not _take_item(save, sub[0], sub[1], need, trades):
            return [], False
        q["Count"] = need
        q["IsCleared"] = q["IsEnableReceiveReward"] = True
    if not q["IsCleared"]:
        return [], False
    gf["quests"].remove(q)
    record_event(save, 1012)
    diff = next((d for d in master("GFightersQuestDifficultyRecord") if d["Difficulty"] == grp.get("Difficulty")), None)
    p = save["profile"]
    if diff:
        medals = min(diff["FightersMedal"], gf_define("FIGHTERS_MEDAL_POSSESSION_LIMIT") - p.get("FightersMedal", 0))
        if medals > 0:
            grant_item(save, FIGHTERS_MEDAL, 107000000, medals, trades)
        grant_item(save, FP, 108000000, diff["FightersPoint"], trades)
        gf["fp_total"] += diff["FightersPoint"]
    for drop in master("GFightersQuestDropDataRecord"):
        if drop["DropItemId"] == q["MstGFQuestId"] and _random.randint(1, 100) <= drop["Rate"]:
            grant_item(save, drop["Type"], drop["ItemId"], drop["Count"], trades)
    graded = False
    while True:
        nxt = next((g for g in master("GFightersGradeRecord") if g["Grade"] == p.get("GFg", 0) + 1), None)
        if not nxt or p.get("Fp", 0) < nxt["RequiredFp"]:
            break
        p["Fp"] -= nxt["RequiredFp"]
        p["GFg"] = nxt["Grade"]
        grant_item(save, nxt["Type"], nxt["ItemId"], nxt["Count"], trades)
        graded = True
    return trades, graded
