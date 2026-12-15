import { handleRoute } from '../lib/intel-api.mjs';

export default (req) => handleRoute('login', req);

export const config = { path: '/api/login' };
