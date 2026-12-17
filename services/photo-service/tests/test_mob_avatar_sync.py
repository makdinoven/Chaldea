"""A new mob template picture reaches the mobs already spawned from it (photo-service upload path)."""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import crud


def _session():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE mob_templates (id INTEGER PRIMARY KEY, avatar VARCHAR(255))"))
        conn.execute(text("CREATE TABLE characters (id INTEGER PRIMARY KEY, user_id INTEGER, avatar VARCHAR(500))"))
        conn.execute(text("CREATE TABLE active_mobs (id INTEGER PRIMARY KEY, mob_template_id INTEGER, character_id INTEGER)"))
        conn.execute(text("INSERT INTO mob_templates VALUES (1, 'old.webp'), (2, NULL)"))
        conn.execute(text(
            "INSERT INTO characters VALUES (10, 0, ''), (11, 0, 'old.webp'), (12, 0, 'custom.webp'), (13, 0, NULL), "
            "(20, 0, ''), (30, 5, '')"
        ))
        conn.execute(text("INSERT INTO active_mobs VALUES (1, 1, 10), (2, 1, 11), (3, 1, 12), (4, 1, 13), (5, 2, 20)"))
    return sessionmaker(bind=engine)()


def _avatar(db, cid):
    return db.execute(text("SELECT avatar FROM characters WHERE id = :i"), {"i": cid}).scalar()


def test_upload_updates_spawned_mobs_with_empty_or_old_picture():
    db = _session()
    crud.update_mob_template_avatar(db, 1, "new.webp")
    assert db.execute(text("SELECT avatar FROM mob_templates WHERE id = 1")).scalar() == "new.webp"
    assert _avatar(db, 10) == "new.webp"
    assert _avatar(db, 11) == "new.webp"
    assert _avatar(db, 13) == "new.webp"
    assert _avatar(db, 12) == "custom.webp"  # a hand-set picture stays
    assert _avatar(db, 20) == ""  # another template's mob
    assert _avatar(db, 30) == ""  # not a mob


def test_unknown_template_changes_nothing():
    db = _session()
    crud.update_mob_template_avatar(db, 99, "new.webp")
    assert _avatar(db, 10) == ""
