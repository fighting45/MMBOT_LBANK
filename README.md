# EXBT/USDT — LBank Market Maker Bot

## Quick Setup (Hetzner VPS)

### 1. Upload files
```bash
scp -r exbt_mm_bot/ root@YOUR_VPS_IP:/root/
```

### 2. Install dependencies
```bash
cd /root/exbt_mm_bot
pip3 install -r requirements.txt
mkdir -p logs
```

### 3. Configure API keys
Edit `config.py` and set:
```python
API_KEY    = "your_lbank_api_key"
SECRET_KEY = "your_lbank_secret_key"
```

LBank API key banane ke steps:
- LBank → Account → API Management
- Permissions: Read + Trade (NO Withdraw)
- Whitelist your VPS IP address

### 4. Set your parameters
```python
PRICE_FLOOR   = 0.00001   # Set after you know listing price
BASE_ORDER_SIZE = 5000    # Adjust based on your EXBT inventory
SPREAD_PCT    = 1.0       # Start with 1%, tighten as volume grows
```

### 5. Test first
```bash
python3 main.py --status
```

### 6. Run
```bash
# Direct run
python3 main.py

# Background run
nohup python3 main.py > logs/nohup.log 2>&1 &

# systemd service (recommended)
cp exbt-mm-bot.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable exbt-mm-bot
systemctl start exbt-mm-bot
systemctl status exbt-mm-bot
```

### 7. Monitor
```bash
# Live logs
tail -f logs/exbt_mm_bot.log

# systemd logs
journalctl -u exbt-mm-bot -f
```

## Files
| File | Purpose |
|------|---------|
| `config.py` | All settings — edit this |
| `lbank_client.py` | LBank API wrapper |
| `market_maker.py` | Core MM engine |
| `volume_bot.py` | Volume generation |
| `main.py` | Entry point |

## Emergency Stop
Set in `config.py`:
```python
EMERGENCY_STOP = True
```
Bot will cancel all orders and stop on next loop.
