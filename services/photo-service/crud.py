from sqlalchemy import text
from sqlalchemy.orm import Session
from models import (
    User, Character, Area, Country, Region, District,
    Location, Skill, SkillRank, Item, GameRule, Race, Subrace,
    MobTemplate, Recipe, Conversation, ConversationParticipant, ClickableZone,
    OriginCountry,
)


def get_character_owner_id(db: Session, character_id: int):
    """Returns user_id of character owner, or None if not found."""
    character = db.query(Character).filter(Character.id == character_id).first()
    return character.user_id if character else None


def update_user_avatar(db: Session, user_id: int, avatar_url: str):
    user = db.query(User).filter(User.id == user_id).first()
    if user:
        user.avatar = avatar_url
        db.commit()


def get_user_avatar(db: Session, user_id: int):
    user = db.query(User).filter(User.id == user_id).first()
    return user.avatar if user else None


def update_character_avatar(db: Session, character_id: int, avatar_url: str, user_id: int):
    character = db.query(Character).filter(Character.id == character_id).first()
    if character:
        character.avatar = avatar_url
        db.commit()


def get_character_avatar(db: Session, character_id: int):
    character = db.query(Character).filter(Character.id == character_id).first()
    return character.avatar if character else None


def update_area_map_image(db: Session, area_id: int, map_url: str):
    area = db.query(Area).filter(Area.id == area_id).first()
    if area:
        area.map_image_url = map_url
        db.commit()


# 1) Обновляем map_image_url в таблице Countries
MAP_OUTLINE_PARENTS = {"area": Area, "country": Country}


def get_map_parent(db: Session, parent_type: str, parent_id: int):
    """Area or Country row owning a map with clickable zones, or None."""
    model = MAP_OUTLINE_PARENTS.get(parent_type)
    return db.query(model).filter(model.id == parent_id).first() if model else None


def get_clickable_zone(db: Session, zone_id: int):
    return db.query(ClickableZone).filter(ClickableZone.id == zone_id).first()


def get_clickable_zones(db: Session, parent_type: str, parent_id: int):
    return (
        db.query(ClickableZone)
        .filter(ClickableZone.parent_type == parent_type, ClickableZone.parent_id == parent_id)
        .order_by(ClickableZone.id)
        .all()
    )


def update_country_map_image(db: Session, country_id: int, map_url: str):
    country = db.query(Country).filter(Country.id == country_id).first()
    if country:
        country.map_image_url = map_url
        db.commit()


def update_country_emblem(db: Session, country_id: int, emblem_url: str):
    country = db.query(Country).filter(Country.id == country_id).first()
    if country:
        country.emblem_url = emblem_url
        db.commit()


# 2) Обновляем map_image_url в таблице Regions
def update_region_map_image(db: Session, region_id: int, map_url: str):
    region = db.query(Region).filter(Region.id == region_id).first()
    if region:
        region.map_image_url = map_url
        db.commit()


# 3) Обновляем image_url в таблице Regions
def update_region_image(db: Session, region_id: int, image_url: str):
    region = db.query(Region).filter(Region.id == region_id).first()
    if region:
        region.image_url = image_url
        db.commit()


# 4) Обновляем image_url в таблице Districts
def update_district_image(db: Session, district_id: int, image_url: str):
    district = db.query(District).filter(District.id == district_id).first()
    if district:
        district.image_url = image_url
        db.commit()


# 4b) Обновляем map_icon_url в таблице Districts
def update_district_icon(db: Session, district_id: int, icon_url: str):
    district = db.query(District).filter(District.id == district_id).first()
    if district:
        district.map_icon_url = icon_url
        db.commit()


def get_district_map_icon_url(db: Session, district_id: int):
    district = db.query(District).filter(District.id == district_id).first()
    return district.map_icon_url if district else None


# 4c) Обновляем map_image_url в таблице Districts
def update_district_map_image(db: Session, district_id: int, map_url: str):
    district = db.query(District).filter(District.id == district_id).first()
    if district:
        district.map_image_url = map_url
        db.commit()


# 5) Обновляем image_url в таблице Locations
def update_location_image(db: Session, location_id: int, image_url: str):
    location = db.query(Location).filter(Location.id == location_id).first()
    if location:
        location.image_url = image_url
        db.commit()


# 6) Обновляем map_icon_url в таблице Locations
def update_location_icon(db: Session, location_id: int, icon_url: str):
    location = db.query(Location).filter(Location.id == location_id).first()
    if location:
        location.map_icon_url = icon_url
        db.commit()


def get_location_map_icon_url(db: Session, location_id: int):
    location = db.query(Location).filter(Location.id == location_id).first()
    return location.map_icon_url if location else None


def update_skill_image(db: Session, skill_id: int, image_url: str):
    skill = db.query(Skill).filter(Skill.id == skill_id).first()
    if skill:
        skill.skill_image = image_url
        db.commit()


def update_skill_rank_image(db: Session, skill_rank_id: int, image_url: str):
    rank = db.query(SkillRank).filter(SkillRank.id == skill_rank_id).first()
    if rank:
        rank.rank_image = image_url
        db.commit()


def update_item_image(db: Session, item_id: int, image_url: str, full_image_url: str = None):
    """Set the icon; also replaces the uncropped original when one is given."""
    item = db.query(Item).filter(Item.id == item_id).first()
    if item:
        item.image = image_url
        if full_image_url is not None:
            item.full_image = full_image_url
        db.commit()


def get_item_full_image(db: Session, item_id: int):
    item = db.query(Item).filter(Item.id == item_id).first()
    return item.full_image if item else None


def update_rule_image(db: Session, rule_id: int, image_url: str):
    rule = db.query(GameRule).filter(GameRule.id == rule_id).first()
    if rule:
        rule.image_url = image_url
        db.commit()


def update_profile_bg_image(db: Session, user_id: int, image_url):
    user = db.query(User).filter(User.id == user_id).first()
    if user:
        user.profile_bg_image = image_url
        db.commit()


def get_profile_bg_image(db: Session, user_id: int):
    user = db.query(User).filter(User.id == user_id).first()
    return user.profile_bg_image if user else None


def update_race_image(db: Session, race_id: int, image_url: str):
    race = db.query(Race).filter(Race.id_race == race_id).first()
    if race:
        race.image = image_url
        db.commit()


def update_subrace_image(db: Session, subrace_id: int, image_url: str):
    subrace = db.query(Subrace).filter(Subrace.id_subrace == subrace_id).first()
    if subrace:
        subrace.image = image_url
        db.commit()


def origin_exists(db: Session, origin_id: int) -> bool:
    return db.query(OriginCountry.id).filter(OriginCountry.id == origin_id).first() is not None


def update_origin_image(db: Session, origin_id: int, kind: str, url: str) -> bool:
    """Set the origin's emblem (kind="emblem") or map (kind="map"). False when the origin is gone."""
    origin = db.query(OriginCountry).filter(OriginCountry.id == origin_id).first()
    if origin is None:
        return False
    if kind == "emblem":
        origin.emblem_url = url
    else:
        origin.map_image_url = url
    db.commit()
    return True


def update_mob_template_avatar(db: Session, mob_template_id: int, avatar_url: str):
    """Set a mob template's avatar and pass it on to the mobs already spawned from it.

    A spawned mob is its own `characters` row that copies the template avatar at spawn time, so mobs placed
    before the picture was uploaded would keep an empty one (no picture on the battle card). Only spawned mobs
    whose avatar is still empty or still the template's previous picture are updated.
    """
    mob = db.query(MobTemplate).filter(MobTemplate.id == mob_template_id).first()
    if mob:
        old_avatar = mob.avatar or ""
        mob.avatar = avatar_url
        db.execute(
            text(
                "UPDATE characters SET avatar = :new_avatar "
                "WHERE id IN (SELECT character_id FROM active_mobs WHERE mob_template_id = :template_id) "
                "AND (avatar IS NULL OR avatar = '' OR avatar = :old_avatar)"
            ),
            {"new_avatar": avatar_url, "template_id": mob_template_id, "old_avatar": old_avatar},
        )
        db.commit()


def is_conversation_participant(db: Session, conversation_id: int, user_id: int) -> bool:
    """True if user_id participates in the conversation."""
    return (
        db.query(ConversationParticipant)
        .filter(
            ConversationParticipant.conversation_id == conversation_id,
            ConversationParticipant.user_id == user_id,
        )
        .first()
    ) is not None


def get_conversation_type(db: Session, conversation_id: int):
    """Return the conversation type ('direct'/'group') or None if not found."""
    conv = db.query(Conversation).filter(Conversation.id == conversation_id).first()
    return conv.type if conv else None


def get_conversation_created_by(db: Session, conversation_id: int):
    """Return the conversation creator's user_id, or None if not found."""
    conv = db.query(Conversation).filter(Conversation.id == conversation_id).first()
    return conv.created_by if conv else None


def update_conversation_avatar(db: Session, conversation_id: int, avatar_url):
    conv = db.query(Conversation).filter(Conversation.id == conversation_id).first()
    if conv:
        conv.avatar = avatar_url
        db.commit()


def get_conversation_avatar(db: Session, conversation_id: int):
    conv = db.query(Conversation).filter(Conversation.id == conversation_id).first()
    return conv.avatar if conv else None


def update_recipe_image(db: Session, recipe_id: int, image_url: str):
    """Update recipe icon and sync image to the auto-created recipe item."""
    recipe = db.query(Recipe).filter(Recipe.id == recipe_id).first()
    if recipe:
        recipe.icon = image_url
        db.commit()
    # Also update the auto-created recipe item's image (item_type='recipe', blueprint_recipe_id=recipe_id)
    from sqlalchemy import text
    db.execute(
        text("UPDATE items SET image = :url WHERE blueprint_recipe_id = :rid AND item_type = 'recipe'"),
        {"url": image_url, "rid": recipe_id},
    )
    db.commit()
