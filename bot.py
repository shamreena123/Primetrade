#!/usr/bin/env python3
"""
simple_futures_bot.py
A friendly, small CLI script to place MARKET, LIMIT and STOP (stop-limit) orders
on Binance USDⓈ-M Futures Testnet using python-binance.
"""
from dotenv import load_dotenv
import os
import argparse
import logging
import time
from decimal import Decimal, ROUND_DOWN
from typing import Optional

from binance.client import Client
from binance.exceptions import BinanceAPIException, BinanceRequestException

load_dotenv()

LOG_FILE = "bot.log"

def setup_logging():
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    logging.basicConfig(
        level=logging.INFO,
        format=fmt,
        handlers=[
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
            logging.StreamHandler()
        ]
    )

def round_down_to_step(value: float, step: str) -> float:
    v = Decimal(str(value))
    s = Decimal(str(step))
    quant = s.normalize()
    return float(v.quantize(quant, rounding=ROUND_DOWN))

class BasicBot:
    def __init__(self, api_key: str, api_secret: str, testnet: bool = True):
        self.log = logging.getLogger("BasicBot")
        
        # Configure client with proper time synchronization
        self.client = Client(
            api_key, 
            api_secret, 
            testnet=testnet,
            tld='com'  # Explicitly set TLD
        )

        if testnet:
            # Force Testnet URL
            self.client.FUTURES_URL = "https://testnet.binancefuture.com"
            self.log.info("Using Binance Futures Testnet")

        # Perform initial time synchronization
        self._synchronize_time()

        # Fetch exchange info
        try:
            self.exchange_info = self.client.futures_exchange_info()
            self.log.info("Fetched futures exchange info.")
        except Exception as e:
            self.exchange_info = None
            self.log.warning("Could not fetch exchange info on init: %s", e)

    def _synchronize_time(self):
        """Synchronize local time with Binance server time"""
        try:
            # Get server time using the spot endpoint (more reliable)
            server_time = self.client.get_server_time()
            server_timestamp = server_time['serverTime']
            local_timestamp = int(time.time() * 1000)
            
            # Calculate offset
            time_offset = server_timestamp - local_timestamp
            # Apply the offset to the client
            self.client.timestamp_offset = time_offset
            
            self.log.info("Time synchronized. Server: %d, Local: %d, Offset: %d ms", 
                         server_timestamp, local_timestamp, time_offset)
            return True
        except Exception as e:
            self.log.warning("Failed to sync time: %s. Using local time.", e)
            self.client.timestamp_offset = 0
            return False

    def _force_time_sync(self):
        """Force time synchronization and wait if necessary"""
        self.log.info("Forcing time synchronization...")
        self._synchronize_time()
        
        # If offset is large, wait to compensate
        if abs(self.client.timestamp_offset) > 5000:  # More than 5 seconds
            wait_time = abs(self.client.timestamp_offset) / 1000
            self.log.info("Large time offset detected. Waiting %.1f seconds...", wait_time)
            time.sleep(wait_time)
            # Sync again after waiting
            self._synchronize_time()

    # --- Helper methods ---
    def _get_symbol_info(self, symbol: str):
        if not self.exchange_info:
            try:
                self.exchange_info = self.client.futures_exchange_info()
            except Exception as e:
                self.log.error("Failed to fetch exchange info: %s", e)
                return None
                
        for s in self.exchange_info.get("symbols", []):
            if s.get("symbol") == symbol:
                return s
        return None

    def _get_filter_value(self, symbol_info, filter_type):
        for f in symbol_info.get("filters", []):
            if f.get("filterType") == filter_type:
                return f
        # Safe default values
        return {"stepSize": "1", "minQty": "0", "maxQty": "1000000", "notional": "0"}

    def _validate_basic(self, symbol: str, side: str, order_type: str, quantity: float,
                        price: Optional[float], stop_price: Optional[float]):
        side_u = side.upper()
        order_type_u = order_type.upper()
        if side_u not in {"BUY", "SELL"}:
            raise ValueError("side must be BUY or SELL")

        symbol_info = self._get_symbol_info(symbol)
        if not symbol_info:
            raise ValueError(f"Symbol {symbol} not found on futures exchange info")

        # Lot size constraints
        lot = self._get_filter_value(symbol_info, "LOT_SIZE")
        step = lot.get("stepSize", "1")
        min_qty = Decimal(lot.get("minQty", "0"))
        max_qty = Decimal(lot.get("maxQty", "0"))

        qty_rounded = Decimal(str(round_down_to_step(quantity, step)))
        if qty_rounded < min_qty:
            raise ValueError(f"Quantity {quantity} rounded -> {qty_rounded} smaller than minQty {min_qty}")
        if max_qty and qty_rounded > max_qty:
            raise ValueError(f"Quantity {quantity} rounded -> {qty_rounded} greater than maxQty {max_qty}")

        return float(qty_rounded)

    # --- Place order with improved retries ---
    def place_order(self, symbol: str, side: str, order_type: str,
                    quantity: float, price: Optional[float] = None,
                    stop_price: Optional[float] = None, position_side: str = "BOTH"):

        symbol = symbol.upper()
        side = side.upper()
        order_type_up = order_type.upper()

        # Validate order parameters
        try:
            qty = self._validate_basic(symbol, side, order_type_up, quantity, price, stop_price)
        except Exception as e:
            self.log.error("Validation error: %s", e)
            raise

        params = {
            "symbol": symbol,
            "side": side,
            "type": order_type_up,
            "quantity": qty,
            "positionSide": position_side
        }

        if order_type_up == "LIMIT":
            params.update({"price": str(price), "timeInForce": "GTC"})
        elif order_type_up == "STOP":
            params.update({"stopPrice": str(stop_price), "price": str(price), "timeInForce": "GTC"})

        max_retries = 5
        for attempt in range(1, max_retries + 1):
            try:
                # Force time synchronization before each attempt
                self._force_time_sync()
                
                self.log.info("Placing order (attempt %d/%d): %s %s %s %f", 
                             attempt, max_retries, symbol, side, order_type_up, qty)
                
                # Place order with increased recvWindow and manual timestamp
                current_time = int(time.time() * 1000) + self.client.timestamp_offset
                params_with_time = params.copy()
                
                # Use futures_create_order with manual timestamp
                resp = self.client.futures_create_order(
                    **params_with_time, 
                    recvWindow=60000
                )
                
                self.log.info("Order placed successfully: %s", resp)
                return resp

            except BinanceAPIException as e:
                self.log.error("BinanceAPIException: code=%s msg=%s", e.code, e.message)
                
                if e.code == -1021:  # Timestamp issue
                    if attempt < max_retries:
                        self.log.warning("Timestamp error, waiting 2 seconds and retrying (%d/%d)...", attempt, max_retries)
                        time.sleep(2)
                        continue
                    else:
                        raise RuntimeError(f"Timestamp synchronization failed after {max_retries} attempts. Please check your system clock.")
                
                elif e.code == -1022:  # Signature issue
                    if attempt < max_retries:
                        self.log.warning("Signature error, retrying (%d/%d)...", attempt, max_retries)
                        time.sleep(1)
                        continue
                    else:
                        raise
                
                elif e.code == -2010:  # Insufficient balance
                    raise RuntimeError("Insufficient balance for this order.")
                
                elif e.code == -2021:  # Order would immediately trigger
                    raise RuntimeError("Order would immediately trigger. Check price parameters.")
                
                else:
                    # For other API errors, don't retry
                    raise

            except BinanceRequestException as e:
                self.log.error("BinanceRequestException: %s", e)
                if attempt < max_retries:
                    self.log.warning("Network error, retrying (%d/%d)...", attempt, max_retries)
                    time.sleep(2)
                    continue
                else:
                    raise RuntimeError("Network error after multiple attempts.")

            except Exception as e:
                self.log.error("Unexpected exception: %s", e)
                if attempt < max_retries:
                    self.log.warning("Unexpected error, retrying (%d/%d)...", attempt, max_retries)
                    time.sleep(1)
                    continue
                else:
                    raise

        raise RuntimeError(f"Failed to place order after {max_retries} attempts")

def parse_args():
    p = argparse.ArgumentParser(description="Simple Binance Futures Testnet order CLI")
    sub = p.add_subparsers(dest="cmd", required=True)
    order = sub.add_parser("order", help="Place an order")
    order.add_argument("--symbol", required=True)
    order.add_argument("--side", required=True, choices=["BUY", "SELL", "buy", "sell"])
    order.add_argument("--type", required=True, choices=["MARKET", "LIMIT", "STOP", "market", "limit", "stop"])
    order.add_argument("--quantity", required=True, type=float)
    order.add_argument("--price", type=float)
    order.add_argument("--stop-price", dest="stop_price", type=float)
    order.add_argument("--position-side", dest="position_side", default="BOTH")
    order.add_argument("--api-key", dest="api_key")
    order.add_argument("--api-secret", dest="api_secret")
    order.add_argument("--no-testnet", dest="no_testnet", action="store_true")
    return p.parse_args()

def main():
    setup_logging()
    args = parse_args()
    
    if args.cmd == "order":
        api_key = args.api_key or os.getenv("BINANCE_API_KEY")
        api_secret = args.api_secret or os.getenv("BINANCE_API_SECRET")
        
        if not api_key or not api_secret:
            raise SystemExit("❌ API key and secret are required. Set them via --api-key/--api-secret or BINANCE_API_KEY/BINANCE_API_SECRET environment variables.")

        bot = BasicBot(api_key, api_secret, testnet=not args.no_testnet)

        try:
            resp = bot.place_order(
                symbol=args.symbol,
                side=args.side,
                order_type=args.type,
                quantity=args.quantity,
                price=args.price,
                stop_price=args.stop_price,
                position_side=args.position_side
            )

            if resp:
                executed_qty = resp.get("executedQty", "0")
                order_status = resp.get("status", "UNKNOWN")
                order_id = resp.get("orderId", "N/A")
                order_price = resp.get("avgFillPrice", resp.get("price", "N/A"))
                print(f"✅ Order placed successfully!")
                print(f"Symbol: {args.symbol}")
                print(f"Side: {args.side.upper()}")
                print(f"Type: {args.type.upper()}")
                print(f"Quantity: {args.quantity}")
                print(f"Order ID: {order_id}")
                print(f"Status: {order_status}")
                print(f"Executed Qty: {executed_qty}")
                print(f"Price: {order_price}")
            else:
                print("❌ Order failed: No response from Binance API")

        except Exception as e:
            print(f"❌ Order failed: {str(e)}")
            if "system clock" in str(e).lower():
                print("💡 Solution: Please synchronize your computer's clock with internet time:")
                print("   - Windows: Control Panel > Date and Time > Internet Time > Change settings > Update now")
                print("   - Or run: w32tm /resync (in Command Prompt as Administrator)")

if __name__ == "__main__":
    main()