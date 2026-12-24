import io
import os
import time
import traceback
from uuid import uuid4

import json
import logging
from typing import List, Literal, Optional

from pydantic import BaseModel, confloat, conint, conlist

from fastapi import FastAPI, File, UploadFile, HTTPException, Form, Depends
from sqlalchemy.orm import Session
from database import get_db
from crud import (
    update_user_avatar, get_user_avatar,
    update_character_avatar, get_character_avatar, update_location_image,
    update_district_image, update_district_icon, update_district_map_image,
    update_region_image, update_region_map_image,
    update_country_map_image,
    update_area_map_image, update_country_emblem,
    update_skill_rank_image, update_skill_image, update_item_image, get_item_full_image, update_rule_image,
    update_profile_bg_image, get_profile_bg_image, get_character_owner_id,
    update_race_image, update_subrace_image, update_location_icon,
    update_mob_template_avatar, update_recipe_image,
    get_district_map_icon_url, get_location_map_icon_url,
    update_conversation_avatar, get_conversation_avatar,
    is_conversation_participant, get_conversation_type, get_conversation_created_by,
    get_map_parent, get_clickable_zones, get_clickable_zone,
    origin_exists, update_origin_image,
)
import map_outlines
from utils import (
    convert_to_webp, generate_unique_filename, upload_file_to_s3, delete_s3_file, validate_image_mime,
    normalize_orientation, crop_image, download_s3_file,
)
import avatar_crop
from fastapi.middleware.cors import CORSMiddleware
from auth_http import get_admin_user, get_current_user_via_http, require_permission

app = FastAPI()

cors_origins = os.environ.get("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.post("/photo/change_user_avatar_photo")
async def change_user_avatar_photo(
    user_id: int = Form(...),
    file: UploadFile = File(...),
    crop_x: Optional[float] = Form(None),
    crop_y: Optional[float] = Form(None),
    crop_width: Optional[float] = Form(None),
    crop_height: Optional[float] = Form(None),
    current_user = Depends(get_current_user_via_http),
    db: Session = Depends(get_db),
):
    """The avatar is the chosen square (crop_* in source pixels); the whole
    picture is kept for re-framing (see avatar_crop)."""
    if user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Вы можете загружать только свой аватар")
    validate_image_mime(file)
    box = avatar_crop.crop_box(crop_x, crop_y, crop_width, crop_height)
    try:
        avatar_url = avatar_crop.upload_framed(
            file.file, f"profile_photo_{user_id}_{uuid4().hex}", "user_avatars", box)
        update_user_avatar(db, user_id, avatar_url)
        return {"message": "Фото успешно загружено", "avatar_url": avatar_url}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/recrop_user_avatar")
async def recrop_user_avatar(
    user_id: int = Form(...),
    crop_x: float = Form(...),
    crop_y: float = Form(...),
    crop_width: float = Form(...),
    crop_height: float = Form(...),
    current_user = Depends(get_current_user_via_http),
    db: Session = Depends(get_db),
):
    """A new frame for the current avatar, cut from its whole picture."""
    if user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Вы можете менять только свой аватар")
    try:
        avatar_url = avatar_crop.reframe(get_user_avatar(db, user_id), (crop_x, crop_y, crop_width, crop_height))
        update_user_avatar(db, user_id, avatar_url)
        return {"message": "Кадр аватара обновлён", "avatar_url": avatar_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/photo/delete_user_avatar_photo")
async def delete_user_avatar_photo(user_id: int, current_user = Depends(get_current_user_via_http), db: Session = Depends(get_db)):
    if user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Вы можете удалять только свой аватар")
    try:
        avatar_url = get_user_avatar(db, user_id)
        if not avatar_url:
            raise HTTPException(status_code=404, detail="Пользователь не найден или аватар не установлен")

        delete_s3_file(avatar_url)
        update_user_avatar(db, user_id, None)
        return {"message": "Фото успешно удалено"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/photo/change_group_avatar")
async def change_group_avatar(conversation_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(get_current_user_via_http), db: Session = Depends(get_db)):
    if get_conversation_type(db, conversation_id) != "group":
        raise HTTPException(status_code=400, detail="Аватар можно задать только групповому чату")
    if get_conversation_created_by(db, conversation_id) != current_user.id:
        raise HTTPException(status_code=403, detail="Только создатель беседы может менять аватар")
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("group_avatar", conversation_id, extension=result.extension)
        avatar_url = upload_file_to_s3(result.data, unique_filename, subdirectory="group_avatars", content_type=result.content_type)
        update_conversation_avatar(db, conversation_id, avatar_url)
        return {"message": "Аватар беседы обновлён", "avatar_url": avatar_url}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/photo/delete_group_avatar")
async def delete_group_avatar(conversation_id: int, current_user = Depends(get_current_user_via_http), db: Session = Depends(get_db)):
    if get_conversation_created_by(db, conversation_id) != current_user.id:
        raise HTTPException(status_code=403, detail="Только создатель беседы может менять аватар")
    try:
        avatar_url = get_conversation_avatar(db, conversation_id)
        if avatar_url:
            delete_s3_file(avatar_url)
        update_conversation_avatar(db, conversation_id, None)
        return {"message": "Аватар беседы удалён"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/upload_chat_image")
async def upload_chat_image(file: UploadFile = File(...), current_user = Depends(get_current_user_via_http)):
    """Upload an image for a chat message. Returns the S3 URL; no DB write
    (the URL is attached to the message by notification-service on send)."""
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("chat_image", current_user.id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="chat_images", content_type=result.content_type)
        return {"image_url": image_url}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _own_character(db: Session, character_id: int, current_user) -> None:
    owner_id = get_character_owner_id(db, character_id)
    if owner_id is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Вы можете загружать аватар только своего персонажа")


@app.post("/photo/change_character_avatar_photo")
async def change_character_avatar_photo(
    character_id: int = Form(...),
    user_id: int = Form(...),
    file: UploadFile = File(...),
    crop_x: Optional[float] = Form(None),
    crop_y: Optional[float] = Form(None),
    crop_width: Optional[float] = Form(None),
    crop_height: Optional[float] = Form(None),
    current_user = Depends(get_current_user_via_http),
    db: Session = Depends(get_db),
):
    _own_character(db, character_id, current_user)
    validate_image_mime(file)
    box = avatar_crop.crop_box(crop_x, crop_y, crop_width, crop_height)
    try:
        avatar_url = avatar_crop.upload_framed(
            file.file, f"profile_photo_{character_id}_{uuid4().hex}", "character_avatars", box)
        update_character_avatar(db, character_id, avatar_url, user_id)
        return {"message": "Фото успешно загружено", "avatar_url": avatar_url}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/recrop_character_avatar")
async def recrop_character_avatar(
    character_id: int = Form(...),
    crop_x: float = Form(...),
    crop_y: float = Form(...),
    crop_width: float = Form(...),
    crop_height: float = Form(...),
    current_user = Depends(get_current_user_via_http),
    db: Session = Depends(get_db),
):
    """A new frame for the character's avatar, cut from its whole picture."""
    _own_character(db, character_id, current_user)
    try:
        avatar_url = avatar_crop.reframe(
            get_character_avatar(db, character_id), (crop_x, crop_y, crop_width, crop_height))
        update_character_avatar(db, character_id, avatar_url, current_user.id)
        return {"message": "Кадр аватара обновлён", "avatar_url": avatar_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_npc_avatar")
async def change_npc_avatar(
    character_id: int = Form(...),
    file: UploadFile = File(...),
    current_user=Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """Admin-only: upload avatar for an NPC character."""
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("npc_avatar", character_id, extension=result.extension)
        avatar_url = upload_file_to_s3(result.data, unique_filename, subdirectory="character_avatars", content_type=result.content_type)
        update_character_avatar(db, character_id, avatar_url, current_user.id)
        return {"message": "Аватар НПС загружен", "avatar_url": avatar_url}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_mob_avatar")
async def change_mob_avatar(
    mob_template_id: int = Form(...),
    file: UploadFile = File(...),
    current_user=Depends(get_admin_user),
    db: Session = Depends(get_db),
):
    """Admin-only: upload avatar for a mob template."""
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("mob_avatar", mob_template_id, extension=result.extension)
        avatar_url = upload_file_to_s3(result.data, unique_filename, subdirectory="mob_avatars", content_type=result.content_type)
        update_mob_template_avatar(db, mob_template_id, avatar_url)
        return {"message": "Аватар моба загружен", "avatar_url": avatar_url}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


logger = logging.getLogger("photo-service")


# ---------------------------------------------------------------------------
# Precise coastline outlines for clickable map zones (areas and countries)
# ---------------------------------------------------------------------------

class MapPoint(BaseModel):
    x: confloat(ge=0, le=100)
    y: confloat(ge=0, le=100)


class MapOutlineRequest(BaseModel):
    parent_type: Literal["area", "country"]
    parent_id: conint(ge=1)
    samples: conlist(MapPoint, min_items=1, max_items=8)
    tolerance: confloat(ge=1, le=60) = 18
    # Set = work on this one zone and store the settings on it instead of the map
    zone_id: Optional[conint(ge=1)] = None


def _load_map_image(parent):
    if not parent.map_image_url:
        raise HTTPException(status_code=404, detail="У карты нет изображения")
    return map_outlines.decode_image(download_s3_file(parent.map_image_url))


def _zone_points(zone):
    return [(p["x"], p["y"]) for p in (zone.zone_data or [])]


def _settings_land(img, settings: dict, cache: dict):
    """Land mask for a settings dict, computed once per distinct settings."""
    key = json.dumps(settings, sort_keys=True)
    if key not in cache:
        samples = [(p["x"], p["y"]) for p in settings["samples"]]
        cache[key] = map_outlines.land_mask(img, samples, settings["tolerance"])
    return cache[key]


def _get_zone_of_map(db: Session, zone_id: int, parent_type: str, parent_id: int):
    zone = get_clickable_zone(db, zone_id)
    if zone is None or zone.parent_type != parent_type or zone.parent_id != parent_id:
        raise HTTPException(status_code=404, detail="Зона не найдена на этой карте")
    return zone


def _recompute_zone_outlines(db: Session, parent, parent_type: str, parent_id: int, zones=None):
    """Recompute precise_path of zones (all of the map by default). A zone uses its own
    land_settings when it has them, otherwise the map's; with neither it is left alone.
    Returns (updated count, ids of zones where no land was found)."""
    map_settings = json.loads(parent.map_land_settings) if parent.map_land_settings else None
    zones = get_clickable_zones(db, parent_type, parent_id) if zones is None else zones
    if not any(z.land_settings for z in zones) and map_settings is None:
        return 0, []

    img = _load_map_image(parent)
    cache: dict = {}
    updated, empty = 0, []
    for zone in zones:
        settings = json.loads(zone.land_settings) if zone.land_settings else map_settings
        if settings is None:
            continue
        zone.precise_path = map_outlines.zone_path(_settings_land(img, settings, cache), _zone_points(zone))
        if zone.precise_path:
            updated += 1
        else:
            empty.append(zone.id)
    return updated, empty


def _refresh_outlines_after_map_upload(db: Session, parent_type: str, parent_id: int) -> Optional[str]:
    """A new map image makes old outlines wrong: recompute with the saved settings.
    Returns a warning for the response if that failed (the upload itself succeeded)."""
    parent = get_map_parent(db, parent_type, parent_id)
    if parent is None:
        return None
    try:
        _recompute_zone_outlines(db, parent, parent_type, parent_id)
        db.commit()
        return None
    except Exception as e:
        db.rollback()
        logger.error("Outline recompute failed for %s %s: %s", parent_type, parent_id, e)
        return "Карта загружена, но контуры по берегу пересчитать не удалось — примените их заново в редакторе зон"


@app.get("/photo/map_outlines/settings/{parent_type}/{parent_id}")
def get_map_outline_settings(
    parent_type: Literal["area", "country"],
    parent_id: int,
    current_user=Depends(require_permission("locations:update")),
    db: Session = Depends(get_db),
):
    parent = get_map_parent(db, parent_type, parent_id)
    if parent is None:
        raise HTTPException(status_code=404, detail="Карта не найдена")
    return json.loads(parent.map_land_settings) if parent.map_land_settings else None


@app.post("/photo/map_outlines/preview")
def preview_map_outlines(
    body: MapOutlineRequest,
    current_user=Depends(require_permission("locations:update")),
    db: Session = Depends(get_db),
):
    """Show which pixels count as land for the given water samples (inside one zone if zone_id is set)."""
    parent = get_map_parent(db, body.parent_type, body.parent_id)
    if parent is None:
        raise HTTPException(status_code=404, detail="Карта не найдена")
    zone = _get_zone_of_map(db, body.zone_id, body.parent_type, body.parent_id) if body.zone_id else None
    try:
        img = _load_map_image(parent)
        land = map_outlines.land_mask(img, [(p.x, p.y) for p in body.samples], body.tolerance)
        if zone is not None:
            land = map_outlines.restrict_to_zone(land, _zone_points(zone))
        mask_png, land_ratio = map_outlines.preview_png(land)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    height, width = land.shape[:2]
    return {"mask_png": mask_png, "width": width, "height": height, "land_ratio": round(land_ratio, 4)}


@app.post("/photo/map_outlines/apply")
def apply_map_outlines(
    body: MapOutlineRequest,
    current_user=Depends(require_permission("locations:update")),
    db: Session = Depends(get_db),
):
    """Save land settings and recompute exact outlines: for the whole map, or for one zone
    (then the settings become that zone's own)."""
    parent = get_map_parent(db, body.parent_type, body.parent_id)
    if parent is None:
        raise HTTPException(status_code=404, detail="Карта не найдена")
    settings = json.dumps({"samples": [p.dict() for p in body.samples], "tolerance": body.tolerance})
    try:
        if body.zone_id:
            zone = _get_zone_of_map(db, body.zone_id, body.parent_type, body.parent_id)
            zone.land_settings = settings
            updated, empty = _recompute_zone_outlines(db, parent, body.parent_type, body.parent_id, zones=[zone])
        else:
            parent.map_land_settings = settings
            updated, empty = _recompute_zone_outlines(db, parent, body.parent_type, body.parent_id)
    except HTTPException:
        db.rollback()
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    db.commit()
    return {"zones_updated": updated, "zones_empty": empty}


@app.delete("/photo/map_outlines/zone/{zone_id}/settings")
def reset_zone_outline_settings(
    zone_id: int,
    current_user=Depends(require_permission("locations:update")),
    db: Session = Depends(get_db),
):
    """Drop a zone's own land settings; it goes back to the map's (recomputed if the map has any)."""
    zone = get_clickable_zone(db, zone_id)
    if zone is None:
        raise HTTPException(status_code=404, detail="Зона не найдена")
    parent = get_map_parent(db, zone.parent_type, zone.parent_id)
    if parent is None:
        raise HTTPException(status_code=404, detail="Карта не найдена")
    zone.land_settings = None
    try:
        _recompute_zone_outlines(db, parent, zone.parent_type, zone.parent_id, zones=[zone])
    except HTTPException:
        db.rollback()
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    db.commit()
    return {"precise_path": zone.precise_path}


@app.post("/photo/change_area_map")
async def change_area_map_photo(area_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает карту области (map_image_url) в таблице Areas.
    Сохранение файлов происходит в папке /media/maps/.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("area_map", area_id, extension=result.extension)

        # Сохраняем файл в подкаталог "maps"
        map_url = upload_file_to_s3(result.data, unique_filename, subdirectory="maps", content_type=result.content_type)

        # Обновляем поле map_image_url в таблице Areas
        update_area_map_image(db, area_id, map_url)

        response = {
            "message": "Карта области успешно загружена",
            "map_image_url": map_url
        }
        outlines_warning = _refresh_outlines_after_map_upload(db, "area", area_id)
        if outlines_warning:
            response["outlines_warning"] = outlines_warning
        return response
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_country_map")
async def change_country_map_photo(country_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает карту страны (map_image_url) в таблице Countries.
    Сохранение файлов происходит в папке /media/maps/.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("country_map", country_id, extension=result.extension)

        # Сохраняем файл в подкаталог "maps"
        map_url = upload_file_to_s3(result.data, unique_filename, subdirectory="maps", content_type=result.content_type)

        # Обновляем поле map_image_url в таблице Countries
        update_country_map_image(db, country_id, map_url)

        response = {
            "message": "Карта страны успешно загружена",
            "map_image_url": map_url
        }
        outlines_warning = _refresh_outlines_after_map_upload(db, "country", country_id)
        if outlines_warning:
            response["outlines_warning"] = outlines_warning
        return response
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_country_emblem")
async def change_country_emblem(country_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает эмблему страны (emblem_url) в таблице Countries.
    Сохранение файлов происходит в папке /media/emblems/.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("country_emblem", country_id, extension=result.extension)

        file_url = upload_file_to_s3(result.data, unique_filename, subdirectory="emblems", content_type=result.content_type)

        update_country_emblem(db, country_id, file_url)

        return {
            "message": "Эмблема страны успешно загружена",
            "emblem_url": file_url
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 2) Добавить фотографию карты региона
@app.post("/photo/change_region_map")
async def change_region_map_photo(region_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает карту региона (map_image_url) в таблице Regions.
    Сохранение файлов происходит в папке /media/maps/.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("region_map", region_id, extension=result.extension)
        map_url = upload_file_to_s3(result.data, unique_filename, subdirectory="maps", content_type=result.content_type)

        update_region_map_image(db, region_id, map_url)

        return {
            "message": "Карта региона успешно загружена",
            "map_image_url": map_url
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 3) Добавить изображение для региона (image_url)
@app.post("/photo/change_region_image")
async def change_region_image(region_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает обычное изображение региона (image_url) в таблице Regions.
    Сохранение файлов происходит в папке /media/locations/.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("region_image", region_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="locations", content_type=result.content_type)

        update_region_image(db, region_id, image_url)

        return {
            "message": "Изображение региона успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 4) Добавить изображение для района (District, image_url)
@app.post("/photo/change_district_image")
async def change_district_image(district_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает изображение для района (image_url) в таблице Districts.
    Сохранение файлов происходит в папке /media/locations/.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("district_image", district_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="locations", content_type=result.content_type)

        update_district_image(db, district_id, image_url)

        return {
            "message": "Изображение района успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 4b) Загрузить иконку района для карты региона (map_icon_url)
@app.post("/photo/change_district_icon")
async def change_district_icon(district_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает иконку района для отображения на карте региона (map_icon_url).
    Сохранение файлов происходит в папке /media/district_icons/.
    """
    validate_image_mime(file)
    try:
        old_icon_url = get_district_map_icon_url(db, district_id)

        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("district_icon", district_id, extension=result.extension)
        file_url = upload_file_to_s3(result.data, unique_filename, subdirectory="district_icons", content_type=result.content_type)

        update_district_icon(db, district_id, file_url)

        if old_icon_url:
            try:
                delete_s3_file(old_icon_url)
            except Exception as del_err:
                print(f"[change_district_icon] failed to delete old S3 icon {old_icon_url}: {del_err}")

        return {
            "message": "Иконка района успешно загружена",
            "map_icon_url": file_url
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 4d) Загрузить карту района/города (map_image_url)
@app.post("/photo/change_district_map")
async def change_district_map_photo(district_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает карту района/города (map_image_url) в таблице Districts.
    Сохранение файлов происходит в папке /media/maps/.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("district_map", district_id, extension=result.extension)
        map_url = upload_file_to_s3(result.data, unique_filename, subdirectory="maps", content_type=result.content_type)

        update_district_map_image(db, district_id, map_url)

        return {
            "message": "Карта района успешно загружена",
            "map_image_url": map_url
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 5) Добавить изображение для локации (Location, image_url)
@app.post("/photo/change_location_image")
async def change_location_image(location_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("location_image", location_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="locations", content_type=result.content_type)

        update_location_image(db, location_id, image_url)

        return {
            "message": "Изображение локации успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 6) Загрузить иконку локации для карты региона (map_icon_url)
@app.post("/photo/change_location_icon")
async def change_location_icon(location_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает иконку локации для отображения на карте региона (map_icon_url).
    Сохранение файлов происходит в папке /media/location_icons/.
    """
    validate_image_mime(file)
    try:
        old_icon_url = get_location_map_icon_url(db, location_id)

        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("location_icon", location_id, extension=result.extension)
        file_url = upload_file_to_s3(result.data, unique_filename, subdirectory="location_icons", content_type=result.content_type)

        update_location_icon(db, location_id, file_url)

        if old_icon_url:
            try:
                delete_s3_file(old_icon_url)
            except Exception as del_err:
                print(f"[change_location_icon] failed to delete old S3 icon {old_icon_url}: {del_err}")

        return {
            "message": "Иконка локации успешно загружена",
            "map_icon_url": file_url
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_skill_image")
async def change_skill_image(skill_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает или заменяет изображение для навыка (Skill).
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("skill_image", skill_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="skills", content_type=result.content_type)

        update_skill_image(db, skill_id, image_url)

        return {
            "message": "Изображение навыка успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_skill_rank_image")
async def change_skill_rank_image(skill_rank_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает или заменяет изображение для ранга навыка (SkillRank).
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("skill_rank_image", skill_rank_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="skill_ranks", content_type=result.content_type)

        update_skill_rank_image(db, skill_rank_id, image_url)

        return {
            "message": "Изображение ранга навыка успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

def _item_crop_box(crop_x, crop_y, crop_width, crop_height):
    """All four crop fields together, or none of them (= icon is the whole picture)."""
    values = (crop_x, crop_y, crop_width, crop_height)
    if all(v is None for v in values):
        return None
    if any(v is None for v in values):
        raise HTTPException(status_code=400, detail="Область обрезки задана не полностью")
    return values


@app.post("/photo/change_item_image")
async def change_item_image(
    item_id: int = Form(...),
    file: UploadFile = File(...),
    crop_x: Optional[float] = Form(None),
    crop_y: Optional[float] = Form(None),
    crop_width: Optional[float] = Form(None),
    crop_height: Optional[float] = Form(None),
    current_user = Depends(require_permission("photos:upload")),
    db: Session = Depends(get_db),
):
    """
    Загружает изображение предмета. Оригинал сохраняется в items.full_image,
    а иконка (items.image) вырезается из него по области crop_* (в пикселях
    оригинала). Без области иконкой становится вся картинка.
    """
    validate_image_mime(file)
    crop_box = _item_crop_box(crop_x, crop_y, crop_width, crop_height)
    try:
        raw = normalize_orientation(file.file.read())
        original = convert_to_webp(io.BytesIO(raw))
        full_image_url = upload_file_to_s3(
            original.data,
            generate_unique_filename("item_full_image", item_id, extension=original.extension),
            subdirectory="items",
            content_type=original.content_type,
        )

        image_url = full_image_url
        if crop_box:
            icon = crop_image(raw, *crop_box)
            image_url = upload_file_to_s3(
                icon.data,
                generate_unique_filename("item_image", item_id, extension=icon.extension),
                subdirectory="items",
                content_type=icon.content_type,
            )

        update_item_image(db, item_id, image_url, full_image_url)

        return {
            "message": "Изображение предмета успешно загружено",
            "image_url": image_url,
            "full_image_url": full_image_url,
        }
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/recrop_item_image")
async def recrop_item_image(
    item_id: int = Form(...),
    crop_x: float = Form(...),
    crop_y: float = Form(...),
    crop_width: float = Form(...),
    crop_height: float = Form(...),
    current_user = Depends(require_permission("photos:upload")),
    db: Session = Depends(get_db),
):
    """
    Заново вырезает иконку предмета из уже загруженного оригинала,
    не требуя повторной загрузки файла.
    """
    full_image_url = get_item_full_image(db, item_id)
    if not full_image_url:
        raise HTTPException(
            status_code=404,
            detail="У предмета нет исходного изображения — загрузите картинку заново",
        )
    try:
        icon = crop_image(download_s3_file(full_image_url), crop_x, crop_y, crop_width, crop_height)
        image_url = upload_file_to_s3(
            icon.data,
            generate_unique_filename("item_image", item_id, extension=icon.extension),
            subdirectory="items",
            content_type=icon.content_type,
        )
        update_item_image(db, item_id, image_url)

        return {
            "message": "Иконка предмета обновлена",
            "image_url": image_url,
            "full_image_url": full_image_url,
        }
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/photo/change_rule_image")
async def change_rule_image(rule_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает или заменяет изображение для блока правил (GameRule).
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("rule_image", rule_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="rules", content_type=result.content_type)

        update_rule_image(db, rule_id, image_url)

        return {
            "message": "Изображение правила успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_race_image")
async def change_race_image(race_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает или заменяет изображение расы.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("race_image", race_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="race_images", content_type=result.content_type)

        update_race_image(db, race_id, image_url)

        return {
            "message": "Изображение расы успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_subrace_image")
async def change_subrace_image(subrace_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает или заменяет изображение подрасы.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("subrace_image", subrace_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="race_images", content_type=result.content_type)

        update_subrace_image(db, subrace_id, image_url)

        return {
            "message": "Изображение подрасы успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


ORIGIN_IMAGE_KINDS = {
    # kind -> (S3 subdirectory, filename prefix, response field, success message)
    "emblem": ("emblems", "origin_emblem", "emblem_url", "Герб происхождения загружен"),
    "map": ("maps", "origin_map", "map_image_url", "Карта происхождения загружена"),
}


def _upload_origin_image(kind: str, origin_id: int, file: UploadFile, db: Session) -> dict:
    validate_image_mime(file)
    if not origin_exists(db, origin_id):
        raise HTTPException(status_code=404, detail="Происхождение не найдено")
    subdirectory, prefix, field, message = ORIGIN_IMAGE_KINDS[kind]
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename(prefix, origin_id, extension=result.extension)
        url = upload_file_to_s3(result.data, unique_filename, subdirectory=subdirectory,
                                content_type=result.content_type)
        if not update_origin_image(db, origin_id, kind, url):
            raise HTTPException(status_code=404, detail="Происхождение не найдено")
        return {"message": message, field: url}
    except HTTPException:
        raise
    except Exception:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail="Не удалось загрузить изображение")


@app.post("/photo/change_origin_emblem")
async def change_origin_emblem(origin_id: int = Form(...), file: UploadFile = File(...),
                               current_user = Depends(require_permission("photos:upload")),
                               db: Session = Depends(get_db)):
    """Uploads an origin's emblem (origin_countries.emblem_url) from the admin's device."""
    return _upload_origin_image("emblem", origin_id, file, db)


@app.post("/photo/change_origin_map")
async def change_origin_map(origin_id: int = Form(...), file: UploadFile = File(...),
                            current_user = Depends(require_permission("photos:upload")),
                            db: Session = Depends(get_db)):
    """Uploads an origin's map image (origin_countries.map_image_url) from the admin's device."""
    return _upload_origin_image("map", origin_id, file, db)


@app.post("/photo/change_profile_background")
async def change_profile_background(user_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(get_current_user_via_http), db: Session = Depends(get_db)):
    """Загрузить фоновое изображение профиля."""
    if user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Вы можете загружать только свой фон профиля")
    validate_image_mime(file)
    try:
        # Delete old background from S3 if exists
        old_bg = get_profile_bg_image(db, user_id)
        if old_bg:
            try:
                delete_s3_file(old_bg)
            except Exception:
                pass

        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("profile_bg", user_id, extension=result.extension)
        bg_url = upload_file_to_s3(result.data, unique_filename, subdirectory="profile_backgrounds", content_type=result.content_type)
        update_profile_bg_image(db, user_id, bg_url)
        return {"message": "Фон профиля успешно загружен", "profile_bg_image": bg_url}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/photo/delete_profile_background")
async def delete_profile_background(user_id: int, current_user = Depends(get_current_user_via_http), db: Session = Depends(get_db)):
    """Удалить фоновое изображение профиля."""
    if user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Вы можете удалить только свой фон профиля")
    try:
        bg_url = get_profile_bg_image(db, user_id)
        if not bg_url:
            raise HTTPException(status_code=404, detail="Фон профиля не установлен")

        delete_s3_file(bg_url)
        update_profile_bg_image(db, user_id, None)
        return {"message": "Фон профиля успешно удалён"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/change_recipe_image")
async def change_recipe_image(recipe_id: int = Form(...), file: UploadFile = File(...), current_user = Depends(require_permission("photos:upload")), db: Session = Depends(get_db)):
    """
    Загружает или заменяет иконку рецепта (Recipe.icon).
    Также обновляет image у авто-созданного предмета-рецепта (item_type='recipe').
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = generate_unique_filename("recipe_image", recipe_id, extension=result.extension)
        image_url = upload_file_to_s3(result.data, unique_filename, subdirectory="recipes", content_type=result.content_type)

        update_recipe_image(db, recipe_id, image_url)

        return {
            "message": "Изображение рецепта успешно загружено",
            "image_url": image_url
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/upload_archive_image")
async def upload_archive_image(
    file: UploadFile = File(...),
    current_user=Depends(require_permission("photos:upload")),
):
    """
    Загружает изображение для статьи архива (Lore Wiki).
    Не привязано к конкретной сущности — просто загружает файл в S3 и возвращает URL.
    URL затем вставляется в HTML-контент статьи через WYSIWYG-редактор.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        timestamp = int(time.time())
        unique_filename = f"archive_{uuid4().hex}_{timestamp}{result.extension}"
        image_url = upload_file_to_s3(
            result.data, unique_filename, subdirectory="archive_images", content_type=result.content_type
        )

        return {"image_url": image_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/admin/cosmetics/frames/upload")
async def upload_cosmetic_frame_image(
    file: UploadFile = File(...),
    current_user=Depends(require_permission("cosmetics:create")),
):
    """
    Загружает изображение рамки аватара (PNG/GIF → WebP/GIF) в S3.
    Возвращает URL загруженного файла.
    Только для администраторов с правом cosmetics:create.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        timestamp = int(time.time())
        unique_filename = f"frame_{uuid4().hex}_{timestamp}{result.extension}"
        image_url = upload_file_to_s3(
            result.data, unique_filename, subdirectory="cosmetic_frames", content_type=result.content_type
        )

        return {"url": image_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/admin/cosmetics/backgrounds/upload")
async def upload_cosmetic_background_image(
    file: UploadFile = File(...),
    current_user=Depends(require_permission("cosmetics:create")),
):
    """
    Загружает изображение подложки сообщений (PNG/GIF → WebP/GIF) в S3.
    Возвращает URL загруженного файла.
    Только для администраторов с правом cosmetics:create.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        timestamp = int(time.time())
        unique_filename = f"background_{uuid4().hex}_{timestamp}{result.extension}"
        image_url = upload_file_to_s3(
            result.data, unique_filename, subdirectory="cosmetic_backgrounds", content_type=result.content_type
        )

        return {"url": image_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


TAROT_IMAGE_FOLDER = "tarot_images"
TAROT_IMAGE_KINDS = {"face", "back"}


@app.post("/photo/upload_tarot_image")
async def upload_tarot_image(
    file: UploadFile = File(...),
    kind: str = Form(...),
    card_id: Optional[int] = Form(None),
    current_user=Depends(require_permission("activities:update")),
):
    """Face of a major arcana (`kind=face`, `card_id` 0..21) or the card back (`kind=back`) for the
    «Карты Таро» daily draw (FEAT-265). Not tied to an entity here: battle-pass-service saves the URL
    and only accepts URLs from this `tarot_images/` folder."""
    if kind not in TAROT_IMAGE_KINDS:
        raise HTTPException(status_code=400, detail="Неизвестный тип изображения")
    if kind == "face" and (card_id is None or card_id < 0 or card_id > 21):
        raise HTTPException(status_code=400, detail="Номер аркана должен быть от 0 до 21")
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        suffix = f"{card_id}" if kind == "face" else "back"
        unique_filename = f"tarot_{suffix}_{uuid4().hex}_{int(time.time())}{result.extension}"
        image_url = upload_file_to_s3(
            result.data, unique_filename, subdirectory=TAROT_IMAGE_FOLDER, content_type=result.content_type
        )
        return {"image_url": image_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


CALENDAR_IMAGE_FOLDER = "calendar_images"


@app.post("/photo/upload_calendar_image")
async def upload_calendar_image(
    file: UploadFile = File(...),
    current_user=Depends(require_permission("activities:update")),
):
    """Illustration of a month's login-calendar theme (FEAT-265). Not tied to an entity: battle-pass-service
    saves the URL and only accepts URLs from this `calendar_images/` folder."""
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        unique_filename = f"calendar_{uuid4().hex}_{int(time.time())}{result.extension}"
        image_url = upload_file_to_s3(
            result.data, unique_filename, subdirectory=CALENDAR_IMAGE_FOLDER, content_type=result.content_type
        )
        return {"image_url": image_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/upload_episode_image")
async def upload_episode_image(
    file: UploadFile = File(...),
    crop_x: Optional[float] = Form(None),
    crop_y: Optional[float] = Form(None),
    crop_width: Optional[float] = Form(None),
    crop_height: Optional[float] = Form(None),
    current_user=Depends(get_current_user_via_http),
):
    """Picture for a player's episode, its location or a mini-role (FEAT-179).
    Not tied to an entity — the URL is saved by locations-service, which only
    accepts URLs from this `episode_images/` folder."""
    validate_image_mime(file)
    box = avatar_crop.crop_box(crop_x, crop_y, crop_width, crop_height)
    try:
        image_url = avatar_crop.upload_framed(
            file.file, f"episode_{current_user.id}_{uuid4().hex}_{int(time.time())}", "episode_images", box)
        return {"image_url": image_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


# Folders whose pictures belong to nothing in the DB yet (a mini-role or a
# character request saves the URL itself), so any signed-in player may re-frame them.
REFRAMABLE_FOLDERS = {"episode_images", "character_avatar_drafts"}


@app.post("/photo/recrop_image")
async def recrop_image(
    image_url: str = Form(...),
    crop_x: float = Form(...),
    crop_y: float = Form(...),
    crop_width: float = Form(...),
    crop_height: float = Form(...),
    current_user=Depends(get_current_user_via_http),
):
    """A new frame for a mini-role or character-request picture; returns its URL.
    The caller stores it — nothing is written here."""
    if avatar_crop.folder_of(image_url) not in REFRAMABLE_FOLDERS:
        raise HTTPException(status_code=400, detail="Эту картинку нельзя перекадрировать")
    try:
        return {"image_url": avatar_crop.reframe(image_url, (crop_x, crop_y, crop_width, crop_height))}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/upload_ticket_attachment")
async def upload_ticket_attachment(
    file: UploadFile = File(...),
    current_user=Depends(get_current_user_via_http),
):
    """
    Загружает изображение-вложение для тикета поддержки.
    Не привязано к конкретной сущности — загружает файл в S3 и возвращает URL.
    URL сохраняется в поле attachment_url сообщения тикета.
    Доступно любому авторизованному пользователю.
    """
    validate_image_mime(file)
    try:
        result = convert_to_webp(file.file)
        timestamp = int(time.time())
        unique_filename = f"ticket_{uuid4().hex}_{timestamp}{result.extension}"
        image_url = upload_file_to_s3(
            result.data, unique_filename, subdirectory="ticket_attachments", content_type=result.content_type
        )

        return {"image_url": image_url}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/photo/upload_character_request_avatar")
async def upload_character_request_avatar(
    file: UploadFile = File(...),
    crop_x: Optional[float] = Form(None),
    crop_y: Optional[float] = Form(None),
    crop_width: Optional[float] = Form(None),
    crop_height: Optional[float] = Form(None),
    current_user=Depends(get_current_user_via_http),
):
    """
    Загружает аватар для заявки на создание персонажа (FEAT-154).

    Персонажа ещё не существует, поэтому запись в БД не делается — файл кладётся
    в S3 и возвращается постоянный URL, который клиент передаёт в теле заявки.
    Доступно любому авторизованному пользователю.
    """
    validate_image_mime(file)
    box = avatar_crop.crop_box(crop_x, crop_y, crop_width, crop_height)
    try:
        avatar_url = avatar_crop.upload_framed(
            file.file, f"char_draft_{uuid4().hex}_{int(time.time())}", "character_avatar_drafts", box)

        return {"avatar_url": avatar_url}
    except HTTPException:
        raise
    except ValueError as e:
        # convert_to_webp сигнализирует о превышении лимита размера через ValueError.
        # Отличаем его от «битого» изображения, чтобы вернуть корректный статус.
        if "exceeds" in str(e).lower():
            raise HTTPException(
                status_code=413,
                detail="Файл слишком большой. Максимальный размер — 15 МБ.",
            )
        raise HTTPException(
            status_code=400,
            detail="Не удалось обработать изображение. Загрузите корректный файл изображения.",
        )
    except Exception as e:
        # Полный текст исключения — только в лог: наружу не должны утекать
        # внутренности boto3/S3/Pillow (имена бакетов, пути, стектрейсы).
        print(f"upload_character_request_avatar failed: {e!r}")
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail="Не удалось загрузить изображение. Попробуйте позже.",
        )
