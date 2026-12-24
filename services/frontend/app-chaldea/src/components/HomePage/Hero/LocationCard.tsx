import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronRight, MapPin } from 'lucide-react';
import { fetchHouseLocationId, fetchLocationImage } from '../../../api/homeRegionMap';
import { useAppSelector } from '../../../redux/store';
import { currentPlace } from './currentPlace';

/**
 * FEAT-262: «Ты сейчас в …» — one clickable card under the portrait with the place's own picture.
 * The picture is decoration only: if its request fails, the card still renders with the name from /users/me.
 */
const LocationCard = () => {
  const character = useAppSelector((state) => state.user.character);
  const place = currentPlace(character);
  const houseId = character?.current_house?.house_id ?? null;
  const locationId = character?.current_location?.id ?? null;
  const [image, setImage] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setImage(null);
    (async () => {
      try {
        // in a house room — the picture of the house's own location
        const at = houseId ? await fetchHouseLocationId(houseId) : locationId;
        if (!at) return;
        const url = await fetchLocationImage(at);
        if (alive) setImage(url);
      } catch {
        /* no picture — the fallback fill is shown, the card itself keeps working */
      }
    })();
    return () => {
      alive = false;
    };
  }, [houseId, locationId]);

  if (!place) {
    return (
      <div className="flex h-[78px] w-full max-w-[340px] items-center gap-3 rounded-card border border-white/10 bg-black/30 px-4 text-left">
        <MapPin size={18} className="shrink-0 text-white/35" strokeWidth={1.5} />
        <span className="font-serif text-base italic text-white/55">Где-то в пути</span>
      </div>
    );
  }

  return (
    <Link
      to={place.to}
      title={`Ты сейчас в: ${place.label}`}
      className="group relative flex h-[78px] w-full max-w-[340px] items-center overflow-hidden rounded-card border border-gold/30 bg-black/40 text-left shadow-card transition-[border-color,box-shadow] duration-300 ease-site hover:border-gold/70 hover:shadow-[0_0_18px_rgba(240,217,92,0.28)]"
    >
      {image ? (
        <span
          aria-hidden
          className="absolute inset-0 bg-cover bg-center transition-transform duration-700 ease-site group-hover:scale-[1.06]"
          style={{ backgroundImage: `url(${image})` }}
        />
      ) : (
        <span aria-hidden className="absolute inset-0 flex items-center justify-end pr-14 text-gold/15">
          <MapPin size={44} strokeWidth={1} />
        </span>
      )}
      <span aria-hidden className="absolute inset-0 bg-gradient-to-r from-black/85 via-black/55 to-black/25" />

      <span className="relative z-10 flex min-w-0 flex-1 flex-col gap-0.5 px-4">
        <span className="text-[10px] uppercase tracking-[0.18em] text-white/55">Ты сейчас в</span>
        <span className="gold-text truncate text-base font-medium uppercase tracking-[0.06em] sm:text-[17px]">
          {place.label}
        </span>
      </span>
      <ChevronRight
        size={20}
        strokeWidth={1.5}
        className="relative z-10 mr-3 shrink-0 text-gold/70 transition-transform duration-300 ease-site group-hover:translate-x-0.5 group-hover:text-gold-light"
      />
    </Link>
  );
};

export default LocationCard;
