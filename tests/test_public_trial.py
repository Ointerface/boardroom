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


def test_precise_denials_and_receipt_refund(tmp_path,monkeypatch):
    monkeypatch.setattr(public_trial,"DAILY_CAP",2)
    first=public_trial.reserve_with_reason(tmp_path,"a","shared-network",b"k",now=120000)
    assert first.allowed and first.receipt
    denied=public_trial.reserve_with_reason(tmp_path,"a","new-network",b"k",now=120001)
    assert denied.reason=="guest" and denied.retry_at==120000+public_trial.GUEST_WINDOW+1
    denied=public_trial.reserve_with_reason(tmp_path,"b","shared-network",b"k",now=120001)
    assert denied.reason=="network" and denied.retry_at==120000+public_trial.IP_WINDOW+1
    second=public_trial.reserve_with_reason(tmp_path,"b","other-network",b"k",now=120001)
    assert second.allowed
    denied=public_trial.reserve_with_reason(tmp_path,"c","third-network",b"k",now=120002)
    assert denied.reason=="daily" and denied.retry_at==172800
    public_trial.release_before_attempt(tmp_path,first.receipt)
    retry=public_trial.reserve_with_reason(tmp_path,"a","shared-network",b"k",now=120003)
    assert retry.allowed
    # A stale receipt cannot refund a new reservation.
    public_trial.release_before_attempt(tmp_path,first.receipt)
    assert not public_trial.reserve(tmp_path,"a","new-network",b"k",now=120004)
