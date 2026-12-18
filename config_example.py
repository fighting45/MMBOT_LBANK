# ============================================================
#  EXBT/USDT — LBank Market Maker Bot (V3 Ready)
#  Copy this file to config.py and fill in your credentials.
# ============================================================

# --- Execution Mode ---
DRY_RUN = True  # Set to False for live trading

# --- LBank API Credentials (Account A - Primary Market Maker) ---
# Create V3 keys (Permissions: Read + Trade, NO Withdraw) and whitelist your VPS IP.
API_KEY    = "YOUR_LBANK_V3_API_KEY_HERE"
SECRET_KEY = "YOUR_LBANK_V3_SECRET_KEY_HERE"

# --- LBank API Credentials (Account B - Secondary MM / Volume & Candle Bot) ---
API_KEY_B    = "YOUR_LBANK_V3_API_KEY_B_HERE"
SECRET_KEY_B = "YOUR_LBANK_V3_SECRET_KEY_B_HERE"

USE_RSA     = False    # HmacSHA256 signing (RSA not implemented)
API_VERSION = "v3"     # "v3" (openapi.lbank.com) or "v2" (api.lbkex.com fallback)
CATEGORY    = "spot"   # V3 product type: spot / linear

# --- Web Dashboard Credentials ---
DASHBOARD_USERNAME = "admin"
DASHBOARD_PASSWORD = "CHANGE_ME"

# --- Trading Pair ---
SYMBOL = "exbt_usdt"
LISTING_PRICE = 0.5000

# --- Spread & Quoting Engine ---
SPREAD_PCT = 1.5
MIN_SPREAD_PCT = 1.5
MAX_SPREAD_PCT = 1.98
BASE_SPREAD_PCT = 1.5
LEVEL_SPACING_PCT = 0.4
MAX_BOOK_SPREAD_PCT = 40.0
MAX_LAST_PRICE_DEVIATION_PCT = 5.0
MAX_DATA_STALENESS_SEC = 25.0

# --- Dual-Account Market Making ---
DUAL_MM_ENABLED = True
MM_STAGGER_DELAY_SEC = 5
MM_ORDERS_PER_ACCOUNT = 5

# --- Order Grid ---
ORDER_LEVELS = 3
LEVEL_STEP_PCT = 0.3
BASE_ORDER_SIZE = 2000
MIN_ORDER_SIZE_EXBT = 14
MAX_ORDER_SIZE_EXBT = 2000
SIZE_MULTIPLIER = 1.1
MIN_ORDER_USDT = 5.0
MIN_BAND_VALUE_USDT = 100

# --- Price Corridor Protection ---
PRICE_FLOOR = 0.3850
PRICE_CEILING = 0.4200
CANDLE_MIN_PRICE = 0.3870
CANDLE_MAX_PRICE = 0.4020
TARGET_MID_PRICE = 0.3950
PRICE_FLOOR_OVERRIDE = 0.3850
PRICE_PUMP_WARN_PCT = 30.0
PRICE_PUMP_STOP_PCT = 50.0

# --- Living Organic Wave Engine ---
WAVE_CENTER_PRICE = 0.3950
WAVE_AMPLITUDE = 0.0075
WAVE_PERIOD_SEC = 1800.0

# --- Quoting Side Controls ---
MM_DISCOUNT_BUY_ENABLED = False
MM_BID_MAX_PRICE = 0.3965
MM_BID_MIN_PRICE = 0.3850
MM_ASK_MIN_PRICE = 0.3995
MM_BUY_ENABLED = True
MM_SELL_ENABLED = True
MIN_SELL_PRICE = 0.3995

# --- Inventory & Risk Management ---
TARGET_INVENTORY_RATIO = 0.50
INVENTORY_TOLERANCE = 0.15
MAX_EXBT_INVENTORY = 250000.0
MAX_USDT_EXPOSURE = 25000.0
MAX_OPEN_ORDER_NOTIONAL = 35000.0

# --- Self-Trade Prevention & Circuit Breaker ---
STP_ENABLED = True
CIRCUIT_BREAKER_MAX_ERRORS = 5
CIRCUIT_BREAKER_COOLDOWN_SEC = 30.0

# --- Funds ---
MIN_USDT_BALANCE = 5000.0
MIN_EXBT_BALANCE = 20000
TOTAL_FUND_TARGET = 10000.0
REBALANCE_THRESHOLD = 0.35

# --- Timing ---
LOOP_INTERVAL_SEC = 8
ORDER_REFRESH_SEC = 45
STARTUP_DELAY_SEC = 5
MAX_OPEN_ORDERS = 20

# --- Risk Controls ---
MAX_DAILY_LOSS_USDT = 500.0
EMERGENCY_STOP = False

# --- Sub-Bots ---
VOLUME_BOT_ENABLED = False
CANDLE_BOT_ENABLED = False

# --- Logging ---
LOG_LEVEL = "INFO"
LOG_FILE = "logs/exbt_mm_bot.log"
LOG_TO_CONSOLE = True
