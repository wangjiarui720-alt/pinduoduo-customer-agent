import os, sys
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")
sys.path.insert(0, str(root)); os.chdir(root)
from database.db_manager import db_manager
rows = db_manager.get_all_accounts_with_details()
for r in rows:
    print(r)