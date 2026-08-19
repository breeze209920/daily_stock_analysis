# -*- coding: utf-8 -*-
"""One-time script to retroactively sync all Watchlist items to the Virtual Portfolio Account."""

import os
import sys

# Add parent directory to path so we can import src
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.services.watchlist_service import WatchlistService
from src.services.watchlist_sync import WatchlistSyncService


def main():
    print("Starting Watchlist synchronization...")
    watchlist_svc = WatchlistService()
    items = watchlist_svc.list_all()
    
    sync_svc = WatchlistSyncService()
    account_id = sync_svc._ensure_virtual_account()
    print(f"Virtual Account ID ensured: {account_id}")
    
    count = 0
    # Sync SQLite Watchlist
    for item in items:
        symbol = item['symbol']
        buy_price = item.get('buy_price')
        sync_svc.sync_upsert(symbol, buy_price=buy_price)
        count += 1
        
    # Sync system config watchlist
    from src.services.system_config_service import SystemConfigService
    sys_config_svc = SystemConfigService()
    config = sys_config_svc.get_config(include_schema=False)
    sys_watchlist = config.get("stock_list", "").split(",")
    for symbol in sys_watchlist:
        symbol = symbol.strip()
        if symbol:
            sync_svc.sync_upsert(symbol)
            count += 1

    print(f"Successfully synchronized {count} Watchlist items to the Virtual Portfolio Account.")

if __name__ == "__main__":
    main()
