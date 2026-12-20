import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import websockets

from binhphap.intel.realtime_stream import RealtimeMarketStream
from binhphap.exchanges.ccxt_adapter import CCXTExchangeAdapter
from binhphap.core.enums import MarketType


async def test_binance_combined_ack_invalid_frames_and_close(monkeypatch):
    stream = RealtimeMarketStream(["SOL/USDT"])
    stream._running = True
    stamp = int(time.time()*1000)
    k = dict(i="1m", t=stamp//60000*60000-60000, x=True, o="2", h="3", l="1", c="2", v="100")
    frames = iter(['?', '{"id":1,"result":null}', '{"data":{"e":"kline"}}',
                   json.dumps({"data":dict(e="kline",s="SOLUSDT",k=dict(k,x="false"))}),
                   json.dumps({"data":dict(e="kline",s="SOLUSDT",k=dict(k,l="3"))}),
                   json.dumps({"data":dict(e="kline",s="SOLUSDT",k=k)})])

    class WS:
        async def __aenter__(self):
            return self

        async def __aexit__(self,*args):
            pass

        async def send(self,payload):
            request = json.loads(payload)
            assert request["method"]=="SUBSCRIBE"
            assert {"solusdt@kline_3m","solusdt@kline_5m","solusdt@aggTrade","!forceOrder@arr"} <= set(request["params"])

        async def recv(self):
            frame = next(frames,None)
            if frame is None:
                stream._running = False
                return "{}"
            return frame

    monkeypatch.setattr(websockets,"connect",lambda *args,**kwargs: WS())
    await asyncio.wait_for(stream._combined_market(),2)
    assert stream.closed_queue.qsize()==1
    assert stream.closed_bars["SOL/USDT","1m"][-1].low==1
    assert not stream._connected_cvd


async def test_cvd_ignore_duplicate_stale_and_coin_margin():
    stream = RealtimeMarketStream(["SOL/USDT"])
    trade = dict(e="aggTrade",m=False,s="SOLUSDT",p="100",q="2",T=int(time.time()*1000),a=1)
    for item in [trade,trade,dict(trade,a=2,st=2),dict(trade,a=3,T=10)]:
        await stream._market_message({"data":item})
    assert stream.get_cvd_snapshot("SOL/USDT")["cvd_60s_usd"]==200


async def test_mexc_single_refresh_linear_units_and_missing_size():
    market = dict(contractSize=.1,info=dict(priceUnit=.01,volUnit=.1,minVol=3,maxLeverage=25,
                                           maintenanceMarginRate=.005,takerFeeRate=.0008))
    client = SimpleNamespace(markets={"SOL/USDT:USDT":market},market=lambda _:market,load_markets=AsyncMock(),
                             fetch_order_book=AsyncMock(return_value=dict(bids=[[100,1]],asks=[[101,1]])))
    adapter = CCXTExchangeAdapter("mexc",SimpleNamespace(supports_futures=True))
    adapter._clients[MarketType.FUTURES] = client
    meta,_ = await asyncio.gather(*(adapter.fetch_contract_risk_parameters("SOL/USDT") for _ in range(2)))
    client.load_markets.assert_awaited_once()
    assert meta["step_size"]==.01 and meta["min_qty"]==.3 and meta["max_leverage"]==25
    assert "fee" not in meta and "takerFeeRate" not in meta
    market["inverse"] = True
    assert await adapter.fetch_contract_risk_parameters("SOL/USDT") is None
    market["inverse"] = False
    market.pop("contractSize")
    assert await adapter.fetch_orderbook("SOL/USDT",MarketType.FUTURES) is None
