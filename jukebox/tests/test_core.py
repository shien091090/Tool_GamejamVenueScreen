from core import Song, SongQueue, parse_command, pick_best, relevance


def song(title, artist="A", vid="x"):
    return {"title": title, "artists": [{"name": artist}], "videoId": vid, "duration": "3:00"}


# ---------- 指令解析 ----------
def test_parse_request_variants():
    assert parse_command("點播 告白氣球") == ("request", "告白氣球")
    assert parse_command("點播告白氣球") == ("request", "告白氣球")
    assert parse_command("點播：yellow coldplay") == ("request", "yellow coldplay")
    assert parse_command("  點播   周杰倫 晴天  ") == ("request", "周杰倫 晴天")


def test_parse_request_with_dian_ge():
    assert parse_command("點歌 告白氣球") == ("request", "告白氣球")
    assert parse_command("點歌：晴天") == ("request", "晴天")
    assert parse_command("點歌") is None


def test_parse_strips_edited_marker():
    assert parse_command("點播 晴天 (已編輯)") == ("request", "晴天")
    assert parse_command("點播 晴天 (edited)") == ("request", "晴天")


def test_parse_other_commands():
    assert parse_command("切歌") == ("skip", None)
    assert parse_command("目前清單") == ("list", None)
    assert parse_command("清單") == ("list", None)


def test_parse_ignores_unrelated_and_own_replies():
    assert parse_command("今天中午吃什麼") is None
    assert parse_command("點播") is None                     # 沒給歌名
    assert parse_command("🎵 已加入第 2 首：晴天") is None    # 自己的回覆
    assert parse_command("我想點播晴天") is None              # 不在開頭不算
    assert parse_command("切歌啦") is None
    # 草稿同步造成回覆前面黏了「點播」: 還是要認得是自己的回覆
    assert parse_command("點播 🎵 已加入第 2 首：魔神 - 美秀集團（3:39）") is None
    assert parse_command("點播 :musical_note: 已加入第 2 首：魔神 - 美秀集團（3:39）") is None
    # 網頁上 emoji 圖片沒讀到時的實際樣子
    assert parse_command("點播 \n 已加入第 2 首：魔神 - 美秀集團（3:39）") is None
    assert parse_command("點歌 現在播放：晴天 - 周杰倫") is None
    # 正常點歌不受影響
    assert parse_command("點播 找不到的歌") == ("request", "找不到的歌")


# ---------- 相關度 ----------
def test_relevance_exact_and_reordered():
    assert relevance("告白氣球", "告白氣球", "周杰倫") == 1
    assert relevance("yellow coldplay", "Yellow", "Coldplay") == 1
    assert relevance("周杰倫 晴天", "晴天", "周杰倫") == 1


def test_relevance_gibberish_is_low():
    assert relevance("asdkjqwhezxcqwe", "LALUNA MUSIC - AKU TAK BUTUH CINTA X MALAM TERAKHIR", "PICXEL PRODUCTION") < 0.5


def test_pick_best_prefers_relevant_over_first():
    results = [song("聽媽媽的話", "周杰倫", "a"), song("晴天", "周杰倫", "b")]
    assert pick_best("晴天", results)["videoId"] == "b"


def test_pick_best_none_when_irrelevant():
    assert pick_best("asdkjqwhezxcqwe", [song("LALUNA MUSIC WEDDING PARTY", "PICXEL")]) is None
    assert pick_best("晴天", []) is None


# ---------- 佇列 ----------
def test_queue_positions_and_order():
    q = SongQueue()
    assert q.add(Song("a", "A", "", "1", "u1")) == 1
    assert q.add(Song("b", "B", "", "2", "u2")) == 2
    assert [s.title for s in q.items] == ["a", "b"]
    assert q.pop().title == "a"
    assert q.pop().title == "b"
    assert q.pop() is None


# ---------- 對話串連結 ----------
def test_parse_thread_link():
    from slack_web import parse_thread_link
    assert parse_thread_link("https://yile.slack.com/archives/C0CPQ7JK18E/p1764918780123456") == ("C0CPQ7JK18E", "1764918780.123456")
    assert parse_thread_link("https://yile.slack.com/archives/C0CPQ7JK18E/p1764918780123456?thread_ts=1.2&cid=C0") == ("C0CPQ7JK18E", "1764918780.123456")
    assert parse_thread_link("") == (None, None)


# ---------- 歌曲長度 ----------
def test_duration_seconds():
    from player import duration_seconds
    assert duration_seconds("4:13") == 253
    assert duration_seconds("1:02:03") == 3723
    assert duration_seconds("") is None
    assert duration_seconds("abc") is None
