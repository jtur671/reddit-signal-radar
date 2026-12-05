from radar.run import _history_series, _detail_blob, _reddit_search_url, _build_context
from radar.render import render_html
from radar.history import History
from radar.models import Signal


def _board_sig(ticker, **k):
    s = Signal(ticker=ticker, mentions=k.get("mentions", 100))
    s.themes = k.get("themes", ["AI Compute"])
    s.summary = k.get("summary", "why it's trending")
    s.subreddits = ["all-stocks"]
    s.vel_24h = 2.0
    return s


def _hist(days):
    h = History("x", {})
    for d, m in days:
        h.record(d, "AAA", weighted=m, raw=m, authors=0, pct_bull=0, score=1, state="new")
    return h


def test_history_series_window_and_order():
    h = _hist([("2025-01-01", 999), ("2026-05-31", 10), ("2026-06-01", 14)])  # ancient one excluded
    series = _history_series(h, "AAA", "2026-06-01", days=90)
    assert [p["d"] for p in series] == ["2026-05-31", "2026-06-01"]   # trimmed + chronological
    assert [p["m"] for p in series] == [10, 14]


def test_history_series_short():
    series = _history_series(_hist([("2026-06-01", 5)]), "AAA", "2026-06-01")
    assert len(series) < 3                                            # JS shows "building history"


def test_detail_blob_shape():
    board = [_board_sig("AAA")]
    blob = _detail_blob(board, _hist([("2026-06-01", 100)]), "2026-06-01")
    d = blob["AAA"]
    assert d["ticker"] == "AAA" and d["vel24"] == "2.0×"
    assert d["summary"] == "why it's trending" and d["subreddits"] == ["all-stocks"]
    assert isinstance(d["series"], list)


def test_detail_blob_has_why():
    s = _board_sig("AAA", mentions=300)
    s.vel_24h = 2.4; s.state = "hot"; s.surprise = 4.7; s.upvotes = 34720
    blob = _detail_blob([s], _hist([("2026-06-01", 300)]), "2026-06-01")
    why = blob["AAA"]["why"]
    assert "2.4×" in why and "300" in why and "AI Compute" in why and "34.7k upvotes" in why


def test_reddit_search_url_sitewide_when_no_subs():
    assert _reddit_search_url("TSLA") == "https://www.reddit.com/search/?q=%24TSLA&sort=top&t=week"


def test_reddit_search_url_scoped_to_subs():
    url = _reddit_search_url("TSLA", ["wallstreetbets", "stocks"])
    assert url == "https://www.reddit.com/r/wallstreetbets+stocks/search/?q=%24TSLA&restrict_sr=1&sort=top&t=week"


def test_detail_blob_reddit_link_uses_configured_subs():
    blob = _detail_blob([_board_sig("AAA")], _hist([("2026-06-01", 100)]), "2026-06-01",
                        reddit_subs=["wallstreetbets", "stocks"])
    assert "/r/wallstreetbets+stocks/search/" in blob["AAA"]["reddit"]
    assert blob["AAA"]["reddit"].endswith("q=%24AAA&restrict_sr=1&sort=top&t=week")


def test_modal_renders_reddit_link_element():
    html = render_html(**_build_context([_board_sig("AAA")], [_board_sig("AAA")], "2026-06-02", 100))
    assert 'id="m-reddit"' in html and "see the Reddit discussion" in html


def test_detail_blob_has_name_and_about():
    s = _board_sig("HPE")
    s.name = "Hewlett Packard Enterprise"
    s.about_desc = "American IT company"
    s.about_extract = "Hewlett Packard Enterprise is an American multinational IT company."
    blob = _detail_blob([s], _hist([("2026-06-01", 100)]), "2026-06-01")
    d = blob["HPE"]
    assert d["name"] == "Hewlett Packard Enterprise"
    assert d["about"].startswith("Hewlett Packard Enterprise")   # prefers extract


def test_local_description_reaches_board_and_email_without_claiming_a_catalyst():
    from radar.run import _build_context, _email_row
    from radar.health import assess

    sig = _board_sig('AAA', mentions=300, summary='')
    sig.vel_24h = 2.4
    sig.price = 10.0
    ctx = _build_context([sig], [sig], '2026-12-04', 300)
    summary = ctx['movers'][0]['summary']
    assert '300 mentions' in summary and '2.4×' in summary
    assert _email_row(sig)['summary'] == summary
    assert sig.summary == ''
    assert assess([sig], [], deepseek_key_present=True)['status'] == 'severe'


def test_unfunded_model_uses_published_news_and_keeps_picks_independent(monkeypatch):
    from radar import run
    from radar.health import assess

    sig = _board_sig("AAA", summary="")
    sig.price = 10.0
    sig.headlines = ["AAA reports quarterly results — Example News"]
    text = "Related news headline — AAA reports quarterly results — Example News"
    assert _build_context([sig], [sig], "2026-12-04", 100)["movers"][0]["summary"] == text
    assert run._email_row(sig)["summary"] == text

    received = []
    monkeypatch.setattr(run, "recommend_buys", lambda candidates: received.extend(candidates) or [])
    assert run._early_plays([sig]) == []
    assert received[0]["summary"] == ""

    event = {"what": "deepseek billing", "reason": "HTTP 402"}
    health = assess([sig], [event], deepseek_key_present=True)
    assert health["sources"]["deepseek"] == "down"
    assert health["status"] == "degraded"
    assert health["summary_coverage"] == {"deepseek": 0, "headline": 1, "activity": 0}
    assert any("HTTP 402" in p for p in health["problems"])


def test_kimi_summary_attribution_reaches_board_and_health(monkeypatch):
    from radar.models import summary_source
    from radar.health import assess

    monkeypatch.setenv("KIMI_API_KEY", "test")
    sig = _board_sig("AAA", summary="Earnings increased.")
    sig.summary_provider = "kimi"
    sig.price = 10
    health = assess([sig], [], provider="kimi")
    assert summary_source(sig) == "kimi"
    assert health["summary_coverage"]["kimi"] == 1
    assert health["sources"] == {"kimi": "ok"}
    context = _build_context([sig], [sig], "2026-12-04", 100, early_plays=[{"ticker":"AAA"}])
    assert "Kimi Early Plays" in render_html(**context)
