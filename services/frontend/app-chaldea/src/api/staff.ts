import axios from 'axios';

/** FEAT-264: one card of the public «Администрация» page (GET /users/staff) */
export interface StaffMember {
  user_id: number;
  username: string;
  avatar: string | null;
  role: string;
  role_display_name: string | null;
  role_level: number;
  staff_duties: string | null;
  staff_order: number;
}

export interface StaffProfileUpdate {
  staff_duties?: string | null;
  staff_order?: number;
  staff_hidden?: boolean;
}

export interface StaffProfileResponse {
  user_id: number;
  username: string;
  staff_duties: string | null;
  staff_order: number;
  staff_hidden: boolean;
}

export const STAFF_DUTIES_MAX_LENGTH = 200;

export const getStaff = async (): Promise<StaffMember[]> => {
  const { data } = await axios.get<StaffMember[]>('/users/staff');
  return data;
};

export const updateStaffProfile = async (
  userId: number,
  payload: StaffProfileUpdate,
): Promise<StaffProfileResponse> => {
  const { data } = await axios.put<StaffProfileResponse>(`/users/admin/staff/${userId}`, payload);
  return data;
};
