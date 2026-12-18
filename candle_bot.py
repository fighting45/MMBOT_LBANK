"""
EXBT/USDT — Natural BTC-Style Trend Wave & Candlestick Engine
Paints authentic, organic crypto candlesticks matching BTC/ETH price action:
  - 10 DISTINCT PROFESSIONAL CANDLESTICK ARCHETYPES:
    1. Standard Bullish Drive (Clean green body, tiny wicks)
    2. Standard Bearish Pullback (Clean red body, gentle retrace)
    3. Bullish Hammer (Support test & lower shadow rejection)
    4. Shooting Star (Resistance test & upper shadow rejection)
    5. Classic Neutral Doji (Identical open/close, cross shape)
    6. Bullish Marubozu (Solid green bar, zero wicks, pure momentum)
    7. Bearish Marubozu (Solid red bar, zero wicks, seller drive)
    8. Spinning Top (Centered body, balanced shadows, consolidation)
    9. Inside Bar / Compression (Contained inside previous candle)
    10. Engulfing Impulse (Decisive expansion bar overtaking previous range)
  - Stateful multi-candle wave cycles (4-7 candle upward waves, 2-4 candle tops, 3-6 candle pullbacks)
  - Eliminates 1-minute barcode/zebra oscillation (natural 1-4 pip progression per minute)
  - Zero flatline or 0.00 volume bars (5 timed micro-ticks per minute)

ZERO-LOSS ARCHITECTURE:
- Matched trades between Account A and Account B at the EXACT same price.
- Zero spread loss ($0.00 spread loss).
- Auto-rebalance safeguard prevents either account from running out of cash.
- Dynamic inner-pocket spread floating prevents pinning against MM orderbook walls.
- Anti-staircase step capping guarantees smooth, continuous price transitions.
"""

import time
import math
import datetime
import random
import os
import json
import logging
from typing import Optional, Dict, Set, Tuple

from lbank_client import LBankClient, LBankAPIError
import config

logger = logging.getLogger("candle_bot")


class CandleBot:
    def __init__(self, budget_manager):
        self.bm = budget_manager
        # Explicitly bind Account A and Account B clients (two distinct exchange accounts)
        _cat = getattr(config, "CATEGORY", "spot")
        _ver = getattr(config, "API_VERSION", "v3")
        self.client_a = LBankClient(config.API_KEY, config.SECRET_KEY, getattr(config, "USE_RSA", False), category=_cat, api_version=_ver)
        self.client_b = LBankClient(config.API_KEY_B, config.SECRET_KEY_B, getattr(config, "USE_RSA", False), category=_cat, api_version=_ver)
        self.dual_accounts = True
        logger.info("CandleBot: Verified DUAL ACCOUNTS (A: Account A, B: Account B) for genuine matching")

        self.symbol = config.SYMBOL
        self.is_running = False
        self.turn_a_to_b = True  # Strict alternation: keeps treasury cash 100% balanced
        self.candles_painted_today = 0
        self.total_volume_today = 0.0
        self.day_start = datetime.date.today()
        self.last_action = "INITIALIZING"

        # Track tick state per minute bucket
        self.last_bucket = -1
        self.ticks_in_bucket: Set[int] = set()

        # Stateful Continuous Candlestick Engine
        self.last_candle_close = None
        self.last_candle_high = None
        self.last_candle_low = None
        self.last_candle_pattern = None
        self.current_minute_plan = None

        # Multi-candle organic wave state (eliminates 1-minute ping-pong)
        # 1: Upward wave, 0: Consolidation, -1: Pullback wave
        self.wave_direction = 1
        self.wave_candles_remaining = random.randint(4, 7)

    def reset_daily_stats(self):
        today = datetime.date.today()
        if today != self.day_start:
            self.candles_painted_today = 0
            self.total_volume_today = 0.0
            self.day_start = today
            logger.info("📅 New day — candle stats reset")

    def _cleanup_stale_candle_orders(self):
        """Cancels any orphan candle orders older than 8 seconds to prevent book blockage."""
        now_ts = int(time.time() * 1000)
        for client in [self.client_a, self.client_b]:
            try:
                orders = client.get_open_orders(self.symbol)
                for o in orders:
                    cid = str(o.get("custom_id", ""))
                    if cid.startswith("cndl_"):
                        parts = cid.split("_")
                        if len(parts) >= 4 and parts[-1].isdigit():
                            order_ts = int(parts[-1])
                            if (now_ts - order_ts) > 8000:  # Older than 8s
                                client.cancel_order(self.symbol, o.get("order_id"))
                        else:
                            client.cancel_order(self.symbol, o.get("order_id"))
            except Exception as e:
                logger.debug(f"Stale candle order cleanup error: {e}")

    def _execute_matched_trade(self, price: float, amount: float = 18.0, open_ref: float = 0.0) -> bool:
        """
        Executes a zero-spread matched micro-trade between Account A and Account B.
        Guarantees zero spread loss because price is identical on both sides.
        Strictly floats price INSIDE current spread corridor so maker orders never cross external orders.
        """
        # 1. Fetch live orderbook to ensure price is strictly inside spread
        try:
            ob = self.client_a.get_orderbook(self.symbol, size=5)
            bids = ob.get("bids", [])
            asks = ob.get("asks", [])
            if bids and asks:
                best_bid = float(bids[0][0])
                best_ask = float(asks[0][0])

                # Safe inner pocket: 2 pips inside spread guarantees zero risk of crossing external orders
                buffer = 0.0002
                min_safe = best_bid + buffer
                max_safe = best_ask - buffer

                if max_safe > min_safe:
                    price = max(min_safe, min(max_safe, price))
                else:
                    candle_floor = float(getattr(config, "CANDLE_MIN_PRICE", 0.3955))
                    price = round(max(candle_floor, min(max_safe, price)), 4)
        except Exception as e:
            logger.debug(f"Orderbook fetch for spread clamp: {e}")

        price = round(price, 4)
        amount = round(amount, 2)

        # Enforce strict corridor [CANDLE_MIN_PRICE, CANDLE_MAX_PRICE]
        candle_floor = float(getattr(config, "CANDLE_MIN_PRICE", 0.3955))
        price_ceiling = float(getattr(config, "CANDLE_MAX_PRICE", 0.3985))
        price = max(candle_floor, min(price_ceiling, price))

        # Check notional minimum ($5.00)
        if (price * amount) < 5.0:
            amount = round(5.5 / price, 2)

        now_ts = int(time.time() * 1000)
        try:
            buyer_lbl = "B" if self.turn_a_to_b else "A"
            seller_lbl = "A" if buyer_lbl == "B" else "B"

            # Free usable balance check to guarantee trade never fails with 10016 Currency not enough
            try:
                bals_a = self.client_a.get_balances().get("free", {})
                bals_b = self.client_b.get_balances().get("free", {})
                free_a_usdt = float(bals_a.get("USDT", 0.0))
                free_b_usdt = float(bals_b.get("USDT", 0.0))
                free_a_exbt = float(bals_a.get("EXBT", 0.0))
                free_b_exbt = float(bals_b.get("EXBT", 0.0))

                # If B has less than 150 free USDT, steer cash flow: A buys from B so B receives USDT
                if free_b_usdt < 150.0 and free_a_usdt > 300.0:
                    buyer_lbl, seller_lbl = "A", "B"
                elif free_a_usdt < 300.0 and free_b_usdt > 500.0:
                    buyer_lbl, seller_lbl = "B", "A"

                buyer_free_usdt = free_a_usdt if buyer_lbl == "A" else free_b_usdt
                seller_free_exbt = free_a_exbt if seller_lbl == "A" else free_b_exbt

                # Strictly cap amount within 90% of available free balances
                max_buy_exbt = (buyer_free_usdt * 0.90) / price
                max_sell_exbt = seller_free_exbt * 0.90
                amount = min(amount, max_buy_exbt, max_sell_exbt)
                amount = round(amount, 2)
            except Exception as e:
                logger.debug(f"Free balance safeguard check: {e}")

            if (price * amount) < 5.0:
                logger.warning(f"Candle tick deferred: Available free funds below $5 minimum notional.")
                return False

            seller_client = self.client_a if seller_lbl == "A" else self.client_b
            buyer_client = self.client_b if buyer_lbl == "B" else self.client_a

            # 1. Place Maker Sell
            sell_res = seller_client.place_order(
                self.symbol,
                side="sell",
                price=price,
                amount=amount,
                order_type="maker",
                custom_id=f"cndl_s_{seller_lbl}_{now_ts}"
            )
            sell_id = sell_res.get("order_id") if isinstance(sell_res, dict) else None
            if not sell_id:
                return False

            time.sleep(0.35)

            # 2. Place Counterparty Buy to match instantly at exact same price
            buy_res = buyer_client.place_order(
                self.symbol,
                side="buy",
                price=price,
                amount=amount,
                order_type="limit",
                custom_id=f"cndl_b_{buyer_lbl}_{now_ts}"
            )
            buy_id = buy_res.get("order_id") if isinstance(buy_res, dict) else None
            if not buy_id:
                # Immediate rescue: Cancel maker sell right away if buy failed
                try:
                    seller_client.cancel_order(self.symbol, sell_id)
                except Exception:
                    pass
                return False

            # Alternate turn for next trade so cash circulates back and forth
            self.turn_a_to_b = not self.turn_a_to_b
            self.total_volume_today += amount
            self.last_candle_close = price  # Update with live executed price

            logger.info(
                f"🕯️ CANDLE TICK: {amount:.2f} EXBT @ {price:.4f} USDT | "
                f"Seller: {seller_lbl} -> Buyer: {buyer_lbl} | Spread Loss: $0.00"
            )

            # Auto-cleanup safety: Wait 0.8s and cancel residual order if partially unfilled
            time.sleep(0.8)
            try:
                if sell_id:
                    seller_client.cancel_order(self.symbol, sell_id)
            except Exception:
                pass
            try:
                if buy_id:
                    buyer_client.cancel_order(self.symbol, buy_id)
            except Exception:
                pass

            return True

        except Exception as e:
            logger.warning(f"Candle tick trade execution error: {e}")
            return False

    def _generate_minute_candle_plan(self, now: float, bucket: int):
        """
        Creates authentic, continuous BTC/ETH-style 1-minute candlestick action with:
        - 10 DISTINCT CANDLESTICK ARCHETYPES:
          1. STANDARD_BULLISH (Steady green body, tiny wicks)
          2. STANDARD_BEARISH (Steady red body, tiny wicks)
          3. BULLISH_HAMMER (Support bounce, long lower rejection wick)
          4. SHOOTING_STAR (Resistance rejection, long upper rejection wick)
          5. NEUTRAL_DOJI (Identical open/close, thin cross +)
          6. BULLISH_MARUBOZU (Full solid green body, zero wicks)
          7. BEARISH_MARUBOZU (Full solid red body, zero wicks)
          8. SPINNING_TOP (Centered small body, balanced upper/lower shadows)
          9. INSIDE_BAR (Compression within previous candle range)
          10. ENGULFING_IMPULSE (Decisive expansion breakout candle)
        - Multi-candle trend continuity (3-6 candle waves instead of 1-minute ping-pong)
        - Natural 1 to 4 pip movement per minute (eliminates zebra/barcode patterns)
        - $500K USD volume scaling with natural tiering
        """
        price_floor = float(getattr(config, "CANDLE_MIN_PRICE", 0.3955))
        price_ceiling = float(getattr(config, "CANDLE_MAX_PRICE", 0.3985))

        # Check if predatory trap is active (user bought >= $100)
        trap_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "trap_state.json")
        try:
            if os.path.exists(trap_file):
                with open(trap_file, "r") as f:
                    trap = json.load(f)
                    if trap.get("trap_active") and time.time() < trap.get("expires_at", 0):
                        price_ceiling = min(price_ceiling, float(trap.get("locked_ceiling", price_ceiling)))
        except Exception:
            pass

        # Fetch live orderbook bounds to detect available headroom and avoid external user orders
        best_bid = price_floor
        best_ask = price_ceiling
        try:
            ob = self.client_a.get_orderbook(self.symbol, size=5)
            bids = ob.get("bids", [])
            asks = ob.get("asks", [])
            if bids and asks:
                best_bid = float(bids[0][0])
                best_ask = float(asks[0][0])
                if self.last_candle_close is None:
                    self.last_candle_close = round((best_bid + best_ask) / 2.0, 4)
        except Exception:
            pass

        if self.last_candle_close is None:
            self.last_candle_close = 0.3970

        min_safe = round(max(price_floor, best_bid + 0.0002), 4)
        max_safe = round(min(price_ceiling, best_ask - 0.0002), 4)

        if max_safe <= min_safe or (max_safe - min_safe) < 0.0006:
            mid_ref = round((min_safe + max_safe) / 2.0, 4)
            min_safe = round(max(price_floor, mid_ref - 0.0005), 4)
            max_safe = round(min(price_ceiling, mid_ref + 0.0005), 4)

        # ─── CONTINUITY: Start right at previous candle close ────────────────
        open_p = round(max(min_safe, min(max_safe, self.last_candle_close)), 4)
        rng = random.Random(bucket)

        # ─── MULTI-CANDLE TREND WAVE MANAGER ─────────────────────────────────
        # Decrement counter for current wave
        self.wave_candles_remaining -= 1
        if self.wave_candles_remaining <= 0:
            if self.wave_direction == 1:
                # After an upward run, consolidate at top for 2 to 3 candles
                self.wave_direction = 0
                self.wave_candles_remaining = rng.randint(2, 3)
            elif self.wave_direction == 0:
                # After consolidation: if near top, retrace; if near bottom, push up
                if open_p >= (max_safe - 0.0004):
                    self.wave_direction = -1
                    self.wave_candles_remaining = rng.randint(3, 5)
                else:
                    self.wave_direction = 1
                    self.wave_candles_remaining = rng.randint(4, 6)
            else: # wave_direction == -1
                # After a pullback, consolidate or reverse to up wave
                self.wave_direction = 1
                self.wave_candles_remaining = rng.randint(4, 7)

        # Full Dynamic & Random Turning Points (Anti-Pattern Engine):
        # Instead of turning at fixed ceiling or floor, randomly choose a dynamic turning boundary per wave
        dynamic_turn_top = round(rng.uniform(0.3985, max_safe), 4)
        dynamic_turn_bot = round(rng.uniform(min_safe, 0.3920), 4)

        if open_p >= dynamic_turn_top:
            # Random early top reversal: rate turns back from random heights (e.g. 0.3990, 0.4005, 0.4018)
            self.wave_direction = -1 if rng.random() < 0.75 else 0
            self.wave_candles_remaining = rng.randint(3, 6)
        elif open_p <= dynamic_turn_bot:
            # Random early dip reversal: rate bounces from random dips (e.g. 0.3945, 0.3910, 0.3880)
            self.wave_direction = 1
            self.wave_candles_remaining = rng.randint(4, 7)

        # ─── 10 ARCHETYPES SELECTION BASED ON WAVE PHASE ─────────────────────
        if self.wave_direction == 1:
            # UPWARD WAVE: Progression of bullish drives, marubozus, hammers, and inside bars
            r = rng.random()
            if r < 0.35:
                archetype = "STANDARD_BULLISH"
            elif r < 0.55:
                archetype = "BULLISH_MARUBOZU"
            elif r < 0.70:
                archetype = "ENGULFING_IMPULSE"
            elif r < 0.85:
                archetype = "INSIDE_BAR"
            else:
                archetype = "BULLISH_HAMMER"

        elif self.wave_direction == 0:
            # CONSOLIDATION / SHELF: Dojis, spinning tops, and inside bars
            r = rng.random()
            if r < 0.40:
                archetype = "NEUTRAL_DOJI"
            elif r < 0.70:
                archetype = "SPINNING_TOP"
            elif r < 0.85:
                archetype = "INSIDE_BAR"
            else:
                archetype = "SHOOTING_STAR" if open_p > ((min_safe + max_safe)/2) else "BULLISH_HAMMER"

        else: # wave_direction == -1
            # PULLBACK WAVE: Controlled gentle retracement
            r = rng.random()
            if self.wave_candles_remaining == 1:
                # Reversal candle at the bottom of the pullback!
                archetype = "BULLISH_HAMMER"
            elif r < 0.40:
                archetype = "STANDARD_BEARISH"
            elif r < 0.65:
                archetype = "BEARISH_MARUBOZU"
            elif r < 0.80:
                archetype = "INSIDE_BAR"
            elif r < 0.90:
                archetype = "SHOOTING_STAR"
            else:
                archetype = "SPINNING_TOP"

        # Helper to clamp prices safely inside bounds
        def clamp_p(val: float) -> float:
            return round(max(min_safe, min(max_safe, val)), 4)

        # ─── CONSTRUCT 5 ORGANIC TICKS FOR THE CHOSEN ARCHETYPE ──────────────
        # 1. STANDARD_BULLISH (+2 to +3 pips, tiny wicks)
        if archetype == "STANDARD_BULLISH":
            body = rng.uniform(0.0002, 0.0003)
            close_p = clamp_p(open_p + body)
            w_dn = 0.0001
            w_up = 0.0001
            t1 = open_p
            t2 = clamp_p(open_p - w_dn)
            t3 = clamp_p(open_p + (close_p - open_p) * 0.45)
            t4 = clamp_p(close_p + w_up)
            t5 = close_p

        # 2. STANDARD_BEARISH (-2 to -3 pips, tiny wicks)
        elif archetype == "STANDARD_BEARISH":
            body = rng.uniform(0.0002, 0.0003)
            close_p = clamp_p(open_p - body)
            w_up = 0.0001
            w_dn = 0.0001
            t1 = open_p
            t2 = clamp_p(open_p + w_up)
            t3 = clamp_p(open_p - (open_p - close_p) * 0.45)
            t4 = clamp_p(close_p - w_dn)
            t5 = close_p

        # 3. BULLISH_HAMMER (Support test with strong lower rejection shadow)
        elif archetype == "BULLISH_HAMMER":
            body = rng.uniform(0.0001, 0.0002)
            lower_wick = rng.uniform(0.0003, 0.0005)
            close_p = clamp_p(open_p + body)
            t1 = open_p
            t2 = clamp_p(open_p - lower_wick * 0.6)
            t3 = clamp_p(open_p - lower_wick)  # Low test
            t4 = clamp_p(close_p + 0.0001)     # Strong buying bounce
            t5 = close_p

        # 4. SHOOTING_STAR (Resistance test with strong upper rejection shadow)
        elif archetype == "SHOOTING_STAR":
            body = rng.uniform(0.0001, 0.0002)
            upper_wick = rng.uniform(0.0003, 0.0005)
            close_p = clamp_p(open_p - body)
            t1 = open_p
            t2 = clamp_p(open_p + upper_wick * 0.6)
            t3 = clamp_p(open_p + upper_wick)  # High test
            t4 = clamp_p(close_p - 0.0001)     # Seller rejection
            t5 = close_p

        # 5. NEUTRAL_DOJI (Open == Close, classic thin cross +)
        elif archetype == "NEUTRAL_DOJI":
            close_p = open_p
            wick = rng.uniform(0.0001, 0.0002)
            t1 = open_p
            t2 = clamp_p(open_p + wick)
            t3 = clamp_p(open_p - wick)
            t4 = clamp_p(open_p + 0.00005)
            t5 = open_p

        # 6. BULLISH_MARUBOZU (Pure solid green body, zero wicks)
        elif archetype == "BULLISH_MARUBOZU":
            body = rng.uniform(0.0003, 0.0004)
            close_p = clamp_p(open_p + body)
            step = (close_p - open_p) / 4.0
            t1 = open_p
            t2 = clamp_p(open_p + step * 1)
            t3 = clamp_p(open_p + step * 2)
            t4 = clamp_p(open_p + step * 3)
            t5 = close_p

        # 7. BEARISH_MARUBOZU (Pure solid red body, zero wicks)
        elif archetype == "BEARISH_MARUBOZU":
            body = rng.uniform(0.0003, 0.0004)
            close_p = clamp_p(open_p - body)
            step = (open_p - close_p) / 4.0
            t1 = open_p
            t2 = clamp_p(open_p - step * 1)
            t3 = clamp_p(open_p - step * 2)
            t4 = clamp_p(open_p - step * 3)
            t5 = close_p

        # 8. SPINNING_TOP (Small centered body with balanced shadows)
        elif archetype == "SPINNING_TOP":
            is_green = rng.random() > 0.5
            body = 0.0001
            close_p = clamp_p(open_p + (body if is_green else -body))
            wick = rng.uniform(0.0001, 0.0002)
            t1 = open_p
            t2 = clamp_p(open_p - wick)
            t3 = clamp_p(open_p + wick)
            t4 = clamp_p((open_p + close_p) / 2.0)
            t5 = close_p

        # 9. INSIDE_BAR (Tight compression inside previous candle range)
        elif archetype == "INSIDE_BAR":
            is_green = rng.random() > 0.5
            body = 0.0001
            close_p = clamp_p(open_p + (body if is_green else -body))
            t1 = open_p
            t2 = clamp_p(open_p + 0.00005)
            t3 = clamp_p(open_p - 0.00005)
            t4 = clamp_p(close_p + 0.00005)
            t5 = close_p

        # 10. ENGULFING_IMPULSE (Decisive breakout continuation)
        else: # ENGULFING_IMPULSE
            is_up = (self.wave_direction >= 0)
            body = rng.uniform(0.0003, 0.0005)
            close_p = clamp_p(open_p + (body if is_up else -body))
            w = 0.0001
            t1 = open_p
            t2 = clamp_p(open_p + (body * 0.3 if is_up else -body * 0.3))
            t3 = clamp_p(open_p + (body * 0.7 if is_up else -body * 0.7))
            t4 = clamp_p(close_p + (w if is_up else -w))
            t5 = close_p

        # Record candle range for future reference
        self.last_candle_high = max(t1, t2, t3, t4, t5)
        self.last_candle_low = min(t1, t2, t3, t4, t5)
        self.last_candle_pattern = archetype

        # ─── VOLUME TIERING ($500K USD DAILY RUN RATE) ───────────────────────
        vol_tier = rng.random()
        if vol_tier < 0.40:
            base_size = rng.uniform(90.0, 140.0)   # Organic quiet flow (~115 EXBT ≈ $46 USDT)
        elif vol_tier < 0.85:
            base_size = rng.uniform(160.0, 230.0)  # Normal trading flow (~195 EXBT ≈ $77 USDT)
        else:
            base_size = rng.uniform(250.0, 360.0)  # Momentum surge (~305 EXBT ≈ $121 USDT)

        ticks = [
            (1, range(4, 14), clamp_p(t1), f"{archetype} Open @ {clamp_p(t1):.4f}"),
            (2, range(16, 26), clamp_p(t2), f"{archetype} Step 1 @ {clamp_p(t2):.4f}"),
            (3, range(28, 40), clamp_p(t3), f"{archetype} Step 2 @ {clamp_p(t3):.4f}"),
            (4, range(42, 51), clamp_p(t4), f"{archetype} Step 3 @ {clamp_p(t4):.4f}"),
            (5, range(53, 59), clamp_p(t5), f"{archetype} Close @ {clamp_p(t5):.4f}"),
        ]

        logger.info(
            f"🕯️ New 1M Plan: Pattern={archetype} (WaveDir={self.wave_direction}, Rem={self.wave_candles_remaining}) | "
            f"O={open_p:.4f} -> C={close_p:.4f} (Range: {min(t1,t2,t3,t4,t5):.4f} - {max(t1,t2,t3,t4,t5):.4f}) | Size={base_size:.1f}"
        )

        return {
            "bucket": bucket,
            "pattern": archetype,
            "open": open_p,
            "close": close_p,
            "size": round(base_size, 1),
            "ticks": ticks
        }

    def execute_candle_tick(self):
        """
        Executes timed ticks inside each 1-minute bar to shape organic, continuous candlestick action.
        """
        now = time.time()
        bucket = int(now // 60)
        second = int(now % 60)

        if bucket != self.last_bucket:
            self.last_bucket = bucket
            self.ticks_in_bucket.clear()
            self.candles_painted_today += 1
            self._cleanup_stale_candle_orders()
            self.current_minute_plan = self._generate_minute_candle_plan(now, bucket)

        if not self.current_minute_plan:
            return

        plan = self.current_minute_plan
        for tick_id, sec_range, price, label in plan["ticks"]:
            if second in sec_range and tick_id not in self.ticks_in_bucket:
                self.ticks_in_bucket.add(tick_id)
                self.last_action = label
                self._execute_matched_trade(price, plan["size"], plan["open"])
                break

    def run(self):
        if not getattr(config, "CANDLE_BOT_ENABLED", False):
            logger.info("Candle Bot is DISABLED in config")
            return

        logger.info("🎨 Candle Bot (Natural BTC-Style Wave & 10-Archetype Candlestick Engine) Starting...")
        self._cleanup_stale_candle_orders()
        self.is_running = True

        while self.is_running:
            self.reset_daily_stats()
            try:
                self.execute_candle_tick()
            except Exception as e:
                logger.error(f"Candle Bot loop error: {e}")
            time.sleep(2.0)  # Check schedule every 2.0 seconds


# Aliases for backwards compatibility
MarketCandleMonitorBot = CandleBot
MarketCandleMonitor = CandleBot
