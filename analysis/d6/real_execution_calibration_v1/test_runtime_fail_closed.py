import asyncio
import types
import pytest
from .test_runtime_qualification import fixture


def test_tick_processing_exception_is_not_silently_discarded(tmp_path):
    c, ledger, now, log, calls = fixture(tmp_path)
    async def broken(tick):
        raise RuntimeError('fixture failure')
    c.v1['on_btc'] = broken
    try:
        with pytest.raises(RuntimeError, match='fixture failure'):
            asyncio.run(c.on_btc(types.SimpleNamespace(event_ts_ms=999, recv_ts_ms=1000, price=100)))
        assert ledger.stop and not ledger.reconciled
        assert 'BTC_PROCESSING_FATAL' in ledger.reasons
        assert not calls
    finally:
        ledger.journal.close()


def test_tick_cancellation_propagates(tmp_path):
    c, ledger, now, log, calls = fixture(tmp_path)
    async def cancelled(tick):
        raise asyncio.CancelledError()
    c.v1['on_btc'] = cancelled
    try:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(c.on_btc(types.SimpleNamespace(event_ts_ms=999, recv_ts_ms=1000, price=100)))
        assert not calls
    finally:
        ledger.journal.close()


def test_reconnect_requires_connected_evidence(tmp_path):
    c, ledger, now, log, calls = fixture(tmp_path)
    c.book_source.stream = types.SimpleNamespace(read=lambda: dict(available=True, fresh=True, book_synced=True))
    c._post_reconnect_verified = False
    ledger.reconciled = True
    try:
        with pytest.raises(ValueError, match='POST_RECONNECT_FRESH_GUARD'):
            c.guard()
        assert not calls
    finally:
        ledger.journal.close()
