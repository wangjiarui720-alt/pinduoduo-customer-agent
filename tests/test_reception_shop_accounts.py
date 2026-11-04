import unittest

from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from database.models import Base, Channel, Shop, Account, ProductKnowledge, CustomerServiceKnowledge, ChatRecord, MessageInbox
from core.reception_shop_accounts import forget_pdd_login


REFERENCE = {"channel_name": "pinduoduo", "shop_id": "official-shop", "user_id": "official-user", "username": "display name"}


class ForgetLoginTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)
        with self.sessions() as session, session.begin():
            pdd, other = Channel(channel_name="pinduoduo"), Channel(channel_name="douyin")
            session.add_all([pdd, other])
            session.flush()
            shop = Shop(channel_id=pdd.id, shop_id="official-shop", shop_name="Knowledge anchor")
            other_shop = Shop(channel_id=other.id, shop_id="official-shop", shop_name="Other platform")
            session.add_all([shop, other_shop])
            session.flush()
            self.shop_id = shop.id
            session.add_all([
                Account(shop_id=shop.id, user_id="official-user", username="same", password="test-password", cookies="private-cookie", status=1),
                Account(shop_id=shop.id, user_id="another-user", username="same", password="another", cookies="other-cookie", status=1),
                Account(shop_id=other_shop.id, user_id="official-user", username="same", password="other-platform", cookies="different-platform", status=1),
                ProductKnowledge(shop_id=shop.id, goods_id=1, goods_name="retained product", extracted_content="retained facts"),
                CustomerServiceKnowledge(shop_id=shop.id, title="retained rule", content="retained instructions"),
                ChatRecord(shop_key="official-shop", customer_uid="buyer", role="customer", content="retained history"),
                MessageInbox(channel="pinduoduo", shop_id="official-shop", buyer_id="buyer", platform_message_id="official-message", message_content="retained inbox"),
            ])

    def count(self, model):
        with self.sessions() as session:
            return session.scalar(select(func.count()).select_from(model))

    def forget(self, reference=REFERENCE):
        return forget_pdd_login(reference, session_factory=self.sessions)

    def test_exact_account_deleted_but_other_accounts_and_all_knowledge_history_remain(self):
        self.assertTrue(self.forget())
        self.assertEqual(self.count(Account), 2)
        self.assertEqual(self.count(Shop), 2)
        for model in (ProductKnowledge, CustomerServiceKnowledge, ChatRecord, MessageInbox):
            self.assertEqual(self.count(model), 1)
        with self.sessions() as session:
            self.assertIsNotNone(session.get(Shop, self.shop_id))
            self.assertEqual({row.password for row in session.scalars(select(Account)).all()}, {"another", "other-platform"})

    def test_repeat_forget_and_missing_official_identity_are_idempotent(self):
        self.assertTrue(self.forget())
        self.assertTrue(self.forget())
        self.assertTrue(self.forget(dict(REFERENCE, user_id="missing-user")))
        self.assertEqual(self.count(Account), 2)

    def test_username_never_selects_or_deletes_an_account(self):
        self.assertTrue(self.forget(dict(REFERENCE, username="different display name")))
        self.assertEqual(self.count(Account), 2)

    def test_wrong_platform_missing_ids_or_credential_payload_fail_closed(self):
        for reference in (None, {}, "name", dict(REFERENCE, channel_name="douyin"),
                          dict(REFERENCE, user_id=""), dict(REFERENCE, shop_id=True),
                          dict(REFERENCE, cookies="private-cookie")):
            self.assertFalse(self.forget(reference))
        self.assertEqual(self.count(Account), 3)

    def test_ambiguous_same_official_account_is_not_deleted(self):
        with self.sessions() as session, session.begin():
            session.add(Account(shop_id=self.shop_id, user_id="official-user", username="duplicate", password="", cookies="duplicate"))
        self.assertFalse(self.forget())
        self.assertEqual(self.count(Account), 4)

    def test_ambiguous_shop_anchor_is_not_deleted(self):
        with self.sessions() as session, session.begin():
            old = session.get(Shop, self.shop_id)
            session.add(Shop(channel_id=old.channel_id, shop_id=old.shop_id, shop_name="duplicate anchor"))
        self.assertFalse(self.forget())
        self.assertEqual(self.count(Account), 3)

    def test_missing_platform_or_shop_is_already_forgotten(self):
        self.assertTrue(self.forget(dict(REFERENCE, shop_id="missing-shop")))
        empty_engine = create_engine("sqlite:///:memory:")
        try:
            Base.metadata.create_all(empty_engine)
            self.assertTrue(forget_pdd_login(REFERENCE, session_factory=sessionmaker(bind=empty_engine)))
        finally:
            empty_engine.dispose()

    def test_database_exception_returns_false_without_private_error_text(self):
        def factory():
            raise RuntimeError("private-cookie test-password")
        self.assertFalse(forget_pdd_login(REFERENCE, session_factory=factory))
        self.assertEqual(self.count(Account), 3)


if __name__ == "__main__":
    unittest.main()
