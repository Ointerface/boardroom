"""Public trial budget tests: no provider calls or email needed."""
from concurrent.futures import ThreadPoolExecutor

from web import public_trial


def test_guest_and_ip_are_both_limited(tmp_path):
    assert public_trial.reserve(tmp_path, "a", "ip1", b"k", now=120000)
    assert not public_trial.reserve(tmp_path, "a", "ip2", b"k", now=120001)
    for n in range(1,5):
        assert public_trial.reserve(tmp_path, f"guest{n}", "ip1", b"k", now=120000+n)
    denied=public_trial.reserve_with_reason(tmp_path, "sixth", "ip1", b"k", now=120005)
    assert denied.reason=="network" and denied.retry_at==120000+public_trial.IP_WINDOW+1
    assert public_trial.reserve(tmp_path, "sixth", "ip1", b"k", now=denied.retry_at)
    assert public_trial.reserve(tmp_path, "b", "ip2", b"k", now=denied.retry_at+1)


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


def test_concurrent_different_guests_have_exactly_five_network_slots(tmp_path):
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda n: public_trial.reserve(tmp_path, f"guest-{n}", "same-ip", b"k", now=120000), range(10)))
    assert sum(results) == 5


def test_real_global_cap_is_five_across_distinct_networks(tmp_path):
    assert public_trial.DAILY_CAP==5 and public_trial.IP_CAP==5
    for n in range(5):
        assert public_trial.reserve(tmp_path, f"guest-{n}", f"network-{n}", b"k", now=120000)
    denied=public_trial.reserve_with_reason(tmp_path,"guest-6","new-network",b"k",now=120001)
    assert denied.reason=="daily" and denied.retry_at==172800
    assert public_trial.reserve(tmp_path,"guest-tomorrow","new-network",b"k",now=172800)
