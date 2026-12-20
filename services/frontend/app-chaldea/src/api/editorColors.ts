import axios from 'axios';
import { BASE_URL_DEFAULT } from './api';

/** The player's own post-editor colours, one set per account (FEAT-254). */
export interface EditorColors {
  saved_colors: string[];
  last_color: string | null;
}

export interface EditorColorsUpdate {
  saved_colors?: string[];
  last_color?: string | null;
}

export const fetchEditorColors = () =>
  axios.get<EditorColors>(`${BASE_URL_DEFAULT}/users/me/editor-colors`);

export const updateEditorColors = (data: EditorColorsUpdate) =>
  axios.put<EditorColors>(`${BASE_URL_DEFAULT}/users/me/editor-colors`, data);
