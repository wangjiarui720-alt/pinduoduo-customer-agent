"""会话级人工接管（暂停自动回复）状态共享逻辑测试。"""

from core import conversation_pause


def setup_function(_):
    conversation_pause.clear()


def test_pause_and_resume():
    assert conversation_pause.is_paused("shop1", "buyer1") is False
    conversation_pause.pause_conversation("shop1", "buyer1")
    assert conversation_pause.is_paused("shop1", "buyer1") is True
    conversation_pause.resume_conversation("shop1", "buyer1")
    assert conversation_pause.is_paused("shop1", "buyer1") is False


def test_toggle_returns_new_state():
    first = conversation_pause.toggle("shop1", "buyer1")
    assert first is True
    assert conversation_pause.is_paused("shop1", "buyer1") is True
    second = conversation_pause.toggle("shop1", "buyer1")
    assert second is False
    assert conversation_pause.is_paused("shop1", "buyer1") is False


def test_conversation_id_isolated():
    conversation_pause.pause_conversation("shop1", "buyer1", "convA")
    assert conversation_pause.is_paused("shop1", "buyer1", "convA") is True
    # 同买家不同会话不受影响
    assert conversation_pause.is_paused("shop1", "buyer1", "convB") is False


def test_normalizes_string_types():
    conversation_pause.pause_conversation(1001, 2002)
    assert conversation_pause.is_paused("1001", "2002") is True


def test_different_shop_buyer_independent():
    conversation_pause.pause_conversation("shop1", "buyer1")
    assert conversation_pause.is_paused("shop2", "buyer1") is False
    assert conversation_pause.is_paused("shop1", "buyer2") is False
