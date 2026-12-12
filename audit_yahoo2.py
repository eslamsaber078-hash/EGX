import os
import sys
sys.path.insert(0, r'E:\boot\backend')
os.environ['DATABASE_URL'] = 'postgresql://postgres:postgres@localhost:5433/egx'

from app.data_providers.universe import UNIVERSE
from app.data_providers.yahoo import YahooProvider
from app.database.session import SessionLocal
from sqlalchemy import text

# Extract symbols from UNIVERSE
universe_symbols = [s[0] for s in UNIVERSE]
universe_names = {s[0]: (s[1], s[2], s[3], s[4]) for s in UNIVERSE}

print(f"Total symbols in universe: {len(universe_symbols)}")

# Initialize Yahoo provider and check what it lists
provider = YahooProvider()
yahoo_listed = provider.list_stocks()
yahoo_symbols = set([s.symbol for s in yahoo_listed])
universe_set = set(universe_symbols)

print(f"\nYahoo lists {len(yahoo_listed)} stocks:")
for s in yahoo_listed:
    name_en, name_ar, sector, sector_ar = universe_names[s.symbol]
    print(f"  {s.symbol}: {name_en} ({sector})")

covered = universe_set & yahoo_symbols
missing = universe_set - yahoo_symbols

print(f"\nUniverse symbols: {len(universe_set)}")
print(f"Covered by Yahoo (listed): {len(covered)}")
print(f"Missing from Yahoo (not listed): {len(missing)}")

if missing:
    print("\nMissing symbols (from _UNSUPPORTED):")
    for m in sorted(missing):
        name_en, name_ar, sector, sector_ar = universe_names[m]
        print(f"  {m}: {name_en} ({sector})")

# Check database stocks vs universe
print("\n=== Database vs Universe ===")
db = SessionLocal()
try:
    db_symbols = db.execute(text("SELECT symbol FROM stocks ORDER BY symbol")).all()
    db_symbol_set = set([s[0] for s in db_symbols])
    print(f"Database stocks: {len(db_symbol_set)}")
    print(f"Universe symbols: {len(universe_set)}")
    
    in_db_not_universe = db_symbol_set - universe_set
    in_universe_not_db = universe_set - db_symbol_set
    
    print(f"In DB but not universe: {len(in_db_not_universe)}")
    if in_db_not_universe:
        for s in sorted(in_db_not_universe):
            print(f"  {s}")
    
    print(f"In universe but not DB: {len(in_universe_not_db)}")
    if in_universe_not_db:
        for s in sorted(in_universe_not_db):
            name_en, name_ar, sector, sector_ar = universe_names[s]
            print(f"  {s}: {name_en} ({sector})")
finally:
    db.close()

# Check DB stocks vs Yahoo listed
print("\n=== Database vs Yahoo Listed ===")
in_db_not_yahoo = db_symbol_set - yahoo_symbols
in_yahoo_not_db = yahoo_symbols - db_symbol_set

print(f"In DB but not Yahoo listed: {len(in_db_not_yahoo)}")
if in_db_not_yahoo:
    for s in sorted(in_db_not_yahoo):
        print(f"  {s}")

print(f"In Yahoo listed but not DB: {len(in_yahoo_not_db)}")
if in_yahoo_not_db:
    for s in sorted(in_yahoo_not_db):
        name_en, name_ar, sector, sector_ar = universe_names[s]
        print(f"  {s}: {name_en} ({sector})")

print("\n=== Done ===")