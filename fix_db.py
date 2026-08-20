import sqlite3
import os

db_path = "data/stock_analysis.db"
if os.path.exists(db_path):
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    try:
        cursor.execute("ALTER TABLE locked_stocks ADD COLUMN custom_stop_pct FLOAT;")
        print("Added custom_stop_pct")
    except Exception as e:
        print("custom_stop_pct:", e)
        
    try:
        cursor.execute("ALTER TABLE locked_stocks ADD COLUMN custom_take_profit_pct FLOAT;")
        print("Added custom_take_profit_pct")
    except Exception as e:
        print("custom_take_profit_pct:", e)
        
    conn.commit()
    conn.close()
else:
    print("DB not found at", db_path)
