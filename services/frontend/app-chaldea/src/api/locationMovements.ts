import axios from 'axios';
import { BASE_URL } from './api';
import type { MovementFeedResponse, MovementItem } from '../types/locationMovements';

/** FEAT-250: who came and went (last 24 h, newest first, at most `limit`). Public. */
export const fetchLocationMovements = async (
  locationId: number | string,
  limit = 30,
): Promise<MovementItem[]> => {
  const { data } = await axios.get<MovementFeedResponse>(
    `${BASE_URL}/locations/${locationId}/movements`,
    { params: { limit } },
  );
  return Array.isArray(data?.items) ? data.items : [];
};
