import sys
import time
import json
import httpx
import schedule
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from shared.notifier import send_alert
from shared.ai_client import ask_ai

POLYMARKET_API = "https://clob.polymarket.com"

def get_active_markets():
    try:
        all_markets = []
        next_cursor = None
        for _ in range(10):
            params = {"active": "true"}
            if next_cursor:
                params["next_cursor"] = next_cursor
            resp = httpx.get(f"{POLYMARKET_API}/markets", params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                markets = data.get("data", [])
                next_cursor = data.get("next_cursor")
            elif isinstance(data, list):
                markets = data
                next_cursor = None
            else:
                break
            all_markets.extend(markets)
            if not next_cursor or next_cursor == "LTE=":
                break
        return all_markets
    except Exception as e:
        print(f"Error fetching markets: {e}")
        return []

def find_opportunities(markets):
    opportunities = []
    skipped_closed = 0
    skipped_dead = 0
    skipped_no_tokens = 0
    checked = 0

    for market in markets:
        if not isinstance(market, dict):
            continue

        # Only skip if explicitly closed AND archived
        if market.get("closed", False) and market.get("archived", False):
            skipped_closed += 1
            continue

        tokens = market.get("tokens", [])
        if len(tokens) != 2:
            skipped_no_tokens += 1
            continue

        try:
            yes_price = float(tokens[0].get("price", 0) or 0)
            no_price = float(tokens[1].get("price", 0) or 0)
        except (ValueError, TypeError):
            continue

        checked += 1

        # Skip dead prices
        if yes_price >= 0.99 and no_price >= 0.99:
            skipped_dead += 1
            continue
        if yes_price <= 0.01 and no_price <= 0.01:
            skipped_dead += 1
            continue
        if yes_price == 0 or no_price == 0:
            skipped_dead += 1
            continue

        total = yes_price + no_price
        spread = abs(1.0 - total)

        # Flag spreads between 2% and 40%
        if 0.02 < spread < 0.40:
            opportunities.append({
                "question": market.get("question", "Unknown"),
                "yes_price": yes_price,
                "no_price": no_price,
                "total": round(total, 4),
                "spread": round(spread, 4),
                "spread_pct": round(spread * 100, 2),
            })

    print(f"  Checked prices: {checked} | Skipped closed: {skipped_closed} | Dead prices: {skipped_dead} | No tokens: {skipped_no_tokens}")
    opportunities.sort(key=lambda x: x["spread"], reverse=True)
    return opportunities

def analyze_with_ai(opportunities):
    if not opportunities:
        return "No opportunities found."
    top_3 = opportunities[:3]
    prompt = f"""These Polymarket markets have YES+NO prices that don't sum to $1:

{json.dumps(top_3, indent=2)}

For each in 2 sentences: real opportunity or data issue? What's the risk? Keep total under 400 chars."""

    return ask_ai(prompt, system="Prediction markets analyst. Ultra concise.", use_cache=False, max_tokens=300)

def run_scan():
    now = datetime.now()
    print(f"\n[{now}] Scanning Polymarket...")

    markets = get_active_markets()
    print(f"  Total markets fetched: {len(markets)}")

    opportunities = find_opportunities(markets)
    print(f"  Opportunities: {len(opportunities)}")

    if opportunities:
        try:
            analysis = analyze_with_ai(opportunities)
        except Exception as e:
            analysis = f"AI unavailable: {e}"

        for i, opp in enumerate(opportunities[:3]):
            msg = (
                f"#{i+1} Polymarket Alert\n"
                f"Q: {opp['question'][:80]}\n"
                f"YES: ${opp['yes_price']} | NO: ${opp['no_price']}\n"
                f"Spread: {opp['spread_pct']}%"
            )
            send_alert(msg)

        if analysis:
            send_alert(f"AI Analysis:\n{analysis[:800]}")

        log_file = Path(__file__).parent.parent.parent / "logs" / "polymarket.log"
        with open(log_file, "a") as f:
            f.write(f"\n{'='*60}\n[{now}]\n")
            f.write(f"Markets: {len(markets)} | Opps: {len(opportunities)}\n")
            f.write(json.dumps(opportunities[:5], indent=2))
            f.write(f"\nAI: {analysis}\n")
    else:
        print("  No opportunities this round.")

if __name__ == "__main__":
    print("Polymarket Scanner v3")
    print("Running initial scan...\n")
    run_scan()

    schedule.every(15).minutes.do(run_scan)

    print("\nRunning every 15 min. Ctrl+C to stop.")
    while True:
        schedule.run_pending()
        time.sleep(60)
