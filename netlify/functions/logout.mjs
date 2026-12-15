import { handleRoute } from '../lib/intel-api.mjs';

export default (req) => handleRoute('logout', req);

export const config = { path: '/api/logout' };
