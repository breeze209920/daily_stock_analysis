from pydantic import BaseModel, Field
from typing import Optional

class BrokerPosition(BaseModel):
    symbol: str = Field(..., description="Stock symbol, e.g. sh600519")
    name: str = Field(..., description="Stock name")
    amount: int = Field(..., description="Hold amount")
    available_amount: int = Field(..., description="Available to sell amount")
    cost_price: float = Field(..., description="Cost price")
    current_price: float = Field(..., description="Current price")
    market_value: float = Field(..., description="Total market value")
    floating_profit: float = Field(..., description="Floating profit")
    floating_profit_rate: float = Field(..., description="Floating profit rate in percentage")

class BrokerAccountInfo(BaseModel):
    total_asset: float = Field(..., description="Total asset value")
    available_cash: float = Field(..., description="Available cash")
    market_value: float = Field(..., description="Total market value of stocks")
    total_profit: float = Field(..., description="Total floating profit")

class BrokerLoginRequest(BaseModel):
    broker_type: str = Field(default="ths", description="Broker type, e.g. ths")
    account: Optional[str] = Field(None, description="Account string if needed")
    password: Optional[str] = Field(None, description="Password if needed")
    cookie: Optional[str] = Field(None, description="Cookie string if using web approach")

class BrokerLoginResponse(BaseModel):
    success: bool
    message: str
    token: Optional[str] = None

class BrokerOrderRequest(BaseModel):
    security: str = Field(..., description="6-digit stock code, e.g. 600519")
    price: float = Field(..., gt=0, description="Limit order price")
    amount: int = Field(..., gt=0, description="Order amount in shares")
    auto_trade: bool = Field(False, description="Mark as auto order, enforced by server-side risk control")

class BrokerCancelRequest(BaseModel):
    entrust_no: str = Field(..., description="Entrust/contract number to cancel")

class BrokerOrderResponse(BaseModel):
    success: bool
    message: str
    order_id: Optional[str] = Field(None, description="Entrust number returned by client if any")
    data: Optional[dict] = Field(None, description="Raw result from broker node")

class BrokerEntrust(BaseModel):
    symbol: str = Field(..., description="Stock code")
    name: str = Field("", description="Stock name")
    entrust_no: str = Field("", description="Entrust number")
    entrust_time: str = Field("", description="Entrust time")
    operation: str = Field("", description="Buy or sell marker")
    price: float = Field(0.0, description="Entrust price")
    amount: int = Field(0, description="Entrust amount")
    deal_amount: int = Field(0, description="Filled amount")
    status: str = Field("", description="Order status text")

class BrokerTrade(BaseModel):
    symbol: str = Field(..., description="Stock code")
    name: str = Field("", description="Stock name")
    deal_no: str = Field("", description="Deal number")
    deal_time: str = Field("", description="Deal time")
    operation: str = Field("", description="Buy or sell marker")
    price: float = Field(0.0, description="Deal price")
    amount: int = Field(0, description="Deal amount")
    amount_money: float = Field(0.0, description="Deal amount in money")
