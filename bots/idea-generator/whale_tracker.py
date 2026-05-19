import sys
import time
import json
import httpx
import schedule
from datetime import datetime, timedelta
from pathlib import Path
from collections import defaultdict

sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from shared.notifier import send_alert

DATA_API = "https://data-api.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"

DATA_DIR = Path(__file__).parent / "data"
DATA_DIR.mkdir(exist_ok=True)
WHALES_FILE = DATA_DIR / "whales.json"
SEEN_FILE = DATA_DIR / "seen_trades.json"
TRADE_LOG_FILE = DATA_DIR / "trade_log.json"

# Seed wallets to start with (known profitable)
SEED_WALLETS = [
    "0x9d84ce0306f8551e02efef1680475fc0f1dc1344",
    "0xee613b3fc183ee44f9da9c05f53e2da107e3debf",
    "0xd218e474776403a330142299f7796e8ba32eb5c9",
    "0x6af75d4e4aaf700450efbac3708cce1665810ff1",
]

MIN_TRADE_VALUE = 50
API_DELAY = 1.5

# ============================================================
# DATA PERSISTENCE
# ============================================================
def load_json(filepath, default):
    if filepath.exists():
        try:
            return json.loads(filepath.read_text())
        except:
            pass
    return default

def save_json(filepath, data):
    filepath.write_text(json.dumps(data, indent=2, default=str))

def load_seen():
    return set(load_json(SEEN_FILE, []))

def save_seen(seen_set):
    save_json(SEEN_FILE, list(seen_set)[-10000:])

def load_whales():
    return load_json(WHALES_FILE, {"wallets": {}, "last_discovery": None})

def save_whales(data):
    save_json(WHALES_FILE, data)

def load_trade_log():
    return load_json(TRADE_LOG_FILE, {"trades": []})

def save_trade_log(data):
    data["trades"] = data["trades"][-5000:]  # Keep last 5000
    save_json(TRADE_LOG_FILE, data)

# ============================================================
# API CALLS
# ============================================================
def api_get(url, params=None):
    try:
        resp = httpx.get(url, params=params or {}, timeout=30)
        if resp.status_code == 200:
            data = resp.json()
            return data if isinstance(data, list) else data
        return None
    except Exception as e:
        return None

def get_activity(address, limit=30):
    data = api_get(f"{DATA_API}/activity", {"user": address, "type": "TRADE", "limit": limit})
    if isinstance(data, list):
        return data
    return []

def get_positions(address):
    data = api_get(f"{DATA_API}/positions", {"user": address})
    if isinstance(data, list):
        return data
    return []

def get_hot_markets():
    """Get highest volume active markets from Gamma API."""
    data = api_get(f"{GAMMA_API}/markets", {
        "active": "true",
        "closed": "false",
        "order": "volume24hr",
        "ascending": "false",
        "limit": 20
    })
    if isinstance(data, list):
        return data
    return []

def get_market_positions(condition_id):
    """Get who holds big positions in a specific market."""
    data = api_get(f"{DATA_API}/positions", {"market": condition_id})
    if isinstance(data, list):
        return data
    return []

# ============================================================
# AUTO-DISCOVERY: Find profitable wallets automatically
# ============================================================
def discover_whales_from_markets():
    """Scan top volume markets and find big position holders."""
    print("  [DISCOVERY] Scanning top markets for whale wallets...")
    
    markets = get_hot_markets()
    if not markets:
        print("  [DISCOVERY] Could not fetch markets")
        return {}
    
    print(f"  [DISCOVERY] Got {len(markets)} hot markets")
    wallet_data = {}
    
    for market in markets[:15]:
        condition_id = market.get("conditionId") or market.get("condition_id", "")
        question = market.get("question", "")[:50]
        
        if not condition_id:
            continue
        
        positions = get_market_positions(condition_id)
        
        for pos in positions:
            wallet = pos.get("proxyWallet", "")
            if not wallet or len(wallet) != 42:
                continue
            
            size = float(pos.get("size", 0) or 0)
            initial = float(pos.get("initialValue", 0) or 0)
            current = float(pos.get("currentValue", 0) or 0)
            pnl = float(pos.get("cashPnl", 0) or 0)
            
            if initial < 100:  # Skip tiny positions
                continue
            
            if wallet not in wallet_data:
                wallet_data[wallet] = {
                    "address": wallet,
                    "total_invested": 0,
                    "total_current": 0,
                    "total_pnl": 0,
                    "positions_found": 0,
                    "markets": []
                }
            
            w = wallet_data[wallet]
            w["total_invested"] += initial
            w["total_current"] += current
            w["total_pnl"] += pnl
            w["positions_found"] += 1
            w["markets"].append(question)
        
        time.sleep(API_DELAY)
    
    # Filter: only wallets with multiple positions and positive PnL
    good_wallets = {
        addr: data for addr, data in wallet_data.items()
        if data["positions_found"] >= 2 and data["total_pnl"] > 0
    }
    
    print(f"  [DISCOVERY] Found {len(good_wallets)} wallets with positive PnL across multiple markets")
    
    # Sort by PnL
    sorted_wallets = sorted(good_wallets.values(), key=lambda x: x["total_pnl"], reverse=True)
    for w in sorted_wallets[:5]:
        print(f"    {w['address'][:10]}... PnL: ${w['total_pnl']:,.0f} | Positions: {w['positions_found']} | Invested: ${w['total_invested']:,.0f}")
    
    return good_wallets

def run_discovery():
    """Full discovery cycle: find whales and merge with existing."""
    print(f"\n[{datetime.now()}] Running whale discovery...")
    
    whale_data = load_whales()
    existing = whale_data.get("wallets", {})
    
    # Add seed wallets if not already tracked
    for addr in SEED_WALLETS:
        if addr not in existing:
            existing[addr] = {
                "address": addr,
                "name": f"Seed-{addr[:6]}",
                "source": "seed",
                "discovered": str(datetime.now()),
                "score": 50,  # Default score for seeds
                "trades_tracked": 0,
                "wins": 0,
                "losses": 0,
                "total_volume": 0,
                "active": True
            }
    
    # Discover new whales from markets
    discovered = discover_whales_from_markets()
    
    new_count = 0
    for addr, data in discovered.items():
        if addr not in existing:
            existing[addr] = {
                "address": addr,
                "name": f"Auto-{addr[:6]}",
                "source": "discovery",
                "discovered": str(datetime.now()),
                "score": 30,  # Start with base score
                "trades_tracked": 0,
                "wins": 0,
                "losses": 0,
                "total_volume": 0,
                "total_pnl": data["total_pnl"],
                "positions_found": data["positions_found"],
                "active": True
            }
            new_count += 1
        else:
            # Update existing with new discovery data
            existing[addr]["total_pnl"] = data.get("total_pnl", existing[addr].get("total_pnl", 0))
            existing[addr]["positions_found"] = data.get("positions_found", 0)
    
    # Score all wallets
    for addr, w in existing.items():
        score = 0
        # PnL score (max 40 points)
        pnl = w.get("total_pnl", 0)
        if pnl > 10000: score += 40
        elif pnl > 1000: score += 30
        elif pnl > 100: score += 20
        elif pnl > 0: score += 10
        
        # Trade count score (max 30 points)
        trades = w.get("trades_tracked", 0)
        if trades > 50: score += 30
        elif trades > 20: score += 20
        elif trades > 5: score += 10
        
        # Win rate score (max 30 points)
        wins = w.get("wins", 0)
        losses = w.get("losses", 0)
        total = wins + losses
        if total >= 5:
            wr = wins / total
            if wr > 0.7: score += 30
            elif wr > 0.6: score += 25
            elif wr > 0.5: score += 15
            elif wr > 0.4: score += 5
        
        # Seed bonus
        if w.get("source") == "seed":
            score += 10
        
        w["score"] = score
    
    # Keep top 50 wallets by score
    sorted_wallets = sorted(existing.items(), key=lambda x: x[1].get("score", 0), reverse=True)
    top_wallets = dict(sorted_wallets[:50])
    
    whale_data["wallets"] = top_wallets
    whale_data["last_discovery"] = str(datetime.now())
    whale_data["total_tracked"] = len(top_wallets)
    save_whales(whale_data)
    
    if new_count > 0:
        msg = (
            f"Whale Discovery Complete\n\n"
            f"New wallets found: {new_count}\n"
            f"Total tracked: {len(top_wallets)}\n\n"
            f"Top 3 by score:\n"
        )
        for addr, w in list(top_wallets.items())[:3]:
            name = w.get("name", addr[:10])
            score = w.get("score", 0)
            pnl = w.get("total_pnl", 0)
            msg += f"  {name} | Score: {score} | PnL: ${pnl:,.0f}\n"
        
        send_alert(msg)
    
    print(f"  Discovery complete. Tracking {len(top_wallets)} wallets. {new_count} new.")

# ============================================================
# TRADE TRACKING & SCORING
# ============================================================
def track_trade_outcome(trade_data):
    """Log a trade and try to determine if it was a win."""
    log = load_trade_log()
    
    trade_entry = {
        "wallet": trade_data["address"],
        "name": trade_data["name"],
        "side": trade_data["side"],
        "outcome": trade_data["outcome"],
        "title": trade_data["title"],
        "price": trade_data["price"],
        "value": trade_data["value"],
        "timestamp": str(datetime.now()),
        "resolved": False,
        "won": None
    }
    log["trades"].append(trade_entry)
    save_trade_log(log)

def check_resolved_trades():
    """Check if any tracked trades have resolved and update win/loss."""
    log = load_trade_log()
    whale_data = load_whales()
    wallets = whale_data.get("wallets", {})
    
    updated = 0
    for trade in log["trades"]:
        if trade.get("resolved"):
            continue
        
        # Check if this market has resolved by looking at current positions
        wallet = trade.get("wallet", "")
        if not wallet:
            continue
        
        # A simple heuristic: if the trade is older than 7 days, 
        # check if the wallet still holds the position
        trade_time = trade.get("timestamp", "")
        if not trade_time:
            continue
        
        try:
            trade_dt = datetime.fromisoformat(trade_time)
        except:
            continue
        
        # Only check trades older than 1 day
        if datetime.now() - trade_dt < timedelta(days=1):
            continue
        
        # Check wallet's closed positions for this market
        positions = get_positions(wallet)
        for pos in positions:
            if pos.get("title", "")[:30] == trade.get("title", "")[:30]:
                pnl = float(pos.get("cashPnl", 0) or 0)
                if pnl != 0:
                    trade["resolved"] = True
                    trade["won"] = pnl > 0
                    
                    # Update wallet score
                    if wallet in wallets:
                        if pnl > 0:
                            wallets[wallet]["wins"] = wallets[wallet].get("wins", 0) + 1
                        else:
                            wallets[wallet]["losses"] = wallets[wallet].get("losses", 0) + 1
                    updated += 1
                break
        
        time.sleep(0.5)
    
    if updated > 0:
        save_trade_log(log)
        whale_data["wallets"] = wallets
        save_whales(whale_data)
        print(f"  [SCORING] Updated {updated} trade outcomes")

# ============================================================
# MAIN CHECK LOOP
# ============================================================
def check_whales():
    now = datetime.now()
    whale_data = load_whales()
    wallets = whale_data.get("wallets", {})
    
    if not wallets:
        print("  No wallets tracked yet. Running discovery first...")
        run_discovery()
        whale_data = load_whales()
        wallets = whale_data.get("wallets", {})
    
    # Sort by score, check top wallets
    sorted_wallets = sorted(wallets.items(), key=lambda x: x[1].get("score", 0), reverse=True)
    check_list = sorted_wallets[:20]  # Check top 20 by score
    
    print(f"\n[{now}] Checking top {len(check_list)} wallets (of {len(wallets)} tracked)...")
    
    seen = load_seen()
    new_trades = []
    active_count = 0
    
    for addr, whale in check_list:
        name = whale.get("name", addr[:10])
        score = whale.get("score", 0)
        
        trades = get_activity(addr)
        
        if trades:
            active_count += 1
        
        for trade in trades:
            tx = trade.get("transactionHash", "")
            if not tx or tx in seen:
                continue
            
            side = trade.get("side", "")
            size = float(trade.get("size", 0) or 0)
            price = float(trade.get("price", 0) or 0)
            usdc = float(trade.get("usdcSize", 0) or 0)
            title = trade.get("title", "Unknown")
            outcome = trade.get("outcome", "")
            
            value = usdc if usdc > 0 else (size * price)
            
            if value < MIN_TRADE_VALUE:
                seen.add(tx)
                continue
            
            trade_data = {
                "name": name,
                "address": addr,
                "score": score,
                "side": side,
                "outcome": outcome,
                "size": round(size, 2),
                "price": round(price, 4),
                "value": round(value, 2),
                "title": title,
                "tx": tx
            }
            new_trades.append(trade_data)
            seen.add(tx)
            
            # Update wallet trade count
            wallets[addr]["trades_tracked"] = wallets[addr].get("trades_tracked", 0) + 1
            wallets[addr]["total_volume"] = wallets[addr].get("total_volume", 0) + value
            
            # Log for outcome tracking
            track_trade_outcome(trade_data)
        
        time.sleep(API_DELAY)
    
    save_seen(seen)
    whale_data["wallets"] = wallets
    save_whales(whale_data)
    
    print(f"  Active: {active_count}/{len(check_list)} | New trades: {len(new_trades)}")
    
    if new_trades:
        new_trades.sort(key=lambda x: x["value"], reverse=True)
        
        for t in new_trades[:5]:
            wins = wallets.get(t["address"], {}).get("wins", 0)
            losses = wallets.get(t["address"], {}).get("losses", 0)
            total = wins + losses
            wr_text = f"{wins}/{total} wins" if total > 0 else "New tracker"
            
            if t["value"] >= 10000:
                conviction = "HIGH"
            elif t["value"] >= 1000:
                conviction = "MED"
            else:
                conviction = "STD"
            
            action = "BOUGHT" if t["side"] == "BUY" else "SOLD"
            
            msg = (
                f"{'='*25}\n"
                f"WHALE ALERT | {t['name']}\n"
                f"Score: {t['score']}/100 | {wr_text}\n"
                f"{'='*25}\n\n"
                f"{action} {t['outcome']}\n"
                f"Market: {t['title'][:65]}\n\n"
                f"Price: ${t['price']:.2f}\n"
                f"Size: {t['size']:,.0f} shares\n"
                f"Value: ${t['value']:,.0f}\n"
                f"Conviction: {conviction}"
            )
            send_alert(msg)
            time.sleep(0.3)
        
        # Summary
        total_val = sum(t["value"] for t in new_trades)
        send_alert(f"{len(new_trades)} whale trades totaling ${total_val:,.0f}")

def daily_report():
    """Automated daily report."""
    whale_data = load_whales()
    wallets = whale_data.get("wallets", {})
    
    sorted_w = sorted(wallets.items(), key=lambda x: x[1].get("score", 0), reverse=True)
    
    msg = "DAILY WHALE REPORT\n\n"
    msg += f"Wallets tracked: {len(wallets)}\n\n"
    msg += "Top 10 by score:\n"
    
    for addr, w in sorted_w[:10]:
        name = w.get("name", addr[:8])
        score = w.get("score", 0)
        wins = w.get("wins", 0)
        losses = w.get("losses", 0)
        total = wins + losses
        wr = f"{(wins/total*100):.0f}%" if total > 0 else "N/A"
        vol = w.get("total_volume", 0)
        
        msg += f"\n{name} | Score: {score}\n"
        msg += f"  WR: {wr} ({wins}W/{losses}L) | Vol: ${vol:,.0f}\n"
    
    send_alert(msg[:3500])

if __name__ == "__main__":
    print("=" * 40)
    print("  POLYMARKET WHALE TRACKER")
    print("  Fully Autonomous Mode")
    print("=" * 40)
    print()
    print("Features:")
    print("  - Auto-discovers profitable wallets")
    print("  - Tracks trade outcomes & win rates")
    print("  - Scores wallets (0-100)")
    print("  - Professional Telegram alerts")
    print("  - Daily summary reports")
    print()
    
    # Initial discovery + check
    run_discovery()
    time.sleep(2)
    check_whales()
    
    # Schedule
    schedule.every(5).minutes.do(check_whales)
    schedule.every(6).hours.do(run_discovery)
    schedule.every(12).hours.do(check_resolved_trades)
    schedule.every().day.at("09:00").do(daily_report)
    
    print("\n" + "=" * 40)
    print("  RUNNING AUTONOMOUSLY")
    print("  Trades: every 5 min")
    print("  Discovery: every 6 hours")
    print("  Scoring: every 12 hours")
    print("  Daily report: 09:00 UTC")
    print("=" * 40)
    
    while True:
        schedule.run_pending()
        time.sleep(30)
