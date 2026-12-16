import logging
from typing import List, Optional

import httpx
from fastapi import FastAPI, Depends, HTTPException, APIRouter
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

import models
import crud
import account_links  # FEAT-239
import schemas
from config import settings
from database import get_db, engine
from auth_http import get_current_user_via_http, UserRead
from internal_auth import internal_token_headers, verify_internal_token

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("party-service")

app = FastAPI(title="Party Service")

_origins = [o.strip() for o in settings.CORS_ORIGINS.split(",")] if settings.CORS_ORIGINS else ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

router = APIRouter(prefix="/party")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
PARTY_INVITE_GATE_TYPE = "party_invite"
PARTY_INVITE_GATE_MESSAGE = "Нужен пост с действием «Пригласить в отряд» с этим персонажем"
GATE_CHECK_TIMEOUT_SECONDS = 5.0


def _has_action_gate(character_id: int, location_id: int, action_type: str, target_ref: int) -> bool:
    """FEAT-237 stage 3: does the character hold an OPEN post gate of ``action_type`` naming ``target_ref`` on
    this location (locations-service internal check, not consumed)? Fails CLOSED on any error."""
    try:
        resp = httpx.get(
            f"{settings.LOCATIONS_SERVICE_URL}/locations/internal/action-gate",
            params={
                "character_id": character_id, "location_id": location_id,
                "action_type": action_type, "target_ref": target_ref,
            },
            headers=internal_token_headers(),
            timeout=GATE_CHECK_TIMEOUT_SECONDS,
        )
        if resp.status_code == 200:
            return bool(resp.json().get("open"))
        logger.warning("action-gate check returned HTTP %s", resp.status_code)
    except Exception as e:
        logger.warning(f"action-gate check failed: {e}")
    return False


def _require_owned(db: Session, character_id: int, current_user: UserRead) -> dict:
    """Fetch character info and assert the JWT user owns it."""
    info = crud.get_character_info(db, character_id)
    if not info:
        raise HTTPException(404, "Персонаж не найден")
    if info["user_id"] != current_user.id:
        raise HTTPException(403, "Это не ваш персонаж")
    return info


def _internal_token_headers() -> dict:
    """Headers for outgoing internal service-to-service calls (FEAT-167 §3.2.5).

    Kept as a thin alias so the service has a single source of truth in
    `internal_auth` (FEAT-169 M1) — `crud.py` uses the same helper.
    """
    return internal_token_headers()


def _charge_active_xp(character_id: int, amount: int) -> None:
    """Deduct active experience for creating a squad (no-op while cost is 0)."""
    if amount <= 0:
        return
    try:
        resp = httpx.put(
            f"{settings.ATTRIBUTES_SERVICE_URL}{character_id}/active_experience",
            json={"amount": -amount},
            headers=_internal_token_headers(),
            timeout=5.0,
        )
        if resp.status_code != 200:
            logger.warning(
                f"Списание активного опыта у {character_id} вернуло "
                f"{resp.status_code}: {resp.text[:200]}"
            )
    except Exception as e:
        logger.warning(f"Не удалось списать активный опыт у {character_id}: {e}")


def _award_passive_xp(character_id: int, amount: int) -> None:
    """Grant passive XP (the party bonus/trickle). Non-fatal."""
    if amount == 0:
        return
    try:
        resp = httpx.put(
            f"{settings.ATTRIBUTES_SERVICE_URL}{character_id}/passive_experience",
            json={"amount": amount},
            headers=_internal_token_headers(),
            timeout=5.0,
        )
        if resp.status_code != 200:
            logger.warning(
                f"Начисление пассивного опыта {character_id} вернуло "
                f"{resp.status_code}: {resp.text[:200]}"
            )
    except Exception as e:
        logger.warning(f"Не удалось начислить пассивный опыт {character_id}: {e}")


# ---------------------------------------------------------------------------
# Endpoints (literal paths before parametric ones)
# ---------------------------------------------------------------------------
@router.post("/", response_model=schemas.PartyOut, status_code=201)
def create_party(
    req: schemas.PartyCreate,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    _require_owned(db, req.leader_character_id, current_user)
    if crud.get_accepted_membership(db, req.leader_character_id):
        raise HTTPException(409, "Персонаж уже состоит в отряде")

    _charge_active_xp(req.leader_character_id, settings.PARTY_CREATE_COST_ACTIVE_XP)

    party = models.Party(
        name=req.name, avatar=req.avatar,
        leader_character_id=req.leader_character_id,
    )
    db.add(party)
    db.flush()
    db.add(models.PartyMember(
        party_id=party.id,
        character_id=req.leader_character_id,
        user_id=current_user.id,
        is_leader=True,
        status=models.MemberStatus.accepted,
    ))
    db.commit()
    db.refresh(party)
    return crud.build_party_out(db, party)


@router.post(
    "/internal/xp-bonus",
    response_model=schemas.XpBonusResult,
    dependencies=[Depends(verify_internal_token)],
)
def xp_bonus(req: schemas.XpBonusRequest, db: Session = Depends(get_db)):
    """Internal (service-to-service, `X-Internal-Token` required): distribute
    the party XP bonus for an
    XP-earning event (FEAT-144 §5).

    - self-bonus +N% to the actor (any source), but only when at least one
      squadmate is co-located (green);
    - trickle +N% to each other green squadmate for combat/dungeon (not posts),
      excluding those who already earned base XP from the same event.
    """
    if req.base_xp <= 0 or req.location_id is None:
        return schemas.XpBonusResult(applied=False)
    membership = crud.get_accepted_membership(db, req.character_id)
    if not membership:
        return schemas.XpBonusResult(applied=False)

    others = [
        m for m in crud.get_members(db, membership.party_id)
        if m.status == models.MemberStatus.accepted and m.character_id != req.character_id
    ]
    info = crud.get_characters_map(db, [m.character_id for m in others])
    green_others = [
        m.character_id for m in others
        if info.get(m.character_id, {}).get("current_location_id") == req.location_id
    ]
    if not green_others:
        # Actor is alone on the location — no party bonus at all.
        return schemas.XpBonusResult(applied=False)

    bonus = round(req.base_xp * settings.PARTY_XP_BONUS_PCT / 100)
    if bonus <= 0:
        return schemas.XpBonusResult(applied=False)

    _award_passive_xp(req.character_id, bonus)
    result = schemas.XpBonusResult(
        applied=True, bonus_per_member=bonus, self_bonus=bonus, trickle=[],
    )
    if req.source in ("combat", "dungeon"):
        participants = set(req.participant_character_ids)
        for cid in green_others:
            if cid in participants:
                continue
            _award_passive_xp(cid, bonus)
            result.trickle.append({"character_id": cid, "amount": bonus})
    return result


@router.get(
    "/internal/active-members",
    response_model=schemas.ActiveMembersResult,
    dependencies=[Depends(verify_internal_token)],
)
def active_members(character_id: int, location_id: int, db: Session = Depends(get_db)):
    """Internal (`X-Internal-Token` required): accepted squadmates of
    `character_id` that are co-located at
    `location_id` (green) — the roster for a party activity (FEAT-144 Ф3).
    Includes the queried character when they are on that location."""
    membership = crud.get_accepted_membership(db, character_id)
    if not membership:
        return schemas.ActiveMembersResult()
    party = crud.get_party(db, membership.party_id)
    if not party:
        return schemas.ActiveMembersResult()
    accepted = [
        m for m in crud.get_members(db, membership.party_id)
        if m.status == models.MemberStatus.accepted
    ]
    info = crud.get_characters_map(db, [m.character_id for m in accepted])
    active = [
        m.character_id for m in accepted
        if info.get(m.character_id, {}).get("current_location_id") == location_id
    ]
    return schemas.ActiveMembersResult(
        party_id=party.id,
        leader_character_id=party.leader_character_id,
        member_character_ids=active,
    )


@router.get("/by-location", response_model=List[schemas.PartyOnLocation])
def parties_by_location(location_id: int, db: Session = Depends(get_db)):
    """Public: squads present on a location, each with ONLY its co-located
    members (FEAT-144 Ф5). Lets others see who's grouped up here."""
    char_ids = crud.get_character_ids_at_location(db, location_id)
    if not char_ids:
        return []
    memberships = (
        db.query(models.PartyMember)
        .filter(
            models.PartyMember.character_id.in_(char_ids),
            models.PartyMember.status == models.MemberStatus.accepted,
        )
        .all()
    )
    if not memberships:
        return []
    info = crud.get_characters_map(db, char_ids)
    by_party: dict = {}
    for m in memberships:
        by_party.setdefault(m.party_id, []).append(m)

    out = []
    for party_id, mems in by_party.items():
        # Only surface squads that are actually grouped up HERE (2+ members
        # co-located) — a lone member on the location isn't a "squad here".
        if len(mems) < 2:
            continue
        party = crud.get_party(db, party_id)
        if not party:
            continue
        out.append(schemas.PartyOnLocation(
            id=party.id,
            name=party.name,
            avatar=party.avatar,
            leader_character_id=party.leader_character_id,
            members=[
                schemas.PartyOnLocationMember(
                    character_id=m.character_id,
                    name=info.get(m.character_id, {}).get("name"),
                    avatar=info.get(m.character_id, {}).get("avatar"),
                    is_leader=m.is_leader,
                )
                for m in mems
            ],
        ))
    return out


@router.get("/mine", response_model=Optional[schemas.PartyOut])
def my_party(
    character_id: int,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    _require_owned(db, character_id, current_user)
    membership = crud.get_accepted_membership(db, character_id)
    if not membership:
        return None
    party = crud.get_party(db, membership.party_id)
    if not party:
        return None
    return crud.build_party_out(db, party)


@router.get("/invites/incoming", response_model=List[schemas.IncomingInvite])
def incoming_invites(
    character_id: int,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    _require_owned(db, character_id, current_user)
    invites = (
        db.query(models.PartyMember)
        .filter(
            models.PartyMember.character_id == character_id,
            models.PartyMember.status == models.MemberStatus.invited,
        )
        .all()
    )
    out = []
    for inv in invites:
        party = crud.get_party(db, inv.party_id)
        if not party:
            continue
        leader = crud.get_character_info(db, party.leader_character_id)
        out.append(schemas.IncomingInvite(
            party_id=party.id,
            party_name=party.name,
            party_avatar=party.avatar,
            leader_character_id=party.leader_character_id,
            leader_name=leader.get("name") if leader else None,
        ))
    return out


def _squad_character_ids(db: Session, party_id: int, statuses=None) -> List[int]:
    q = db.query(models.PartyMember.character_id).filter(models.PartyMember.party_id == party_id)
    if statuses:
        q = q.filter(models.PartyMember.status.in_(statuses))
    return [int(r[0]) for r in q.all()]


def _ensure_squad_account_free(db: Session, party_id: int, character_id: int) -> None:
    """FEAT-239: 403 when any member of the squad (invited or accepted) shares ``character_id``'s account."""
    if account_links.same_account_character_ids(db, character_id, _squad_character_ids(db, party_id)):
        raise HTTPException(403, account_links.PARTY_MESSAGE)


@router.post("/{party_id}/invite", response_model=schemas.PartyOut)
def invite_member(
    party_id: int,
    req: schemas.PartyInvite,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    party = crud.get_party(db, party_id)
    if not party:
        raise HTTPException(404, "Отряд не найден")
    leader = _require_owned(db, party.leader_character_id, current_user)  # leader-only

    target = crud.get_character_info(db, req.character_id)
    if not target:
        raise HTTPException(404, "Приглашаемый персонаж не найден")
    if target["current_location_id"] is None or target["current_location_id"] != leader["current_location_id"]:
        raise HTTPException(400, "Пригласить можно только игрока на вашей локации")
    if crud.count_committed_members(db, party_id) >= settings.PARTY_MAX_SIZE:
        raise HTTPException(400, f"В отряде максимум {settings.PARTY_MAX_SIZE} участников")

    existing = (
        db.query(models.PartyMember)
        .filter(
            models.PartyMember.party_id == party_id,
            models.PartyMember.character_id == req.character_id,
        )
        .first()
    )
    if existing:
        raise HTTPException(409, "Игрок уже приглашён или состоит в отряде")
    if crud.get_accepted_membership(db, req.character_id):
        raise HTTPException(409, "Игрок уже состоит в другом отряде")

    # FEAT-239: no two characters of one account in a squad (invited or accepted) — before the gate check.
    _ensure_squad_account_free(db, party_id, req.character_id)

    # FEAT-237 stage 3: the leader needs a «Пригласить в отряд» post naming the target (checked, not consumed).
    if not _has_action_gate(
        party.leader_character_id, leader["current_location_id"], PARTY_INVITE_GATE_TYPE, req.character_id,
    ):
        raise HTTPException(403, PARTY_INVITE_GATE_MESSAGE)

    db.add(models.PartyMember(
        party_id=party_id,
        character_id=req.character_id,
        user_id=target["user_id"],
        is_leader=False,
        status=models.MemberStatus.invited,
    ))
    db.commit()
    db.refresh(party)

    # Notify the invited player (bell + WS).
    try:
        from notifications import publish_notification
        leader_name = leader.get("name") or "Лидер"
        publish_notification(
            target["user_id"],
            f"{leader_name} приглашает вас в отряд «{party.name}»",
            ws_type="party_invitation",
            ws_data={"party_id": party.id, "party_name": party.name},
        )
    except Exception as e:
        logger.warning(f"party invite notification failed: {e}")

    return crud.build_party_out(db, party)


@router.post("/{party_id}/respond", response_model=Optional[schemas.PartyOut])
def respond_invite(
    party_id: int,
    req: schemas.PartyRespond,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    _require_owned(db, req.character_id, current_user)  # the invitee acts
    member = (
        db.query(models.PartyMember)
        .filter(
            models.PartyMember.party_id == party_id,
            models.PartyMember.character_id == req.character_id,
            models.PartyMember.status == models.MemberStatus.invited,
        )
        .first()
    )
    if not member:
        raise HTTPException(404, "Приглашение не найдено")

    if not req.accept:
        db.delete(member)
        db.commit()
        return None

    if crud.get_accepted_membership(db, req.character_id):
        raise HTTPException(409, "Вы уже состоите в отряде")
    if crud.count_committed_members(db, party_id) > settings.PARTY_MAX_SIZE:
        raise HTTPException(400, "Отряд уже заполнен")
    # FEAT-239 (use-time): another character of this account may have joined meanwhile (or FEAT-240 links) —
    # the invite is dropped.
    if account_links.same_account_character_ids(
            db, req.character_id, _squad_character_ids(db, party_id, [models.MemberStatus.accepted])):
        db.delete(member)
        db.commit()
        raise HTTPException(403, account_links.PARTY_MESSAGE)

    member.status = models.MemberStatus.accepted
    # Drop this character's pending invites to OTHER parties (one squad only).
    db.query(models.PartyMember).filter(
        models.PartyMember.character_id == req.character_id,
        models.PartyMember.status == models.MemberStatus.invited,
        models.PartyMember.party_id != party_id,
    ).delete(synchronize_session=False)
    db.commit()
    party = crud.get_party(db, party_id)
    return crud.build_party_out(db, party)


@router.post("/{party_id}/leave")
def leave_party(
    party_id: int,
    req: schemas.PartyLeave,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    _require_owned(db, req.character_id, current_user)
    party = crud.get_party(db, party_id)
    if not party:
        raise HTTPException(404, "Отряд не найден")
    member = (
        db.query(models.PartyMember)
        .filter(
            models.PartyMember.party_id == party_id,
            models.PartyMember.character_id == req.character_id,
        )
        .first()
    )
    if not member:
        raise HTTPException(404, "Вы не состоите в этом отряде")

    was_leader = member.is_leader
    if was_leader:
        successor = (
            db.query(models.PartyMember)
            .filter(
                models.PartyMember.party_id == party_id,
                models.PartyMember.status == models.MemberStatus.accepted,
                models.PartyMember.character_id != req.character_id,
            )
            .order_by(models.PartyMember.joined_at.asc())
            .first()
        )
        if successor:
            db.delete(member)
            successor.is_leader = True
            party.leader_character_id = successor.character_id
            db.commit()
            return {"detail": "left", "disbanded": False, "new_leader": successor.character_id}
        # No accepted successor — disband the whole squad.
        db.query(models.PartyMember).filter(models.PartyMember.party_id == party_id).delete(synchronize_session=False)
        db.delete(party)
        db.commit()
        return {"detail": "left", "disbanded": True}

    db.delete(member)
    db.commit()
    return {"detail": "left", "disbanded": False}


@router.patch("/{party_id}", response_model=schemas.PartyOut)
def update_party(
    party_id: int,
    req: schemas.PartyUpdate,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    party = crud.get_party(db, party_id)
    if not party:
        raise HTTPException(404, "Отряд не найден")
    _require_owned(db, party.leader_character_id, current_user)  # leader-only
    if req.name is not None:
        party.name = req.name
    if req.avatar is not None:
        party.avatar = req.avatar
    db.commit()
    db.refresh(party)
    return crud.build_party_out(db, party)


@router.delete("/{party_id}")
def disband_party(
    party_id: int,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    party = crud.get_party(db, party_id)
    if not party:
        raise HTTPException(404, "Отряд не найден")
    _require_owned(db, party.leader_character_id, current_user)  # leader-only
    db.query(models.PartyMember).filter(models.PartyMember.party_id == party_id).delete(synchronize_session=False)
    db.delete(party)
    db.commit()
    return {"detail": "disbanded"}


app.include_router(router)


@app.get("/party/health")
def health():
    return {"status": "ok"}
