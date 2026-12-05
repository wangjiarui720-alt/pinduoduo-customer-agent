"""Unanswered questions and confirmed staff answers in the shared business database."""
from __future__ import annotations

import time

from core.customer_query import is_test_only_note


_SCHEMA = """CREATE TABLE IF NOT EXISTS reception_followup_v1 (
    case_key TEXT PRIMARY KEY, platform TEXT NOT NULL, shop_id TEXT NOT NULL,
    operator_id TEXT NOT NULL, buyer_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
    source_id TEXT NOT NULL, source_kind TEXT NOT NULL, question TEXT NOT NULL, goods_id TEXT NOT NULL,
    reason TEXT NOT NULL, fallback TEXT NOT NULL, delivery TEXT NOT NULL,
    fallback_id TEXT NOT NULL DEFAULT '', created REAL NOT NULL,
    human_id TEXT NOT NULL DEFAULT '', human_text TEXT NOT NULL DEFAULT '',
    learned_question TEXT NOT NULL DEFAULT '', handled REAL,
    retry_after REAL NOT NULL DEFAULT 0,
    recheck_text TEXT NOT NULL DEFAULT ''
)"""
REASON_LABELS = {"buyer_video": "买家发来视频，需要人工查看", "image_no_text": "图片未识别出文字",
                 "opaque_media": "买家发来需要人工查看的附件",
                 "answer_unclear": "咨询内容需要人工核实", "generation_unavailable": "AI 未能生成有效答复",
                 "after_sales_consultation": "售后咨询需人工核实"}
_DELIVERY = {"PENDING", "SENT", "SENT_UNVERIFIED", "ANSWER_PRESENT", "CANCELLED"}
_SCOPE = ("platform", "shop_id", "operator_id", "buyer_id", "conversation_id", "source_id")


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and value == value.strip() and not any(ord(c) < 32 for c in value)


def _question(text):
    return isinstance(text, str) and bool(text.strip()) and not (text.startswith("[") and text.endswith("]"))


class ReceptionFollowups:
    def __init__(self, session_factory):
        self.sessions = session_factory
        self._ready = False

    @staticmethod
    def _ensure_column(connection, table, column, ddl):
        # CREATE TABLE IF NOT EXISTS 不会给已存在的旧表补列；运行中的实例
        # 是旧 schema（缺 retry_after），必须显式 ALTER 迁移，否则 record/
        # retryable 对缺失列会静默失败，二次复核永远不生效。
        names = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
        if column not in names:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {ddl}")

    def _ensure(self):
        if not self._ready and self.sessions is not None:
            with self.sessions() as db:
                connection = db.connection()
                connection.exec_driver_sql(_SCHEMA)
                self._ensure_column(connection, "reception_followup_v1", "retry_after",
                                    "retry_after REAL NOT NULL DEFAULT 0")
                self._ensure_column(connection, "reception_followup_v1", "recheck_text",
                                    "recheck_text TEXT NOT NULL DEFAULT ''")
                connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS reception_followup_pending ON reception_followup_v1 (handled,platform,shop_id,operator_id,created)")
                connection.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS reception_followup_human ON reception_followup_v1 (platform,shop_id,conversation_id,human_id) WHERE human_id != ''")
                db.commit()
            self._ready = True

    def record(self, reservation, delivery, outgoing_id="", retry_after=0.0):
        if self.sessions is None:
            return False
        job, reason = reservation.job, reservation.followup_reason
        snap = job.snapshot
        fields = (snap.platform, snap.shop_id, snap.operator_id, snap.customer_uid, snap.conversation_id, snap.message_id)
        if (snap.identity_verified is not True or snap.platform not in {"pinduoduo", "douyin"}
                or not all(_identifier(value) for value in (*fields, job.message_key))
                or reason not in REASON_LABELS or delivery not in _DELIVERY
                or (outgoing_id and (delivery != "SENT" or not _identifier(outgoing_id)))):
            return False
        self._ensure()
        with self.sessions() as db:
            connection = db.connection()
            connection.exec_driver_sql("INSERT OR IGNORE INTO reception_followup_v1 "
                "(case_key,platform,shop_id,operator_id,buyer_id,conversation_id,source_id,source_kind,question,goods_id,reason,fallback,delivery,created) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (job.message_key, *fields, snap.source_kind, snap.source_text[:12000],
                snap.goods_id or "", reason, reservation.candidate_text, delivery, time.time()))
            connection.exec_driver_sql("UPDATE reception_followup_v1 SET delivery=?,fallback_id=CASE WHEN ?!='' THEN ? ELSE fallback_id END "
                "WHERE case_key=? AND platform=? AND shop_id=? AND operator_id=? AND buyer_id=? AND conversation_id=? AND source_id=? "
                "AND handled IS NULL AND (delivery='PENDING' OR (delivery='SENT_UNVERIFIED' AND ?='SENT'))",
                (delivery, outgoing_id, outgoing_id, job.message_key, *fields, delivery))
            if retry_after > 0:
                connection.exec_driver_sql("UPDATE reception_followup_v1 SET retry_after=? "
                    "WHERE case_key=? AND handled IS NULL", (retry_after, job.message_key))
            db.commit()
        return True

    def retryable(self, now):
        """Cases whose fallback was sent and are due for a one-shot re-understand.

        Only technical-failure fallbacks carry a retry_after marker (set by the
        caller); handled or non-marked cases never appear here.
        """
        if self.sessions is None:
            return []
        self._ensure()
        with self.sessions() as db:
            con = db.connection()
            rows = [dict(row) for row in con.exec_driver_sql(
                "SELECT * FROM reception_followup_v1 WHERE handled IS NULL AND retry_after > 0 "
                "AND retry_after <= ? AND delivery IN ('SENT','ANSWER_PRESENT') ORDER BY retry_after,case_key",
                (now,)).mappings()]
        return rows

    def mark_retried(self, key, *, handled=False):
        """Clear the retry marker after one attempt; optionally close the case."""
        if self.sessions is None:
            return False
        self._ensure()
        with self.sessions() as db:
            connection = db.connection()
            if handled:
                changed = connection.exec_driver_sql(
                    "UPDATE reception_followup_v1 SET retry_after=0, handled=? WHERE case_key=? AND handled IS NULL",
                    (time.time(), key))
            else:
                changed = connection.exec_driver_sql(
                    "UPDATE reception_followup_v1 SET retry_after=0 WHERE case_key=? AND handled IS NULL", (key,))
            db.commit()
            return changed.rowcount > 0

    def store_recheck_text(self, key, text):
        """二次复核重理解成功后的答案暂存；仅未处理且首次写入才生效。"""
        if self.sessions is None or not isinstance(text, str) or not 0 < len(text.strip()) <= 8000:
            return False
        self._ensure()
        with self.sessions() as db:
            changed = db.connection().exec_driver_sql(
                "UPDATE reception_followup_v1 SET recheck_text=? WHERE case_key=? AND handled IS NULL AND recheck_text=''",
                (text.strip(), key))
            db.commit()
            return changed.rowcount > 0

    def recheck_ready(self):
        """重理解答案已就绪、等待自动补发的单例（仍未人工处理）。"""
        if self.sessions is None:
            return []
        self._ensure()
        with self.sessions() as db:
            rows = [dict(row) for row in db.connection().exec_driver_sql(
                "SELECT * FROM reception_followup_v1 WHERE handled IS NULL AND recheck_text!='' "
                "AND delivery IN ('SENT','ANSWER_PRESENT') ORDER BY created,case_key").mappings()]
        return rows

    def mark_recheck_sent(self, key, outgoing_id, text):
        """自动补发成功后标记处理（AI 回复，不入学习库）。"""
        if self.sessions is None or not _identifier(outgoing_id) or not isinstance(text, str) or not text.strip():
            return False
        self._ensure()
        with self.sessions() as db:
            changed = db.connection().exec_driver_sql(
                "UPDATE reception_followup_v1 SET human_id=?,human_text=?,handled=? WHERE case_key=? AND handled IS NULL",
                (outgoing_id, text.strip(), time.time(), key))
            db.commit()
            return changed.rowcount > 0

    def pending(self, outcome_reader=None):
        if self.sessions is None:
            return []
        self._ensure()
        with self.sessions() as db:
            con = db.connection()
            rows = [dict(row) for row in con.exec_driver_sql(
                "SELECT case_key,platform,shop_id,operator_id,buyer_id,conversation_id,source_id,reason,delivery,created "
                "FROM reception_followup_v1 WHERE handled IS NULL ORDER BY created,case_key").mappings()]
        unsettled = [r for r in rows if r["delivery"] in ("PENDING", "SENT_UNVERIFIED", "CANCELLED")]
        if unsettled and callable(outcome_reader):
            updates = outcome_reader([r["case_key"] for r in unsettled])
            with self.sessions() as db:
                for row in unsettled:
                    status = updates.get(row["case_key"])
                    if status in _DELIVERY and status != row["delivery"]:
                        changed = db.connection().exec_driver_sql("UPDATE reception_followup_v1 SET delivery=? WHERE case_key=? "
                            "AND delivery=? AND handled IS NULL", (status, row["case_key"], row["delivery"]))
                        if changed.rowcount:
                            row["delivery"] = status
                db.commit()
        return rows

    def get(self, key):
        if self.sessions is None:
            return None
        self._ensure()
        with self.sessions() as db:
            row = db.connection().exec_driver_sql("SELECT * FROM reception_followup_v1 WHERE case_key=? AND handled IS NULL", (key,)).mappings().first()
            return dict(row) if row is not None else None

    def describe(self, target, text):
        if self.sessions is None or not isinstance(text, str) or len(text) > 500:
            return False
        self._ensure()
        with self.sessions() as db:
            changed = db.connection().exec_driver_sql("UPDATE reception_followup_v1 SET learned_question=? WHERE case_key=? "
                "AND platform=? AND shop_id=? AND operator_id=? AND buyer_id=? AND conversation_id=? AND source_id=? AND handled IS NULL",
                (text.strip(), target["case_key"], *(target[name] for name in _SCOPE)))
            db.commit()
            return changed.rowcount == 1

    def finish(self, target, *, outgoing_id, reply, question="", use_original_question=True):
        """Called only after an actual staff send gesture and matching new platform outbound."""
        if self.sessions is None or not _identifier(outgoing_id) or not isinstance(reply, str) or not 0 < len(reply.strip()) <= 8000:
            return False
        key = target["case_key"]
        self._ensure()
        from core.reception_chat_record_bridge import _INGEST_TABLE_SQL, _ensure_platform_columns
        from database.models import Base, ChatRecord
        with self.sessions() as db:
            con = db.connection()
            row = con.exec_driver_sql("SELECT * FROM reception_followup_v1 WHERE case_key=? AND handled IS NULL", (key,)).mappings().first()
            if (row is None or any(row[name] != target.get(name) for name in _SCOPE) or outgoing_id in (row["source_id"], row["fallback_id"])
                    or reply.strip() == row["fallback"].strip()):
                return False
            learned = next((text for text in (row["learned_question"], question,
                row["question"] if use_original_question and row["source_kind"] == "text" else "") if _question(text)), "")
            test_only = is_test_only_note(learned)
            if test_only:
                learned = ""
            Base.metadata.create_all(bind=con)
            con.exec_driver_sql(_INGEST_TABLE_SQL)
            _ensure_platform_columns(con)
            if con.exec_driver_sql("SELECT 1 FROM reception_ingest_v1 WHERE message_key=? AND role='native_ai_out' AND platform=?",
                                   (outgoing_id, row["platform"])).first():
                return False
            saved = con.exec_driver_sql("UPDATE OR IGNORE reception_followup_v1 SET human_id=?,human_text=?,learned_question=?,handled=? "
                "WHERE case_key=? AND handled IS NULL", (outgoing_id, reply.strip(), learned[:2000], time.time(), key))
            if saved.rowcount != 1:
                return False
            # The Douyin chat collector may already have written this same staff message.
            seen = con.exec_driver_sql("INSERT OR IGNORE INTO reception_ingest_v1 (message_key,role,platform) VALUES (?,'assistant',?)",
                                       (outgoing_id, row["platform"])).rowcount
            if test_only:
                # The platform collector may have saved either message before the reminder was opened.
                for role, source, body in (("customer", key, row["question"].strip()),
                                           ("assistant", outgoing_id, reply.strip())):
                    con.exec_driver_sql(
                        "UPDATE chat_records SET is_learned=1 WHERE id=(SELECT chat_record_id "
                        "FROM reception_ingest_v1 WHERE platform=? AND message_key=? AND role=?) "
                        "AND platform=? AND shop_key=? AND customer_uid=? AND role=? AND content=? AND is_learned=0",
                        (row["platform"], source, role, row["platform"], row["shop_id"], row["buyer_id"], role, body))
            elif seen == 1 and learned:
                # Save the original message verbatim. An operator's description belongs
                # only in learned_question, never in a row attributed to the buyer.
                new_source = con.exec_driver_sql("INSERT OR IGNORE INTO reception_ingest_v1 (message_key,role,platform) "
                    "VALUES (?,'customer',?)", (key, row["platform"])).rowcount
                if new_source:
                    source = ChatRecord(shop_key=row["shop_id"],platform=row["platform"],customer_uid=row["buyer_id"],
                                        content=row["question"],role="customer",is_learned=True)
                    db.add(source)
                    db.flush()
                    con.exec_driver_sql("UPDATE reception_ingest_v1 SET chat_record_id=? WHERE message_key=? AND role='customer'", (source.id,key))
                staff = ChatRecord(shop_key=row["shop_id"], platform=row["platform"], customer_uid=row["buyer_id"],
                                   content=reply.strip(), role="assistant", is_learned=False)
                db.add(staff)
                db.flush()
                con.exec_driver_sql("UPDATE reception_ingest_v1 SET chat_record_id=? WHERE message_key=? AND role='assistant'", (staff.id,outgoing_id))
            db.commit()
        return True


def reserved_staff_capture(connection, platform, shop_id, customer, server_id, text):
    """The generic history collector cannot identify who authored an open case's reply."""
    if not connection.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_followup_v1'").first():
        return False
    return bool(connection.exec_driver_sql("SELECT 1 FROM reception_followup_v1 WHERE platform=? AND shop_id=? "
        "AND (buyer_id=? OR conversation_id=?) AND (handled IS NULL OR fallback_id=? OR human_id=? OR fallback=?) LIMIT 1",
        (platform, str(shop_id), str(customer), str(customer), server_id, server_id, text)).first())


def linked_training_pairs(session, record_ids):
    """Recover exact case pairs even if a different conversation happened in between."""
    con = session.connection()
    if not record_ids or not con.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_followup_v1'").first():
        return {}
    if not con.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_ingest_v1'").first():
        return {}
    pairs = {}
    for start in range(0, len(record_ids), 250):
        ids = tuple(record_ids[start:start + 250])
        slots = ",".join("?" for _ in ids)
        pairs.update((a, (q, original)) for a, q, original in con.exec_driver_sql(
            "SELECT staff.chat_record_id, f.learned_question, src.chat_record_id FROM reception_followup_v1 f "
            "JOIN reception_ingest_v1 staff ON staff.message_key=f.human_id AND staff.role='assistant' AND staff.platform=f.platform "
            "JOIN reception_ingest_v1 src ON src.message_key=f.case_key AND src.role='customer' AND src.platform=f.platform "
            "JOIN chat_records a ON a.id=staff.chat_record_id AND a.platform=f.platform AND a.shop_key=f.shop_id "
            "AND a.customer_uid=f.buyer_id AND a.role='assistant' AND a.content=f.human_text "
            "JOIN chat_records q ON q.id=src.chat_record_id AND q.platform=f.platform AND q.shop_key=f.shop_id "
            "AND q.customer_uid=f.buyer_id AND q.role='customer' "
            f"WHERE f.handled IS NOT NULL AND f.learned_question!='' AND staff.chat_record_id IN ({slots})",ids))
    return pairs


def reusable_staff_pair(question, answer):
    from core.customer_query import (is_context_bound_question, is_learnable_answer,
                                     is_learnable_question, is_topic_matched)
    return (is_learnable_question(question) and not is_context_bound_question(question)
            and is_learnable_answer(answer) and is_topic_matched(question, answer))


def learned_context(db, platform, shop_id, goods_id, query):
    """Only matched shop/product and substantive buyer text may inform future replies."""
    if not _question(query):
        return ""
    con = db.connection()
    if not con.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_followup_v1'").first():
        return ""
    from core.manual_review import _jaccard_similarity
    rows = con.exec_driver_sql("SELECT learned_question,human_text FROM reception_followup_v1 "
        "WHERE platform=? AND shop_id=? AND goods_id=? AND handled IS NOT NULL AND learned_question!='' ORDER BY handled DESC LIMIT 100",
        (platform, str(shop_id), str(goods_id or "")))
    ranked = sorted(((_jaccard_similarity(query, q), q, a) for q, a in rows if reusable_staff_pair(q, a)), reverse=True)
    cases = [f"买家曾问：{q[:120]}\n人工确认回复：{a[:300]}" for score, q, a in ranked[:2] if score >= 0.45]
    return "【本店人工跟进案例】\n" + "\n".join(cases) if cases else ""
