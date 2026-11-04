import os,time
os.environ['QT_QPA_PLATFORM']='offscreen'
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QFontDatabase
from ui.main_ui import MainWindow, Widget
from ui.auto_reply_ui import AutoReplyUI
from ui.theme import apply_theme
class Preview(MainWindow):
    def lazy_load_views(self):
        self.monitor_view=AutoReplyUI(self)
        for attr,title in [('customer_workspace_view','客户工作台'),('review_recovery_view','评价恢复'),('compensation_policy_view','补偿策略'),('auto_reply_policy_view','自动回复策略'),('keyword_manager_view','关键词管理'),('user_manager_view','账号管理'),('knowledge_view','知识库'),('chat_learning_view','聊天学习'),('settingInterface','设置')]: setattr(self,attr,Widget(title,self))
        self.initNavigation()
app=QApplication([])
QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc')
apply_theme(app)
w=Preview(); w.showNormal(); w.resize(1536,1024)
for _ in range(20): app.processEvents(); time.sleep(.05)
w.grab().save('main_sidebar_reference_preview_new.png')
print('saved',w.navigationInterface.size(),w.navigationInterface.panel.size(),flush=True)
app.quit()
