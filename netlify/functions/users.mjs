import { handleRoute } from '../lib/intel-api.mjs';

export default (req) => handleRoute('users', req);

export const config = { path: '/api/users' };
