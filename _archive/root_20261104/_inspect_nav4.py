import os,time,sys
os.environ['QT_QPA_PLATFORM']='offscreen'
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QFontDatabase
from qfluentwidgets import NavigationWidget
from ui.main_ui import MainWindow,Widget
from ui.auto_reply_ui import AutoReplyUI
from ui.theme import apply_theme
class Preview(MainWindow):
 def lazy_load_views(self):
  self.monitor_view=AutoReplyUI(self)
  for attr,title in [('customer_workspace_view','客户工作台'),('review_recovery_view','评价恢复'),('compensation_policy_view','补偿策略'),('auto_reply_policy_view','自动回复策略'),('keyword_manager_view','关键词管理'),('user_manager_view','账号管理'),('knowledge_view','知识库'),('chat_learning_view','聊天学习'),('settingInterface','设置')]: setattr(self,attr,Widget(title,self))
  self.initNavigation()
app=QApplication([]); QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc'); apply_theme(app); w=Preview(); w.showNormal(); w.resize(1536,1024)
for _ in range(20): app.processEvents(); time.sleep(.05)
lines=['panel children']
for x in w.navigationInterface.panel.findChildren(NavigationWidget):
 lines.append(f'{type(x).__name__} hasItem={hasattr(x,"itemWidget")} marked={getattr(getattr(x,"itemWidget",None),"_vutide_sidebar_paint",None)} selected={x.isSelected} size={x.size()}')
open('nav_inspect.txt','w',encoding='utf8').write('\n'.join(lines)); print('\n'.join(lines)); sys.stdout.flush()
