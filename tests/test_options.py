import json, pathlib
from radar.options import parse_chain, is_put, option_stats

def test_is_put_classifier():
    assert is_put("AAPL260807C00110000") is False
    assert is_put("AAPL260807P00110000") is True
    assert is_put("GARBAGE") is None
    assert is_put("") is None

def test_parse_chain_from_fixture():
    raw = json.loads(pathlib.Path("tests/fixtures/cboe_options.json").read_text())
    stats = parse_chain(raw)
    assert stats["total_vol"] >= 0 and stats["total_oi"] >= 0
    assert stats["pc_ratio"] is None or stats["pc_ratio"] >= 0

def test_parse_chain_math():
    raw = {"data": {"options": [
        {"option": "X260101C00010000", "volume": 30, "open_interest": 100},
        {"option": "X260101P00010000", "volume": 60, "open_interest": 100},
        {"option": "BAD", "volume": 5, "open_interest": 5},          # unclassifiable -> vol counted, not in P/C
    ]}}
    s = parse_chain(raw)
    assert s["call_vol"] == 30 and s["put_vol"] == 60
    assert abs(s["pc_ratio"] - 2.0) < 1e-9
    assert s["total_vol"] == 95 and s["total_oi"] == 205

def test_parse_chain_never_raises():
    for raw in (None, {}, {"data": {}}, {"data": {"options": ["x", {"volume": "?"}]}}):
        assert isinstance(parse_chain(raw), dict)

def test_option_stats_fail_soft(monkeypatch):
    import radar.options as op
    monkeypatch.setattr(op, "_get_json", lambda *a, **k: None)
    from types import SimpleNamespace
    assert option_stats("AAPL", SimpleNamespace(cboe=SimpleNamespace())) is None

def test_get_json_404_returns_missing_sentinel(monkeypatch):
    import radar.options as op
    class Resp:
        status_code = 404
    monkeypatch.setattr(op.requests, "get", lambda *a, **k: Resp())
    assert op._get_json("http://x", "ua", retries=1, sleep_s=0, timeout=5) == "missing"

def test_get_json_other_non_retryable_status_returns_none(monkeypatch):
    import radar.options as op
    class Resp:
        status_code = 400
    monkeypatch.setattr(op.requests, "get", lambda *a, **k: Resp())
    assert op._get_json("http://x", "ua", retries=1, sleep_s=0, timeout=5) is None

def test_get_json_retries_retryable_statuses_then_gives_up(monkeypatch):
    import radar.options as op
    calls = []
    class Resp:
        status_code = 503
    def fake_get(*a, **k):
        calls.append(1)
        return Resp()
    monkeypatch.setattr(op.requests, "get", fake_get)
    monkeypatch.setattr(op.time, "sleep", lambda s: None)
    assert op._get_json("http://x", "ua", retries=3, sleep_s=0, timeout=5) is None
    assert len(calls) == 3

def test_get_json_passes_timeout_through_to_requests(monkeypatch):
    import radar.options as op
    captured = {}
    class Resp:
        status_code = 200
        def json(self):
            return {"ok": True}
    def fake_get(url, headers=None, timeout=None):
        captured["timeout"] = timeout
        return Resp()
    monkeypatch.setattr(op.requests, "get", fake_get)
    assert op._get_json("http://x", "ua", retries=1, sleep_s=0, timeout=7) == {"ok": True}
    assert captured["timeout"] == 7

def test_option_stats_returns_missing_on_404_and_annotates_nothing(monkeypatch):
    import radar.options as op
    monkeypatch.setattr(op, "_get_json", lambda *a, **k: "missing")
    from types import SimpleNamespace
    assert option_stats("NOSUCH", SimpleNamespace(cboe=SimpleNamespace())) == "missing"

def test_option_stats_reads_cboe_config_and_passes_through(monkeypatch):
    import radar.options as op
    captured = {}
    def fake_get_json(url, ua, **k):
        captured.update(k)
        return None
    monkeypatch.setattr(op, "_get_json", fake_get_json)
    from types import SimpleNamespace
    cfg = SimpleNamespace(cboe=SimpleNamespace(timeout=3, max_retries=5, sleep_seconds=0.25))
    option_stats("AAPL", cfg)
    assert captured == {"retries": 5, "sleep_s": 0.25, "timeout": 3}

def test_option_stats_defaults_when_cboe_fields_absent(monkeypatch):
    import radar.options as op
    captured = {}
    def fake_get_json(url, ua, **k):
        captured.update(k)
        return None
    monkeypatch.setattr(op, "_get_json", fake_get_json)
    from types import SimpleNamespace
    option_stats("AAPL", SimpleNamespace(cboe=SimpleNamespace()))
    assert captured == {"retries": 1, "sleep_s": 1.0, "timeout": 10}


def test_denied_cboe_chain_routes_to_alternative(monkeypatch):
    import radar.options as op
    from types import SimpleNamespace
    monkeypatch.setattr(op.requests, "get", lambda *a, **k: SimpleNamespace(status_code=403))
    assert op.option_stats("MSTR", SimpleNamespace()) == "denied"


def test_occ_daily_volume_and_series(monkeypatch):
    from radar.occ import DailyOptions
    report = DailyOptions("2026-12-04", 10)
    requested = []
    def fetch(path, params):
        if path == "series-search":
            return ("Series Search Results for MSTR\nProductSymbol\tyear\tMonth\tDay\tInteger\tDec\tC/P\tCall\tPut\tPosition Limit\n"
                    "MSTR  \t\t2026\t12\t04\t10\t000\tC P \t16\t4\t25000000")
        requested.append(params["reportDate"])
        if params["reportDate"] == "20261204":
            return "Report date cannot be greater than 12/03/2026"
        return ("quantity,underlying,symbol,actype,porc,exchange,actdate\n"
                "60,MSTR,MSTR,C,C,CBOE,12/03/2026,\n"
                "30,MSTR,MSTR,M,P,CBOE,12/03/2026,")
    monkeypatch.setattr(report, "_report", fetch)
    assert report.stats("MSTR") == dict(pc_ratio=0.5, call_vol=30, put_vol=15, total_vol=45,
                                        total_oi=20, source="occ", volume_date="2026-12-03")
    assert requested == ["20261204", "20261203"]
    report.stats("MSTR")
    assert requested[-1] == "20261203"


def test_occ_refuses_stale_and_invalid_reports(monkeypatch):
    from radar.occ import DailyOptions
    report = DailyOptions("2026-12-04", 10)
    for body in ("Report date cannot be greater than 11/23/2026", "<html>maintenance</html>",
                 "quantity,underlying,symbol,actype,porc,exchange,actdate\n10,CC,CC,M,C,CBOE,12/04/2026,"):
        monkeypatch.setattr(report, "_report", lambda *a: body)
        assert report.stats("MSTR") is None
    monkeypatch.setattr(report, "_report", lambda *a: "No record(s) found")
    assert report.stats("MSTR") == "missing"
