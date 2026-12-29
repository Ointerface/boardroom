"""Public trial budget tests: no provider calls or email needed."""
from concurrent.futures import ThreadPoolExecutor

from web import public_trial


def test_guest_and_ip_are_both_limited(tmp_path):
    assert public_trial.reserve(tmp_path, "a", "ip1", b"k", now=120000)
    assert not public_trial.reserve(tmp_path, "a", "ip2", b"k", now=120001)
    assert not public_trial.reserve(tmp_path, "b", "ip1", b"k", now=120001)
    assert public_trial.reserve(tmp_path, "b", "ip2", b"k", now=120001)


def test_concurrent_requests_do_not_double_spend(tmp_path):
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: public_trial.reserve(tmp_path, "a", "ip", b"k", now=120000), range(8)))
    assert sum(results) == 1


def test_daily_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(public_trial, "DAILY_CAP", 2)
    assert public_trial.reserve(tmp_path, "a", "ip1", b"k", now=120000)
    assert public_trial.reserve(tmp_path, "b", "ip2", b"k", now=120001)
    assert not public_trial.reserve(tmp_path, "c", "ip3", b"k", now=120002)
