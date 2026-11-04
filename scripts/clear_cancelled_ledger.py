# -*- coding: utf-8 -*-
import sqlite3, os
base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
db = os.path.join(base, "runtime", "reception_auto_reply.sqlite3")
c = sqlite3.connect(db)
c.execute("DELETE FROM reception_messages WHERE status='CANCELLED'")
c.commit()
print("cleared", c.total_changes)
for row in c.execute("SELECT status, COUNT(*) FROM reception_messages GROUP BY status ORDER BY COUNT(*) DESC"):
    print(row)
c.close()
