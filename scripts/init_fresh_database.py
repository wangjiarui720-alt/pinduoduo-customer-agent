# -*- coding: utf-8 -*-
"""新用户干净库初始化（商用交付）。

建表并播种 12 条通用基础规则（占位符模板版，店铺事实由六步基础配置提供）。
幂等：同 section_title 的基础规则已存在则跳过。

用法：
    python scripts/init_fresh_database.py [--db 数据库文件路径]

新用户完整上线路径见 docs/COMMERCIAL_ONBOARDING.md。
"""
import argparse
import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from database.db_manager import DatabaseManager
from database.models import KnowledgeMetaEntry

SEED_PATH = PROJECT / "database" / "seeds" / "base_rules.json"


def main():
    parser = argparse.ArgumentParser(description="初始化干净知识库（建表 + 播种基础规则）")
    parser.add_argument("--db", default=None, help="目标数据库文件路径（默认使用项目当前配置）")
    args = parser.parse_args()

    db = DatabaseManager(args.db) if args.db else DatabaseManager()
    db.init_db()

    seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    inserted = skipped = 0
    with db.Session() as session:
        for item in seed:
            exists = (
                session.query(KnowledgeMetaEntry)
                .filter(
                    KnowledgeMetaEntry.shop_id == 0,
                    KnowledgeMetaEntry.section_title == item["section_title"],
                )
                .first()
            )
            if exists:
                skipped += 1
                continue
            session.add(KnowledgeMetaEntry(
                shop_id=0,
                source_type="customer_service",
                source_id=0,
                priority=10,
                scenario=item["scenario"],
                section_title=item["section_title"],
                aliases=item["aliases"],
                answer=item["answer"],
                enabled=item["enabled"],
            ))
            inserted += 1
        session.commit()

    print(f"完成：新增基础规则 {inserted} 条，已存在跳过 {skipped} 条")
    print("下一步：1) 软件内完成店铺基础设置（发货地/快递/时效等）")
    print("        2) 用 docs/templates/案例导入模板.xlsx 导入常用问答")
    print("        3) 开启接待，系统将从真实聊天自动学习")


if __name__ == "__main__":
    main()






