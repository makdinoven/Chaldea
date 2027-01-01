"""FEAT-279: `GET /locations/regions/lookup` also returns each region's `country_id`.

The recipe menu groups the cook's dishes country → region by `items.origin_region_id`; the country
is derived from this lookup. The field is additive (old consumers read id/name only).
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

import crud
import schemas


@pytest.mark.asyncio
async def test_lookup_rows_carry_country_id():
    result = MagicMock()
    result.all.return_value = [(3, "Хопфенау", 1), (9, "Мэттанхейм", 2)]
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)

    rows = await crud.get_regions_lookup(session)

    assert rows == [
        {"id": 3, "name": "Хопфенау", "country_id": 1},
        {"id": 9, "name": "Мэттанхейм", "country_id": 2},
    ]


def test_schema_field_is_optional():
    assert schemas.RegionLookup(id=1, name="Край").country_id is None
    assert schemas.RegionLookup(id=1, name="Край", country_id=4).country_id == 4
