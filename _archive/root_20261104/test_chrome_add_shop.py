"""测试添加店铺的 Chrome 启动/隐藏功能。"""
import sys
import os
import time

sys.path.insert(0, os.path.dirname(__file__))

from core.chrome_manager import ChromeManager


def test():
    print("=" * 50)
    print("测试添加店铺 Chrome 功能")
    print("=" * 50)

    # 用一个测试店铺 ID
    shop_id = "test_shop_001"
    print(f"\n1. 创建 ChromeManager，shop_id={shop_id}")
    mgr = ChromeManager(shop_id=shop_id)
    print(f"   端口: {mgr.cdp_port}")
    print(f"   用户目录: {mgr._user_data_dir}")

    print(f"\n2. 检查是否已在运行...")
    running = mgr.is_running()
    print(f"   运行状态: {running}")

    if not running:
        print(f"\n3. 启动 Chrome（显示窗口）...")
        ok = mgr.start(headless=False)
        print(f"   启动结果: {ok}")
        time.sleep(3)
    else:
        print("   已经在运行，跳过启动")

    print(f"\n4. 再次检查运行状态...")
    running = mgr.is_running()
    print(f"   运行状态: {running}")

    print(f"\n5. 等待 5 秒...")
    time.sleep(5)

    print(f"\n6. 隐藏 Chrome 窗口...")
    mgr.hide_window()
    print("   已隐藏")

    print(f"\n7. 等待 2 秒...")
    time.sleep(2)

    print(f"\n8. 测试完成！")
    print("   你应该看到 Chrome 窗口先弹出来，然后被隐藏了")
    print("=" * 50)


if __name__ == "__main__":
    test()
