"""FEAT-278: «Сундук с выбором».

* A chest is a misc item with `items.is_choice_chest`; its variants are rows of `item_choice_options`.
* Unopened, it is an ordinary item: stacks, sells, trades, lies in a house, drops on the ground, goes to the auction.
  Every grant path (quest rewards, mob / boss loot, dungeon chests and rooms, battle pass) hands it out like any
  other misc item — never unidentified (misc is not gear, see crud.UNIDENTIFIED_LOOT_ITEM_TYPES).
* «Открыть»: the player picks ONE variant; the chest row is locked (`SELECT … FOR UPDATE`), one chest is taken and
  the variant is added to the bag in the same commit. A concurrent second open of the same row waits on the lock and
  then finds one chest less (or none). Any variant may be picked — also one the class / subclass cannot wear
  (`fits_class: false`, the UI asks once more); the level never restricts the choice.
* Limits (FEAT-277): neither the chest nor its variants may have `max_copies` — the editor refuses it both ways,
  and opening refuses a chest whose data went bad anyway (the chest is kept). So the open creates a copy of an
  unlimited item only; the chest row itself is a counted holder row (`character_inventory`) and simply disappears.
"""
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

import crud
import equipment_rules
import models
import schemas

MSG_CHEST_NOT_FOUND = "Сундук не найден в инвентаре"
MSG_NOT_A_CHEST = "Этот предмет нельзя открыть"
MSG_NOT_IN_CHEST = "Такого предмета в сундуке нет"
MSG_OPTION_MISSING = "Предмет из сундука не найден"
MSG_OPTION_SELF = "Сундук не может лежать сам в себе"
MSG_CHEST_EMPTY = "Сундук пуст — сообщите администрации"
MSG_CHEST_UNIDENTIFIED = "Сначала опознайте предмет"
MSG_CHEST_USE = "Сундук с выбором открывают через «Открыть»"
MSG_CHEST_FAST_SLOT = "Сундук нельзя положить в быстрый слот"
MSG_CHEST_IN_BATTLE = "Сундук нельзя открыть в бою"


def _enum(value) -> Optional[str]:
    return getattr(value, "value", value)


def msg_option_limited(name: str) -> str:
    return f"В сундуке не может лежать предмет с тиражом: «{name}»"


def msg_bad_chest(name: str) -> str:
    return (f"Сундук настроен неверно: у «{name}» есть тираж. Сундук не открыт и остался у вас — "
            f"сообщите администрации")


def msg_in_chest(chest_name: str) -> str:
    return (f"Предмет лежит в сундуке с выбором «{chest_name}» — у содержимого сундуков тиража нет. "
            f"Сначала уберите его из сундука")


def is_chest(item: Optional[models.Items]) -> bool:
    return bool(item is not None and item.is_choice_chest)


# ---------------------------------------------------------------------------
# Item editor
# ---------------------------------------------------------------------------

def option_rows(db: Session, chest_item_id: int) -> List[models.ItemChoiceOption]:
    return (
        db.query(models.ItemChoiceOption)
        .filter(models.ItemChoiceOption.chest_item_id == int(chest_item_id))
        .order_by(models.ItemChoiceOption.sort_order.asc(), models.ItemChoiceOption.id.asc())
        .all()
    )


def ensure_not_in_a_chest(db: Session, item_id: int) -> None:
    """A variant of some chest may not get a limit (400 names the chest)."""
    row = (
        db.query(models.Items.name)
        .join(models.ItemChoiceOption, models.ItemChoiceOption.chest_item_id == models.Items.id)
        .filter(models.ItemChoiceOption.option_item_id == int(item_id))
        .first()
    )
    if row is not None:
        raise HTTPException(status_code=400, detail=msg_in_chest(row[0]))


def _refuse(db: Session, detail: str) -> None:
    """400 of the item editor — the item row flushed by the caller is rolled back with it."""
    db.rollback()
    raise HTTPException(status_code=400, detail=detail)


def save_admin_options(db: Session, db_item: models.Items, item_in: schemas.ItemCreate) -> None:
    """Create / update of an item (after the columns are set and flushed, before the commit). No commit.

    Not a chest (or no longer misc) → flag off, no variants. A chest → no limit; the variants, when sent, are
    replaced (each must exist, must not be the chest itself and must have no limit); in the end the chest must hold
    CHOICE_CHEST_MIN_OPTIONS..MAX variants."""
    if _enum(db_item.item_type) != schemas.CHOICE_CHEST_ITEM_TYPE:
        db_item.is_choice_chest = False
    if not db_item.is_choice_chest:
        db.query(models.ItemChoiceOption).filter(
            models.ItemChoiceOption.chest_item_id == db_item.id,
        ).delete(synchronize_session=False)
        return
    if db_item.max_copies is not None:
        _refuse(db, schemas.MSG_CHEST_NO_LIMIT)

    if "choice_options" in item_in.__fields_set__ and item_in.choice_options is not None:
        wanted = item_in.choice_options
        ids = [row.item_id for row in wanted]
        if db_item.id in ids:
            _refuse(db, MSG_OPTION_SELF)
        items = {i.id: i for i in db.query(models.Items).filter(models.Items.id.in_(ids)).all()} if ids else {}
        for row in wanted:
            item = items.get(row.item_id)
            if item is None:
                _refuse(db, f"{MSG_OPTION_MISSING} (id {row.item_id})")
            if item.max_copies is not None:
                _refuse(db, msg_option_limited(item.name))
        db.query(models.ItemChoiceOption).filter(
            models.ItemChoiceOption.chest_item_id == db_item.id,
        ).delete(synchronize_session=False)
        for order, row in enumerate(wanted):
            db.add(models.ItemChoiceOption(
                chest_item_id=db_item.id, option_item_id=row.item_id,
                quantity=row.quantity, sort_order=order,
            ))
        db.flush()

    count = db.query(models.ItemChoiceOption.id).filter(
        models.ItemChoiceOption.chest_item_id == db_item.id,
    ).count()
    if not schemas.CHOICE_CHEST_MIN_OPTIONS <= count <= schemas.CHOICE_CHEST_MAX_OPTIONS:
        _refuse(db, schemas.MSG_CHEST_OPTIONS_COUNT)


def attach_admin_options(db: Session, db_item: models.Items) -> models.Items:
    """Sets the transient `choice_options` read by `ItemAdminRead`."""
    rows = option_rows(db, db_item.id) if db_item.is_choice_chest else []
    items = {
        i.id: i for i in db.query(models.Items).filter(
            models.Items.id.in_([r.option_item_id for r in rows])).all()
    } if rows else {}
    db_item.choice_options = [
        {
            "item_id": r.option_item_id,
            "quantity": r.quantity,
            "sort_order": r.sort_order,
            "name": items[r.option_item_id].name if r.option_item_id in items else None,
            "image": items[r.option_item_id].image if r.option_item_id in items else None,
            "item_type": _enum(items[r.option_item_id].item_type) if r.option_item_id in items else None,
            "item_rarity": _enum(items[r.option_item_id].item_rarity) if r.option_item_id in items else None,
            "max_copies": items[r.option_item_id].max_copies if r.option_item_id in items else None,
        }
        for r in rows
    ]
    return db_item


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------

def can_wear(rules: equipment_rules.EffectiveRules, item: models.Items) -> bool:
    """Whether the class / subclass rules let the character wear the item anywhere (non-gear: always)."""
    if _enum(item.item_type) == "weapon":
        return bool(equipment_rules.allowed_hands(rules, item))
    return equipment_rules.armor_allowed(rules, item)


def _chest_row(db: Session, character_id: int, row_id: int, lock: bool) -> models.CharacterInventory:
    query = db.query(models.CharacterInventory).filter(
        models.CharacterInventory.id == int(row_id),
        models.CharacterInventory.character_id == int(character_id),
    )
    if lock:
        query = query.with_for_update().populate_existing()
    row = query.first()
    if row is None or (row.quantity or 0) < 1:
        raise HTTPException(status_code=404, detail=MSG_CHEST_NOT_FOUND)
    return row


def _chest_of(db: Session, row: models.CharacterInventory) -> models.Items:
    chest = db.query(models.Items).filter(models.Items.id == row.item_id).first()
    if not is_chest(chest):
        raise HTTPException(status_code=400, detail=MSG_NOT_A_CHEST)
    if row.is_identified is False:
        raise HTTPException(status_code=400, detail=MSG_CHEST_UNIDENTIFIED)
    return chest


def chest_view(db: Session, character_id: int, row_id: int) -> dict:
    row = _chest_row(db, character_id, row_id, lock=False)
    chest = _chest_of(db, row)
    rows = option_rows(db, chest.id)
    items = {
        i.id: i for i in db.query(models.Items).filter(
            models.Items.id.in_([r.option_item_id for r in rows])).all()
    } if rows else {}
    rules = equipment_rules.rules_for_character(db, character_id)
    options = []
    for r in rows:
        item = items.get(r.option_item_id)
        if item is None:
            continue
        options.append({
            "item_id": item.id,
            "quantity": r.quantity,
            "fits_class": can_wear(rules, item),
            "item": item,
        })
    return {"inventory_item_id": row.id, "chest": chest, "options": options}


def _place_in_bag(db: Session, character_id: int, item: models.Items, quantity: int) -> None:
    """Add `quantity` of `item` to the bag: onto identified unfilled stacks first, then new rows. No commit.

    The stacks are read with a LOCKING read: on MySQL a plain read of a transaction that waited for the chest lock
    still sees its older REPEATABLE READ snapshot, and two opens in a row would both write «old + n» (a lost
    update — seen live before this lock). `FOR UPDATE` reads the latest committed row and holds it
    (crud.lock_open_stacks — the same helper as the common grant path)."""
    max_stack = max(1, int(item.max_stack_size or 1))
    remaining = int(quantity)
    stacks = crud.lock_open_stacks(db, character_id, item.id, max_stack, crud._identified_filter())
    for stack in stacks:
        if remaining <= 0:
            break
        to_add = min(max_stack - stack.quantity, remaining)
        stack.quantity += to_add
        remaining -= to_add
    while remaining > 0:
        to_add = min(remaining, max_stack)
        db.add(models.CharacterInventory(character_id=int(character_id), item_id=item.id, quantity=to_add,
                                         is_identified=True))
        remaining -= to_add
    db.flush()


def open_chest(db: Session, character_id: int, row_id: int, option_item_id: int) -> dict:
    """Take one chest from the bag row and add the picked variant — one commit. Errors raise HTTPException
    (the caller rolls back, the chest stays)."""
    row = _chest_row(db, character_id, row_id, lock=True)
    chest = _chest_of(db, row)
    option = (
        db.query(models.ItemChoiceOption)
        .filter(
            models.ItemChoiceOption.chest_item_id == chest.id,
            models.ItemChoiceOption.option_item_id == int(option_item_id),
        )
        .first()
    )
    if option is None:
        if not option_rows(db, chest.id):
            raise HTTPException(status_code=409, detail=MSG_CHEST_EMPTY)
        raise HTTPException(status_code=400, detail=MSG_NOT_IN_CHEST)
    granted = db.query(models.Items).filter(models.Items.id == option.option_item_id).first()
    if granted is None:
        raise HTTPException(status_code=409, detail=MSG_OPTION_MISSING)
    # FEAT-277: the contents of a chest are never limited — refuse bad data instead of granting past a limit
    for limited in (granted, chest):
        if limited.max_copies is not None:
            raise HTTPException(status_code=409, detail=msg_bad_chest(limited.name))

    quantity = int(option.quantity or 1)
    row.quantity -= 1
    if row.quantity <= 0:
        db.delete(row)
    db.flush()
    # Identified, stacked with identified rows only (FEAT-272) — the chest is the reward
    _place_in_bag(db, character_id, granted, quantity)
    fits = can_wear(equipment_rules.rules_for_character(db, character_id), granted)
    db.commit()

    got = granted.name if quantity == 1 else f"{granted.name} ×{quantity}"
    return {
        "success": True,
        "message": f"Вы открыли «{chest.name}» и получили: {got}",
        "chest_item_id": chest.id,
        "item_id": granted.id,
        "item_name": granted.name,
        "quantity": quantity,
        "fits_class": fits,
    }
