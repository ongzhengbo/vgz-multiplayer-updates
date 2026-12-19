import clock
import datetime, json, os, uuid

import boxgacha
import characters
import clanlevel
import crafting
import events
import exchange
import gacha
import gemshop
import loginbonus
import myroom
import quests
import ranking
import rewards
import shoptournament

HERE = os.path.dirname(os.path.abspath(__file__))
# VGZ_SAVE = scratch save for tests
SAVE_PATH = os.environ.get("VGZ_SAVE") or os.path.join(HERE, "save", "user.json")
SCHEMAS = json.load(open(os.path.join(HERE, "schemas.json"), encoding="utf-8"))
ASSET_VERSION = "38a6c8c626f5f1f3ccfc6ba71da6f895"


def now_iso():
    return clock.now().strftime("%Y-%m-%dT%H:%M:%S")


NEW_USER = {
    "profile": {
        "UserId": 100000001, "Name": "", "PaidGem": 0, "FreeGem": 0, "Coin": 0, "Vp": 0,
        "Stamina": 100, "MaxStamina": 100, "TutorialStep": 0, "Rank": 1, "RankPoint": 0, "RankStreaks": 0,
        "RankRecentResults": 0, "RankFightCount": 0, "RankUpFight": 0, "Title": 0, "Emblem": 0,
        "Comment": "", "Fg": 0, "BirthYYYYMM": 200001, "PostCount": 0, "FriendId": 100000001,
        "RecoverStaminaCount": 0, "LastRecoveredTime": "2000-01-01T00:00:00", "EventCoin": 0,
        "ShopTournamentId": 0, "HomeSkinId": 0, "RankFightIgonoreUserId": [], "GFg": 0, "Fp": 0,
        "FightersMedal": 0,
    },
    "uuid": "",
    "cards": {},
    "decks": [],
    "stories": {},
    "items": {},
    "configs": {},
}


MASTER_DIR = os.path.join(HERE, "master")

ITEM_TYPES = {
    1100: ("UserCardList", "CardId", True),
    620: ("UserFightSkinList", "FightSkinId", False),
    630: ("UserHomeSkinList", "HomeSkinId", False),
    640: ("UserHomeBgList", "HomeBgId", False),
    600: ("UserFightBGList", "FightBGId", False),
    610: ("UserSleeveList", "SleeveId", False),
    710: ("UserFurnitureList", "FurnitureId", True),
    700: ("UserMyRoomCharacterList", "MyRoomCharacterId", False),
    800: ("UserEmblemList", "EmblemId", False),
    300: ("UserTitleList", "TitleId", False),
}


def master(name):
    return json.load(open(os.path.join(MASTER_DIR, name + ".json"), encoding="utf-8"))


def grant(save, item_type, item_id, count=1):
    lst, _, _ = ITEM_TYPES[item_type]
    inv = save.setdefault("inv", {}).setdefault(lst, {})
    inv[str(item_id)] = inv.get(str(item_id), 0) + count


def grant_starter_kit(save):
    for it in master("DefaultItemDataRecord"):
        if it["Type"] in ITEM_TYPES:
            grant(save, it["Type"], it["ItemId"], it["Count"])
    d = master("DefaultDeckDataRecord")[0]
    save["decks"] = [{
        "DeckId": 1, "DeckName": d["NameId"], "ClanId": d["ClanId"], "FvCardId": d["CardId"][0],
        "CardId": d["CardId"][1:], "Trigger": d["Trigger"], "FightSkinId": d["SkinId"], "SleeveId": d["SleeveId"],
        "GSleeveId": d["GSleeveId"], "FightBGId": d["MatId"], "IsLeaderDeck": True,
    }]
    save.setdefault("clans", {})[str(d["ClanId"])] = {"ClanLv": 1, "ClanExp": 0, "RankFightWins": 0}
    p = save["profile"]
    p["HomeSkinId"] = 630010101
    p["Emblem"] = 810000000001
    p["Title"] = 3400000001
    save["starter_granted"] = True


_story_master = None


def story_master():
    global _story_master
    if _story_master is None:
        _story_master = master("MainStoryDataRecord")
    return _story_master


def unlock_stories(save, cleared_id=0):
    stories = save.setdefault("stories", {})
    for s in story_master():
        if s["OpenCondition"] == cleared_id and str(s["Id"]) not in stories:
            stories[str(s["Id"])] = {"IsNew": True, "IsClear": False,
                                     "MissionCleared1": False, "MissionCleared2": False, "MissionCleared3": False}


def clear_story(save, story_id, missions=(False, False, False)):
    st = save.setdefault("stories", {}).setdefault(str(story_id), {})
    first = not st.get("IsClear")
    st.update({"IsNew": False, "IsClear": True})
    for i, m in enumerate(missions, 1):
        st[f"MissionCleared{i}"] = bool(st.get(f"MissionCleared{i}")) or bool(m)
    unlock_stories(save, int(story_id))
    return first


def stories_list(save):
    return [dict(StoryId=int(k), **v) for k, v in save.get("stories", {}).items()]


def load_save():
    _mp_reset_if_asked()
    if os.path.exists(SAVE_PATH):
        save = json.load(open(SAVE_PATH, encoding="utf-8"))
    else:
        save = json.loads(json.dumps(NEW_USER))
    _mp_fixups(save)
    if not save.get("starter_granted"):
        grant_starter_kit(save)
        write_save(save)
    if not save.get("stories_initialised"):
        unlock_stories(save, 0)
        save["stories_initialised"] = True
        write_save(save)
    return save


# ---- multiplayer additions -------------------------------------------------
COSMETIC_TABLES = ("TitleNameRecord", "FightBGRecord", "PlayMatRecord", "SleeveRecord",
                   "FightSkinRecord", "HomeSkinRecord", "HomeBgRecord", "MyRoomCharacterRecord",
                   "FurnitureRecord", "EmblemRecord")


def _external_dir():
    d = os.environ.get("VGZ_DATA0")
    return os.path.dirname(d.rstrip("/")) if d else None


ALL_TUTORIALS_DONE = 1153027056649375742  # bits 1-11, 30-44, 46, 60
NAME_ENTRY_STEP = 1 << 1  # opening scene, where the game asks for a player name
CHAPTER0_STORIES = (10100011, 10100021, 10100031)  # Vanguard of Destiny, Ride 1-3


def _mp_fixups(save):
    """Give every install its own player id (the offline server used one fixed
    id for everybody, which collides as soon as two players meet), and let new
    players skip the tutorial."""
    import random
    p = save["profile"]
    changed = False
    if p.get("UserId") in (None, 0, 100000001):
        new_id = random.randint(100000002, 999999999)
        p["UserId"] = new_id
        p["FriendId"] = new_id
        changed = True
    if not save.get("mp_skip_tutorial") and not p.get("Name"):
        # brand-new player: skip the tutorial, but leave the opening scene
        # (tutorial bit 1), which is where the game asks for a player name.
        # Start at Fighter's Grade 2 so Friend Fight is unlocked.
        p["TutorialStep"] = p.get("TutorialStep", 0) | (ALL_TUTORIALS_DONE & ~NAME_ENTRY_STEP)
        p["Fg"] = max(p.get("Fg", 0), 2)
        # the Chapter 0 story battles (Ride 1-3) are the playable tutorial:
        # mark them cleared and still pay their first-clear rewards
        for sid in CHAPTER0_STORIES:
            if clear_story(save, sid):
                rewards.story_fight(save, sid, [], True, [])
        save["mp_skip_tutorial"] = True
        changed = True
    if not save.get("mp_all_fv_v1"):
        # every first vanguard (grade 0, not a trigger) the FV shop sells,
        # given once so every clan's deck can use any of its FVs
        owned = save.setdefault("inv", {}).setdefault("UserCardList", {})
        for u in quests.master("UnitRecord"):
            if u["Grade"] == 0 and u["TriggerId"] == 0 and u["SubType"] != 1 and str(u["Id"]) not in owned:
                quests.grant_item(save, 1100, u["Id"], 1)
        save["mp_all_fv_v1"] = True
        changed = True
    if not save.get("mp_all_cosmetics_v1"):
        # every cosmetic in the game, given once: titles, playmats, sleeves,
        # fight skins, home skins and backgrounds, My Room characters and
        # furniture (one of each), and emblems
        for table in COSMETIC_TABLES:
            for r in quests.master(table):
                kind = r.get("Type", r.get("ItemType"))
                if kind not in quests.INVENTORY_TYPES:
                    continue
                lst = quests.INVENTORY_TYPES[kind][0]
                if str(r["Id"]) not in save.setdefault("inv", {}).setdefault(lst, {}):
                    quests.grant_item(save, kind, r["Id"], 1)
        save["mp_all_cosmetics_v1"] = True
        changed = True
    if not save.get("mp_cloud_code"):
        import cloud
        save["mp_cloud_code"] = cloud.new_code()  # secret transfer code for cloud save
        changed = True
    if changed and os.path.exists(SAVE_PATH):
        write_save(save)


def _mp_reset_if_asked():
    """Testing aid: if a file named vgz_reset_save is put in the game's external
    folder, keep the current save as user.before_reset.json and start fresh."""
    ext = _external_dir()
    marker = os.path.join(ext, "vgz_reset_save") if ext else None
    if marker and os.path.exists(marker):
        os.remove(marker)
        if os.path.exists(SAVE_PATH):
            os.replace(SAVE_PATH, os.path.join(os.path.dirname(SAVE_PATH), "user.before_reset.json"))


def write_save(save):
    os.makedirs(os.path.dirname(SAVE_PATH), exist_ok=True)
    tmp = SAVE_PATH + ".tmp"
    json.dump(save, open(tmp, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    os.replace(tmp, SAVE_PATH)


class Context:
    def __init__(self, api, data, session, host):
        self.api, self.data, self.session, self.host = api, data, session, host
        self.result_code = 0
        self.save = load_save()

    @property
    def profile(self):
        return self.save["profile"]

    def commit(self):
        write_save(self.save)


SELF_KEYS = {"Stamina", "MaxStamina", "LastRecoveredTime", "TutorialStep", "Coin", "FreeGem", "PaidGem",
             "Vp", "GFg", "Fp", "Fg", "RecoverStaminaCount", "EventCoin", "FightersMedal", "BirthYYYYMM",
             "HomeSkinId"}


def fill_state(result, schema, save):
    fill_profile(result, schema, save["profile"])
    if "UserStoriesList" in schema and not result.get("UserStoriesList"):
        result["UserStoriesList"] = stories_list(save)
    if "UserQuestList" in schema and not result.get("UserQuestList"):
        result["UserQuestList"] = quests.user_quest_list(save)
    if "PresentCount" in schema:
        result["PresentCount"] = loginbonus.present_count(save)
    fq, other = quests.achieved_counts(save)
    if "AchievedCountFightersQuest" in schema:
        result["AchievedCountFightersQuest"] = fq
    if "AchievedCountOtherQuest" in schema:
        result["AchievedCountOtherQuest"] = other


QUEST_EVENT_APIS = {"DrawGacha": [46], "BuyMyRoomItem": [42, 12], "UpdateMyRoom": [44], "PostMyRoomGood": [55]}


def on_api(ctx):
    conds = QUEST_EVENT_APIS.get(ctx.api)
    if conds:
        amount = int(ctx.data.get("Count") or 1) if ctx.api == "BuyMyRoomItem" else 1
        for cond in conds:
            quests.record_event(ctx.save, cond, amount)
        ctx.commit()


FIGHT_TRAINING, FIGHT_CHALLENGE = 92, 93
FIGHT_RANK = 1


def extra_fight_records():
    return master("TrainingRecord") + master("ExtraFightRecord")


def h_get_extra_fight_list(ctx):
    cleared = ctx.save.get("extra_fights", {})
    return {"UserExtraFightList": [
        {"ExtraFightId": r["Id"], "ChallengeType": r["ChallengeType"],
         "IsClear": str(r["Id"]) in cleared, "IsNew": str(r["Id"]) not in cleared}
        for r in extra_fight_records()]}


def clear_extra_fight(save, fight_type, fight_id):
    ctype = 1 if fight_type == FIGHT_TRAINING else 2
    rec = next((r for r in extra_fight_records() if r["Id"] == fight_id and r["ChallengeType"] == ctype), None)
    cleared = save.setdefault("extra_fights", {})
    if not rec or str(fight_id) in cleared:
        return []
    cleared[str(fight_id)] = True
    trades = []
    if rec.get("ItemType"):
        quests.grant_item(save, rec["ItemType"], rec["ItemId"], rec["Count"], trades)
    return trades


def h_get_banner_list(ctx):
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
    from vgz_server import catalog_names
    names = catalog_names()
    now = clock.now().strftime("%Y/%m/%d %H:%M:%S")
    out = []
    for b in master("BannerRecord"):
        if not (b["StartDate"] <= now <= b["EndDate"]):
            continue
        bundle = b["BannerImageId"].split(",")[0]
        if bundle and bundle not in names:
            continue
        out.append({
            "BannerId": b["Id"], "Category": b["Category"], "ActiveFG": b["ActiveFG"], "Priority": b["Priority"],
            "BannerImageId": b["BannerImageId"], "EndDate": b["EndDate"].replace("/", "-"),
            "EventEndDate": b["EventEndDate"].replace("/", "-"), "IsTeam": False,
            "TextRouleId": b["TextRouleId"], "Text1Condition": b["Text1Condition"],
            "TextRouleId2": b["TextRouleId2"], "Text2Condition": b["Text2Condition"],
            "TransitionType": str(b["TransitionType"]), "TransitionScenes01": b["TransitionScenes01"],
            "TransitionScenes02": b["TransitionScenes02"], "Params01": b["Params01"], "Params02": b["Params02"],
        })
    return {"BannerList": out}


def _gf_response(ctx):
    gf = ctx.save.get("gf", {})
    return {"UserGFQuestList": quests.gf_quest_list(ctx.save),
            "LastSupplementCount": gf.get("supplements_today", 0),
            "GfFreeExchangeCount": max(0, quests.gf_define("QUEST_EXCHANGE_FREE_COUNT") - gf.get("exchanges_today", 0))}


def h_gf_quest_list(ctx):
    out = _gf_response(ctx)
    ctx.commit()
    return out


def h_gf_add_quest(ctx):
    if not quests.gf_add_quests(ctx.save):
        ctx.result_code = 43
    ctx.commit()
    return _gf_response(ctx)


def h_gf_exchange_quest(ctx):
    if not quests.gf_exchange_quest(ctx.save, ctx.data.get("GFQuestId")):
        ctx.result_code = 43
    ctx.commit()
    return _gf_response(ctx)


def h_gf_receive_quest(ctx):
    trades, graded = quests.gf_receive(ctx.save, ctx.data.get("GFQuestId"))
    ctx.commit()
    return {"ItemTradeList": trades, "IsGradeUp": graded, "UserData": dict(ctx.profile), **_gf_response(ctx)}


def h_get_quest_list(ctx):
    ql = quests.user_quest_list(ctx.save)
    ctx.commit()
    return {"UserQuestList": ql}


def h_receive_quest_reward(ctx):
    trades = quests.receive_rewards(ctx.save, ctx.data.get("QuestIds") or [])
    ctx.commit()
    return {"ItemTradeList": trades, "UserQuestList": quests.user_quest_list(ctx.save)}


def h_upgrade_fg(ctx):
    trades, g = quests.upgrade_fg(ctx.save)
    ctx.commit()
    return {"ItemTradeList": trades or [], "UserQuestList": quests.user_quest_list(ctx.save)}


def fill_profile(result, schema, profile):
    for key, typ in schema.items():
        if key == "UserData" and isinstance(result.get(key), dict):
            for k in result[key]:
                if k in profile:
                    result[key][k] = profile[k]
        elif key in SELF_KEYS and not isinstance(typ, dict):
            result[key] = profile[key]


def h_get_domain(ctx):
    # pin the domain, client remembers whatever we send
    return {"ServerDomain": os.environ.get("VGZ_SERVER_DOMAIN") or f"http://{ctx.host}", "IsExam": False}


def h_get_unique_id(ctx):
    if not ctx.save["uuid"]:
        ctx.save["uuid"] = str(uuid.uuid4())
        ctx.commit()
    return {"Uuid": ctx.save["uuid"]}


def h_launch(ctx):
    ctx.session = uuid.uuid4().hex
    return {
        "AssetVersionAtBoot": ASSET_VERSION,
        "NextAssetUpdateDateAtBoot": "2099-12-31T00:00:00",
        "UpdateTermsOfServiceDate": "2000-01-01T00:00:00",
        "FightSessionId": "",
        "SessionFightType": 0,
    }


def inventory_lists(save):
    out = {}
    for lst, id_field, counted in quests.INVENTORY_TYPES.values():
        if lst in out:
            continue
        rows = []
        for k, v in save.get("inv", {}).get(lst, {}).items():
            row = {id_field: int(k)}
            if counted:
                row["Count"] = v
                if lst in ("UserItemList", "UserStroyKeyList"):
                    row["TotalGetCount"] = v
            rows.append(row)
        out[lst] = rows
    return out


def h_login(ctx):
    quests.on_login(ctx.save)
    loginbonus.on_login(ctx.save)
    ctx.commit()
    s = ctx.save
    user_data = dict(s["profile"])
    return {
        "UserData": user_data,
        **inventory_lists(s),
        "UserDeckList": s["decks"],
        "UserClanInfoList": [dict(ClanId=int(k), **v) for k, v in s.get("clans", {}).items()],
        "UserStoriesList": stories_list(s),
        "UserLoginBonusList": loginbonus.login_list(s),
    }


def h_update_tutorial_step(ctx):
    step = ctx.data.get("TutorialStep")
    if step is not None:
        ctx.profile["TutorialStep"] = step
        ctx.commit()
    return {}


def h_change_string(ctx):
    kind, value = ctx.data.get("ConfigKind"), ctx.data.get("ConfigString", "")
    ctx.save["configs"][str(kind)] = value
    if kind == 3:
        ctx.profile["Name"] = value
    elif kind == 4:
        ctx.profile["Comment"] = value
        quests.record_event(ctx.save, 53)
    ctx.commit()
    return {"ConfigKind": kind, "ConfigString": value}


def h_change_birthday(ctx):
    ym = int(ctx.data.get("BirthYear", 2000)) * 100 + int(ctx.data.get("BirthMonth", 1))
    ctx.profile["BirthYYYYMM"] = ym
    ctx.commit()
    return {"BirthYYYYMM": ym}


def _deck_id(value):
    if isinstance(value, list):
        return value[0] if value else None
    return value


def h_update_deck(ctx):
    d = dict(ctx.data)
    d["DeckId"] = _deck_id(d.get("DeckId"))
    decks = ctx.save["decks"]
    if d.get("IsDelete"):
        raw = ctx.data.get("DeckId")
        ids = [int(i) for i in (raw if isinstance(raw, list) else [raw]) if i is not None]
        gone = [x for x in decks if x["DeckId"] in ids]
        ctx.save["decks"] = [x for x in decks if x["DeckId"] not in ids]
        ctx.commit()
        return {"IsDelete": True, "UserDeck": dict(gone[0] if gone else {}, DeckId=ids)}
    old = next((x for x in decks if x["DeckId"] == d.get("DeckId")), None)
    if old is None:
        quests.record_event(ctx.save, 6, clan=d.get("ClanId"))
    else:
        if d.get("SleeveId") and d.get("SleeveId") != old.get("SleeveId"):
            quests.record_event(ctx.save, 50)
        if d.get("FightBGId") and d.get("FightBGId") != old.get("FightBGId"):
            quests.record_event(ctx.save, 51)
    deck_id = d.get("DeckId") or (max([x["DeckId"] for x in decks], default=0) + 1)
    deck = {k: d.get(k, v) for k, v in {
        "DeckId": deck_id, "DeckName": "", "FightBGId": 0, "SleeveId": 0, "ClanId": 0, "FvCardId": 0,
        "CardId": [], "Trigger": [], "FightSkinId": 0, "IsLeaderDeck": False, "GSleeveId": 0}.items()}
    deck["DeckId"] = deck_id
    ctx.save["decks"] = [x for x in decks if x["DeckId"] != deck_id] + [deck]
    ctx.commit()
    return {"UserDeck": deck, **deck}


FIGHT_STORY, FIGHT_TUTORIAL = 21, 91


def h_start_fight(ctx):
    session = uuid.uuid4().hex
    ctx.save["last_fight"] = dict(ctx.data, FightSessionId=session)
    if ctx.data.get("FightType") == characters.FIGHT_CHARACTER:
        characters.on_start(ctx.save, ctx.data.get("Id"))
    ctx.commit()
    return {"FightSessionId": session, "SessionFightType": ctx.data.get("FightType", 0), "SeasonId": rewards.SEASON_ID}


def h_result_fight(ctx):
    d = ctx.data
    fight = ctx.save.get("last_fight") or {}
    won = not d.get("IsRetire") and int(d.get("Damage") or 0) < 6
    ftype = fight.get("FightType")
    out_char = {}
    trades = []
    vp, vp_capped = rewards.award_vp(ctx.save, d.get("GetVpIds"), trades) if not d.get("IsRetire") else (0, False)
    deck = next((x for x in ctx.save.get("decks", []) if x["DeckId"] == fight.get("DeckId")), None)
    deck_clan = deck["ClanId"] if deck else None
    if not d.get("IsRetire"):
        quests.record_event(ctx.save, 56, fight_type=ftype)
        quests.record_event(ctx.save, 15, fight_type=ftype)
        quests.record_event(ctx.save, 138, fight_type=ftype)
        if ftype in (FIGHT_TRAINING, FIGHT_CHALLENGE):
            quests.record_event(ctx.save, 60)
    if won:
        if ftype == quests.GF_FIGHT_TYPE:
            quests.gf_record_event(ctx.save, "gf_fight", mst_id=fight.get("Id"))
        quests.record_event(ctx.save, 57, fight_type=ftype)
        quests.record_event(ctx.save, 16, fight_type=ftype, clan=deck_clan)
        quests.record_event(ctx.save, 62, damage=int(d.get("Damage") or 0))
        if ftype == characters.FIGHT_CHARACTER:
            res = characters.on_win(ctx.save, fight.get("Id"), d.get("ClearMissionIds") or [])
            if res:
                cf = characters.fights()[fight.get("Id")]
                out_char = {"CharacterList": [{"CharacterId": res["CharacterId"], "BondsLevel": res["BondsLevel"],
                                               "BondsPoint": res["BondsPoint"]}],
                            "IsMissionCleared": rewards.missions(ctx.save, cf["Id"], cf["MissionId"],
                                                                 d.get("ClearMissionIds"), trades),
                            "DropItemList": rewards.drops(ctx.save, cf["DropItemId"], trades),
                            "UserCharacterFightList": characters.fight_list(ctx.save)}
    out = {"IsRetry": False, "SeasonId": rewards.SEASON_ID, "FightVP": vp,
           "VpAcquisitionStatus": {"NowVpCount": rewards.season(ctx.save)["vp_today"], "IsUpperLimitVp": vp_capped}}
    out.update(out_char)
    if ftype in (shoptournament.FIGHT_SHOP, shoptournament.FIGHT_SHOP_SENIOR):
        shoptournament.on_fight(ctx.save, ctx.profile.get("ShopTournamentId") or fight.get("Id"), won)
    if ftype == FIGHT_RANK:
        out.update(ranking.on_result(ctx.save, won, trades))
    if ftype not in (FIGHT_TUTORIAL,) and not d.get("IsRetire"):
        out.update(clanlevel.on_fight(ctx.save, deck_clan, won, ftype == FIGHT_RANK, trades))
    if ftype in (FIGHT_TRAINING, FIGHT_CHALLENGE) and won and fight.get("Id"):
        out["ItemTradeList"] = clear_extra_fight(ctx.save, ftype, fight["Id"])
    if fight.get("FightType") in (FIGHT_STORY, FIGHT_TUTORIAL) and fight.get("Id") and won:
        missions = d.get("ClearMissionIds") or []
        out["IsFirstClear"] = clear_story(ctx.save, fight["Id"])
        if fight.get("FightType") == FIGHT_STORY:
            out["IsMissionCleared"] = rewards.story_fight(ctx.save, fight["Id"], missions, out["IsFirstClear"], trades)
            out["UserStoriesList"] = stories_list(ctx.save)
    out["ItemTradeList"] = trades + out.get("ItemTradeList", [])
    ctx.save["last_fight"] = None
    ctx.commit()
    return out


def h_start_story(ctx):
    # actually sent when a story ends
    sid = ctx.data.get("StoryId")
    first = clear_story(ctx.save, sid) if sid else False
    trades = []
    if first:
        rewards.story_fight(ctx.save, sid, [], True, trades)
    ctx.commit()
    return {"IsFirstClear": first, "UserStoriesList": stories_list(ctx.save), "ItemTradeList": trades}


def h_get_character_fight_list(ctx):
    out = {"UserCharacterFightList": characters.fight_list(ctx.save)}
    ctx.commit()
    return out


def h_sync_home(ctx):
    out = {"CharacterList": characters.character_list(ctx.save),
           "CharacterLotteryList": characters.lottery_list(ctx.save), **rewards.season_home_fields(ctx.save),
           "UserLoginBonusList": loginbonus.synchome_list(ctx.save)}
    ctx.commit()
    return out


def h_get_gacha_list(ctx):
    out = gacha.gacha_list(ctx.save)
    ctx.commit()
    return out


def h_draw_gacha(ctx):
    d = ctx.data
    out, err = gacha.draw(ctx.save, d.get("GachaId"), d.get("GachaCostId"), d.get("Count") or 1)
    ctx.result_code = err
    ctx.commit()
    return out


def _box_call(fn, ctx, *args):
    out, err = fn(ctx.save, *args)
    ctx.result_code = err
    ctx.commit()
    return out


def h_check_clan_release(ctx):
    new, fvs, trades = characters.check_clan_release(ctx.save)
    ctx.commit()
    return {"ReleaseClanId": new, "ReleaseFvId": fvs, "ItemTradeList": trades}


HOME_SKIN_PRICE = 1


def h_change_home_skin(ctx):
    skin = ctx.data.get("HomeSkinId")
    owned = ctx.save.setdefault("inv", {}).setdefault("UserHomeSkinList", {})
    trades = []
    if str(skin) not in owned:
        if not any(r["Id"] == skin for r in master("HomeSkinRecord")):
            return {"HomeSkinId": ctx.profile["HomeSkinId"], "ItemTradeList": []}
        p = ctx.profile
        if p.get("FreeGem", 0) + p.get("PaidGem", 0) < HOME_SKIN_PRICE:
            ctx.result_code = 42
            return {"HomeSkinId": p["HomeSkinId"], "ItemTradeList": []}
        free = min(p.get("FreeGem", 0), HOME_SKIN_PRICE)
        p["FreeGem"] -= free
        p["PaidGem"] = p.get("PaidGem", 0) - (HOME_SKIN_PRICE - free)
        trades.append({"TradeType": 2, "Type": quests.GEM_FREE, "ObjectId": 101000000, "Count": -free})
        if HOME_SKIN_PRICE - free:
            trades.append({"TradeType": 2, "Type": quests.GEM_PAID, "ObjectId": 100000000, "Count": -(HOME_SKIN_PRICE - free)})
        quests.grant_item(ctx.save, 630, skin, 1, trades)
    ctx.profile["HomeSkinId"] = skin
    ctx.commit()
    return {"HomeSkinId": skin, "ItemTradeList": trades}


def h_change_config(ctx):
    kind, value = ctx.data.get("ConfigKind"), ctx.data.get("ConfigValue")
    if kind == 1:
        ctx.profile["Title"] = value
        quests.record_event(ctx.save, 52)
    elif kind == 2:
        ctx.profile["Emblem"] = value
    ctx.save.setdefault("configs", {})[f"n{kind}"] = value
    ctx.commit()
    return {"ConfigKind": kind, "ConfigValue": value}


def _craft_call(fn, ctx, *args):
    out, err = fn(ctx.save, *args)
    ctx.result_code = err
    if not err:
        ctx.commit()
    return out


def h_call_auto_exchange(ctx):
    out = gacha.auto_exchange(ctx.save)
    ctx.commit()
    return out


def h_exchange_pack_ticket(ctx):
    out, err = gacha.exchange_pack_ticket(ctx.save, ctx.data.get("PackTicketExchangeId"), ctx.data.get("Count"))
    ctx.result_code = err
    ctx.commit()
    return out


def h_receive_present(ctx):
    out = loginbonus.receive(ctx.save, ctx.data.get("PresentIds"))
    ctx.commit()
    return out


def h_exchange_item(ctx):
    out, err = exchange.exchange(ctx.save, ctx.data.get("PrizeExchangeId") or ctx.data.get("ChargePointExchangeId"),
                                 ctx.data.get("Count"))
    ctx.result_code = err
    if not err:
        ctx.commit()
    return out


def _gem_call(fn, ctx, *args):
    out = fn(ctx.save, *args)
    ctx.commit()
    return out


def _room_call(fn, ctx, *args):
    out = fn(ctx.save, *args)
    if isinstance(out, tuple):
        out, ctx.result_code = out
    if not ctx.result_code:
        ctx.commit()
    return out


HANDLERS = {
    "GetShopTournamentList": lambda ctx: _room_call(shoptournament.tournament_list, ctx),
    "JoinShopTournament": lambda ctx: _room_call(shoptournament.join, ctx, ctx.data.get("ShopTournamentId"),
                                                 ctx.data.get("ShopTournamentJoinType")),
    "RetireShopTournament": lambda ctx: _room_call(shoptournament.retire, ctx, ctx.data.get("ShopTournamentId")),
    "GetMyRoom": lambda ctx: myroom.get_room(ctx.save),
    "UpdateMyRoom": lambda ctx: _room_call(myroom.update_room, ctx, ctx.data),
    "SyncMyRoom": lambda ctx: myroom.sync(ctx.save),
    "ReceiveMyRoomPresent": lambda ctx: myroom.receive_present(ctx.save),
    "GetMyRoomShopList": lambda ctx: myroom.shop_list(ctx.save),
    "BuyMyRoomItem": lambda ctx: _room_call(myroom.buy, ctx, ctx.data.get("MyRoomShopId"), ctx.data.get("Count"),
                                            ctx.data.get("IsDiscount")),
    "ExchangeMyRoomCoin": lambda ctx: _room_call(myroom.exchange_coin, ctx, ctx.data.get("Type"),
                                                 ctx.data.get("ItemId"), ctx.data.get("Count")),
    "VisitMyRoom": lambda ctx: _room_call(myroom.visit, ctx, ctx.data.get("FriendId")),
    "VisitMyRoomRandom": lambda ctx: _room_call(myroom.visit, ctx),
    "PostMyRoomGood": lambda ctx: _room_call(myroom.like, ctx, ctx.data.get("FriendId")),
    "GetInformationList": lambda ctx: __import__("cloud").add_info(events.info_list(ctx.host), ctx.host),
    "GetBuyGemList": lambda ctx: gemshop.gem_list(ctx.save),
    "GetOrderId": lambda ctx: _gem_call(gemshop.order_id, ctx, ctx.data.get("ProductId")),
    "CheckPurchase": lambda ctx: _gem_call(gemshop.check_purchase, ctx, ctx.data.get("GemShopId")),
    "BuyGemComplete": lambda ctx: _gem_call(gemshop.complete, ctx),
    "GetExchangeList": lambda ctx: exchange.exchange_list(ctx.save),
    "ExchangeItem": h_exchange_item,
    "ExchangeChargePointItem": h_exchange_item,
    "GetPresentList": lambda ctx: loginbonus.present_list(ctx.save),
    "GetReceivedPresentList": lambda ctx: loginbonus.received_list(ctx.save),
    "ReceivePresent": h_receive_present,
    "CallAutoExchange": h_call_auto_exchange,
    "ExchangePackTicket": h_exchange_pack_ticket,
    "CraftCard": lambda ctx: _craft_call(crafting.craft, ctx, ctx.data.get("CardId"), ctx.data.get("CraftId")),
    "MaterializeCard": lambda ctx: _craft_call(crafting.materialize, ctx, ctx.data.get("CardId")),
    "ChangeConfig": h_change_config,
    "ChangeHomeSkin": h_change_home_skin,
    "CheckClanRelease": h_check_clan_release,
    "BoxGachaList": lambda ctx: _box_call(lambda s: (boxgacha.box_list(s), 0), ctx),
    "BoxGacha": lambda ctx: _box_call(boxgacha.box_detail, ctx, ctx.data.get("BoxGachaId")),
    "ResetBoxGacha": lambda ctx: _box_call(boxgacha.reset, ctx, ctx.data.get("BoxGachaId")),
    "DrawBoxGacha": lambda ctx: _box_call(boxgacha.draw, ctx, ctx.data.get("BoxGachaId"),
                                          ctx.data.get("BoxGachaCostId"), ctx.data.get("Count")),
    "GetGachaList": h_get_gacha_list,
    "DrawGacha": h_draw_gacha,
    "GetCharacterFightList": h_get_character_fight_list,
    "SyncHome": h_sync_home,
    "GetDomain": h_get_domain,
    "GetUniqueId": h_get_unique_id,
    "Launch": h_launch,
    "Login": h_login,
    "UpdateTutorialStep": h_update_tutorial_step,
    "ChangeString": h_change_string,
    "ChangeBirthday": h_change_birthday,
    "UpdateDeck": h_update_deck,
    "StartFight": h_start_fight,
    "ResultFight": h_result_fight,
    "StartStory": h_start_story,
    "GetExtraFightList": h_get_extra_fight_list,
    "GetBannerList": h_get_banner_list,
    "GFQuestList": h_gf_quest_list,
    "GFAddQuest": h_gf_add_quest,
    "GFExchangeQuest": h_gf_exchange_quest,
    "GFReceiveQuest": h_gf_receive_quest,
    "GetQuestList": h_get_quest_list,
    "ReceiveQuestReward": h_receive_quest_reward,
    "UpgradeFG": h_upgrade_fg,
}
