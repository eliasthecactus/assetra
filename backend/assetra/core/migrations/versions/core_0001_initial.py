"""Core schema: principals, auth, asset engine, history, search index.

Revision ID: core_0001
Revises:
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from assetra.core.db import JSONType

revision = "core_0001"
down_revision = None
branch_labels = ("core",)
depends_on = None

TS = sa.DateTime(timezone=True)


def _ts(name: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, TS, nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "org_unit",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("parent_id", sa.String(36), nullable=True),
        _ts("created_at"),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["org_unit.id"], name="fk_org_unit_parent_id_org_unit", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_org_unit"),
        sa.UniqueConstraint("parent_id", "name", name="uq_org_unit_parent_id"),
    )
    op.create_table(
        "principal",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("idp", sa.String(80), nullable=False),
        sa.Column("external_id", sa.String(500), nullable=True),
        sa.Column("username", sa.String(200), nullable=True),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("email", sa.String(320), nullable=True),
        sa.Column("password_hash", sa.String(255), nullable=True),
        sa.Column("totp_secret_enc", sa.Text(), nullable=True),
        sa.Column("totp_enabled", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_break_glass", sa.Boolean(), nullable=False),
        sa.Column("failed_logins", sa.Integer(), nullable=False),
        _ts("locked_until", nullable=True),
        _ts("last_login_at", nullable=True),
        sa.Column("org_unit_id", sa.String(36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(
            ["org_unit_id"], ["org_unit.id"], name="fk_principal_org_unit_id_org_unit", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_principal"),
        sa.UniqueConstraint("idp", "external_id", name="uq_principal_idp"),
        sa.UniqueConstraint("username", name="uq_principal_username"),
    )
    op.create_index("ix_principal_email", "principal", ["email"])

    op.create_table(
        "role",
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("permissions", JSONType, nullable=False),
        sa.Column("builtin", sa.Boolean(), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("key", name="pk_role"),
    )
    op.create_table(
        "role_assignment",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("principal_id", sa.String(36), nullable=False),
        sa.Column("role_key", sa.String(80), nullable=False),
        sa.Column("scope", JSONType, nullable=True),
        sa.Column("source", sa.String(120), nullable=False),
        _ts("created_at"),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["principal.id"],
            name="fk_role_assignment_principal_id_principal",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_key"], ["role.key"], name="fk_role_assignment_role_key_role", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_role_assignment"),
    )
    op.create_index("ix_role_assignment_principal_id", "role_assignment", ["principal_id"])

    op.create_table(
        "group_membership",
        sa.Column("group_id", sa.String(36), nullable=False),
        sa.Column("member_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"], ["principal.id"], name="fk_group_membership_group_id_principal", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["principal.id"],
            name="fk_group_membership_member_id_principal",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("group_id", "member_id", name="pk_group_membership"),
    )
    op.create_table(
        "auth_source",
        sa.Column("id", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("preset", sa.String(40), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("config", JSONType, nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=True),
        sa.Column("role_mapping", JSONType, nullable=False),
        sa.Column("jit_provisioning", sa.Boolean(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_auth_source"),
    )
    op.create_table(
        "api_token",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("principal_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("scopes", JSONType, nullable=False),
        _ts("expires_at", nullable=True),
        _ts("last_used_at", nullable=True),
        _ts("revoked_at", nullable=True),
        _ts("created_at"),
        sa.ForeignKeyConstraint(
            ["principal_id"], ["principal.id"], name="fk_api_token_principal_id_principal", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_api_token"),
        sa.UniqueConstraint("token_hash", name="uq_api_token_token_hash"),
    )
    op.create_index("ix_api_token_principal_id", "api_token", ["principal_id"])

    op.create_table(
        "user_session",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("principal_id", sa.String(36), nullable=False),
        sa.Column("csrf_token", sa.String(64), nullable=False),
        sa.Column("auth_source", sa.String(80), nullable=False),
        _ts("created_at"),
        _ts("last_seen_at"),
        _ts("expires_at"),
        _ts("reauth_at", nullable=True),
        sa.Column("ip", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(400), nullable=True),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["principal.id"],
            name="fk_user_session_principal_id_principal",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_user_session"),
    )
    op.create_index("ix_user_session_principal_id", "user_session", ["principal_id"])

    op.create_table(
        "setting",
        sa.Column("key", sa.String(120), nullable=False),
        sa.Column("value", JSONType, nullable=True),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("key", name="pk_setting"),
    )
    op.create_table(
        "module_state",
        sa.Column("id", sa.String(80), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.String(40), nullable=True),
        _ts("changed_at"),
        sa.PrimaryKeyConstraint("id", name="pk_module_state"),
    )
    op.create_table(
        "idempotency_key",
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("principal_id", sa.String(36), nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("path", sa.String(500), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response", JSONType, nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("key", "principal_id", name="pk_idempotency_key"),
    )
    op.create_index("ix_idempotency_key_created_at", "idempotency_key", ["created_at"])

    # -- asset engine ------------------------------------------------------------------
    op.create_table(
        "asset_type",
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("icon", sa.String(80), nullable=False),
        sa.Column("parent_key", sa.String(80), nullable=True),
        sa.Column("module", sa.String(80), nullable=True),
        sa.Column("schema", JSONType, nullable=False),
        sa.Column("custom_fields", JSONType, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_abstract", sa.Boolean(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(
            ["parent_key"],
            ["asset_type.key"],
            name="fk_asset_type_parent_key_asset_type",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("key", name="pk_asset_type"),
    )
    op.create_table(
        "relation_type",
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("inverse_name", sa.String(200), nullable=False),
        sa.Column("from_types", JSONType, nullable=False),
        sa.Column("to_types", JSONType, nullable=False),
        sa.Column("cardinality", sa.String(20), nullable=False),
        sa.Column("propagates_protection", sa.Boolean(), nullable=False),
        sa.Column("module", sa.String(80), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("key", name="pk_relation_type"),
    )
    op.create_table(
        "asset",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("type_key", sa.String(80), nullable=False),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("owner_id", sa.String(36), nullable=True),
        sa.Column("org_unit_id", sa.String(36), nullable=True),
        sa.Column("location_id", sa.String(36), nullable=True),
        sa.Column("criticality", sa.String(20), nullable=True),
        sa.Column("attributes", JSONType, nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        _ts("deleted_at", nullable=True),
        sa.ForeignKeyConstraint(
            ["type_key"], ["asset_type.key"], name="fk_asset_type_key_asset_type", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["principal.id"], name="fk_asset_owner_id_principal", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["org_unit_id"], ["org_unit.id"], name="fk_asset_org_unit_id_org_unit", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["location_id"], ["asset.id"], name="fk_asset_location_id_asset", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_asset"),
    )
    for col in ("type_key", "status", "owner_id", "org_unit_id", "location_id", "deleted_at"):
        op.create_index(f"ix_asset_{col}", "asset", [col])
    op.create_index("ix_asset_name", "asset", ["name"])

    op.create_table(
        "relation",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("type_key", sa.String(80), nullable=False),
        sa.Column("from_id", sa.String(36), nullable=False),
        sa.Column("to_id", sa.String(36), nullable=False),
        sa.Column("attributes", JSONType, nullable=False),
        _ts("valid_from", nullable=True),
        _ts("valid_to", nullable=True),
        _ts("created_at"),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.ForeignKeyConstraint(
            ["type_key"],
            ["relation_type.key"],
            name="fk_relation_type_key_relation_type",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["from_id"], ["asset.id"], name="fk_relation_from_id_asset", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["to_id"], ["asset.id"], name="fk_relation_to_id_asset", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_relation"),
        sa.UniqueConstraint("type_key", "from_id", "to_id", name="uq_relation_type_key"),
    )
    op.create_index("ix_relation_from_id", "relation", ["from_id"])
    op.create_index("ix_relation_to_id", "relation", ["to_id"])

    op.create_table(
        "tag",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("colour", sa.String(20), nullable=False),
        sa.Column("scope", sa.String(80), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_tag"),
        sa.UniqueConstraint("name", name="uq_tag_name"),
    )
    op.create_table(
        "asset_tag",
        sa.Column("asset_id", sa.String(36), nullable=False),
        sa.Column("tag_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name="fk_asset_tag_asset_id_asset", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["tag_id"], ["tag.id"], name="fk_asset_tag_tag_id_tag", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("asset_id", "tag_id", name="pk_asset_tag"),
    )
    op.create_index("ix_asset_tag_tag_id", "asset_tag", ["tag_id"])

    op.create_table(
        "attribute_source",
        sa.Column("asset_id", sa.String(36), nullable=False),
        sa.Column("field", sa.String(120), nullable=False),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("locked", sa.Boolean(), nullable=False),
        _ts("observed_at"),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name="fk_attribute_source_asset_id_asset", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("asset_id", "field", name="pk_attribute_source"),
    )
    op.create_table(
        "change_event",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.String(80), nullable=True),
        sa.Column("asset_id", sa.String(36), nullable=True),
        sa.Column("actor_id", sa.String(36), nullable=True),
        sa.Column("actor_name", sa.String(200), nullable=False),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("diff", JSONType, nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("token_id", sa.String(36), nullable=True),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("hash", sa.String(64), nullable=False),
        _ts("at"),
        sa.PrimaryKeyConstraint("id", name="pk_change_event"),
        sa.UniqueConstraint("hash", name="uq_change_event_hash"),
    )
    op.create_index("ix_change_event_asset_id", "change_event", ["asset_id"])
    op.create_index("ix_change_event_actor_id", "change_event", ["actor_id"])
    op.create_index("ix_change_event_at", "change_event", ["at"])

    op.create_table(
        "saved_view",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("owner_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("query", JSONType, nullable=False),
        sa.Column("shared", sa.Boolean(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["principal.id"], name="fk_saved_view_owner_id_principal", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_saved_view"),
    )
    op.create_index("ix_saved_view_owner_id", "saved_view", ["owner_id"])

    _create_search_index()


def _create_search_index() -> None:
    """Full-text index over ``asset.name`` + ``asset.search_text`` (see ``core.assets.search``)."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "CREATE INDEX ix_asset_fulltext ON asset USING gin ("
            "to_tsvector('simple'::regconfig, regexp_replace(coalesce(name, '') || ' ' || "
            "coalesce(search_text, ''), '[^[:alnum:]]+', ' ', 'g')))"
        )
        return
    # SQLite: FTS5 needs integer rowids; asset ids are UUID strings, so a map table assigns stable rowids.
    op.execute(
        "CREATE TABLE asset_fts_map (id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id TEXT NOT NULL UNIQUE)"
    )
    op.execute(
        "CREATE VIRTUAL TABLE asset_fts USING fts5("
        "name, search_text, tokenize = 'unicode61 remove_diacritics 0')"
    )
    op.execute(
        """
        CREATE TRIGGER asset_fts_ai AFTER INSERT ON asset BEGIN
            INSERT INTO asset_fts_map (asset_id) VALUES (new.id);
            INSERT INTO asset_fts (rowid, name, search_text)
                SELECT id, new.name, new.search_text FROM asset_fts_map WHERE asset_id = new.id;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER asset_fts_au AFTER UPDATE OF name, search_text ON asset BEGIN
            UPDATE asset_fts SET name = new.name, search_text = new.search_text
                WHERE rowid = (SELECT id FROM asset_fts_map WHERE asset_id = new.id);
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER asset_fts_ad AFTER DELETE ON asset BEGIN
            DELETE FROM asset_fts WHERE rowid = (SELECT id FROM asset_fts_map WHERE asset_id = old.id);
            DELETE FROM asset_fts_map WHERE asset_id = old.id;
        END
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        for trig in ("asset_fts_ai", "asset_fts_au", "asset_fts_ad"):
            op.execute(f"DROP TRIGGER IF EXISTS {trig}")
        op.execute("DROP TABLE IF EXISTS asset_fts")
        op.execute("DROP TABLE IF EXISTS asset_fts_map")
    for table in (
        "saved_view",
        "change_event",
        "attribute_source",
        "asset_tag",
        "tag",
        "relation",
        "asset",
        "relation_type",
        "asset_type",
        "idempotency_key",
        "module_state",
        "setting",
        "user_session",
        "api_token",
        "auth_source",
        "group_membership",
        "role_assignment",
        "role",
        "principal",
        "org_unit",
    ):
        op.drop_table(table)
