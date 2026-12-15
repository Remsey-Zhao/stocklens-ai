import { handleRoute } from '../lib/intel-api.mjs';

export default (req) => handleRoute('me', req);

export const config = { path: '/api/me' };
