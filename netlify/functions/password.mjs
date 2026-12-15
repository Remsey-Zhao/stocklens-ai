import { handleRoute } from '../lib/intel-api.mjs';

export default (req) => handleRoute('password', req);

export const config = { path: '/api/password' };
