import os, sys
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")
sys.path.insert(0, str(root)); os.chdir(root)
from database.db_manager import db_manager
ok = db_manager.delete_account('pinduoduo', '965057479', '189747403')
print('delete_account', ok)